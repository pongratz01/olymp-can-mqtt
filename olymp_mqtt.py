#!/usr/bin/env python3
"""Olymp-Kessel (Elfatherm E6 / BM8) -> MQTT -> Home Assistant.

Hoert am CAN-Bus mit, dekodiert die Elster-Telegramme und veroeffentlicht
die Werte per MQTT. Optional ([abfrage] aktiv = true) fragt er zusaetzlich
einige Werte regelmaessig ab - ausschliesslich mit LESE-Anfragen (Typ 1).
Eine Funktion zum Schreiben gibt es in diesem Programm nicht. Home Assistant
legt das Geraet "Olymp Heizung" ueber MQTT-Discovery automatisch an.

Live:     python3 olymp_mqtt.py --config /etc/olymp-mqtt.ini
Test:     python3 olymp_mqtt.py --file olymp_nacht.txt --dry-run
          (spielt einen candump -ta Mitschnitt ab, ohne MQTT)
"""
import argparse
import configparser
import json
import os
import re
import signal
import socket
import struct
import sys
import time

VERSION = "0.6.0"
DEVICE_ID = "olymp_h220"

# ---------------------------------------------------------------- Elster-Protokoll

E6, BM8, HK2 = 0x180, 0x302, 0x602


def decode(can_id, data):
    """Elster-Telegramm -> (sender, typ, index, rohwert) oder None."""
    if len(data) < 5:
        return None
    mtype = data[0] & 0x0F
    if data[2] == 0xFA:
        if len(data) < 7:
            return None
        index, raw = (data[3] << 8) | data[4], (data[5] << 8) | data[6]
    else:
        index, raw = data[2], (data[3] << 8) | data[4]
    return can_id, mtype, index, raw


def read_request(sender, target, index):
    """LESE-Anfrage (Typ 1) im Format des BM8. Der E6 versteht nur die Kurzform
    (Index < 0x100), das BM8 zusaetzlich die erweiterte Form mit 0xFA."""
    head = [((target >> 7) << 4) | 1, target & 0x7F]
    if index < 0x100:
        body = [index, 0x0C, 0xFD, 0x00, 0x00]
    else:
        body = [0xFA, index >> 8, index & 0xFF, 0x0C, 0xFD]
    return struct.pack("=IB3x8s", sender, 7, bytes(head + body + [0]))


class Poller:
    def __init__(self, sender, start):
        self.sender = sender
        # gestaffelt starten, damit nicht alles auf einmal kommt
        self.due = {(t, i): start + 5 + n * 2 for n, (t, i, _) in enumerate(POLL)}
        self.every = {(t, i): sec for t, i, sec in POLL}
        self.last = 0
        self.errors = 0

    def next_frame(self, now):
        if now - self.last < POLL_GAP:
            return None
        key = min(self.due, key=self.due.get)
        if self.due[key] > now:
            return None
        self.due[key] = now + self.every[key]
        self.last = now
        return read_request(self.sender, *key)


def temp(raw):
    v = raw - 0x10000 if raw & 0x8000 else raw
    return round(v / 10, 1)


def little(raw):
    return ((raw & 0xFF) << 8) | (raw >> 8)


CLOCK = 0x780


# ---------------------------------------------------------------- Entitaeten
# key: (Name, Absender, Index, Art, Komponente, Extras)
#   Art "t" = Temperatur 1/10 °C, "on" = Status little-endian (1 = an)
#   expire: Sekunden ohne Telegramm, nach denen HA den Wert als nicht verfuegbar zeigt
T = {"device_class": "temperature", "unit_of_measurement": "°C", "state_class": "measurement"}
RUN = {"device_class": "running"}

