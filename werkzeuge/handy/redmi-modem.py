#!/usr/bin/env python3
# Redmi A5: LTE-Modem laden und ueber trusty starten - eigene Umsetzung nach dem Vorbild von
# Androids modem_control (nur dessen Texte/Konfiguration gelesen, nichts kopiert).
#
#   redmi-modem.py plan    - NUR LESEN: rechnet den Ladeplan aus und zeigt ihn an.
#                            Startet nichts, schreibt nichts, sendet nichts an trusty.
#   redmi-modem.py laden   - schreibt modem, ldsp, gdsp, cpcmdline, Startcode und NV (deltanv,
#                            fixnv, runnv; je 1:1, Pruefsumme kontrolliert) in den reservierten
#                            Arbeitsspeicher und liest alles zurueck. KEIN trusty, KEIN Start.
#                            Alles nur im RAM: nach einem Neustart ist es weg. Flash bleibt unveraendert.
#   redmi-modem.py zustand - NUR LESEN: vergleicht die geladenen Bereiche mit dem Original
#                            (veraendert = dort hat Code gearbeitet) und sucht im Modem-Bereich
#                            nach Bloecken mit fremdem Inhalt (weder Ladegut noch Speichertest-Muster).
#   redmi-modem.py pubcp   - NUR LESEN: benannte Register des Modem-Subsystems (PUBCP, Cortex-R5)
#                            aus AON-APB/PMU-APB mit Bitnamen (Quelle: sprd,qogirl6-mask.h, GPL/X11)
#   redmi-modem.py beobachten - wie "starten", liest dabei aber in einem zweiten Faden staendig die
#                            bekannten Steuer-/Statusregister mit und zeigt jede Aenderung mit Zeitstempel
#   redmi-modem.py otto    - kombinierter Start mit Ottos remoteproc-Treiber (sprd_modem.ko):
#                            Firmware-Dateien nach /lib/firmware/sprd (nur auf dem Handy, aus den eigenen
#                            Partitionen) -> trusty UNLOCK_DDR -> modprobe sprd_modem (laedt, Stromdomaene an,
#                            SIPC-Zuhoerer auf Mailbox 2) -> cpcmdline wie Android -> trusty VERIFY_ALL
#   redmi-modem.py at BEFEHL...  - AT-Abfragen ueber /dev/modem-at0 (nur Abfragen: "AT", "AT+CGMR", alles mit "?";
#                            Befehle, die etwas einstellen, werden verweigert; 15-stellige Nummern werden maskiert)
#   redmi-modem.py pin     - SIM-PIN verdeckt abfragen und EINMAL senden (nie angezeigt/protokolliert; zeigt vorher die
#                            verbleibenden Versuche und sendet nicht, wenn nur noch einer uebrig ist). Aufruf mit "ssh -t".
#   redmi-modem.py flugmodus | minimal - CFUN=4 (SIM lesbar, Funk aus) bzw. CFUN=0. Funk an gibt es hier nicht.
#   redmi-modem.py anhalten - Modem ueber trusty anhalten (UNLOCK_DDR haelt den Kern im Reset), z. B. beim Herunterfahren
#   redmi-modem.py trustytest N - N-mal UNLOCK_DDR (Ladeart Modem) hintereinander, mit Zeit und Anklopf-Zaehler
#                            (Dauertest fuer das Haengen in "sleep 50ms"; haelt dabei das Modem an)
#   redmi-modem.py starten - wie Android: trusty UNLOCK_DDR (Ladeart Modem) -> laden ->
#                            trusty VERIFY_ALL (prueft die Signaturen, gibt den Modem-Kern frei).
#                            Vorher SIM-Karte entnehmen.
#
# Grundsaetze (MODEM.md): Firmware, NV und Kalibrierung werden nie veraendert, nur 1:1 geladen.
# NV-Partitionen werden in "plan" nicht gelesen (nur Name und Groesse).
import os, struct, sys

DT = os.environ.get('REDMI_DT', '/sys/firmware/devicetree/base')
PART = os.environ.get('REDMI_PART', '/dev/disk/by-partlabel')

def bootargs():
    with open(DT + '/chosen/bootargs', 'rb') as f:
        return f.read().rstrip(b'\0').decode('ascii', 'replace')

def cpcmdline(args):
    # wie modem_control: alles von "modem=" bis einschliesslich "cpcmdline=end"
    a = args.find('modem='); e = args.find('cpcmdline=end')
    if a < 0 or e < 0 or e < a:
        sys.exit('Marken modem= / cpcmdline=end nicht in /chosen/bootargs')
    return args[a:e + len('cpcmdline=end')]

def wert(args, schluessel):
    for t in args.split():
        if t.startswith(schluessel + '='):
            return t.split('=', 1)[1]
    return None

def groesse(p):
    with open(p, 'rb') as f:
        return f.seek(0, 2)

