#!/usr/bin/python3 -u
# Redmi A5: Zeit-Anfragen des Modems beantworten (1.1.2027).
#
# Das Modem fragt kurz nach dem Start ueber den Kanal lte_time (/dev/wwan0sprdtime0) nach Uhrzeit und Datum.
# Unter Android beantwortet das refnotify aus /dev/rtc0. Dieses Werkzeug macht nur diesen Teil nach.
#
# Protokoll (aus refnotify gelesen, nur zur Interoperabilitaet): Nachrichten mit 8 Byte Kopf
# (u32 Typ, u32 Gesamtlaenge mit Kopf), danach Nutzdaten.
#   Typ 3  Uhrzeit?   -> Antwort 12 Bytes: 3, 12, Sekunde, Minute, Stunde, Zeitzone
#   Typ 4  Datum?     -> Antwort 14 Bytes: 4, 14, Tag, Monat (1-12), Jahr (u16), Wochentag (0 = Sonntag), Zeitzone
#   Typ 10 Laufzeitzaehler des Modems (nur gemeldet, Android reicht ihn an lokale Programme weiter)
#   Typ 5/8 Neustart-Wuensche des Modems an den AP -> werden hier NUR protokolliert, nie ausgefuehrt
# Zeit ist UTC (wie die RTC unter Android), Zeitzone 0 (persist.vendor.sys.modemtz ist dort meist leer).
#
#   redmi-zeitdienst.py lauschen [s]   nur lesen und zeigen, was beantwortet wuerde
#   redmi-zeitdienst.py antworten [s]  beantworten (als Dienst ohne Zeitangabe)
import os, sys, struct, select, time

GERAET = '/dev/wwan0sprdtime0'
NAMEN = {3: 'Uhrzeit', 4: 'Datum', 5: 'Neustart-Wunsch', 8: 'Neustart-Wunsch', 10: 'Laufzeitzaehler',
         12: 'Zeit und Datum (ausfuehrlich)', 13: 'Geraeteinfo'}

def log(*a):
    print(time.strftime('%H:%M:%S'), *a, flush=True)

def antwort(typ):
    t = time.gmtime()
    if typ == 3:
        return struct.pack('<II4B', 3, 12, t.tm_sec, t.tm_min, t.tm_hour, 0)
    if typ == 4:
        return struct.pack('<II2BH2B', 4, 14, t.tm_mday, t.tm_mon, t.tm_year, (t.tm_wday + 1) % 7, 0)
    return None

def main():
    art = sys.argv[1] if len(sys.argv) > 1 else ''
    if art not in ('lauschen', 'antworten'):
        print('redmi-zeitdienst.py lauschen|antworten [Sekunden]'); sys.exit(2)
    dauer = float(sys.argv[2]) if len(sys.argv) > 2 else 0
    senden = art == 'antworten'
    if dauer == 0:
        for _ in range(120):
            if os.path.exists(GERAET): break
            time.sleep(1)
        else:
            log('kein %s (Modem aus?) - nichts zu tun' % GERAET); sys.exit(0)
    fd = os.open(GERAET, os.O_RDWR if senden else os.O_RDONLY)
    log('%s auf %s%s' % (art, GERAET, (' fuer %g s' % dauer) if dauer else ''))
    puffer = b''
    ende = time.time() + dauer if dauer else None
    while ende is None or time.time() < ende:
        r, _, _ = select.select([fd], [], [], 1.0)
        if not r:
            continue
        try:
            roh = os.read(fd, 4096)
        except OSError as e:
            log('Kanal weg (%s) - Ende' % e); sys.exit(1)
        if not roh:
            time.sleep(0.5); continue
        puffer += roh
        while len(puffer) >= 8:
            typ, laenge = struct.unpack('<II', puffer[:8])
            if laenge < 8 or laenge > 2048:
                log('unsinnige Laenge %d - %d Bytes verworfen' % (laenge, len(puffer))); puffer = b''; break
            if len(puffer) < laenge:
                break
            nutz = puffer[8:laenge]; puffer = puffer[laenge:]
            zusatz = (' Daten ' + nutz.hex()) if nutz else ''
            log('Modem: Typ %d (%s)%s' % (typ, NAMEN.get(typ, '?'), zusatz))
            a = antwort(typ)
            if a is None:
                if typ in (5, 8):
                    log('  -> nur protokolliert, es wird NICHTS neu gestartet')
                continue
            if senden:
                os.write(fd, a)
            log('  Antwort %s%s' % (a.hex(), '' if senden else ' (nur gezeigt)'))
    os.close(fd)

if __name__ == '__main__':
    main()
