# Änderungen

## 0.6.0
- Neue Entität „Holz nachlegen“: an, wenn der Holzofen ausbrennt (Feststoffpumpe läuft noch, Ofen unter 65 °C und in 30 min um mindestens 3 K gefallen); aus nach dem Nachlegen (Ofen steigt wieder) oder wenn die Pumpe abschaltet. Einstellbar unter `[holzofen]`

## 0.5.3
- Neue Entität „Brennerstatus“: Läuft / Bereit / Gesperrt (Holzofen)

## 0.5.2
- E6 0x17 heißt jetzt „Feststoff-Rücklauf“ (Anschluss unten am Ölkessel, Wasser Richtung Holzofen)

## 0.5.1
- „Feststoff-Zulauf“ (E6 0x17) ist bestätigt und steht jetzt bei den normalen Sensoren statt unter Diagnose

## 0.5.0
- E6 0x59 bestätigt als Freigabe des Ölkessels → „Ölkessel freigegeben“
- Neue Entität „Holzofen heizt“ (an, solange die Feststoffpumpe den Ölbrenner sperrt)

## 0.4.6
- „Fehlermeldung“ hat jetzt Attribute: je Fehler Gerät, Nummer, Code, Text und ein kurzer Handlungshinweis; zusätzlich `hinweis` als zusammengefasster Text (z. B. für Push-Nachrichten)

## 0.4.5
- BM8-Fehlerstatus (0x01) wird jede Minute abgefragt: Das BM8 meldet einen Fehler nur einmal und nie dessen Ende, die Fehlermeldung blieb sonst stehen

## 0.4.4
- Fehlermeldung im Klartext: Nummer aus dem oberen Byte (z. B. 0x5945 → E89 Gerätekennung), Tabelle aus den Anleitungen von Kesselregler und BM8

## 0.4.3
- Diagnose „E6 Status 0x59“ (jede Minute): war bei laufender Feststoffpumpe 0, sonst 1 – vermutlich Freigabe des Ölkessels (Beobachtung)

## 0.4.2
- 0x12 bestätigt als wirksamer Raum-Soll (inkl. Drehknopf) → „Raum-Soll wirksam (BM8)“

## 0.4.1
- „Heizbetrieb“: gültiges Icon (mdi:theme-light-dark)

## 0.4.0
- Neue Entität „Heizbetrieb“ (Heizbetrieb / Absenkbetrieb) aus BM8 0x6E, jede Minute (vorläufige Zuordnung)
- Diagnose: Heizkreis-Status 0x6E, Raum-Soll aktuell 0x12
- WW-Soll des BM8 als „ohne Wirkung bei HK2“ gekennzeichnet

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