def fusszeile(p):
    with open(p, 'rb') as f:
        f.seek(-64, 2); fz = f.read(64)
    if fz[:4] != b'AVBf':
        return None
    _, vmaj, vmin, orig, vo, vl = struct.unpack_from('>4sIIQQQ', fz, 0)
    return dict(orig=orig, vbmeta=vo, vbmeta_len=vl, roh=fz)

def mecp(p):
    with open(p, 'rb') as f:
        k = f.read(0x400)
    if k[:8] != b'MECPV1.0':
        sys.exit('%s: kein MECP-Kopf' % p)
    e = {}
    for start in (0x10, 0x1a0):
        o = start
        while o + 0x30 <= len(k):
            name = k[o:o + 16].split(b'\0')[0]
            if not name or not all(32 < c < 127 for c in name):
                break
            _, adr, gr, art = struct.unpack_from('<QQQQ', k, o + 16)
            e.setdefault(name.decode(), (adr, gr, art))
            o += 0x30
    n = struct.unpack_from('<I', k, 0xd0)[0]
    w = struct.unpack_from('<2I', k, 0xd4)
    return e, n, w

def reserviert():
    r = []
    rm = DT + '/reserved-memory'
    if not os.path.isdir(rm):
        return r
    for k in sorted(os.listdir(rm)):
        p = os.path.join(rm, k, 'reg')
        if os.path.isfile(p):
            d = open(p, 'rb').read()
            for i in range(0, len(d) - 15, 16):
                a, g = struct.unpack_from('>QQ', d, i)
                r.append((k, a, g))
    return r

def plan():
    args = bootargs()
    slot = wert(args, 'sprdboot.slot_suffix') or '_a'
    modus = wert(args, 'sprdboot.mode')
    print('== Bootloader: Slot %s, Modus %s, rfboard.id %s' % (slot, modus, wert(args, 'rfboard.id')))
    if modus != 'normal':
        print('   ACHTUNG: Modus ist nicht "normal" - so nicht starten')
    cl = cpcmdline(args)
    print('\n== cpcmdline (%d Bytes, Fenster 2 KB):\n   %s' % (len(cl), cl))

    pm = PART + '/l_modem' + slot
    e, n, w = mecp(pm)
    print('\n== MECP-Ladeplan aus l_modem%s:' % slot)
    for name, (adr, gr, art) in e.items():
        print('   %-12s %#010x  %#9x (%5.1f MB)  Art %d' % (name, adr, gr, gr / 1048576, art))
    print('   Startcode: %d Woerter, beginnt %#010x %#010x -> nach iRAM 0x65003400' % (n, w[0], w[1]))

    print('\n== Signierte Abbilder (AVB-Fusszeile) und Platz im Ziel:')
    ok = True
    tabelle = []
    for name, part in (('modem', 'l_modem' + slot), ('ldsp', 'l_ldsp' + slot), ('gdsp', 'l_gdsp' + slot)):
        p = PART + '/' + part
        fz = fusszeile(p)
        adr, gr, _ = e.get(name, (0, 0, 0))
        if not fz or not adr:
            print('   %-6s FEHLT (Fusszeile %s, MECP-Eintrag %s)' % (name, bool(fz), bool(adr))); ok = False; continue
        ende = fz['vbmeta'] + fz['vbmeta_len']
        passt = ende <= gr
        ok &= passt
        print('   %-6s %-11s Abbild %#9x  vbmeta %#9x+%#x  -> nach %#010x, Fenster %#9x: %s' %
              (name, part, fz['orig'], fz['vbmeta'], fz['vbmeta_len'], adr, gr,
               'passt' if passt else 'ZU GROSS'))
        tabelle.append((name, adr, gr, ende))

    print('\n== NV (wird in "plan" NICHT gelesen, nur Groesse):')
    for name, kand in (('deltanv', ['l_deltanv' + slot]), ('fixnv', ['l_fixnv1' + slot, 'l_fixnv2' + slot]),
                       ('runnv', ['l_runtimenv1', 'l_runtimenv2'])):
        adr, gr, _ = e.get(name, (0, 0, 0))
        for k in kand:
            p = PART + '/' + k
            s = groesse(p) if os.path.exists(p) else None
            print('   %-8s %-14s %s  -> nach %#010x, Fenster %#x' %
                  (name, k, ('%#x Bytes' % s) if s else 'FEHLT', adr, gr))

    print('\n== Reservierter Speicher (Geraetebaum) im Modem-Bereich 0x87800000-0x8E8FFFFF:')
    for k, a, g in reserviert():
        if a < 0x8e900000 and a + g > 0x87800000:
            print('   %-28s %#010x - %#010x' % (k, a, a + g - 1))
    for name, (adr, gr, _) in e.items():
        if gr and not any(a <= adr and adr + gr <= a + g for _, a, g in reserviert()):
            print('   Hinweis: %s (%#x + %#x) liegt NICHT ganz in reserviertem Speicher' % (name, adr, gr))

    print('\n== Pruefauftrag fuer trusty (wuerde gesendet, wird hier NICHT gesendet):')
    for i, (name, adr, gr, ende) in enumerate(tabelle):
        print('   Eintrag %d @%#05x: %-6s Adresse %#010x  Laenge %#x  Abbildlaenge %#x ❓' %
              (i, i * 0x70, name, adr, gr, ende))
    print('   Ladeart: Bit 1 (Modem)')
    print('\n== trusty-Geraet: %s' % ('/dev/trusty-ipc-dev0 da' if os.path.exists('/dev/trusty-ipc-dev0') else 'FEHLT (Module laden)'))
    print('\nErgebnis: %s' % ('Plan vollstaendig' if ok else 'Plan hat Luecken (s. o.)'))

