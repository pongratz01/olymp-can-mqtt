# Elster-CAN-Bus an Olymp / Elfatherm (E6, BM8)

Erkenntnisse aus Mitschnitten und Lese-Abfragen an einer Anlage (Olymp H220, Elfatherm E6 in RegelStar 2000, Bedienmodul BM8 für Heizkreis 2 mit Mischer). An anderen Anlagen können Adressen und Indizes abweichen.

## Bus

- 20 kbit/s, Standard-IDs (11 bit), meist 7 Datenbytes
- **CAN-ID = Absender**

## Telegrammaufbau

```
Byte 0   = (Empfänger >> 7) << 4  |  Typ
Byte 1   = Empfänger & 0x7F            (0x79 = an alle)
Byte 2   = Index                       (0xFA = erweiterter Index folgt)
Byte 3/4 = Wert (16 bit, big-endian)   bzw. bei 0xFA: Index hi/lo
Byte 5/6 = —                           bzw. bei 0xFA: Wert hi/lo
```

Typ: `0` schreiben/senden, `1` lesen (Anfrage), `2` Antwort, `6`/`7` Anmeldung

Werte:
- Temperaturen in 1/10 °C, vorzeichenbehaftet (`0xFFED` = −1,9 °C)
- Statuswerte (0x51–0x5E, 0x58, 0x59) **little-endian**: `01 00` = 1
- `0xFFFF` = unbekannt / nicht vorhanden (E6), `0x8000` = nicht vorhanden (BM8)
- Uhrzeit (Index 0x09): Low-Byte = Stunde, High-Byte = Minute

## Teilnehmer

| ID | Gerät |
|---|---|
| `0x180` | Regler E6 (Kessel) |
| `0x302` | Bedienmodul BM8 (Buskennung 2) |
| `0x602` | Heizkreis 2 / Mischer (sendet nur, beantwortet keine Anfragen) |
| `0x780` | Zeitgeber – vom BM8 als ZEITMASTER, alle 5 min Zeit und Datum |
| `0x680` | PC-Adresse. Das BM8 schickt Fehlermeldungen dorthin und sendet beim Neustart selbst einmal mit dieser ID. Für eigene Abfragen besser `0x700` nehmen. |

Das BM8 sendet alle 10 Minuten `66 02 FD 08` und `67 02 FD 01`.

## Mitgehörte Werte (Sammel-Rundspruch alle 2–7 min, Status zusätzlich bei Änderung)

| Absender | Index | Bedeutung |
|---|---|---|
| E6 | 0x0C | Außentemperatur (auch von HK2) |
| E6 | 0x0D | Kessel-Isttemperatur |
| E6 | 0x0E | Warmwasser-Isttemperatur |
| E6 | 0x51 | Brenner / Warmwasser-Ladung (1 = an) |
| E6 | 0x52 | Heizkreispumpe (auch von HK2) |
| E6 | 0x01 | Fehlermeldung (0 = OK) |
| BM8 → E6 | 0x02 | Kessel-Anforderung des Heizkreises (Vorlauf-Soll + Kurvenabstand) |
| BM8 → HK2 | 0x04 | Vorlauf-Solltemperatur |
| BM8 | 0x58 | Status (meist 2; beim Neustart 0, beim Umschalten der Betriebsart kurz 3) |
| BM8 | 0x59 | Warmwasser-Freigabe nach WW-Zeitprogramm (1 = frei) |
| HK2 | 0x0F | Vorlauf-Isttemperatur |
| HK2 | 0x56 | Mischer fährt → Vorlauf wärmer |
| HK2 | 0x57 | Mischer fährt → Vorlauf kälter |
| 0x780 / BM8 | 0x09, 0x0121–0x0126 | Uhrzeit, Wochentag, Tag, Monat, Jahr, Stunde, Minute |

Die Richtung von 0x56/0x57 wurde aus der Wirkung bestimmt (Vorlauf steigt/fällt). Wie der Relaistest am Regler „Mischer auf/zu“ benennt, ist dabei egal.

## Lese-Anfragen