BUS_VALUES = {
    "aussen":            ("Außentemperatur",             E6,  0x0C, "t", "sensor", dict(T, expire=1200)),
    "kessel_ist":        ("Kessel-Isttemperatur",        E6,  0x0D, "t", "sensor", dict(T, expire=1200)),
    "kessel_soll":       ("Kessel-Soll (Regler)",        E6,  0x02, "t", "sensor", dict(T, expire=1200)),
    "kessel_anforderung": ("Kessel-Anforderung Heizkreis", BM8, 0x02, "t", "sensor", dict(T, expire=1200)),
    "ww_ist":            ("Warmwasser-Isttemperatur",    E6,  0x0E, "t", "sensor", dict(T, expire=1200)),
    "ww_soll":           ("Warmwasser-Solltemperatur",   E6,  0x03, "t", "sensor", dict(T, expire=1200)),
    "vorlauf_ist":       ("Vorlauf-Isttemperatur",       HK2, 0x0F, "t", "sensor", dict(T, expire=1200)),
    "vorlauf_soll":      ("Vorlauf-Solltemperatur",      BM8, 0x04, "t", "sensor", dict(T, expire=1200)),
    "brenner":           ("Brenner",                     E6,  0x51, "on", "binary_sensor", dict(RUN, expire=1200)),
    "pumpe":             ("Heizkreispumpe",              HK2, 0x52, "on", "binary_sensor", dict(RUN, expire=1200)),
    "mischer_waermer":   ("Mischer fährt wärmer",        HK2, 0x56, "on", "binary_sensor", dict(RUN, expire=1200)),
    "mischer_kaelter":   ("Mischer fährt kälter",        HK2, 0x57, "on", "binary_sensor", dict(RUN, expire=1200)),
    # unique_id bleibt "bm8_0x59", damit HA den Verlauf behaelt (bestaetigt 05.12.: 0 um 13:21, 1 ab 15:00:25)
    "bm8_0x59":          ("Warmwasser-Freigabe",         BM8, 0x59, "on", "binary_sensor",
                          dict(expire=1200, icon="mdi:water-boiler")),
    # --- nur mit aktiver Abfrage ---
    "feststoffkessel":   ("Feststoffkessel-Temperatur",  E6,  0x16, "t", "sensor", dict(T, expire=1200)),
    "e6_fuehler_17":     ("Feststoff-Rücklauf",          E6,  0x17, "t", "sensor", dict(T, expire=1200)),
    "raum_ist":          ("Raumtemperatur BM8",          BM8, 0x11, "t", "sensor", dict(T, expire=600)),
    "raum_soll_1":       ("Raum-Soll 1 (BM8)",           BM8, 0x05, "t", "sensor", dict(T, expire=10800, entity_category="diagnostic")),
    "raum_soll_absenk":  ("Absenktemperatur (BM8)",      BM8, 0x08, "t", "sensor", dict(T, expire=10800, entity_category="diagnostic")),
    "ww_soll_bm8":       ("WW-Soll BM8 (ohne Wirkung bei HK2)",       BM8, 0x13, "t", "sensor", dict(T, expire=10800, entity_category="diagnostic")),
    "heizkurve":         ("Heizkurve (BM8)",             BM8, 0x010E, "c", "sensor",
                          dict(expire=10800, icon="mdi:chart-bell-curve-cumulative", entity_category="diagnostic")),
    "heizgrenze_tag":    ("Heizgrenze Tag (BM8)",        BM8, 0x0116, "t", "sensor", dict(T, expire=10800, entity_category="diagnostic")),
    "heizgrenze_nacht":  ("Heizgrenze Nacht (BM8)",      BM8, 0x0117, "t", "sensor", dict(T, expire=10800, entity_category="diagnostic")),
    "programmschalter":  ("Programmschalter BM8 (0x0112)", BM8, 0x0112, "n", "sensor",
                          dict(expire=600, icon="mdi:cog-outline", entity_category="diagnostic")),
    "hk_status":         ("Heizkreis-Status BM8 (0x6E)", BM8, 0x6E, "i", "sensor",
                          dict(expire=600, icon="mdi:cog-outline", entity_category="diagnostic")),
    "raum_soll_aktuell": ("Raum-Soll wirksam (BM8)",     BM8, 0x12, "t", "sensor",
                          dict(T, expire=600, entity_category="diagnostic")),
    # E6 0x59 = Freigabe Ölkessel (bestätigt 06./07.12.: 0 solange die Feststoffpumpe läuft, 1 danach -
    # der Brenner startete eine Minute nach dem Wechsel auf 1)
    "e6_0x59":           ("Ölkessel freigegeben", E6, 0x59, "on", "binary_sensor",
                          dict(expire=600, entity_category="diagnostic")),
    "betriebsart":       ("Status 0x58 (BM8)",      BM8, 0x58, "n", "sensor",
                          dict(expire=1200, icon="mdi:cog-outline", entity_category="diagnostic")),
}
BY_SOURCE = {(v[1], v[2]): k for k, v in BUS_VALUES.items()}
NAMES = {E6: "E6", BM8: "BM8", HK2: "HK2"}