# Nur in diese Fenster darf "laden" schreiben (Geraetebaum: cp@89600000; iRAM modem_bootcode)
ERLAUBT = [(0x89600000, 0x4900000), (0x65003400, 0x1000)]

def schreiben(adr, daten, name):
    import hashlib, mmap
    daten = bytes(daten) + bytes((-len(daten)) % 16)       # auf 16 Byte auffuellen (ausgerichtet)
    if not any(a <= adr and adr + len(daten) <= a + g for a, g in ERLAUBT):
        sys.exit('VERWEIGERT: %s %#x+%#x liegt ausserhalb der erlaubten Fenster' % (name, adr, len(daten)))
    basis = adr & ~0xfff; vers = adr - basis
    laenge = (vers + len(daten) + 0xfff) & ~0xfff
    fd = os.open('/dev/mem', os.O_RDWR | os.O_SYNC)
    try:
        m = mmap.mmap(fd, laenge, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE, offset=basis)
        for o in range(0, len(daten), 0x100000):                # in 1-MB-Stuecken
            t = daten[o:o + 0x100000]
            m[vers + o:vers + o + len(t)] = t
        zurueck = bytes(m[vers:vers + len(daten)])
        m.close()
    finally:
        os.close(fd)
    gleich = zurueck == daten
    print('   %-10s %#010x  %#9x Bytes  sha256 %s  Ruecklesen: %s' %
          (name, adr, len(daten), hashlib.sha256(daten).hexdigest()[:16], 'gleich' if gleich else 'ANDERS'))
    return gleich

def laden():
    args = bootargs()
    slot = wert(args, 'sprdboot.slot_suffix') or '_a'
    if wert(args, 'sprdboot.mode') != 'normal':
        sys.exit('Bootloader-Modus ist nicht "normal" - abgebrochen')
    e, n, _ = mecp(PART + '/l_modem' + slot)
    print('== Laden nach RAM (Slot %s), ohne trusty, ohne Start:' % slot)
    ok = True
    for name, part in (('modem', 'l_modem' + slot), ('ldsp', 'l_ldsp' + slot), ('gdsp', 'l_gdsp' + slot)):
        p = PART + '/' + part
        fz = fusszeile(p); adr, gr, _ = e[name]
        ende = fz['vbmeta'] + fz['vbmeta_len']
        if ende > gr:
            sys.exit('%s passt nicht ins Fenster' % name)
        with open(p, 'rb') as f:
            ok &= schreiben(adr, f.read(ende), name)
    adr, gr, _ = e['cpcmdline']
    cl = cpcmdline(args).encode()
    ok &= schreiben(adr, cl + bytes(gr - len(cl)), 'cpcmdline')
    with open(PART + '/l_modem' + slot, 'rb') as f:
        f.seek(0xd4); code = f.read(4 * n)
    if n != 49:
        sys.exit('Startcode hat %d statt 49 Woerter - abgebrochen' % n)
    ok &= schreiben(0x65003400, code, 'startcode')
    ok &= nv_laden(e, slot)
    print('\nErgebnis: %s' % ('alles geladen und gleich zurueckgelesen' if ok else 'FEHLER beim Zuruecklesen'))
    return ok

def nv_pruefsumme(d):
    import array
    a = array.array('H', d[:len(d) & ~1]); s = sum(a)
    if len(d) & 1: s += d[-1]
    s = (s >> 16) + (s & 0xffff); s += s >> 16
    return (~s) & 0xffff

def nv_gueltig(p):
    # Kopf 0x200 Byte: u32 Kennung 0x4e56, u32 Laenge, u32 Pruefsumme, u32 Version; Daten ab 0x200
    with open(p, 'rb') as f:
        d = f.read()
    mg, ln, cs, ver = struct.unpack_from('<IIII', d, 0)
    if mg != 0x4e56 or ln == 0 or 0x200 + ln > len(d):
        return None, 'Kopf ungueltig'
    dat = d[0x200:0x200 + ln]
    if nv_pruefsumme(dat) != cs & 0xffff:
        return None, 'Pruefsumme falsch'
    return dat, 'gueltig, Laenge %#x' % ln