- **E6 versteht nur kurze Indizes (< 0x100):** `31 00 0E 0C FD 00 00`. Auf die erweiterte Form (`31 00 FA 00 0E 0C FD`) antwortet er mit `.. .. FA FF FF FF FF`.
- **BM8 versteht beide Formen**, auch erweiterte Indizes.
- `0C FD` ist der Platzhalter, den das BM8 in seinen Anfragen verwendet.
- Antwort an den Absender, z. B. an 0x700: Byte 0/1 = `E2 00`.

### E6 (Scan 0x00–0xFF)

| Index | Beispiel | Bedeutung |
|---|---|---|
| 0x02 | 65,0 | Kessel-Soll des Reglers |
| 0x03 | 65,0 | Warmwasser-Soll des Reglers |
| 0x0B | 0x0305 | Geräte-ID |
| 0x10 | 0x0151 | Gerätekonfiguration |
| 0x16 | 7,7 | Feststoffkessel-Fühler (im Holz-/Kohleofen) |
| 0x17 | 17–67 | Feststoff-Rücklauf: Leitung zwischen Holzofen und dem Anschluss unten am Ölkessel. Bei laufender Feststoffpumpe kühler als Ofen und Kessel (z. B. 67 °C bei 76/74 °C); ohne Pumpe wird sie bei jedem Ölbrennerlauf warm (17 → 36 °C) |
| 0x18 | −40,0 | kein Fühler |
| 0x59 | 1 / 0 | Freigabe Ölkessel (0 = Feststoffpumpe läuft, Brenner gesperrt) |
| 0x5A | 2 | Speicher-Status |

### BM8 (Scan 0x0000–0x02FF)

| Index | Beispiel | Bedeutung |
|---|---|---|
| 0x05 / 0x06 / 0x07 | 21,0 / 21,0 / 20,0 | Raum-Soll 1 / 2 / 3 |
| 0x08 | 18,5 | Absenktemperatur |
| 0x0A | 05.12. | Datum |
| 0x11 | 22,2 | Raumtemperatur am BM8 |
| 0x12 | 21,0 / 18,0 | wirksamer Raum-Soll: im Heizbetrieb Raum-Soll inkl. Drehknopf, in der Absenkung die Absenktemperatur |
| 0x6E | 2 / 1 | Heizkreis-Status: 2 = Heizbetrieb, 1 = Absenkbetrieb |
| 0x13, 0x013E | 60,0 | Warmwasser-Soll im BM8 – laut Anleitung nur für Heizkreis 1; bei HK2 ohne Wirkung, es gilt das WW-Soll am Kessel (E6 0x03) |
| 0x22 | 5,0 | Kurvenabstand |
| 0x28 / 0x29 | 80 / 10 | max. / min. Vorlauftemperatur |
| 0x2A / 0x2B | 30 / 120 | Mischer KP / TN |
| 0x010E | 119 | Heizkurve × 100 (1,19) |
| 0x0112 | 11 (little-endian) | Betriebsart: 1 Bereitschaft, 3 Nachtbetrieb, 4 Sommerbetrieb, 5 Tagbetrieb, 11 Automatik 1, 12 Automatik 2 (am Gerät bestätigt) |
| 0x0116 / 0x0117 | 19,0 / 10,0 | Heizgrenze Tag / Nacht |
| 0x013D | 15,0 | Abwesenheitstemperatur |
| 0x02F3 | 0x0602 | Adresse des Heizkreises |

Die Brennerzähler, die das BM8 im Menü anzeigt (Laufzeit / Starts), wurden im Bereich 0x0000–0x02FF nicht gefunden.

## Fehlermeldungen (Index 0x01)

Der Fehlercode trägt die angezeigte Fehlernummer im oberen Byte: `0x5945` → **E89**. Das BM8 schickt seine Fehlermeldung an die PC-Adresse 0x680 (`D0 00 01 59 45`).

| Nr. | Bedeutung (Anleitung Kesselregler / BM8) |
|---|---|
| E60 / E61 | Störung STB / Brenner-Störung (S3) |
| E67–E70 | Kollektorfühler 2/1, Vorlauffühler HK2, Vorlauffühler (HK1) defekt |
| E73–E79 | Speicherfühler unten, Solarzonenfühler, Außen-, Speicher-, Kessel-, Sammler-, Relaisfühler |
| E80 / E81 | Raumfühler defekt / EEPROM-Fehler |
| E83 / E84 | Raumfühler HK2 bzw. Pufferfühler unten / Feuchtefühler |
| E89 | Gerätekennung – ein angeschlossenes Regelgerät erfüllt nicht die Systemanforderungen |
| E90 / E91 | Kennung 0 und 1 am Bus / Buskennung belegt |

