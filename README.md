# olymp-can-mqtt

Ölheizung **Olymp** mit Elster-Kromschröder-Regelung (**Elfatherm E6** im Kesselschaltfeld RegelStar 2000, Bedienmodul **BM8**) über den CAN-Bus auslesen und per **MQTT** an **Home Assistant** übergeben. Home Assistant legt das Gerät „Olymp Heizung“ per MQTT-Discovery automatisch an.

*English summary: Reads an Olymp oil boiler with Elster-Kromschröder Elfatherm E6 / BM8 controls via CAN bus (20 kbit/s) on a Raspberry Pi and publishes all values to Home Assistant via MQTT discovery. Read-only: the code contains no function that writes to the bus.*

> **Nur lesen.** Die Programme schicken höchstens Lese-Anfragen auf den Bus. Eine Funktion zum Schreiben (Sollwerte, Programme) gibt es bewusst nicht. Nutzung auf eigene Gefahr. Dies ist kein Produkt von Olymp oder Elster-Kromschröder.

## Was in Home Assistant ankommt

| Bereich | Entitäten |
|---|---|
| Temperaturen | Außen, Kessel Ist/Soll, Kessel-Anforderung des Heizkreises, Warmwasser Ist/Soll, Vorlauf Ist/Soll |
| Zustände | Brenner, Brennerstatus (Läuft / Bereit / Gesperrt durch Holzofen), Heizkreispumpe, Mischer fährt wärmer / kälter, Warmwasser-Freigabe |
| Zähler | Brennerstarts, Brennerlaufzeit, Ölverbrauch (gesamt und heute), Mischer-Fahrten und -Laufzeit heute |
| Überwachung | „Holz nachlegen“ (Holzofen brennt aus), „Mischer reagiert nicht“ (Vorlauf zu lange zu weit über Soll), Fehlermeldung im Klartext mit Handlungshinweis (Attribut `hinweis`), Uhr-Abweichung der Heizung |
| Mit aktiver Abfrage | Heizbetrieb/Absenkung, Holzofen heizt / Ölkessel freigegeben, Betriebsart (Automatik 1/2, Tag, Nacht, Sommer, Bereitschaft), Raumtemperatur am BM8, Feststoffkessel-Temperatur, Heizkurve, Heizgrenzen, Raum-Soll, Absenktemperatur, Warmwasser-Soll des BM8, Programmschalter |

Der Ölverbrauch wird aus der Brennerlaufzeit und dem Düsendurchsatz berechnet (Einstellung `oel_liter_pro_stunde`).

## Hardware

- Raspberry Pi (getestet mit Raspberry Pi OS)
- USB-CAN-Adapter mit **candleLight**-Firmware (gs_usb), z. B. RH-02 mit STM32F072. Achtung: Manche Adapter kommen im DFU-Modus (`0483:df11`); dann den BOOT-Schalter umstellen. Richtig erkannt wird er als `1d50:606f`.
- Anschluss an den Bus des BM8: **CAN_H, CAN_L, GND** (beim BM8 Klemme 1 = H, 2 = L, 3 = −). Die 12-V-Versorgung (+) **nicht** anschließen.

Bitrate des Elster-Busses: **20 kbit/s**.

## Installation

```bash
sudo apt install python3-paho-mqtt git
sudo git clone https://github.com/pongratz01/olymp-can-mqtt /opt/olymp-can-mqtt
sudo cp /opt/olymp-can-mqtt/olymp-mqtt.ini.example /etc/olymp-mqtt.ini
sudo nano /etc/olymp-mqtt.ini          # IP von Home Assistant, MQTT-Benutzer, Passwort
sudo chown root:pi /etc/olymp-mqtt.ini && sudo chmod 640 /etc/olymp-mqtt.ini
sudo cp /opt/olymp-can-mqtt/olymp-mqtt.service /etc/systemd/system/
sudo nano /etc/systemd/system/olymp-mqtt.service   # User= an deinen Benutzer anpassen
sudo systemctl daemon-reload
sudo systemctl enable --now olymp-mqtt
journalctl -u olymp-mqtt -f
```

Im Mosquitto-Add-on von Home Assistant kann man einen normalen HA-Benutzer (z. B. `olymp`) für MQTT verwenden.

**Erst von Hand testen** (Strg+C beendet):

```bash
python3 /opt/olymp-can-mqtt/olymp_mqtt.py --config /etc/olymp-mqtt.ini --state /tmp/test.json
```

Läuft das Skript zweimal gleichzeitig, werfen sich beide beim Broker gegenseitig raus. Im Log erscheint dann alle paar Sekunden „MQTT verbunden“.

## Nur mithören oder auch abfragen?

- `[abfrage] aktiv = false` (Standard): Der Dienst hört nur mit. Die meisten Werte kommen trotzdem, weil sich die Geräte gegenseitig alle 2–7 Minuten informieren.
- `[abfrage] aktiv = true`: Zusätzlich fragt der Dienst einige Werte regelmäßig ab, höchstens eine Anfrage pro Sekunde, als Teilnehmer `0x700`. Dafür darf `can0` **nicht** im listen-only-Modus laufen. Die mitgelieferte Service-Datei fährt `can0` entsprechend hoch.

Achtung: Linux merkt sich `listen-only`. Beim Umschalten muss man es ausdrücklich ausschalten:

```bash
sudo ip link set can0 down
sudo ip link set can0 type can bitrate 20000 listen-only off restart-ms 100
sudo ip link set can0 up
```

## Werkzeuge

| Datei | Zweck |
|---|---|
| `olymp_mqtt.py` | Der Dienst. Mit `--file mitschnitt.txt --dry-run` spielt er einen `candump -ta`-Mitschnitt ab, ohne MQTT. |
| `olymp_can_monitor.py` | Zeigt alle mitgehörten Werte als Tabelle, live oder aus einem Mitschnitt. Mit `-v` jedes Telegramm. Lädt optional `ElsterTable.inc` aus dem Projekt *can_progs* für weitere Index-Namen (nicht enthalten). |
| `olymp_query.py` | Einzelne Werte abfragen oder einen Index-Bereich durchsuchen (`--scan 0x0000-0x00FF`), nur lesend. |

Mitschnitt aufnehmen: `candump -ta can0 > mitschnitt.txt`

## Protokoll

Was wir über den Bus herausgefunden haben (Telegrammaufbau, Teilnehmer, Indizes, Besonderheiten von E6 und BM8), steht in [docs/protokoll.md](docs/protokoll.md).

## Andere Anlagen

Entwickelt und getestet an **einer** Anlage: Olymp-Heizschrank H220 mit E6 (Bus `0x180`), BM8 als Bedienmodul für Heizkreis 2 mit Mischer (`0x302`/`0x602`). Bei anderen Elfatherm-Konfigurationen (E8, weitere Heizkreise, andere Buskennung) können die Adressen abweichen. Mit `olymp_can_monitor.py -v` sieht man, wer bei dir auf dem Bus spricht. Rückmeldungen und Ergänzungen sind willkommen.

## Lizenz

MIT, siehe [LICENSE](LICENSE).