def nv_laden(e, slot):
    ok = True
    for name, kopien in (('fixnv', ['l_fixnv1' + slot, 'l_fixnv2' + slot]),
                         ('runnv', ['l_runtimenv1', 'l_runtimenv2'])):
        adr, gr, _ = e[name]
        dat = None
        for k in kopien:
            dat, info = nv_gueltig(PART + '/' + k)
            print('   %-10s %-14s %s' % (name, k, info))
            if dat is not None:
                break
        if dat is None or len(dat) > gr:
            print('   %s: keine gueltige Kopie oder zu gross - abgebrochen' % name); return False
        ok &= schreiben(adr, dat + bytes(gr - len(dat)), name)
    adr, gr, _ = e['deltanv']
    with open(PART + '/l_deltanv' + slot, 'rb') as f:
        d = f.read()
    if not d.startswith(b'hw_ver'):
        print('   deltanv: beginnt nicht mit hw_ver - abgebrochen'); return False
    benutzt = len(d.rstrip(b'\0').rstrip(b'\xff').rstrip(b'\0'))
    if benutzt > gr:
        print('   deltanv: %#x Bytes passen nicht ins Fenster %#x - abgebrochen' % (benutzt, gr)); return False
    ok &= schreiben(adr, d[:benutzt] + bytes(gr - benutzt), 'deltanv')
    return ok

# --- trusty (kernelbootcp), Nachrichtenformat wie in kbc.py ----------------------------------
GERAET = '/dev/trusty-ipc-dev0'
DIENST = b'com.android.trusty.kernelbootcp\0'
TIPC_IOC_CONNECT = 0x40087280
TABELLE = 0x1d0
LADEART_MODEM = 0x2
CMD_VERIFY_ALL, CMD_UNLOCK_DDR = 0, 2