# Fehlernummern laut Anleitung Kesselregler (RegelStar/E6) und BM8.
# Im Bus steht die Nummer im oberen Byte des Fehlercodes (0x5945 -> E89).
FAKH = "Fachmann rufen."
FUEHLER = "Fühler oder Kabel unterbrochen/kurzgeschlossen. " + FAKH
FEHLER = {
    60: ("Störung STB", "Der Sicherheitstemperaturbegrenzer hat ausgelöst – der Kessel war zu heiß. "
         "Kessel abkühlen lassen und " + FAKH),
    61: ("Brenner-Störung (S3)", "Brenner ist auf Störung. Ölvorrat prüfen, dann einmal die Entstörtaste am "
         "Brenner drücken. Geht er wieder auf Störung: " + FAKH),
    67: ("Kollektorfühler 2", FUEHLER), 68: ("Kollektorfühler 1", FUEHLER),
    69: ("Vorlauffühler HK2", "Der Mischer kann nicht mehr richtig regeln. " + FUEHLER),
    70: ("Vorlauffühler defekt", "Der Mischer kann nicht mehr richtig regeln. " + FUEHLER),
    73: ("Speicherfühler unten", FUEHLER), 74: ("Solarzonenfühler", FUEHLER),
    75: ("Außenfühler defekt", "Die Heizung rechnet mit einem Ersatzwert und heizt evtl. zu viel oder zu wenig. "
         + FUEHLER),
    76: ("Speicherfühler defekt", "Warmwasser/Speicher wird evtl. nicht richtig geladen. " + FUEHLER),
    77: ("Kesselfühler defekt", "Der Kessel regelt nicht mehr richtig. " + FUEHLER),
    78: ("Sammlerfühler", FUEHLER), 79: ("Relais-Fühler defekt", FUEHLER),
    80: ("Raumfühler defekt", FUEHLER), 81: ("EEPROM-Fehler", "Ein Einstellwert wurde auf Werkseinstellung "
         "zurückgesetzt. Einstellungen am Regler und am BM8 prüfen."),
    83: ("Raumfühler HK2 / Pufferfühler unten", FUEHLER), 84: ("Feuchtefühler", FUEHLER),
    89: ("Gerätekennung (Regelgerät erfüllt Systemanforderungen nicht)", "Meist eine kurze Störung am Bus, "
         "die von selbst verschwindet. Bleibt sie stehen: Kessel kurz stromlos machen (RESET). "
         "Kommt sie öfter: " + FAKH),
    90: ("Kennung 0 und 1 am Bus", "Buskennungen der Bedienmodule prüfen (0 und 1 nicht gleichzeitig)."),
    91: ("Buskennung belegt", "Zwei Geräte haben dieselbe Buskennung. BUS-KENNUNG am BM8 prüfen."),
}


def fehler_text(code):
    nr = code >> 8
    name = FEHLER.get(nr, (None,))[0]
    return f"E{nr} {name} (0x{code:04X})" if name else f"0x{code:04X}"


def fehler_info(sender, code):
    nr = code >> 8
    name, hint = FEHLER.get(nr, (None, "Unbekannter Fehlercode – im Handbuch des Kesselreglers nachsehen."))
    return {"geraet": NAMES.get(sender, hex(sender)), "nummer": f"E{nr}" if name else None,
            "code": f"0x{code:04X}", "text": name or "unbekannt", "hinweis": hint}


# Heizkreis-Status des BM8 (Index 0x6E, big-endian). Vorlaeufig: 05.12. Tag = 2, Absenkung = 1
HK_STATUS = {1: "Absenkbetrieb", 2: "Heizbetrieb"}

# Programmschalter des BM8 (Index 0x0112, little-endian) - am Geraet bestaetigt
PROGRAMME = {
    1: "Bereitschaft",
    3: "Nachtbetrieb",
    4: "Sommerbetrieb",
    5: "Tagbetrieb",
    11: "Automatik 1",
    12: "Automatik 2",
}

