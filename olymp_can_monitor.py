#!/usr/bin/env python3
"""Olymp / Elfatherm (Elster-Kromschroeder) CAN-Bus - passiver Monitor.

Hoert nur mit (sendet nichts) und dekodiert die Elster-Telegramme,
die Regler (z. B. E6, BM8) untereinander austauschen. Zeigt die zuletzt gesehenen Werte.

Live:        python3 olymp_can_monitor.py
Aus Datei:   python3 olymp_can_monitor.py --file olymp_dump.txt   (candump -ta Ausgabe)

Liegt ElsterTable.inc (can_progs) neben dem Skript, werden alle dort
bekannten Indizes mit Namen und passendem Format angezeigt.
"""
import os
import argparse
import re
import socket
import struct
import sys
import time

# Geraete-Adressen im Elster-Bus (CAN-ID = Absender)
DEVICES = {
    0x180: "Regler E6",
    0x300: "Bedienmodul", 0x301: "Raumgeraet 1", 0x302: "Bedienmodul BM8", 0x303: "Raumgeraet 3",
    0x480: "Manager", 0x500: "Heizmodul",
    0x600: "Mischer 0", 0x601: "Mischer 1", 0x602: "Heizkreis 2", 0x603: "Mischer 3",
    0x680: "PC/ComfortSoft", 0x700: "Fremdgeraet", 0x780: "Funkuhr/Zeitgeber",
}
TYPES = {0: "schreibt", 1: "fragt", 2: "antwortet", 3: "bestaetigt", 6: "meldet an"}

# (Name, Format) - Format: "t" = 1/10 Grad, "b" = Byte, "raw" = Rohwert
INDEX = {
    0x0001: ("Fehlermeldung", "raw"),
    0x0002: ("Kessel-Solltemperatur", "t"),
    0x0003: ("Warmwasser-Solltemperatur", "t"),
    0x0004: ("Vorlauf-Solltemperatur", "t"),
    0x0005: ("Raum-Soll Tag", "t"),
    0x0008: ("Raum-Soll Nacht", "t"),
    0x0009: ("Uhrzeit", "time"),
    0x000C: ("Aussentemperatur", "t"),
    0x000D: ("Kessel-Isttemperatur", "t"),
    0x000E: ("Warmwasser-Isttemperatur", "t"),
    0x000F: ("Vorlauf-Isttemperatur", "t"),
    0x0010: ("Geraetekonfiguration", "raw"),
    0x0011: ("Raum-Isttemperatur", "t"),
    0x0016: ("Ruecklauf-Isttemperatur", "t"),
    0x0019: ("Index 0x0019 (bei E6 keine Temperatur)", "raw"),
    0x0029: ("MAX_TEMP_HZK (Byte)", "b"),
    0x002A: ("KP Mischer (Byte)", "b"),
    0x0051: ("Brenner / WW-Ladung (1 = an)", "le"),
    0x0052: ("Heizkreispumpe (1 = an)", "le"),
    0x0053: ("Index 0x0053 (immer 0)", "raw"),
    0x0055: ("Speicherladepumpe", "raw"),
    0x0056: ("Mischer: Vorlauf wärmer (1 = fährt)", "le"),
    0x0057: ("Mischer: Vorlauf kälter (1 = fährt)", "le"),
    0x0058: ("Betriebsart HK (vom BM8)", "le"),
    0x0059: ("Warmwasser-Freigabe vom BM8 (1 = ja)", "le"),
    0x005A: ("Speicher-Status", "le"),
    0x008A: ("Modulationsgrad", "raw"),
    0x0121: ("Wochentag", "b"), 0x0122: ("Tag", "b"), 0x0123: ("Monat", "b"),
    0x0124: ("Jahr", "b"), 0x0125: ("Stunde", "b"), 0x0126: ("Minute", "b"),
}


TYPE_MAP = {"et_dec_val": "t", "et_cent_val": "c", "et_mil_val": "m", "et_byte": "b",
            "et_little_endian": "le", "et_little_bool": "le", "et_bool": "bool",
            "et_zeit": "time", "et_datum": "date"}


def load_elster_table(path):
    """Liest ElsterTable.inc (can_progs) ein; eigene Namen oben haben Vorrang."""
    if not path or not os.path.exists(path):
        return 0
    pat = re.compile(r'\{\s*"([^"]+)"\s*,\s*0x([0-9a-fA-F]+)\s*,\s*([A-Za-z_0-9]+)\s*\}')
    n = 0
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.lstrip().startswith("//"):
                continue
            m = pat.search(line)
            if m:
                idx = int(m.group(2), 16)
                if idx not in INDEX:
                    INDEX[idx] = (m.group(1), TYPE_MAP.get(m.group(3), "raw"))
                    n += 1
    return n


def decode(can_id, data):
    """Elster-Telegramm -> dict oder None."""
    if len(data) < 5:
        return None
    mtype = data[0] & 0x0F
    receiver = (data[0] & 0xF0) * 8 + (data[1] & 0x7F)
    if data[2] == 0xFA:
        index = (data[3] << 8) | data[4]
        raw = (data[5] << 8) | data[6] if len(data) >= 7 else None
    else:
        index = data[2]
        raw = (data[3] << 8) | data[4]
    return {"sender": can_id, "receiver": receiver, "type": mtype, "index": index, "raw": raw}


