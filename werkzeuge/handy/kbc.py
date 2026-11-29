#!/usr/bin/env python3
# Etappe 4: trusty-Dienst kernelbootcp (Sensorhub-Freigabe), eigene Umsetzung.
# Nachrichtenformat aus Androids libkernelbootcp nachvollzogen (nur gelesen, nichts kopiert).
#   verbinden  - nur Verbindung zum Dienst auf- und wieder abbauen, kein Befehl
#   fusszeile  - letzte 64 Byte der Partition pm_sys_a lesen (nur lesend)
#   ddr        - UNLOCK_DDR (2) mit leerer Tabelle, Ladeart = 1 (nur Sensorhub)
#   pruefen    - VERIFY_ALL (0): pmsys-Eintrag mit Adresse, Laenge, AVB-Fusszeile, Name
#   zustand    - nur lesen: Startbit des M4 (AON 0x8c) und Anfang von pm_sys im Speicher
#   laeuft     - nur lesen: Rueckgabe 0, wenn der M4 laeuft (Startbit geloest), sonst 1
# Rueckgabewert: 0 = Antwort passt, 2 = unerwartete Antwort (fuer redmi-sensorhub.sh).
# Das Modem wird nie angefasst: Ladeart-Bit 1 (Modem) wird nie gesetzt.
import fcntl, os, struct, sys

GERAET = '/dev/trusty-ipc-dev0'
DIENST = b'com.android.trusty.kernelbootcp\0'
TIPC_IOC_CONNECT = 0x40087280          # _IOW('r', 0x80, char *)
PARTITION = '/dev/disk/by-partlabel/pm_sys_a'

def verbinden():
    fd = os.open(GERAET, os.O_RDWR)
    try:
        fcntl.ioctl(fd, TIPC_IOC_CONNECT, DIENST)
        print('verbunden mit', DIENST[:-1].decode())
    finally:
        os.close(fd)
        print('getrennt')

# Tabelle: 4 Eintraege zu 112 Byte (Modem, ldsp, gdsp/phy, pmsys), dann Ladeart (0x1c0),
# 0x1c4, Ladeversatz (0x1c8); zusammen 464 Byte.
# Eintrag: u64 Adresse, u32 Laenge, u32 Abbildlaenge, 64 Byte AVB-Fusszeile, 32 Byte Name.
TABELLE = 0x1d0
LADEART_SENSORHUB = 0x1          # Bit 1 (Modem) wird nie gesetzt
CMD_VERIFY_ALL, CMD_UNLOCK_DDR = 0, 2

def tabelle_leer():
    t = bytearray(TABELLE)
    struct.pack_into('<I', t, 0x1c0, LADEART_SENSORHUB)
    return t