def trusty_senden(cmd, t):
    import fcntl
    assert len(t) == TABELLE
    assert t[0x150:0x1c0] == bytes(0x70), 'pmsys-Eintrag muss leer bleiben'
    fd = os.open(GERAET, os.O_RDWR)
    try:
        fcntl.ioctl(fd, TIPC_IOC_CONNECT, DIENST)
        os.write(fd, struct.pack('<I', cmd) + bytes(t))
        a = os.read(fd, 256)
    finally:
        os.close(fd)
    r = struct.unpack_from('<I', a, 0)[0] if len(a) >= 4 else None
    rest = [hex(v) for v in struct.unpack_from('<%di' % ((len(a) - 4) // 4), a, 4)] if len(a) >= 8 else []
    print('   trusty Befehl %d: Antwort %s (%s) %s' % (cmd, hex(r) if r is not None else '-',
          'passt' if r == cmd | 1 else 'UNERWARTET', rest))
    return r == cmd | 1

def tabelle_modem(mit_eintraegen):
    t = bytearray(TABELLE)
    struct.pack_into('<I', t, 0x1c0, LADEART_MODEM)
    if not mit_eintraegen:
        return t
    args = bootargs(); slot = wert(args, 'sprdboot.slot_suffix') or '_a'
    e, _, _ = mecp(PART + '/l_modem' + slot)
    for i, (name, part) in enumerate((('modem', 'l_modem'), ('ldsp', 'l_ldsp'), ('gdsp', 'l_gdsp'))):
        adr, gr, _ = e[name]
        fz = fusszeile(PART + '/' + part + slot)
        o = i * 0x70
        struct.pack_into('<QII', t, o, adr, gr, gr)     # wie beim pmsys: Laenge = Abbildlaenge = Fenster ❓
        t[o + 0x10:o + 0x50] = fz['roh']
        t[o + 0x50:o + 0x50 + len(part)] = part.encode()
        print('   Eintrag %d: %-7s %#010x %#x  Fusszeile %s...' % (i, part, adr, gr, fz['roh'][:8].hex()))
    return t

def starten():
    if not os.path.exists(GERAET):
        sys.exit('%s fehlt - trusty-Module laden' % GERAET)
    print('== 1. trusty UNLOCK_DDR, Ladeart Modem')
    if not trusty_senden(CMD_UNLOCK_DDR, tabelle_modem(False)):
        sys.exit('UNLOCK_DDR nicht bestaetigt - abgebrochen, nichts geladen')
    print('\n== 2. laden')
    if not laden():
        sys.exit('Laden fehlgeschlagen - trusty wird NICHT gefragt')
    print('\n== 3. trusty VERIFY_ALL (Signaturen pruefen, Modem freigeben)')
    ok = trusty_senden(CMD_VERIFY_ALL, tabelle_modem(True))
    print('\nErgebnis: %s' % ('trusty hat bestaetigt - jetzt dmesg beobachten' if ok else 'trusty hat NICHT bestaetigt'))
    return ok

BEOBACHTET = [('corereset/PCP_SOFT_RST', 0x64000174), ('PUBCP_CTRL', 0x64000178),
              ('shutdown/PD_PUBCP_CFG', 0x64020330), ('deepsleep', 0x64020818), ('sysreset', 0x64020b98)]

def beobachten():
    import mmap, threading, time
    fd = os.open('/dev/mem', os.O_RDONLY | os.O_SYNC)
    seiten = {}
    for _, a in BEOBACHTET:
        b = a & ~0xfff
        if b not in seiten:
            seiten[b] = mmap.mmap(fd, 0x1000, mmap.MAP_SHARED, mmap.PROT_READ, offset=b)
    def lies(a):
        b = a & ~0xfff; o = (a - b) & ~0xf
        return struct.unpack('<4I', seiten[b][o:o + 16])[((a - b) & 0xf) // 4]
    stop = threading.Event(); log = []; zaehler = [0]
    t0 = time.monotonic()
    def faden():
        alt = None
        while not stop.is_set():
            w = tuple(lies(a) for _, a in BEOBACHTET); zaehler[0] += 1
            if w != alt:
                log.append((time.monotonic() - t0, w)); alt = w
    th = threading.Thread(target=faden, daemon=True); th.start()
    ok = starten()
    time.sleep(3)
    stop.set(); th.join()
    print('\n== Registerverlauf (%d Messungen, %d Aenderungen):' % (zaehler[0], len(log)))
    print('   %9s  %s' % ('Zeit s', '  '.join('%-10s' % n.split('/')[0][:10] for n, _ in BEOBACHTET)))
    for t, w in log[:200]:
        wfi = 'WFI' if not (w[1] & 0x1000) else 'LAEUFT'
        print('   %9.4f  %s  R5:%s' % (t, '  '.join('%#010x' % x for x in w), wfi))
    for m in seiten.values():
        m.close()
    os.close(fd)
    return ok

def zustand():
    import mmap
    args = bootargs(); slot = wert(args, 'sprdboot.slot_suffix') or '_a'
    e, n, _ = mecp(PART + '/l_modem' + slot)
    fd = os.open('/dev/mem', os.O_RDONLY | os.O_SYNC)
    def lese(a, l):
        b = a & ~0xfff
        m = mmap.mmap(fd, (a - b + l + 0xfff) & ~0xfff, mmap.MAP_SHARED, mmap.PROT_READ, offset=b)
        r = bytes(m[a - b:a - b + l]); m.close(); return r
    def vergleich(name, a, soll):
        soll = bytes(soll)
        ist = lese(a, (len(soll) + 15) & ~15)[:len(soll)]   # Geraetespeicher: nur 16-Byte-ausgerichtet lesen
        soll += bytes((-len(soll)) % 4); ist += bytes((-len(ist)) % 4)
        wi = struct.unpack('<%dI' % (len(ist) // 4), ist); ws = struct.unpack('<%dI' % (len(soll) // 4), soll)
        diff = [i for i in range(len(ws)) if wi[i] != ws[i]]
        print('   %-10s %#010x %#9x Bytes: %s' % (name, a, len(soll), 'unveraendert' if not diff else
              '%d Woerter VERAENDERT (erstes bei +%#x)' % (len(diff), diff[0] * 4)))
    print('== geladene Bereiche jetzt vs. Original:')
    for name, part in (('modem', 'l_modem'), ('ldsp', 'l_ldsp'), ('gdsp', 'l_gdsp')):
        fz = fusszeile(PART + '/' + part + slot)
        with open(PART + '/' + part + slot, 'rb') as f:
            vergleich(name, e[name][0], f.read(fz['vbmeta'] + fz['vbmeta_len']))
    cl = cpcmdline(args).encode()
    vergleich('cpcmdline', e['cpcmdline'][0], cl + bytes(0x800 - len(cl)))
    with open(PART + '/l_modem' + slot, 'rb') as f:
        f.seek(0xd4); vergleich('startcode', 0x65003400, f.read(4 * n))
    print('== Steuerregister des Modems (nur lesen; Bit gesetzt = aktiv):')
    for name, adr, maske in (('shutdown', 0x64020330, 0x2000000), ('deepsleep', 0x64020818, 0x02),
                             ('sysreset', 0x64020b98, 0x800), ('corereset', 0x64000174, 0x400),
                             ('dspreset', 0x64020b88, 0x18)):
        v = struct.unpack('<4I', lese(adr & ~0xf, 16))[(adr & 0xf) // 4]
        print('   %-10s %#010x = %#010x  -> %s' % (name, adr, v, 'GESETZT' if v & maske else 'frei'))
    print('== trusty beim letzten Start (kbc_start_cp):')
    import subprocess
    d = subprocess.run(['dmesg'], capture_output=True, text=True).stdout.splitlines()
    st = [k for k, l in enumerate(d) if 'kbc_start_cp() enter' in l]
    if st:
        for l in d[st[-1]:st[-1] + 40]:
            if 'sprd-shub' not in l:
                print('   ' + l.split('trusty: ', 1)[-1])
            if 'kbc_start_cp() leave' in l:
                break
    print('== 1-MB-Bloecke im Modem-Bereich mit fremdem Inhalt (weder Speichertest-Muster noch 0):')
    geladen = [(e[k][0], e[k][0] + e[k][1]) for k in ('modem', 'ldsp', 'gdsp', 'cpcmdline', 'deltanv', 'fixnv', 'runnv')]
    for a in range(0x89600000, 0x8DF00000, 0x100000):
        w = struct.unpack('<262144I', lese(a, 0x100000))
        f = sum(1 for x in w if x not in (0, 0x0000ffff, 0xffff0000))
        if f:
            print('   %#010x  %6d fremde Woerter  %s' % (a, f, '(enthaelt unser Ladegut)' if any(
                x < a + 0x100000 and y > a for x, y in geladen) else '<-- NEU, nicht von uns'))
    os.close(fd)

PUBCP_REGISTER = [
    ('AON PCP_AON_EB', 0x64000170, [('SYST_RTC_EB', 0x800), ('TMR_EB', 0x400), ('TMR_RTC_EB', 0x200),
        ('SYST_EB', 0x100), ('WDG_EB', 0x80), ('WDG_RTC_EB', 0x40), ('ARCH_RTC_EB', 0x20), ('EIC_EB', 0x10),
        ('EIC_RTCDV5_EB', 0x8), ('EIC_RTC_EB', 0x4)]),
    ('AON PCP_SOFT_RST', 0x64000174, [('CR5_CORE_SOFT_RST', 0x400), ('CR5_DBG_SOFT_RST', 0x200),
        ('CR5_ETM_SOFT_RST', 0x100), ('CR5_MP_SOFT_RST', 0x80), ('CR5_CS_DBG_SOFT_RST', 0x40),
        ('TMR_SOFT_RST', 0x20), ('SYST_SOFT_RST', 0x10), ('WDG_SOFT_RST', 0x8), ('EIC_SOFT_RST', 0x4)]),
    ('AON PUBCP_CTRL', 0x64000178, [('AON_ACCESS_PUBCP', 0x2000), ('CR5_STANDBYWFI_N', 0x1000),
        ('CR5_STANDBYWFE_N', 0x800), ('CR5_CLKSTOPPED0_N', 0x400), ('CR5_L2IDLE', 0x200),
        ('CR5_VALIRQ0_N', 0x100), ('CR5_VALFIQ0_N', 0x80), ('CR5_STOP', 0x40), ('CR5_CSYSACK_ATB', 0x20),
        ('CR5_CACTIVE_ATB', 0x10), ('CR5_CSSYNC_REQ', 0x8), ('CR5_CSYSREQ_ATB', 0x4), ('CR5_NODBGCLK', 0x2),
        ('CR5_CFGEE', 0x1)]),
    ('AON PUBCP_LPC_CTRL', 0x64000184, [('FRC_STOP_ACK', 0x100), ('FRC_STOP_REQ', 0x1)]),
    ('PMU PD_PUBCP_CFG_0', 0x64020330, [('FORCE_SHUTDOWN', 0x2000000)]),
]

def pubcp():
    import mmap
    fd = os.open('/dev/mem', os.O_RDONLY | os.O_SYNC)
    try:
        for name, adr, bits in PUBCP_REGISTER:
            basis = adr & ~0xfff
            m = mmap.mmap(fd, 0x1000, mmap.MAP_SHARED, mmap.PROT_READ, offset=basis)
            o = (adr - basis) & ~0xf
            v = struct.unpack('<4I', bytes(m[o:o + 16]))[((adr - basis) & 0xf) // 4]
            m.close()
            gesetzt = [n for n, b in bits if v & b]
            print('%-20s %#010x = %#010x  gesetzt: %s' % (name, adr, v, ' '.join(gesetzt) or '-'))
    finally:
        os.close(fd)

FW = '/lib/firmware/sprd'

def firmware_dateien():
    # Ottos Treiber erwartet Dateien; Inhalt 1:1 aus den eigenen Partitionen (bleibt auf dem Handy)
    args = bootargs(); slot = wert(args, 'sprdboot.slot_suffix') or '_a'
    os.makedirs(FW, exist_ok=True)
    def schreibe(name, daten):
        with open(FW + '/' + name, 'wb') as f:
            f.write(daten)
        os.chmod(FW + '/' + name, 0o600)
        print('   %-18s %#9x Bytes' % (name, len(daten)))
    for name, part in (('l_modem.bin', 'l_modem'), ('l_ldsp.bin', 'l_ldsp'), ('l_gdsp.bin', 'l_gdsp')):
        fz = fusszeile(PART + '/' + part + slot)
        with open(PART + '/' + part + slot, 'rb') as f:
            schreibe(name, f.read(fz['vbmeta'] + fz['vbmeta_len']))
    for name, kopien in (('l_fixnv.bin', ['l_fixnv1' + slot, 'l_fixnv2' + slot]),
                         ('l_runtimenv.bin', ['l_runtimenv1', 'l_runtimenv2'])):
        for k in kopien:
            dat, info = nv_gueltig(PART + '/' + k)
            if dat is not None:
                schreibe(name, dat); break
        else:
            return False
    with open(PART + '/l_deltanv' + slot, 'rb') as f:
        d = f.read()
    schreibe('l_deltanv.bin', d[:len(d.rstrip(b'\0').rstrip(b'\xff').rstrip(b'\0'))])
    return True

def otto():
    import subprocess, time, glob
    if not os.path.exists(GERAET):
        sys.exit('%s fehlt - trusty-Module laden' % GERAET)
    print('== 1. Firmware-Dateien nach %s' % FW)
    if not firmware_dateien():
        sys.exit('keine gueltige NV-Kopie - abgebrochen')
    print('\n== 2. trusty UNLOCK_DDR, Ladeart Modem')
    if not trusty_senden(CMD_UNLOCK_DDR, tabelle_modem(False)):
        sys.exit('UNLOCK_DDR nicht bestaetigt - abgebrochen')
    print('\n== 3. modprobe sprd_modem (Ottos Treiber startet selbst: laden, Domaene, Reset)')
    r = subprocess.run(['modprobe', 'sprd_modem'], capture_output=True, text=True)
    print('   modprobe: %d %s' % (r.returncode, r.stderr.strip()))
    rp = None
    for _ in range(30):
        for d in glob.glob('/sys/class/remoteproc/*'):
            if open(d + '/name').read().strip().startswith('modem'):
                rp = d
        if rp and open(rp + '/state').read().strip() != 'offline':
            break
        time.sleep(0.5)
    print('   remoteproc: %s  Zustand: %s' % (rp, open(rp + '/state').read().strip() if rp else '-'))
    print('\n== 4. cpcmdline wie Android (Otto setzt nur Nullen)')
    e, _, _ = mecp(PART + '/l_modem' + (wert(bootargs(), 'sprdboot.slot_suffix') or '_a'))
    cl = cpcmdline(bootargs()).encode()
    schreiben(e['cpcmdline'][0], cl + bytes(e['cpcmdline'][1] - len(cl)), 'cpcmdline')
    print('\n== 5. trusty VERIFY_ALL (pruefen, Sperren loesen)')
    ok = trusty_senden(CMD_VERIFY_ALL, tabelle_modem(True))
    print('\n== 6. 20 s warten, dann Register:')
    time.sleep(20)
    pubcp()
    return ok

AT_ERLAUBT = ('AT', 'AT+CGMR', 'ATI', 'AT+CMEE?', 'AT+CPIN?', 'AT+CPINR', 'AT+CPINR="SIM PIN"', 'AT+CPINR="SIM PUK"')   # CPINR: nur Versuchszaehler lesen

AT_GERAET = '/dev/modem-at0'

def at_roh(b, geraet=AT_GERAET):
    """Einen AT-Befehl senden und die Antwort als Text zurueckgeben - ohne etwas anzuzeigen oder zu protokollieren."""
    import select
    if not os.path.exists(geraet):
        sys.exit('%s fehlt - Modem nicht gestartet? (redmi-modem.sh status)' % geraet)
    fd = os.open(geraet, os.O_RDWR | os.O_NONBLOCK)
    try:
        os.write(fd, b.encode() + b'\r'); a = b''
        for _ in range(10):
            r, _, _ = select.select([fd], [], [], 0.5)
            if r:
                try:
                    a += os.read(fd, 4096)
                except BlockingIOError:
                    pass
            if a.rstrip().endswith((b'OK', b'ERROR')) or b'ERROR:' in a:
                break
    finally:
        os.close(fd)
    return a.decode('ascii', 'replace')

def maskieren(t):
    import re
    # IMEI, IMSI, ICCID, Telefonnummern: jede Ziffernfolge ab 10 Stellen -> erste 2 und letzte 4 bleiben
    t = re.sub(r'(?<!\d)(\d{2})(\d{4,})(\d{4})(?!\d)', lambda m: m.group(1) + '*' * len(m.group(2)) + m.group(3), t)
    return ' | '.join(z.strip() for z in t.replace('\r', '\n').split('\n') if z.strip())

def at(befehle, geraet=AT_GERAET):
    for b in befehle:
        b = b.strip()
        if not (b.upper() in AT_ERLAUBT or b.endswith('?')):
            print('%-12s -> VERWEIGERT (nur Abfragen; Funkteil und Einstellungen bleiben unberuehrt)' % b)
            continue
        print('%-12s -> %s' % (b, maskieren(at_roh(b, geraet))))

def funk(stufe):
    """CFUN bewusst setzen. Erlaubt sind nur 0 (minimal) und 4 (Flugmodus) - in beiden bleibt das Funkteil aus.
    Funk an (CFUN=1) gibt es hier absichtlich nicht."""
    wert = {'minimal': 0, 'flugmodus': 4}[stufe]
    print('AT+CFUN?     -> %s' % maskieren(at_roh('AT+CFUN?')))
    print('AT+CFUN=%d    -> %s   (%s, Funkteil bleibt aus)' % (wert, maskieren(at_roh('AT+CFUN=%d' % wert)), stufe))
    print('AT+CFUN?     -> %s' % maskieren(at_roh('AT+CFUN?')))

def pin():
    """SIM-PIN eingeben: verdeckt abfragen, nie anzeigen oder protokollieren, genau ein Versuch,
    nicht senden, wenn nur noch ein Versuch uebrig ist."""
    import getpass, re
    st = at_roh('AT+CPIN?')
    print('AT+CPIN?     -> %s' % maskieren(st))
    if 'READY' in st:
        print('SIM ist bereit - keine PIN noetig.'); return True
    if 'PUK' in st:
        print('Die SIM will die PUK. Das macht dieses Werkzeug absichtlich nicht - bitte in einem anderen Handy entsperren.')
        return False
    if 'SIM PIN' not in st:
        print('Das Modem fragt gerade keine PIN ab (z. B. im Zustand CFUN=0 oder ohne SIM) - nichts gesendet.')
        return False
    z = at_roh('AT+CPINR="SIM PIN"')
    if '+CPINR' not in z:
        z = at_roh('AT+CPINR')                       # manche Modems wollen den Befehl ohne Argument
    m = re.search(r'\+CPINR:\s*"?SIM PIN"?\s*,\s*(\d+)', z)
    versuche = int(m.group(1)) if m else None
    if versuche is None:
        print('Verbleibende Versuche: unbekannt (AT+CPINR -> %s)' % maskieren(z))
        if input('Trotzdem EINEN Versuch machen? Tippe "ja": ').strip() != 'ja':
            print('abgebrochen, nichts gesendet'); return False
    else:
        print('Verbleibende Versuche: %d' % versuche)
        if versuche <= 1:
            print('Nur noch ein Versuch - das Werkzeug sendet nichts (sonst droht die PUK-Sperre).')
            return False
    p = getpass.getpass('SIM-PIN (wird nicht angezeigt): ')
    if not re.fullmatch(r'\d{4,8}', p):
        print('Eine PIN hat 4 bis 8 Ziffern - nichts gesendet.'); return False
    at_roh('ATE0')                                   # kein Echo: sonst schickt das Modem die PIN zurueck
    a = at_roh('AT+CPIN="%s"' % p)
    p = None
    ergebnis = [z.strip() for z in a.replace('\r', '\n').split('\n') if z.strip() in ('OK', 'ERROR') or z.strip().startswith('+CME ERROR')]
    print('PIN gesendet -> %s' % (' | '.join(ergebnis) or 'keine Antwort'))
    import time; time.sleep(2)
    st = at_roh('AT+CPIN?')
    print('AT+CPIN?     -> %s' % maskieren(st))
    return 'READY' in st

def anhalten():
    ok = trusty_senden(CMD_UNLOCK_DDR, tabelle_modem(False))
    print('Modem %s' % ('angehalten (trusty STOP_CP)' if ok else 'NICHT angehalten'))
    return ok

def trustytest(n):
    import time
    gut = 0
    for i in range(n):
        t0 = time.monotonic()
        fd = os.open(GERAET, os.O_RDWR)
        try:
            import fcntl
            fcntl.ioctl(fd, TIPC_IOC_CONNECT, DIENST)
            os.write(fd, struct.pack('<I', CMD_UNLOCK_DDR) + bytes(tabelle_modem(False)))
            a = os.read(fd, 256)
        finally:
            os.close(fd)
        r = struct.unpack_from('<I', a, 0)[0]
        ok = r == CMD_UNLOCK_DDR | 1; gut += ok
        print('   Lauf %2d: Antwort %#x %s  %.2f s' % (i + 1, r, 'ok' if ok else 'FALSCH',
              time.monotonic() - t0), flush=True)
    print('Ergebnis: %d von %d ok' % (gut, n))
    return gut == n

if __name__ == '__main__':
    if sys.argv[1:] == ['plan']:
        plan()
    elif sys.argv[1:] == ['laden']:
        sys.exit(0 if laden() else 1)
    elif sys.argv[1:] == ['zustand']:
        zustand()
    elif sys.argv[1:] == ['pubcp']:
        pubcp()
    elif sys.argv[1:2] == ['at'] and len(sys.argv) > 2:
        at(sys.argv[2:])
    elif sys.argv[1:] == ['pin']:
        sys.exit(0 if pin() else 1)
    elif sys.argv[1:] in (['flugmodus'], ['minimal']):
        funk(sys.argv[1])
    elif sys.argv[1:2] == ['trustytest'] and len(sys.argv) == 3:
        sys.exit(0 if trustytest(int(sys.argv[2])) else 2)
    elif sys.argv[1:] == ['anhalten']:
        sys.exit(0 if anhalten() else 2)
    elif sys.argv[1:] == ['otto']:
        sys.exit(0 if otto() else 2)
    elif sys.argv[1:] == ['starten']:
        sys.exit(0 if starten() else 2)
    elif sys.argv[1:] == ['beobachten']:
        sys.exit(0 if beobachten() else 2)
    else:
        sys.exit('redmi-modem.py plan | laden | zustand | pubcp | starten | beobachten | otto | at BEFEHL... | pin | flugmodus | minimal | anhalten')