def fmt_value(index, raw):
    if raw is None:
        return "-"
    if raw == 0xFFFF:
        return "nicht vorhanden"
    name, kind = INDEX.get(index, (None, "raw"))
    if kind == "t":
        v = raw - 0x10000 if raw & 0x8000 else raw
        return f"{v / 10:.1f} °C"
    if kind == "b":
        return str(raw >> 8 if raw > 0xFF else raw)
    if kind == "le":
        return str(((raw & 0xFF) << 8) | (raw >> 8))
    if kind == "bool":
        return "ein" if raw else "aus"
    if kind in ("c", "m"):
        v = raw - 0x10000 if raw & 0x8000 else raw
        return f"{v / (100 if kind == 'c' else 1000):g}"
    if kind == "date":
        return f"{raw >> 8}.{raw & 0xFF}."
    if kind == "time":
        return f"{raw & 0xFF:02d}:{raw >> 8:02d}"
    return f"0x{raw:04X} ({raw})"


def name_of(dev):
    return DEVICES.get(dev, "an alle" if dev & 0x7F == 0x79 else f"0x{dev:03X}")


class State:
    def __init__(self):
        self.values = {}  # (sender, index) -> (raw, zeit)
        self.now = time.time()  # bei --file: Zeit aus dem Mitschnitt

    def feed(self, can_id, data, verbose):
        m = decode(can_id, data)
        if not m or m["index"] == 0xFFFF:  # FFFF = "diesen Index kenne ich nicht"
            return
        # Echte Messwerte: Antworten (2) und Schreib-/Rundsende-Telegramme (0)
        if m["type"] in (0, 2) and m["raw"] != 0x0CFD:
            self.values[(m["sender"], m["index"])] = (m["raw"], self.now)
        if verbose:
            iname = INDEX.get(m["index"], (f"Index 0x{m['index']:04X}",))[0]
            val = fmt_value(m["index"], m["raw"]) if m["type"] in (0, 2) else ""
            print(f"{name_of(m['sender']):>20} {TYPES.get(m['type'], m['type']):>10} "
                  f"{name_of(m['receiver']):<20} {iname:<36} {val}")

    def table(self):
        rows = []
        for (sender, index), (raw, seen) in sorted(self.values.items(), key=lambda x: (x[0][1], x[0][0])):
            iname = INDEX.get(index, (f"Index 0x{index:04X}",))[0]
            age = int(self.now - seen)
            when = "gerade" if age < 60 else f"vor {age // 60} min"
            rows.append(f"  {iname:<36} {fmt_value(index, raw):>18}   von {name_of(sender):<18} {when}")
        return "\n".join(rows)


TS = re.compile(r"\((\d+\.\d+)\)")
LINE = re.compile(r"can\d+\s+([0-9A-Fa-f]{3,8})\s+\[(\d)\]\s+((?:[0-9A-Fa-f]{2}\s*)+)")


def run_file(path, verbose):
    st = State()
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = LINE.search(line)
            if m:
                t = TS.search(line)
                if t:
                    st.now = float(t.group(1))
                st.feed(int(m.group(1), 16), bytes.fromhex(m.group(3)), verbose)
    print("\nZuletzt gesehene Werte:\n" + st.table())


def run_live(iface, verbose, every):
    s = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
    s.bind((iface,))
    s.settimeout(1.0)
    st, last = State(), time.time()
    print(f"Hoere auf {iface} mit (Strg+C beendet) ...")
    try:
        while True:
            try:
                frame = s.recv(16)
                st.now = time.time()
                can_id, dlc, data = struct.unpack("=IB3x8s", frame)
                st.feed(can_id & 0x1FFFFFFF, data[:dlc], verbose)
            except socket.timeout:
                st.now = time.time()
            if time.time() - last >= every:
                last = time.time()
                print(time.strftime("\n%H:%M:%S") + "\n" + st.table(), flush=True)
    except KeyboardInterrupt:
        print("\nZuletzt gesehene Werte:\n" + st.table())


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--iface", default="can0")
    ap.add_argument("--file", help="candump-Ausgabe statt live lesen")
    ap.add_argument("-v", "--verbose", action="store_true", help="jedes Telegramm anzeigen")
    ap.add_argument("--table", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "ElsterTable.inc"),
                    help="Pfad zu ElsterTable.inc (Standard: neben dem Skript)")
    ap.add_argument("--every", type=int, default=30, help="Tabelle alle N Sekunden (live)")
    a = ap.parse_args()
    n = load_elster_table(a.table)
    print(f"ElsterTable: {n} zusaetzliche Indizes geladen" if n else "ElsterTable.inc nicht gefunden - nur Grundnamen")
    if a.file:
        run_file(a.file, a.verbose)
    else:
        run_live(a.iface, a.verbose, a.every)
        sys.exit(0)