DERIVED = {
    "brenner_starts":       ("Brennerstarts gesamt", "sensor",
                             {"state_class": "total_increasing", "icon": "mdi:fire"}),
    "brenner_laufzeit":     ("Brennerlaufzeit gesamt", "sensor",
                             {"device_class": "duration", "unit_of_measurement": "h", "state_class": "total_increasing"}),
    "oel":                  ("Ölverbrauch gesamt", "sensor",
                             {"device_class": "volume", "unit_of_measurement": "L", "state_class": "total_increasing"}),
    "brenner_starts_heute": ("Brennerstarts heute", "sensor",
                             {"state_class": "total_increasing", "icon": "mdi:fire"}),
    "brenner_laufzeit_heute": ("Brennerlaufzeit heute", "sensor",
                             {"device_class": "duration", "unit_of_measurement": "min", "state_class": "total_increasing"}),
    "oel_heute":            ("Ölverbrauch heute", "sensor",
                             {"device_class": "volume", "unit_of_measurement": "L", "state_class": "total_increasing"}),
    "mischer_fahrten_heute": ("Mischer-Fahrten heute", "sensor",
                             {"state_class": "total_increasing", "icon": "mdi:valve"}),
    "mischer_laufzeit_heute": ("Mischer-Laufzeit heute", "sensor",
                             {"device_class": "duration", "unit_of_measurement": "min", "state_class": "total_increasing"}),
    "heizbetrieb":          ("Heizbetrieb", "sensor",
                             {"device_class": "enum", "icon": "mdi:theme-light-dark",
                              "options": sorted(set(HK_STATUS.values())) + ["unbekannt"], "expire_after": 600}),
    "programm":             ("Betriebsart", "sensor",
                             {"device_class": "enum", "icon": "mdi:radiator",
                              "options": sorted(set(PROGRAMME.values())) + ["unbekannt"], "expire_after": 600}),
    "holz_nachlegen":       ("Holz nachlegen", "binary_sensor",
                             {"icon": "mdi:fireplace-off", "expire_after": 1200}),
    "brenner_status":       ("Brennerstatus", "sensor",
                             {"device_class": "enum", "icon": "mdi:fire",
                              "options": ["Läuft", "Bereit", "Gesperrt (Holzofen)"], "expire_after": 1200}),
    "holzbetrieb":          ("Holzofen heizt", "binary_sensor",
                             {"icon": "mdi:fireplace", "expire_after": 600}),
    "mischer_alarm":        ("Mischer reagiert nicht", "binary_sensor", {"device_class": "problem"}),
    "uhr_abweichung":       ("Uhr-Abweichung Heizung", "sensor",
                             {"unit_of_measurement": "min", "state_class": "measurement",
                              "icon": "mdi:clock-alert-outline", "expire_after": 1200}),
    "fehler":               ("Fehlermeldung", "sensor", {"icon": "mdi:alert-circle-outline",
                                                       "entity_category": "diagnostic"}),
}

# Regelmaessige LESE-Anfragen: (Ziel, Index, alle N Sekunden)
POLL = [
    (E6, 0x0E, 60),        # Warmwasser-Ist (Zapfen erkennen)
    (BM8, 0x11, 120),      # Raumtemperatur am BM8
    (E6, 0x02, 300), (E6, 0x03, 300), (E6, 0x16, 300), (E6, 0x17, 300),
    (BM8, 0x05, 3600), (BM8, 0x08, 3600), (BM8, 0x13, 3600),
    (BM8, 0x0112, 60),     # Betriebsart
    (BM8, 0x6E, 60),       # Heizbetrieb / Absenkung
    (E6, 0x59, 60),        # Freigabe Ölkessel / Holzbetrieb
    (BM8, 0x01, 60),       # Fehler des BM8 (meldet es sonst nur einmal, nie das Ende)
    (BM8, 0x12, 300),      # Raum-Soll aktuell (Beobachtung)
    (BM8, 0x010E, 3600), (BM8, 0x0116, 3600), (BM8, 0x0117, 3600),
]
POLL_GAP = 1.0         # s zwischen zwei Anfragen

MAX_GAP = 300          # s ohne Telegramm -> Bus gilt als still, Zaehler pausieren
SAVE_EVERY = 300       # s Zaehlerstaende sichern
REPEAT_EVERY = 60      # s gleichen Wert hoechstens so oft erneut senden


# ---------------------------------------------------------------- Zustand