def senden(cmd, tabelle):
    assert len(tabelle) == TABELLE
    assert struct.unpack_from('<I', tabelle, 0x1c0)[0] & ~LADEART_SENSORHUB == 0, 'nur Sensorhub erlaubt'
    assert tabelle[0:0x150] == bytes(0x150), 'Modem-/DSP-Eintraege muessen leer bleiben'
    fd = os.open(GERAET, os.O_RDWR)
    try:
        fcntl.ioctl(fd, TIPC_IOC_CONNECT, DIENST)
        n = os.write(fd, struct.pack('<I', cmd) + bytes(tabelle))
        print('gesendet: Befehl %d, %d Bytes' % (cmd, n))
        antwort = os.read(fd, 256)
    finally:
        os.close(fd)
    print('Antwort: %d Bytes: %s' % (len(antwort), antwort.hex()))
    if len(antwort) < 4:
        return False
    r = struct.unpack_from('<I', antwort, 0)[0]
    print('  Kopf %#x (%s), Rest: %s' % (r, 'passt' if r == cmd | 1 else 'unerwartet',
          [hex(v) for v in struct.unpack_from('<%di' % ((len(antwort) - 4) // 4), antwort, 4)]))
    return r == cmd | 1

# pmsys-Eintrag wie Androids modem_control (modem_sp_info.xml: pmsys base 0x88040000 size 0x200000)
PMSYS_EINTRAG = 0x150
PMSYS_ADRESSE = 0x88040000
PMSYS_LAENGE = 0x200000
PMSYS_NAME = b'pm_sys'

def fusszeile_lesen():
    with open(PARTITION, 'rb') as f:
        f.seek(-64, 2)
        fz = f.read(64)
    if fz[:4] != b'AVBf':
        sys.exit('keine AVB-Fusszeile in %s' % PARTITION)
    return fz

def tabelle_pmsys():
    t = tabelle_leer()
    fz = fusszeile_lesen()
    struct.pack_into('<QII', t, PMSYS_EINTRAG, PMSYS_ADRESSE, PMSYS_LAENGE, PMSYS_LAENGE)
    t[PMSYS_EINTRAG + 0x10:PMSYS_EINTRAG + 0x50] = fz
    t[PMSYS_EINTRAG + 0x50:PMSYS_EINTRAG + 0x50 + len(PMSYS_NAME)] = PMSYS_NAME
    print('pmsys-Eintrag: Adresse %#x, Laenge %#x, Fusszeile %s..., Name %s' %
          (PMSYS_ADRESSE, PMSYS_LAENGE, fz[:8].hex(), PMSYS_NAME.decode()))
    return t

def zustand():
    import mmap
    fd = os.open('/dev/mem', os.O_RDONLY | os.O_SYNC)
    try:
        aon = mmap.mmap(fd, 0x1000, mmap.MAP_SHARED, mmap.PROT_READ, offset=0x64000000)
        v = struct.unpack_from('<I', aon, 0x8c)[0]
        print('AON 0x8c = %#010x  -> M4 %s' % (v, 'im Reset' if v & 1 else 'LAEUFT (Reset geloest)'))
        aon.close()
        ddr = mmap.mmap(fd, 0x100000, mmap.MAP_SHARED, mmap.PROT_READ, offset=PMSYS_ADRESSE)
        print('pm_sys im Speicher, Anfang  : %s' % ddr[:16].hex())
        print('pm_sys im Speicher, 0xc9000 : %s  (vbmeta, soll mit 41564230 = "AVB0" beginnen)' % ddr[0xc9000:0xc9010].hex())
        print('pm_sys im Speicher, Ende    : %s  (Fusszeile, soll mit 41564266 = "AVBf" beginnen)' % ddr[0xfffc0:0xfffd0].hex())
        ddr.close()
    finally:
        os.close(fd)

def m4_laeuft():
    import mmap
    fd = os.open('/dev/mem', os.O_RDONLY | os.O_SYNC)
    try:
        aon = mmap.mmap(fd, 0x1000, mmap.MAP_SHARED, mmap.PROT_READ, offset=0x64000000)
        v = struct.unpack_from('<I', aon, 0x8c)[0]
        aon.close()
    finally:
        os.close(fd)
    return not v & 1

def fusszeile():
    with open(PARTITION, 'rb') as f:
        f.seek(0, 2)
        groesse = f.tell()
        f.seek(groesse - 64)
        fz = f.read(64)
    print('Partition %s: %d Bytes (%#x)' % (os.path.realpath(PARTITION), groesse, groesse))
    magic, vmaj, vmin, orig, vbm_off, vbm_len = struct.unpack_from('>4sIIQQQ', fz, 0)
    print('Fusszeile: magic %r, Version %d.%d' % (magic, vmaj, vmin))
    print('  Abbildgroesse %#x, vbmeta bei %#x, Laenge %#x' % (orig, vbm_off, vbm_len))

befehl = sys.argv[1] if len(sys.argv) > 1 else ''
if befehl == 'verbinden':
    verbinden()
elif befehl == 'ddr':
    sys.exit(0 if senden(CMD_UNLOCK_DDR, tabelle_leer()) else 2)
elif befehl == 'pruefen':
    sys.exit(0 if senden(CMD_VERIFY_ALL, tabelle_pmsys()) else 2)
elif befehl == 'laeuft':
    sys.exit(0 if m4_laeuft() else 1)
elif befehl == 'zustand':
    zustand()
elif befehl == 'fusszeile':
    fusszeile()
else:
    sys.exit('Aufruf: kbc.py verbinden|fusszeile|ddr|pruefen|zustand|laeuft')
