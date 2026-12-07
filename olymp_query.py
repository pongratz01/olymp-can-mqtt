#!/usr/bin/env python3
"""Olymp / Elfatherm: einzelne Werte gezielt ABFRAGEN (nur lesen).

Schickt Lese-Anfragen (Elster-Typ 1) als Teilnehmer 0x700
und zeigt die Antworten. Dieses Skript kann NICHT schreiben - es gibt
darin keine Funktion, die einen Schreib-Befehl (Typ 0) baut.

Voraussetzung: can0 NICHT im listen-only-Modus, z. B.
  sudo ip link set can0 down
  sudo ip link set can0 up type can bitrate 20000 restart-ms 100

Beispiele:
  python3 olymp_query.py 0x0003 0x0002 0x000E           # an den E6
  python3 olymp_query.py --to 0x302 0x0003              # an das BM8
  python3 olymp_query.py --scan 0x0000-0x00FF           # Bereich durchsuchen (langsam)
  python3 olymp_query.py --watch 0x0051 0x0053 0x0059   # laufend, nur Änderungen
"""
import argparse
import re
import socket
import struct
import subprocess
import sys
import time

DEVICES = {0x180: "E6", 0x302: "BM8", 0x602: "HK2"}
FMT = "=IB3x8s"


def read_request(sender, target, index, extended=False):
    """Elster-Leseanfrage im Format des BM8: Index < 0x100 kurz (31 00 02 0C FD 00 00),
    groessere Indizes mit 0xFA (31 00 FA 01 99 0C FD)."""
    head = [((target >> 7) << 4) | 1, target & 0x7F]
    if index < 0x100 and not extended:
        body = [index, 0x0C, 0xFD, 0x00, 0x00]
    else:
        body = [0xFA, index >> 8, index & 0xFF, 0x0C, 0xFD]
    return struct.pack(FMT, sender, 7, bytes(head + body + [0]))


REJECT = "REJECT"


def answer(frame, sender, target, index):
    can_id, dlc, data = struct.unpack(FMT, frame)
    if (can_id & 0x1FFFFFFF) != target or dlc < 5:
        return None
    if data[0] & 0x0F != 2 or (data[0] & 0xF0) * 8 + (data[1] & 0x7F) != sender:
        return None
    if data[2] == 0xFA:
        idx, raw = (data[3] << 8) | data[4], (data[5] << 8) | data[6]
        if idx == 0xFFFF:
            return REJECT                    # Geraet kennt den Index / die Anfrage nicht
    else:
        idx, raw = data[2], (data[3] << 8) | data[4]
    return raw if idx == index else None


def show(raw):
    if raw is None:
        return "keine Antwort"
    if raw == REJECT:
        return "abgelehnt (Antwort FA FFFF - Index/Anfrage unbekannt)"
    if raw == 0xFFFF:
        return "nicht vorhanden (FFFF)"
    if raw == 0x8000:
        return "nicht vorhanden (8000)"
    signed = raw - 0x10000 if raw & 0x8000 else raw
    le = ((raw & 0xFF) << 8) | (raw >> 8)
    return f"0x{raw:04X}  = {raw:5d}  | /10: {signed / 10:7.1f}  | little-endian: {le:5d}"


def listen_only(iface):
    try:
        out = subprocess.run(["ip", "-details", "link", "show", iface], capture_output=True, text=True).stdout
    except OSError:
        return False
    return re.search(r"[<,]LISTEN-ONLY[,>]", out) is not None


def parse_index(text):
    return int(text, 16) if text.lower().startswith("0x") else int(text)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("index", nargs="*", help="Index, z. B. 0x0003")
    ap.add_argument("--to", default="0x180", help="Ziel: 0x180 E6 (Standard), 0x302 BM8, 0x602 HK2")
    ap.add_argument("--as", dest="sender", default="0x700", help="eigene Adresse (Standard 0x700)")
    ap.add_argument("--scan", help="Bereich, z. B. 0x0000-0x00FF")
    ap.add_argument("--fa", action="store_true", help="auch kleine Indizes mit 0xFA (erweitert) anfragen")
    ap.add_argument("--iface", default="can0")
    ap.add_argument("--pause", type=float, default=0.4, help="Sekunden zwischen Anfragen (min. 0.2)")
    ap.add_argument("--all", action="store_true", help="beim Scan auch FFFF/keine Antwort zeigen")
    ap.add_argument("--watch", action="store_true",
                    help="Indizes immer wieder abfragen und nur Änderungen mit Uhrzeit zeigen (Strg+C beendet)")
    a = ap.parse_args()

    target, sender = parse_index(a.to), parse_index(a.sender)
    indices = [parse_index(i) for i in a.index]
    if a.scan:
        lo, hi = (parse_index(x) for x in a.scan.split("-"))
        indices += list(range(lo, hi + 1))
    if not indices:
        ap.error("mindestens einen Index oder --scan angeben")
    if listen_only(a.iface):
        sys.exit(f"{a.iface} ist im listen-only-Modus - so kann nichts gesendet werden. "
                 "Siehe Hilfe (-h) zum Umschalten.")

    s = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
    s.bind((a.iface,))
    s.settimeout(0.1)
    pause = max(a.pause, 0.2)
    print(f"Frage {DEVICES.get(target, hex(target))} ({hex(target)}) als {hex(sender)}, {len(indices)} Index/Indizes")
    def ask(idx):
        s.send(read_request(sender, target, idx, a.fa))
        raw, until = None, time.time() + 1.5
        while time.time() < until and raw is None:
            try:
                raw = answer(s.recv(16), sender, target, idx)
            except socket.timeout:
                pass
        return raw

    if a.watch:
        last = {}
        print("Beobachte – nur Änderungen werden gezeigt (Strg+C beendet)", flush=True)
        try:
            while True:
                for idx in indices:
                    raw = ask(idx)
                    if raw is not None and raw != last.get(idx):
                        mark = "" if idx not in last else "   <-- GEÄNDERT"
                        print(f"{time.strftime('%H:%M:%S')}  0x{idx:04X}: {show(raw)}{mark}", flush=True)
                        last[idx] = raw
                    time.sleep(pause)
        except KeyboardInterrupt:
            return

    for i, idx in enumerate(indices):
        try:
            raw = ask(idx)
        except OSError as e:
            sys.exit(f"Senden fehlgeschlagen: {e}")
        if a.all or not a.scan or raw not in (None, 0xFFFF, 0x8000, REJECT):
            print(f"  0x{idx:04X}: {show(raw)}", flush=True)
        if a.scan and i % 32 == 31:
            print(f"  ... bis 0x{idx:04X}", flush=True)
        time.sleep(pause)


if __name__ == "__main__":
    main()