class Olymp:
    def __init__(self, cfg, publish, state_file=None):
        self.cfg = cfg
        self.publish = publish            # publish(key, wert)
        self.state_file = state_file
        self.v = {}                       # key -> (wert, zeit)
        self.errors = {}                  # sender -> Fehlercode
        self.sent = {}                    # key -> (wert, zeit)
        self.last_frame = None
        self.last_tick = None
        self.last_save = 0
        self.alarm_since = None
        self.alarm = False
        self.ofen_hist = []               # (zeit, Ofentemperatur) der letzten ~90 min
        self.nachlegen = None
        self.events = []                  # fuer --dry-run
        self.c = {"starts": 0, "laufzeit_s": 0.0, "day": None,
                  "starts_d": 0, "laufzeit_d_s": 0.0, "mischer_n_d": 0, "mischer_s_d": 0.0}
        self.load()

    # -- Zaehler sichern
    def load(self):
        if self.state_file and os.path.exists(self.state_file):
            try:
                with open(self.state_file) as f:
                    self.c.update(json.load(f))
            except (OSError, ValueError) as e:
                print(f"Zaehlerdatei nicht lesbar ({e}) - starte bei 0", file=sys.stderr)

    def save(self):
        if not self.state_file:
            return
        tmp = self.state_file + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.c, f)
        os.replace(tmp, self.state_file)

    def get(self, key, max_age=None, now=None):
        if key not in self.v:
            return None
        val, t = self.v[key]
        if max_age is not None and now - t > max_age:
            return None
        return val

    # -- Telegramm verarbeiten
    def frame(self, can_id, data, now):
        self.tick(now)                    # Laufzeiten bis jetzt aufsummieren (alter Zustand)
        self.last_frame = now
        m = decode(can_id, data)
        if not m:
            return
        sender, mtype, index, raw = m
        # Messwerte stehen in Schreib-/Rundsende- (0) und Antwort-Telegrammen (2)
        if mtype not in (0, 2) or raw in (0xFFFF, 0x0CFD, 0x8000) or index == 0xFFFF:
            return
        if index == 0x01:
            self.set_error(sender, raw, now)
            return
        if index == 0x09 and mtype == 0 and sender in (CLOCK, BM8):
            self.clock(raw, now)
            return
        key = BY_SOURCE.get((sender, index))
        if not key:
            return
        kind = BUS_VALUES[key][3]
        if kind == "t":
            val = temp(raw)
        elif kind == "c":
            val = round(raw / 100, 2)
        elif kind == "n":
            val = little(raw)
        elif kind == "i":
            val = raw
        else:
            val = little(raw) == 1
        old = self.get(key)
        self.v[key] = (val, now)
        self.edges(key, old, val, now)
        self.send(key, val, now)
        if key == "e6_0x59":
            self.send("holzbetrieb", not val, now)
            if val and self.nachlegen:          # Pumpe aus -> Ofen ist aus, keine Erinnerung mehr
                self.set_nachlegen(False, now)
        if key == "feststoffkessel":
            self.check_nachlegen(val, now)
        if key in ("brenner", "e6_0x59"):
            self.send_brenner_status(now)
        if key == "hk_status":
            if val not in HK_STATUS:
                print(f"Unbekannter Heizkreis-Status {val} - bitte melden", flush=True)
            self.send("heizbetrieb", HK_STATUS.get(val, "unbekannt"), now)
        if key == "programmschalter":
            if val not in PROGRAMME:
                print(f"Unbekannte Betriebsart {val} - bitte melden", flush=True)
            self.send("programm", PROGRAMME.get(val, "unbekannt"), now)

    def set_nachlegen(self, on, now):
        if on != self.nachlegen:
            self.events.append((now, "Holz nachlegen" if on else "Holz nachlegen: erledigt/aus"))
        self.nachlegen = on
        self.send("holz_nachlegen", on, now, force=True)

    def check_nachlegen(self, ofen, now):
        """Erinnerung, wenn der Holzofen ausbrennt: Pumpe läuft noch, Ofen unter Schwelle
        und seit ~30 min deutlich fallend. Aus, sobald er wieder steigt (nachgelegt)
        oder die Pumpe abschaltet."""
        c = self.cfg
        self.ofen_hist = [(t, v) for t, v in self.ofen_hist if now - t <= 90 * 60] + [(now, ofen)]
        holz = self.get("e6_0x59", 600, now) is False
        old = [v for t, v in self.ofen_hist if now - t >= c["holz_minuten"] * 60]
        ref = old[-1] if old else None
        recent = [v for t, v in self.ofen_hist if now - t <= 20 * 60]
        if not holz:
            on = False
        elif self.nachlegen and ofen >= min(recent) + c["holz_abfall"]:
            on = False                           # steigt wieder -> nachgelegt
        elif ref is not None and ofen <= c["holz_unter"] and ref - ofen >= c["holz_abfall"]:
            on = True
        else:
            on = bool(self.nachlegen)
        self.set_nachlegen(on, now)

    def send_brenner_status(self, now):
        brenner, frei = self.get("brenner", 1200, now), self.get("e6_0x59", 600, now)
        if brenner:
            status = "Läuft"
        elif frei is False:
            status = "Gesperrt (Holzofen)"
        elif brenner is False:
            status = "Bereit"
        else:
            return
        self.send("brenner_status", status, now)

    def clock(self, raw, now):
        """Uhrzeit vom Bus (Low-Byte Stunde, High-Byte Minute) mit echter Zeit vergleichen."""
        hh, mm = raw & 0xFF, raw >> 8
        if hh > 23 or mm > 59:
            return
        lt = time.localtime(now)
        real = lt.tm_hour * 60 + lt.tm_min + lt.tm_sec / 60
        # Bus kennt nur volle Minuten -> im Mittel 0,5 min "zu frueh"
        dev = (hh * 60 + mm + 0.5 - real + 720) % 1440 - 720
        self.clock_devs = (getattr(self, "clock_devs", []) + [dev])[-15:]
        med = sorted(self.clock_devs)[len(self.clock_devs) // 2]
        if abs(dev - med) > 3:                 # Uhr wurde verstellt -> neu anfangen
            self.clock_devs, med = [dev], dev
        self.send("uhr_abweichung", int(round(med)), now)

    def set_error(self, sender, raw, now):
        self.errors[sender] = raw
        bad = [f"{NAMES.get(s, hex(s))}: {fehler_text(c)}" for s, c in sorted(self.errors.items()) if c]
        text = ", ".join(bad) if bad else "OK"
        infos = [fehler_info(s, c) for s, c in sorted(self.errors.items()) if c]
        attrs = {"fehler": infos, "hinweis": " ".join(i["hinweis"] for i in infos)}
        self.send("fehler/attr", json.dumps(attrs, ensure_ascii=False), now)
        self.send("fehler", text, now)

    def edges(self, key, old, val, now):
        c = self.c
        if key == "brenner" and old is False and val:
            c["starts"] += 1
            c["starts_d"] += 1
            self.events.append((now, "Brenner an"))
        elif key == "brenner" and old and val is False:
            self.events.append((now, "Brenner aus"))
        elif key in ("mischer_waermer", "mischer_kaelter") and old is False and val:
            c["mischer_n_d"] += 1

    # -- regelmaessig: Laufzeiten, Tageswechsel, Alarm, Sichern
    def tick(self, now):
        c = self.c
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        if c["day"] != day:
            if c["day"] is not None:
                self.events.append((now, f"Tageswechsel {c['day']}: {c['starts_d']} Starts, "
                                         f"{c['laufzeit_d_s'] / 60:.0f} min Brenner, "
                                         f"{c['laufzeit_d_s'] / 3600 * self.cfg['oel_l_h']:.1f} l, "
                                         f"{c['mischer_n_d']} Mischerfahrten"))
            c.update(day=day, starts_d=0, laufzeit_d_s=0.0, mischer_n_d=0, mischer_s_d=0.0)

        bus_ok = self.last_frame is not None and now - self.last_frame <= MAX_GAP
        if self.last_tick is not None and bus_ok:
            dt = min(max(now - self.last_tick, 0), MAX_GAP)
            if self.get("brenner"):
                c["laufzeit_s"] += dt
                c["laufzeit_d_s"] += dt
            if self.get("mischer_waermer") or self.get("mischer_kaelter"):
                c["mischer_s_d"] += dt
        self.last_tick = now
        self.check_alarm(now)

        if now - self.last_save >= SAVE_EVERY:
            self.last_save = now
            self.save()
            self.publish_derived(now)

    def check_alarm(self, now):
        ist = self.get("vorlauf_ist", 1200, now)
        soll = self.get("vorlauf_soll", 1200, now)
        pumpe = self.get("pumpe", 1200, now)
        delta, minutes = self.cfg["alarm_delta"], self.cfg["alarm_minutes"]
        if ist is None or soll is None or not pumpe:
            too_hot = False
        elif self.alarm:
            too_hot = ist > soll + delta / 2      # Hysterese beim Zuruecksetzen
        else:
            too_hot = ist > soll + delta
        if too_hot:
            if self.alarm_since is None:
                self.alarm_since = now
            if not self.alarm and now - self.alarm_since >= minutes * 60:
                self.alarm = True
                self.events.append((now, f"MISCHER-ALARM: Vorlauf {ist} bei Soll {soll} seit {minutes} min"))
                self.send("mischer_alarm", True, now, force=True)
        else:
            self.alarm_since = None
            if self.alarm:
                self.alarm = False
                self.events.append((now, "Mischer-Alarm vorbei"))
                self.send("mischer_alarm", False, now, force=True)

    def publish_derived(self, now):
        c, lph = self.c, self.cfg["oel_l_h"]
        out = {
            "brenner_starts": c["starts"],
            "brenner_laufzeit": round(c["laufzeit_s"] / 3600, 2),
            "oel": round(c["laufzeit_s"] / 3600 * lph, 2),
            "brenner_starts_heute": c["starts_d"],
            "brenner_laufzeit_heute": round(c["laufzeit_d_s"] / 60, 1),
            "oel_heute": round(c["laufzeit_d_s"] / 3600 * lph, 2),
            "mischer_fahrten_heute": c["mischer_n_d"],
            "mischer_laufzeit_heute": round(c["mischer_s_d"] / 60, 1),
            "mischer_alarm": self.alarm,
        }
        for k, val in out.items():
            self.send(k, val, now, force=True)

    def send(self, key, val, now, force=False):
        last = self.sent.get(key)
        if not force and last and last[0] == val and now - last[1] < REPEAT_EVERY:
            return
        self.sent[key] = (val, now)
        self.publish(key, val)

    def republish_all(self, now):
        self.sent.clear()
        for key, (val, _) in self.v.items():
            self.send(key, val, now)
        if self.errors:
            self.set_error(next(iter(self.errors)), self.errors[next(iter(self.errors))], now)
        self.publish_derived(now)


# ---------------------------------------------------------------- MQTT

def payload(val):
    if isinstance(val, bool):
        return "ON" if val else "OFF"
    return str(val)


class Mqtt:
    def __init__(self, cfg):
        import paho.mqtt.client as mqtt
        self.cfg = cfg
        self.base = cfg["topic"]
        self.disc = cfg["discovery_prefix"]
        self.on_ready = None
        try:  # paho-mqtt 2.x
            self.cl = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="olymp-mqtt")
        except AttributeError:  # paho-mqtt 1.x
            self.cl = mqtt.Client(client_id="olymp-mqtt")
        if cfg["user"]:
            self.cl.username_pw_set(cfg["user"], cfg["password"])
        self.cl.will_set(f"{self.base}/status", "offline", retain=True)
        self.cl.on_connect = self._connected
        self.cl.on_message = self._message
        self.cl.on_disconnect = self._disconnected
        self.cl.reconnect_delay_set(1, 60)
        self.cl.connect_async(cfg["host"], cfg["port"], keepalive=60)
        self.cl.loop_start()

    def _connected(self, client, userdata, flags, rc, *props):
        if getattr(rc, "is_failure", rc != 0):
            print(f"MQTT-Verbindung abgelehnt: {rc}", file=sys.stderr)
            return
        print(f"MQTT verbunden mit {self.cfg['host']}:{self.cfg['port']}", flush=True)
        client.subscribe(f"{self.disc}/status")
        self.discovery()
        if self.on_ready:
            self.on_ready()

    def _disconnected(self, client, userdata, *args):
        if getattr(self, "closing", False):
            return
        rc = args[1] if len(args) >= 2 else args[0]   # paho 2.x: flags, rc, props / 1.x: rc
        print(f"MQTT getrennt ({rc}) - verbinde neu. Laeuft das Skript noch ein zweites Mal?", flush=True)

    def _message(self, client, userdata, msg):
        if msg.payload == b"online" and self.on_ready:   # HA neu gestartet
            self.discovery()
            self.on_ready()

    def discovery(self):
        dev = {"identifiers": [DEVICE_ID], "name": "Olymp Heizung", "manufacturer": "Olymp",
               "model": "H220 · Elfatherm E6 · BM8", "sw_version": VERSION}
        items = [(k, v[0], v[4], v[5]) for k, v in BUS_VALUES.items()]
        items += [(k, v[0], v[1], v[2]) for k, v in DERIVED.items()]
        for key, name, comp, extra in items:
            conf = {"name": name, "unique_id": f"{DEVICE_ID}_{key}", "state_topic": f"{self.base}/{key}",
                    "availability_topic": f"{self.base}/status", "device": dev,
                    "origin": {"name": "olymp-mqtt", "sw": VERSION}}
            for k, val in extra.items():
                conf["expire_after" if k == "expire" else k] = val
            if key == "fehler":
                conf["json_attributes_topic"] = f"{self.base}/fehler/attr"
            self.cl.publish(f"{self.disc}/{comp}/{DEVICE_ID}/{key}/config", json.dumps(conf), retain=True)

    def status(self, online):
        self.cl.publish(f"{self.base}/status", "online" if online else "offline", retain=True)

    def __call__(self, key, val):
        self.cl.publish(f"{self.base}/{key}", payload(val), retain=True)

    def close(self):
        self.closing = True
        self.status(False)
        time.sleep(0.5)
        self.cl.loop_stop()
        self.cl.disconnect()