E89 trat an dieser Anlage am 04.12. (Mischer-Störung, Regler hing), beim Neustart danach und am 06.12. um 13:50 auf. Am 06.12. ist die Ursache im Mitschnitt zu sehen: Bei der Geräteabfrage des BM8 (Index 0xFE, alle 10 min) antwortete der Heizkreis 0x602 einmal mit `67 02 FE 00 01` statt `67 02 FE 01 00` (Bytes vertauscht); 80 s später meldete das BM8 E89. Das BM8 meldet den Fehler nur einmal per Telegramm – das Ende sieht man nur durch Abfragen von BM8 0x01.

## Feststoffkessel-Funktion (P28 = 1, P29 = 50 °C)

Die Pumpe des Festbrennstoffkessels läuft erst, wenn der Ofen (0x16) heiß genug ist, und taktet dann. Solange sie läuft, ist der Ölbrenner gesperrt. Ein eigenes Telegramm für die Pumpe gibt es nicht (06.12. geprüft: 0x53/0x55/0x5B/0x5D/0x5E bleiben 0). Erkennbar ist der Holzbetrieb am Feststoff-Rücklauf (0x17 > ~45 °C ohne laufenden Ölbrenner). **E6 0x59 (nur auf Anfrage) = Freigabe des Ölkessels:** 0, solange die Feststoffpumpe läuft, sonst 1. Bestätigt am 06./07.12.: Wechsel auf 1 um 23:55 bei Ofentemperatur 47 °C (unter P29 = 50 °C), der Ölbrenner startete eine Minute später. Am 07.12. bei laufender Abfrage alle ~3 s (`olymp_query.py --watch` über 0x51–0x5E): 0x59 sprang beim Anlaufen der Feststoffpumpe um 12:52:20 auf 0, alle anderen Statuswerte blieben unverändert – auch kein kurzes Umschalten. 0x59 ist damit das einzige Signal für die Feststoffpumpe.

## Betriebsart umschalten

Am BM8 wird eine Betriebsart 5 s nach dem letzten Tastendruck wirksam. Das BM8 schickt dann sofort einen neuen Vorlauf-Soll (0x04 an HK2) und eine neue Kessel-Anforderung (0x02 an E6). Bereitschaft setzt zusätzlich die Warmwasser-Freigabe (0x59) auf 0, Bereitschaft und Sommer senken den Vorlauf-Soll auf rund 21 °C. Beim Durchblättern des Info-Menüs fragt das BM8 die angezeigten Werte (0x0C, 0x0D, 0x02, 0x0E, 0x03, 0x0F) bei E6 und HK2 ab.

## Tag / Absenkung

Beim Wechsel in die Absenkung (Heizprogramm 22:00) senkt das BM8 den Vorlauf-Soll (0x04) und die Kessel-Anforderung (0x02) um rund 5 K – auf denselben Wert wie im Nachtbetrieb. Ein eigenes Telegramm dafür wird nicht gesendet; der Zustand lässt sich über BM8 0x6E abfragen. Der Drehknopf am BM8 verschiebt die Raum-Solltemperatur im Heizbetrieb (auch mit RAUMEINFL = 0, weil der Vorlauf-Soll aus Außentemperatur und Raum-Soll berechnet wird), nicht aber die Absenktemperatur.

## Beobachtungen an der Anlage

- Das Warmwasser-Zeitprogramm des Kesselreglers gilt **zusätzlich** zu dem des BM8 (laut BM8-Anleitung). Steht der Kessel auf „Sonnenprogramm“, ist Warmwasser rund um die Uhr freigegeben.
- Der Kessel nutzt sein eigenes Warmwasser-Soll (hier 65 °C), auch wenn im BM8 ein niedrigerer Wert steht.
- Ein Zapfen an einer Frischwasserstation mit Durchflussschalter erzeugt kein eigenes Telegramm. Es zeigt sich nur über das Absinken der Warmwasser-Temperatur.
