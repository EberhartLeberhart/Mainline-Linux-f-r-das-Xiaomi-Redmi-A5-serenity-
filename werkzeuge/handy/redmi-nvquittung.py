#!/usr/bin/python3 -u
# Redmi A5: NV-Wuensche des Modems quittieren, OHNE etwas zu schreiben (1.1.2027).
#
# Das Modem schickt ueber den Kanal lte_nv (/dev/wwan0sprdnv0) geaenderte Teile seines Laufzeit-NV und
# will sie gespeichert haben. Unter Android macht das cp_diskserver (startet modem_control). Wir schreiben
# NV grundsaetzlich NICHT zurueck (Kalibrierung und Funk-Firmware bleiben unveraendert). Dieses Werkzeug
# spielt den Protokoll-Teil von cp_diskserver nach, verwirft die Daten und antwortet wie er - damit das
# Modem nicht endlos nachfragt. Es oeffnet KEIN Blockgeraet und KEINE Partition; es gibt keinen Schreibweg.
#
# Protokoll (aus cp_diskserver gelesen, nur zur Interoperabilitaet):
#   Paket  = Kopf 20 Bytes (Kennung "VNMR", 0, Gruppe, Teilnummer, Laenge) + Laenge Bytes.
#            Neue Gruppe: Teilnummer 0; weitere Pakete derselben Gruppe: Teilnummer +1.
#   Strom  = Eintraege zu je 20 Bytes (5 x u32): Typ, Nummer, a, b, c
#            Typ 0 = Anfang (Nummer = Startwert, a = Bereich), Typ 1 = Daten (b = ab Sektor, c = Sektoren,
#            danach c*512 Bytes Rohdaten), Typ 2 = Schluss. Die Nummern laufen lueckenlos hoch.
#   Antwort = 36 Bytes: Kopf des letzten Pakets (Laenge = 1) + Statusbyte (1 = weiter/gespeichert, 0 = Fehler),
#            gesendet wenn ein Paket mitten in einem Eintrag endet (es fehlt noch etwas), am Schluss und bei Fehlern.
#
#   redmi-nvquittung.py lauschen   nur lesen und zeigen, was beantwortet wuerde (sendet nichts)
#   redmi-nvquittung.py quittieren  lesen, verwerfen und antworten (als Dienst)
import os, sys, struct, select, time

GERAET = '/dev/wwan0sprdnv0'
KENNUNG = 0x524d4e56            # "VNMR"
SEKTOR = 512

def log(*a):
    print(time.strftime('%H:%M:%S'), *a, flush=True)