# ---------------------------------------------------------------- Ablauf

LINE = re.compile(r"\((\d+\.\d+)\)\s+can\d+\s+([0-9A-Fa-f]{3,8})\s+\[(\d)\]\s+((?:[0-9A-Fa-f]{2}\s*)+)")


def run_file(path, cfg, show_all):
    pubs = []
    ol = Olymp(cfg, lambda k, v: pubs.append((k, v)))
    n = 0
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = LINE.search(line)
            if m:
                n += 1
                now = float(m.group(1))
                ol.frame(int(m.group(2), 16), bytes.fromhex(m.group(4)), now)
                if show_all:
                    for k, v in pubs:
                        print(f"{time.strftime('%H:%M:%S', time.localtime(now))}  {cfg['topic']}/{k} = {payload(v)}")
                pubs.clear()
    ol.publish_derived(now)
    print(f"{n} Telegramme abgespielt\n\nEreignisse:")
    for t, e in ol.events:
        print(f"  {time.strftime('%d.%m. %H:%M:%S', time.localtime(t))}  {e}")
    print("\nLetzte Werte:")
    for k in BUS_VALUES:
        if k in ol.v:
            print(f"  {BUS_VALUES[k][0]:<32} {payload(ol.v[k][0])}")
    for k, (val, _) in sorted(ol.sent.items()):
        if k in DERIVED:
            print(f"  {DERIVED[k][0]:<32} {payload(val)}")


