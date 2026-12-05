# Änderungen

## 0.3.0
- Neue Entität „Betriebsart“ im Klartext (Bereitschaft, Automatik 1/2, Tag-, Nacht-, Sommerbetrieb), jede Minute abgefragt
- 0x58 heißt jetzt „Status 0x58 (BM8)“

## 0.2.1
- Fühler 0x17 als „Fühler Feststoff-Zulauf“ zugeordnet
- Protokoll: Feststoffkessel-Funktion beschrieben

## 0.2.0
- Optionale Lese-Abfragen (`[abfrage] aktiv = true`, Absender 0x700): Raumtemperatur BM8, Feststoffkessel, Kessel-/WW-Soll, Heizkurve, Heizgrenzen, Raum-Soll, Absenktemperatur, Programmschalter
- WW-Ist zusätzlich jede Minute
- Service-Datei fährt can0 ohne listen-only hoch

## 0.1.3
- Uhr-Abweichung der Heizung, Betriebsart BM8

## 0.1.2
- Index 0x59 als „Warmwasser-Freigabe“ bestätigt

## 0.1.1
- Hinweis im Log bei MQTT-Trennung (z. B. zweite Instanz)

## 0.1.0
- Erste Version: passives Mithören, MQTT-Discovery, Brenner-/Ölzähler, Mischer-Alarm