class NvQuittung:
    def __init__(self, fd, senden):
        self.fd, self.senden = fd, senden
        self.puffer = b''          # Rohstrom vom Kanal (Pakete koennen zerteilt ankommen)
        self.gruppe, self.teil = -1, 0
        self.kopf = None           # Kopf des letzten Pakets (fuer die Antwort)
        self.reset()

    def reset(self):
        self.imsync = False
        self.zustand = 0           # 0 = Anfangs-Eintrag, 1 = Eintrag, 2 = Rohdaten
        self.eintrag = b''         # angefangener 20-Byte-Eintrag
        self.nummer = 0
        self.rest = 0              # noch ausstehende Rohdaten-Bytes
        self.bereich = None
        self.stellen = []          # (Sektor, Anzahl) - nur zum Protokoll, Inhalte werden verworfen

    def antwort(self, status):
        if self.kopf is None:
            return
        magic, f4, grp, sub, _ = self.kopf
        a = struct.pack('<5I', magic, 0, grp, sub, 1) + bytes([status]) + bytes(15)
        if self.senden:
            os.write(self.fd, a)
        log('  Antwort: Gruppe %d Teil %d Status %d%s' % (grp, sub, status, '' if self.senden else ' (nur gezeigt)'))

    def fehler(self, grund):
        log('  FEHLER im Strom: %s - verwerfe, Status 0' % grund)
        self.reset()
        self.antwort(0)

    def paket(self, kopf, daten):
        magic, f4, grp, sub, laenge = kopf
        self.kopf = kopf
        if grp != self.gruppe:
            if sub != 0:
                log('Paket Gruppe %d Teil %d ohne Anfang - uebersprungen' % (grp, sub)); return
            if self.imsync:
                log('neue Gruppe %d, vorige nicht abgeschlossen - verworfen' % grp)
                self.reset()
            self.gruppe, self.teil = grp, 0
            self.imsync = True
            log('Gruppe %d beginnt (%d Bytes)' % (grp, laenge))
        else:
            if sub != self.teil + 1:
                log('Gruppe %d: Teil %d statt %d - uebersprungen' % (grp, sub, self.teil + 1)); return
            self.teil = sub
            if not self.imsync:
                self.fehler('Fortsetzung ohne Anfang'); return
        self.strom(daten)

    def strom(self, d):
        while True:
            if self.zustand == 2:
                if len(d) >= self.rest:
                    d = d[self.rest:]; self.rest = 0; self.zustand = 1
                else:
                    self.rest -= len(d); self.antwort(1); return
                continue
            if not d:
                return                  # Paket endet genau an einer Eintragsgrenze: keine Antwort (wie das Original)
            fehlt = 20 - len(self.eintrag)
            if len(d) < fehlt:
                self.eintrag += d; self.antwort(1); return
            self.eintrag += d[:fehlt]; d = d[fehlt:]
            typ, nr, a, b, c = struct.unpack('<5I', self.eintrag); self.eintrag = b''
            if self.zustand == 0:
                if typ != 0:
                    self.fehler('Anfangs-Eintrag erwartet, Typ %d' % typ); return
                self.nummer, self.bereich = nr, a
                log('  Anfang: Nummer %d, Bereich %d' % (nr, a))
                self.zustand = 1
            elif typ == 1:
                if nr != self.nummer + 1:
                    self.fehler('Daten-Eintrag %d statt %d' % (nr, self.nummer + 1)); return
                self.nummer = nr
                self.stellen.append((b, c))
                self.rest = c * SEKTOR
                self.zustand = 2
            elif typ == 2:
                if nr != self.nummer + 1:
                    self.fehler('Schluss %d statt %d' % (nr, self.nummer + 1)); return
                s = ', '.join('%#x+%#x' % (x * SEKTOR, n * SEKTOR) for x, n in self.stellen)
                log('  Schluss: Bereich %s wollte %d Stuecke speichern: %s' % (self.bereich, len(self.stellen), s))
                log('  -> NICHTS geschrieben, quittiert')
                self.reset()
                self.antwort(1)
                return
            else:
                self.fehler('unbekannter Typ %d' % typ); return

    def futter(self, roh):
        self.puffer += roh
        while len(self.puffer) >= 20:
            kopf = struct.unpack('<5I', self.puffer[:20])
            if kopf[0] != KENNUNG:
                # Nach einem kurzen letzten Paket schickt das Modem Fuellbytes (1.1.2027: 412 Nullen) - still ueberspringen
                i = self.puffer.find(b'VNMR', 1)
                weg = self.puffer[:i] if i > 0 else self.puffer
                if weg.strip(b'\0'):
                    log('  (Rest nach kurzem Paket, %d Bytes, uebersprungen)' % len(weg))
                self.puffer = self.puffer[i:] if i > 0 else b''
                continue
            if kopf[4] > 0x100000:
                log('unsinnige Laenge %#x - verworfen' % kopf[4]); self.puffer = self.puffer[4:]; continue
            if len(self.puffer) < 20 + kopf[4]:
                return
            daten = self.puffer[20:20 + kopf[4]]; self.puffer = self.puffer[20 + kopf[4]:]
            self.paket(kopf, daten)

def main():
    art = sys.argv[1] if len(sys.argv) > 1 else ''
    if art not in ('lauschen', 'quittieren'):
        print(__doc__ if __doc__ else 'redmi-nvquittung.py lauschen|quittieren'); sys.exit(2)
    dauer = float(sys.argv[2]) if len(sys.argv) > 2 else 0
    senden = art == 'quittieren'
    if senden and dauer == 0:
        # als Dienst: warten, bis das Modem den Kanal anbietet
        for _ in range(120):
            if os.path.exists(GERAET): break
            time.sleep(1)
        else:
            log('kein %s (Modem aus?) - nichts zu tun' % GERAET); sys.exit(0)
    fd = os.open(GERAET, os.O_RDWR if senden else os.O_RDONLY)
    q = NvQuittung(fd, senden)
    log('%s auf %s%s' % (art, GERAET, (' fuer %g s' % dauer) if dauer else ''))
    ende = time.time() + dauer if dauer else None
    while ende is None or time.time() < ende:
        r, _, _ = select.select([fd], [], [], 1.0)
        if r:
            try:
                roh = os.read(fd, 65536)
            except OSError as e:
                log('Kanal weg (%s) - Ende' % e); sys.exit(1)   # Modem angehalten: der Dienst startet neu
            if not roh:
                time.sleep(0.5); continue
            q.futter(roh)
    os.close(fd)

if __name__ == '__main__':
    main()