def run_live(cfg, state_file):
    mq = Mqtt(cfg)
    ol = Olymp(cfg, mq, state_file)
    online = [False]

    def ready():
        mq.status(online[0])
        ol.republish_all(time.time())
    mq.on_ready = ready

    s = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
    s.bind((cfg["iface"],))
    s.settimeout(0.5)
    poll = Poller(cfg["absender"], time.time()) if cfg["abfrage"] else None

    def stop(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    mode = f"fragt als 0x{cfg['absender']:03X} ab (nur lesen)" if poll else "nur mithoeren"
    print(f"olymp-mqtt {VERSION}: {cfg['iface']}, {mode}", flush=True)
    try:
        while True:
            now = time.time()
            try:
                frame = s.recv(16)
                can_id, dlc, data = struct.unpack("=IB3x8s", frame)
                ol.frame(can_id & 0x1FFFFFFF, data[:dlc], time.time())
            except socket.timeout:
                ol.tick(now)
            if poll:
                req = poll.next_frame(time.time())
                if req:
                    try:
                        s.send(req)
                        poll.errors = 0
                    except OSError as e:
                        poll.errors += 1
                        if poll.errors in (1, 100):
                            print(f"Abfrage nicht moeglich ({e}) - ist can0 im listen-only-Modus?", flush=True)
            alive = ol.last_frame is not None and time.time() - ol.last_frame <= MAX_GAP
            if alive != online[0]:
                online[0] = alive
                mq.status(alive)
                print("Bus aktiv" if alive else f"Seit {MAX_GAP} s kein Telegramm - offline", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        ol.save()
        mq.close()


def load_config(path):
    cp = configparser.ConfigParser()
    if path:
        if not cp.read(path, encoding="utf-8"):
            sys.exit(f"Konfiguration {path} nicht gefunden")
    g = lambda sec, key, d: cp.get(sec, key, fallback=d)
    return {
        "host": g("mqtt", "host", "localhost"), "port": int(g("mqtt", "port", "1883")),
        "user": g("mqtt", "user", ""), "password": g("mqtt", "password", ""),
        "topic": g("mqtt", "topic", "olymp"), "discovery_prefix": g("mqtt", "discovery_prefix", "homeassistant"),
        "iface": g("can", "iface", "can0"),
        "abfrage": g("abfrage", "aktiv", "false").strip().lower() in ("1", "true", "ja", "yes", "on"),
        "absender": int(g("abfrage", "absender", "0x700"), 0),
        "oel_l_h": float(g("kessel", "oel_liter_pro_stunde", "2.26")),
        "alarm_delta": float(g("kessel", "alarm_vorlauf_ueber_soll", "8")),
        "alarm_minutes": float(g("kessel", "alarm_minuten", "30")),
        "holz_unter": float(g("holzofen", "nachlegen_unter", "65")),
        "holz_abfall": float(g("holzofen", "nachlegen_abfall_k", "3")),
        "holz_minuten": float(g("holzofen", "nachlegen_minuten", "30")),
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="/etc/olymp-mqtt.ini")
    ap.add_argument("--state", default=os.environ.get("STATE_DIRECTORY", ".") + "/olymp-zaehler.json",
                    help="Datei fuer Brennerstarts/-laufzeit")
    ap.add_argument("--file", help="candump -ta Mitschnitt abspielen statt live")
    ap.add_argument("--dry-run", action="store_true", help="mit --file: nichts senden, nur auswerten")
    ap.add_argument("--all", action="store_true", help="mit --file: jede MQTT-Nachricht zeigen")
    a = ap.parse_args()
    if a.file:
        cfg = load_config(a.config if os.path.exists(a.config) else None)
        run_file(a.file, cfg, a.all)
    else:
        run_live(load_config(a.config), a.state)
