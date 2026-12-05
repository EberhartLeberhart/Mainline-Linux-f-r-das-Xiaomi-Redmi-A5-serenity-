#!/usr/bin/env python3
# vsp_forscher.py - Lesetest fuer den Video-Decoder (VSP) des Redmi A5, ohne Video und ohne Android-Bibliothek
#
# Frage: Bekommt die Bitstrom-Einheit (BSM) des VSP ueberhaupt irgendwo eine Antwort vom Speicher?
# Unter Android dekodiert derselbe VSP; bei uns bleibt jede Leseanfrage offen (AXI_STS 0x55, DECODER.md).
#
# Ablauf je Versuch: VSP holen und einschalten, zuruecksetzen, IOMMU an (IOVA aus VSP_GET_IOVA) oder aus
# (physische Adresse), BSM mit "lies ab Adresse X" starten, 200 ms beobachten, Bus anhalten, zuruecksetzen.
# Geschrieben werden nur Register des VSP selbst (ueber mmap von /dev/sprd_vsp, Treiber kernel/vsp).
#
#   vsp_forscher.py karte        nur lesen: bekannte Register im Ruhezustand
#   vsp_forscher.py lesetest     Lesetest ueber IOMMU und mit physischen Adressen aus vielen Speicherbereichen
#   vsp_forscher.py ueberlauf    Kleiner Puffer ohne Startcode: liest der Decoder ueber das Pufferende hinaus,
#                                und kommt dann der IOMMU-Fehler (+0xac) mit Haenger?
#   vsp_forscher.py bits         Startcode-Suche mit allen Kombinationen von GLB+0x134 Bit 23,
#                                BSM+0x08-Befehl und BSM-Bit 30
#   vsp_forscher.py zweimal      zwei Startcode-Suchen hintereinander ohne RESET, wie die Bibliothek
#                                (mit test.h264), mit verschiedenen Zwischenschritten
#   vsp_forscher.py satzende     nur ein NAL im Puffer, Endmarke 00 00 00 01 wie die Bibliothek
#                                per CPU nach dem Abbilden - mit und ohne Cache-Abgleich
#   vsp_forscher.py springen     Bitleser nach dem Startcode: Fenster BSM+0x10 zeigen, n Bit verbrauchen
#                                (BSM+0x08 = n<<24 | 1 wie read_bits), Bitzaehler BSM+0x0c - springt der
#                                Lesezeiger genau um n Bit? (Grundlage: Slice-Kopf im eigenen Treiber ueberspringen)
#   vsp_forscher.py wiedergabe [VIDEO] [TABELLE]
#                                erstes Bild OHNE Android-Bibliothek: I-Bild 176x144 aus VIDEO
#                                (Standard /root/slicekopf/v_grund.h264); Registerstand aus dem Mitschnitt
#                                vom 02.12. (Bild nach dem I-Bild), Tabelle +0x3000 aus TABELLE
#                                (Standard /root/vsp-tab3000.txt, privat, 18 Hex-Woerter aus dem Mitschnitt).
#                                Ergebnis /root/wiedergabe.nv12 + Vergleich mit aus_hw/bild_000.nv12
#   vsp_forscher.py nachspielen [VIDEO] [SPUR]
#                                erstes Bild OHNE Android-Bibliothek, nach der Schreibspur der Bibliothek
#                                (vsp_h264test mit VSP_SPUR, Standard /srv/vsp-android/test/spur.txt, privat):
#                                Oeffnungsblock + alle Schreibzugriffe des I-Bildes in Reihenfolge; ersetzt
#                                werden nur Bitleser-Zugriffe (eigene Suche + Kopf ueberspringen), Puffer-
#                                adressen und ioctls. Ergebnis /root/wiedergabe.nv12 + Vergleich
#   vsp_forscher.py eigen [VIDEO] [BREITE HOEHE] [SPUR]
#                                ganzes Video OHNE Bibliothek UND ohne ihre Registerwerte: alle Register aus
#                                SPS/PPS/Slice-Kopf, die Tabelle +0x3000 aus der Norm (DECODER.md 03.12.).
#                                SPUR ist freiwillig und dient nur zum Gegenpruefen der Tabelle.
#                                Vergleich mit aus_hw/bild_NNN.nv12
#   vsp_forscher.py abstand      Gegenprobe: Testpuffer weit weg vom Fensterende (Fuellpuffer davor)
#   vsp_forscher.py wie_bib      Einstellung wie die Android-Bibliothek (Mitschnitt 29.11.), drei Varianten:
#                                IOMMU an / IOMMU aus (physisch) / IOMMU an mit Bypass ausserhalb des Fensters;
#                                beobachtet dabei auch die IOMMU-Statusregister (+0x40..+0xb0)
#
# Registerbedeutung aus DECODER.md (Ablauf der Android-Bibliothek, aus dem Maschinencode nachvollzogen).
import ctypes, mmap, os, struct, sys, time

GERAET = '/dev/sprd_vsp'
MAP_GROESSE = 0x14000
GLB, BSM = 0x1000, 0x8000
MMU_CFG = 0x04

# ioctl-Nummern wie Unisocs sprd_vsp.h (Magie 'm')
VSP_ENABLE, VSP_DISABLE, VSP_ACQUAIRE, VSP_RELEASE, VSP_RESET = 0x6d03, 0x6d04, 0x6d05, 0x6d06, 0x6d08
VSP_GET_IOVA, VSP_FREE_IOVA = 0xC0206D0B, 0x40206D0C      # struct vsp_iommu_map_data (32 Bytes)
DMA_HEAP_ALLOC = 0xC0184800                             # struct dma_heap_allocation_data (24 Bytes)
SEITE = 4096
MUSTER = bytes.fromhex('00000001674200') + bytes(SEITE - 7)   # Startcode + Anfang einer SPS

libc = ctypes.CDLL(None, use_errno=True)
libc.ioctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_void_p]


def ioctl(fd, nr, arg=None):
    r = libc.ioctl(fd, nr, arg)
    if r < 0:
        e = ctypes.get_errno()
        raise OSError(e, '%s (ioctl %#x)' % (os.strerror(e), nr))
    return r


class Register:
    """32-Bit-Zugriffe auf die abgebildeten VSP-Register (keine Byte-Zugriffe auf Geraetespeicher)."""
    def __init__(self, fd):
        self.mm = mmap.mmap(fd, MAP_GROESSE, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
        self.basis = ctypes.addressof(ctypes.c_char.from_buffer(self.mm))

    def r(self, off):
        return ctypes.c_uint32.from_address(self.basis + off).value

    def w(self, off, v):
        ctypes.c_uint32.from_address(self.basis + off).value = v & 0xffffffff


def zustand(reg):
    return 'AXI %#06x  RAW %#06x  BSM18 %#010x  BSM1c %#06x' % (
        reg.r(GLB + 0x1c), reg.r(GLB + 0x0c), reg.r(BSM + 0x18), reg.r(BSM + 0x1c))


def karte(reg):
    for name, anfang, ende in (('IOMMU', 0x0, 0x100), ('GLB', GLB, GLB + 0x200), ('BSM', BSM, BSM + 0x40)):
        print('--- %s (+%#x)' % (name, anfang))
        for off in range(anfang, ende, 16):
            werte = [reg.r(off + i) for i in range(0, 16, 4)]
            if any(werte):
                print('  +%#06x: %s' % (off, ' '.join('%08x' % v for v in werte)))


def bus_frei(reg, fd):
    """Bus anhalten wie die Bibliothek; klappt das nicht, VSP zuruecksetzen. Rueckgabe: wie es frei wurde."""
    reg.w(GLB + 0x18, 3)
    for _ in range(50):
        if reg.r(GLB + 0x1c) == 0:
            return 'frei'
        time.sleep(0.001)
    reg.w(GLB + 0x18, 4)
    ioctl(fd, VSP_RESET)
    time.sleep(0.002)
    return 'erst nach Reset frei' if reg.r(GLB + 0x1c) == 0 else 'BLEIBT BELEGT'


def ein_versuch(reg, fd, adresse, iommu, name):
    ioctl(fd, VSP_RESET)
    cfg = reg.r(MMU_CFG)
    reg.w(MMU_CFG, cfg | 1 if iommu else cfg & ~1)
    reg.w(GLB + 0x10, 0xd0)               # Grundeinstellung
    reg.w(GLB + 0x20, 0x4)                # Betriebsart H.264
    reg.w(GLB + 0x80, adresse >> 4)       # Stromadresse in 16-Byte-Schritten
    reg.w(BSM + 0x08, 6)                  # BSM leeren/vorbereiten
    reg.w(BSM + 0x04, 0x80000000)         # ab Byte 0
    reg.w(BSM + 0x00, SEITE | 0x80000000)  # Laenge + Start
    gefunden, t0 = False, time.monotonic()
    while time.monotonic() - t0 < 0.2:
        if reg.r(BSM + 0x1c) & 4:
            gefunden = True
            break
        time.sleep(0.001)
    dauer = (time.monotonic() - t0) * 1000
    vorher = zustand(reg)
    frei = bus_frei(reg, fd)
    reg.w(MMU_CFG, cfg)
    print('  %-26s %#012x  %-10s %s  -> %s' % (
        name, adresse, ('STARTCODE %.0f ms' % dauer) if gefunden else 'keine Antw.', vorher, frei))
    return gefunden


def iommu_status(reg):
    return {off: reg.r(off) for off in range(0x40, 0xb0, 4)}


def iommu_diff(a, b):
    d = ['+%#04x %x->%x' % (o, a[o], b[o]) for o in sorted(a) if a[o] != b[o]]
    return ', '.join(d) if d else 'keine'


def wie_bib_versuch(reg, fd, adresse, art, name, puffer):
    """Einstellung wie im Mitschnitt der Bibliothek, dann 200 ms beobachten."""
    ioctl(fd, VSP_RESET)
    cfg_alt = reg.r(MMU_CFG)
    cfg = cfg_alt | 1
    if art == 'aus':
        cfg &= ~1
    elif art == 'bypass':
        cfg |= 0x10
    reg.w(MMU_CFG, cfg)
    vorher = iommu_status(reg)
    reg.w(GLB + 0x10, 0xd0)
    reg.w(GLB + 0x20, 0x4)
    reg.w(GLB + 0x134, reg.r(GLB + 0x134) | 0x00800000)   # Bit 23 wie die Bibliothek
    reg.w(GLB + 0x80, adresse >> 4)
    reg.w(BSM + 0x08, 6)
    reg.w(BSM + 0x04, 0xC0000000)                          # Bit 31+30, ab Byte 0
    reg.w(BSM + 0x00, 0xC0FFFFFC)                          # Bit 31+30, Laenge wie die Bibliothek
    t0 = time.monotonic()
    axi_max, gefunden = 0, False
    while time.monotonic() - t0 < 0.2:
        axi_max = max(axi_max, reg.r(GLB + 0x1c))
        if reg.r(BSM + 0x1c) & 4:
            gefunden = True
        time.sleep(0.0005)
    zeiger = reg.r(BSM + 0x04)
    nachher = iommu_status(reg)
    z = zustand(reg)
    frei = bus_frei(reg, fd)
    reg.w(MMU_CFG, cfg_alt)
    reg.w(GLB + 0x134, reg.r(GLB + 0x134) & ~0x00800000)
    print('  %-8s %-20s %#012x  %s  AXI max %#x  Zeiger %#010x  %s -> %s' % (
        art, name, adresse, 'STARTCODE' if gefunden else 'kein Startc.', axi_max, zeiger, z, frei))
    print('           IOMMU-Status geaendert: %s' % iommu_diff(vorher, nachher))


def wie_bib(reg, fd):
    heap = os.open('/dev/dma_heap/system', os.O_RDWR)
    groesse = 1 << 20
    daten = bytearray(struct.pack('<QIIQ', groesse, 0, os.O_RDWR | os.O_CLOEXEC, 0))
    ap = (ctypes.c_char * len(daten)).from_buffer(daten)
    ioctl(heap, DMA_HEAP_ALLOC, ctypes.addressof(ap))
    dmafd = struct.unpack_from('<QIIQ', daten)[1]
    m = mmap.mmap(dmafd, groesse, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
    for i in range(0, groesse, SEITE):
        m[i:i + 7] = MUSTER[:7]
    kd = bytearray(struct.pack('<iiQQB7x', dmafd, 0, groesse, 0, 0))
    kp = (ctypes.c_char * len(kd)).from_buffer(kd)
    ioctl(fd, VSP_GET_IOVA, ctypes.addressof(kp))
    iova = struct.unpack_from('<iiQQB7x', kd)[3]
    print('--- Puffer 1 MiB aus dem DMA-Heap, IOVA %#x' % iova)
    wie_bib_versuch(reg, fd, iova, 'an', 'IOVA', m)
    wie_bib_versuch(reg, fd, iova, 'bypass', 'IOVA', m)
    ioctl(fd, VSP_FREE_IOVA, ctypes.addressof(kp))
    # ohne IOMMU: eigene Seiten, physische Adressen (4 Stueck ueber den Bereich verteilt)
    anzahl = 1024
    anon = mmap.mmap(-1, anzahl * SEITE)
    basis = ctypes.addressof(ctypes.c_char.from_buffer(anon))
    for i in range(anzahl):
        anon[i * SEITE:i * SEITE + 7] = MUSTER[:7]
    libc.mlock(ctypes.c_void_p(basis), ctypes.c_size_t(anzahl * SEITE))
    seiten = sorted({phys(basis + i * SEITE) for i in range(anzahl)} - {None})
    _ = bytearray(16 * 1024 * 1024)
    for a in sorted({seiten[round(k * (len(seiten) - 1) / 3)] for k in range(4)}) if seiten else []:
        wie_bib_versuch(reg, fd, a, 'aus', 'eigene Seite', None)


def dma_puffer(heap, fd, groesse, inhalt=b'\xff', kopf=b''):
    daten = bytearray(struct.pack('<QIIQ', groesse, 0, os.O_RDWR | os.O_CLOEXEC, 0))
    ap = (ctypes.c_char * len(daten)).from_buffer(daten)
    ioctl(heap, DMA_HEAP_ALLOC, ctypes.addressof(ap))
    dmafd = struct.unpack_from('<QIIQ', daten)[1]
    m = mmap.mmap(dmafd, groesse, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
    m[:] = inhalt * groesse
    m[0:len(kopf)] = kopf                       # vor dem Abbilden schreiben
    kd = bytearray(struct.pack('<iiQQB7x', dmafd, 0, groesse, 0, 0))
    kp = (ctypes.c_char * len(kd)).from_buffer(kd)
    ioctl(fd, VSP_GET_IOVA, ctypes.addressof(kp))
    return struct.unpack_from('<iiQQB7x', kd)[3], m, kd, kp


def abstand(reg, fd):
    """Gegenprobe zu ueberlauf: ein 32-MiB-Fuellpuffer belegt das obere Ende des IOMMU-Fensters,
    der Testpuffer ohne Startcode liegt dadurch weit unter dem Fensterende (0x30000000)."""
    heap = os.open('/dev/dma_heap/system', os.O_RDWR)
    fiova, fm, fkd, fkp = dma_puffer(heap, fd, 32 << 20)
    iova, m, kd, kp = dma_puffer(heap, fd, 64 << 10)
    ende = (reg.r(0x1c) + reg.r(0x20) + 1) << 12
    print('Fuellpuffer IOVA %#x, Testpuffer IOVA %#x, Abstand zum Fensterende %d MiB' % (
        fiova, iova, (ende - iova) >> 20))
    for runde in (1, 2):
        ioctl(fd, VSP_RESET)
        cfg_alt = reg.r(MMU_CFG)
        reg.w(MMU_CFG, cfg_alt | 1)
        vorher = iommu_status(reg)
        reg.w(GLB + 0x10, 0xd0)
        reg.w(GLB + 0x20, 0x4)
        reg.w(GLB + 0x134, reg.r(GLB + 0x134) | 0x00800000)
        reg.w(GLB + 0x80, iova >> 4)
        reg.w(BSM + 0x08, 6)
        reg.w(BSM + 0x04, 0xC0000000)
        reg.w(BSM + 0x00, 0xC0FFFFFC)
        t0, axi_max = time.monotonic(), 0
        while time.monotonic() - t0 < 0.5:
            axi_max = max(axi_max, reg.r(GLB + 0x1c))
            time.sleep(0.0002)
        nachher = iommu_status(reg)
        z = zustand(reg)
        frei = bus_frei(reg, fd)
        reg.w(MMU_CFG, cfg_alt)
        reg.w(GLB + 0x134, reg.r(GLB + 0x134) & ~0x00800000)
        print('  Runde %d: AXI max %#x  +0x54=%x +0xac=%x  %s -> %s' % (
            runde, axi_max, nachher[0x54], nachher[0xac], z, frei))
        print('           IOMMU-Status geaendert: %s' % iommu_diff(vorher, nachher))
    ioctl(fd, VSP_FREE_IOVA, ctypes.addressof(kp))
    ioctl(fd, VSP_FREE_IOVA, ctypes.addressof(fkp))


def bits(reg, fd):
    """Welche Einstellung braucht die Startcode-Suche? Die Bibliothek setzt GLB+0x134 Bit 23
    erst NACH der Zeitueberschreitung und schreibt BSM+0x08 womoeglich nicht. Hier alle
    Kombinationen mit Startcode an Byte 0 (wie im Strompuffer der Bibliothek)."""
    heap = os.open('/dev/dma_heap/system', os.O_RDWR)
    iova, m, kd, kp = dma_puffer(heap, fd, 2 << 20, b'\x00',
                                 bytes.fromhex('0000000167' '42c00bd902c4ec04400000'))
    print('Strompuffer 2 MiB, IOVA %#x, Anfang %s' % (iova, m[0:16].hex(' ')))
    for bit23 in (False, True):
        for befehl in (6, None):
            for bit30 in (True, False):
                ioctl(fd, VSP_RESET)
                cfg_alt = reg.r(MMU_CFG)
                reg.w(MMU_CFG, cfg_alt | 1)
                g134 = reg.r(GLB + 0x134)
                reg.w(GLB + 0x10, 0xd0)
                reg.w(GLB + 0x20, 0x4)
                reg.w(GLB + 0x134, (g134 | 0x00800000) if bit23 else (g134 & ~0x00800000))
                reg.w(GLB + 0x80, iova >> 4)
                if befehl is not None:
                    reg.w(BSM + 0x08, befehl)
                obere = 0xC0000000 if bit30 else 0x80000000
                reg.w(BSM + 0x04, obere)
                reg.w(BSM + 0x00, obere | 0x00FFFFFC)
                t0, gefunden = time.monotonic(), None
                while time.monotonic() - t0 < 0.1:
                    if reg.r(BSM + 0x1c) & 4:
                        gefunden = (time.monotonic() - t0) * 1000
                        break
                    time.sleep(0.0002)
                zeiger = reg.r(BSM + 0x04) & 0x3fffffff
                z = zustand(reg)
                frei = bus_frei(reg, fd)
                reg.w(MMU_CFG, cfg_alt)
                reg.w(GLB + 0x134, g134)
                print('  Bit23 %-4s BSM08 %-6s Bit30 %-4s -> %-22s Zeiger %#9x  %s -> %s' % (
                    'an' if bit23 else 'aus', str(befehl) if befehl is not None else 'nicht',
                    'an' if bit30 else 'aus',
                    'STARTCODE nach %.1f ms' % gefunden if gefunden is not None else 'kein Startcode',
                    zeiger, z, frei))
    ioctl(fd, VSP_FREE_IOVA, ctypes.addressof(kp))


TESTDATEI = '/srv/vsp-android/test/test.h264'


def suche(reg, adresse, laenge_s=0.05):
    """Startcode-Suche genau wie H264Dec_cfg_bsm der Bibliothek (ohne RESET davor)."""
    t0 = time.monotonic()
    while reg.r(BSM + 0x18) & 0x08000000 and time.monotonic() - t0 < 0.01:
        pass                                           # warten bis BSM frei (Bit 27)
    reg.w(GLB + 0x80, (adresse & ~0xf) >> 4)
    reg.w(BSM + 0x08, 6)
    reg.w(BSM + 0x04, 0xC0000000 | (adresse & 0xf))
    reg.w(BSM + 0x00, 0xC0FFFFFC)
    t0 = time.monotonic()
    while time.monotonic() - t0 < laenge_s:
        if reg.r(BSM + 0x1c) & 4:
            return True
    return False


def zweimal(reg, fd):
    """Die Bibliothek sucht zweimal hintereinander ohne RESET: erst in get_startcode_len,
    dann in get_nalu_info. Ablauf dazwischen wie in der Bibliothek: BSM+0x34 lesen,
    warten bis BSM frei, BSM+0x04 = 0. Bewertet wird, ob der Zeiger danach STEHT -
    das "gefunden"-Bit allein kann noch von der ersten Suche stammen."""
    with open(TESTDATEI, 'rb') as f:
        strom = f.read(2 << 20)
    heap = os.open('/dev/dma_heap/system', os.O_RDWR)
    iova, m, kd, kp = dma_puffer(heap, fd, 2 << 20, b'\x00', strom)
    print('test.h264 %d Bytes im Puffer, IOVA %#x, Anfang %s' % (len(strom), iova, m[0:16].hex(' ')))
    for art in ('wie Bibliothek', 'INT_CLR Bit 0', 'INT_CLR alle', 'RESET'):
        ioctl(fd, VSP_RESET)
        cfg_alt = reg.r(MMU_CFG)
        reg.w(MMU_CFG, cfg_alt | 1)
        reg.w(GLB + 0x10, 0xd0)
        reg.w(GLB + 0x28, 0)
        reg.w(GLB + 0x20, 0x4)
        eins = suche(reg, iova)
        time.sleep(0.002)
        z1 = reg.r(BSM + 0x04) & 0x3fffffff
        b34, b38 = reg.r(BSM + 0x34), reg.r(BSM + 0x38)
        reg.w(GLB + 0x34, b38)                         # wie die Bibliothek
        t0 = time.monotonic()
        while reg.r(BSM + 0x18) & 0x08000000 and time.monotonic() - t0 < 0.01:
            pass
        reg.w(BSM + 0x04, 0)
        if art == 'INT_CLR Bit 0':
            reg.w(GLB + 0x08, 0x1)
        elif art == 'INT_CLR alle':
            reg.w(GLB + 0x08, 0x1fff)
        elif art == 'RESET':
            ioctl(fd, VSP_RESET)
            reg.w(MMU_CFG, cfg_alt | 1)
            reg.w(GLB + 0x10, 0xd0)
            reg.w(GLB + 0x20, 0x4)
        vor = 'RAW %x BSM1c %x' % (reg.r(GLB + 0x0c), reg.r(BSM + 0x1c))
        zwei = suche(reg, iova + (b34 & 0xffff))
        za = reg.r(BSM + 0x04) & 0x3fffffff
        time.sleep(0.002)
        zb = reg.r(BSM + 0x04) & 0x3fffffff
        z = zustand(reg)
        frei = bus_frei(reg, fd)
        reg.w(MMU_CFG, cfg_alt)
        print('  %-15s 1.: %-4s Zeiger %#x (BSM34 %#x) | vor 2.: %s | 2.: %-4s Zeiger %#x -> %#x %s | %s -> %s' % (
            art, 'JA' if eins else 'NEIN', z1, b34, vor, 'JA' if zwei else 'NEIN', za, zb,
            'STEHT' if za == zb else 'LAEUFT WEITER', z, frei))
    ioctl(fd, VSP_FREE_IOVA, ctypes.addressof(kp))


DMA_BUF_IOCTL_SYNC = 0x40086200        # _IOW('b', 0, struct dma_buf_sync)


def dmabuf_sync(dmafd, ende):
    flags = (4 if ende else 0) | 3       # START/END | READ|WRITE
    b = bytearray(struct.pack('<Q', flags))
    p = (ctypes.c_char * 8).from_buffer(b)
    ioctl(dmafd, DMA_BUF_IOCTL_SYNC, ctypes.addressof(p))


def satzende(reg, fd):
    """Nachbau der Lage der Bibliothek: im Strompuffer steht nur EIN NAL (das SPS),
    dahinter Nullen. Die Bibliothek schreibt in get_startcode_len selbst einen Startcode
    00 00 00 01 hinter das NAL - per CPU, NACHDEM der Puffer abgebildet und abgeglichen
    wurde. Liegt der noch im CPU-Cache, sieht der VSP ihn nicht und sucht endlos weiter."""
    with open(TESTDATEI, 'rb') as f:
        strom = f.read(4096)
    ende = strom.find(b'\x00\x00\x00\x01', 4)
    nal = strom[:ende if ende > 0 else 64]
    print('erstes NAL (SPS): %d Bytes: %s' % (len(nal), nal.hex(' ')))
    heap = os.open('/dev/dma_heap/system', os.O_RDWR)
    for art in ('ohne Endmarke', 'Endmarke ohne Abgleich', 'Endmarke + Abgleich', 'Endmarke vor Abbildung'):
        daten = bytearray(struct.pack('<QIIQ', 2 << 20, 0, os.O_RDWR | os.O_CLOEXEC, 0))
        ap = (ctypes.c_char * len(daten)).from_buffer(daten)
        ioctl(heap, DMA_HEAP_ALLOC, ctypes.addressof(ap))
        dmafd = struct.unpack_from('<QIIQ', daten)[1]
        m = mmap.mmap(dmafd, 2 << 20, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
        m[0:len(nal)] = nal
        marke = b'\x00\x00\x00\x01'
        if art == 'Endmarke vor Abbildung':
            m[len(nal):len(nal) + 4] = marke
        kd = bytearray(struct.pack('<iiQQB7x', dmafd, 0, 2 << 20, 0, 0))
        kp = (ctypes.c_char * len(kd)).from_buffer(kd)
        ioctl(fd, VSP_GET_IOVA, ctypes.addressof(kp))
        iova = struct.unpack_from('<iiQQB7x', kd)[3]
        ioctl(fd, VSP_RESET)
        if art in ('Endmarke ohne Abgleich', 'Endmarke + Abgleich'):
            if art == 'Endmarke + Abgleich':
                dmabuf_sync(dmafd, False)
            m[len(nal):len(nal) + 4] = marke             # wie die Bibliothek: nach dem Abbilden
            if art == 'Endmarke + Abgleich':
                dmabuf_sync(dmafd, True)
        cfg_alt = reg.r(MMU_CFG)
        reg.w(GLB + 0x10, 0xd0)
        reg.w(GLB + 0x28, 0)
        reg.w(GLB + 0x20, 0x4)
        eins = suche(reg, iova)
        b34 = reg.r(BSM + 0x34)
        t0 = time.monotonic()
        while reg.r(BSM + 0x18) & 0x08000000 and time.monotonic() - t0 < 0.01:
            pass
        reg.w(BSM + 0x04, 0)
        zwei = suche(reg, iova + (b34 & 0xffff))
        za = reg.r(BSM + 0x04) & 0x3fffffff
        time.sleep(0.002)
        zb = reg.r(BSM + 0x04) & 0x3fffffff
        z = zustand(reg)
        frei = bus_frei(reg, fd)
        reg.w(MMU_CFG, cfg_alt)
        print('  %-24s 1.: %-4s 2.: %-4s Zeiger %#x -> %#x %-13s | %s -> %s' % (
            art, 'JA' if eins else 'NEIN', 'JA' if zwei else 'NEIN', za, zb,
            'STEHT' if za == zb else 'LAEUFT WEITER', z, frei))
        ioctl(fd, VSP_FREE_IOVA, ctypes.addressof(kp))
        m.close()
        os.close(dmafd)


SPRUNG_DATEN = bytes.fromhex('00000001 65 b5 3c 9e 71 0f d2 48 a6 e3 5b 17 c9 84 2d f0 6a 3e 91 cc 05 7b')


def bsm_bereit(reg):
    """Wie read_bits: warten, bis BSM+0x20 Bit 0 (Daten bereit) gesetzt ist."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < 0.01:
        if reg.r(BSM + 0x20) & 1:
            return True
    return False


def bsm_zeigen(reg, n):
    """Wie show_bits: BSM+0x08 = n<<24, Fenster BSM+0x10 lesen (nichts verbrauchen)."""
    reg.w(BSM + 0x08, n << 24)
    return reg.r(BSM + 0x10)


def bsm_springen(reg, n):
    """Wie der zweite Schritt von read_bits: n Bit verbrauchen (BSM+0x08 = n<<24 | 1)."""
    bereit = bsm_bereit(reg)
    reg.w(BSM + 0x08, (n << 24) | 1)
    return bereit


def springen(reg, fd):
    """Bekanntes Bitmuster hinter einem Startcode; nach jedem Sprung muss das Fenster genau die
    Bits ab der neuen Stelle zeigen und der Bitzaehler BSM+0x0c um n weiterzaehlen."""
    heap = os.open('/dev/dma_heap/system', os.O_RDWR)
    inhalt = SPRUNG_DATEN + b'\x00\x00\x00\x01' + bytes(64)
    iova, m, kd, kp = dma_puffer(heap, fd, 64 << 10, b'\x00', inhalt)
    alle = int.from_bytes(inhalt[:len(SPRUNG_DATEN)], 'big')
    nbits = len(SPRUNG_DATEN) * 8

    def erwartet(pos, n=32):
        return (alle >> (nbits - pos - n)) & ((1 << n) - 1) if pos + n <= nbits else None

    ioctl(fd, VSP_RESET)
    cfg_alt = reg.r(MMU_CFG)
    reg.w(GLB + 0x10, 0xd0)
    reg.w(GLB + 0x28, 0)
    reg.w(GLB + 0x20, 0x4)
    gefunden = suche(reg, iova)
    print('Startcode gefunden: %s, Bitzaehler BSM+0x0c = %d, Zeiger BSM+0x04 = %#x' % (
        'JA' if gefunden else 'NEIN', reg.r(BSM + 0x0c), reg.r(BSM + 0x04) & 0x3fffffff))
    if gefunden:
        bsm_bereit(reg)
        fenster = bsm_zeigen(reg, 32)
        start = next((p for p in range(0, nbits - 31) if erwartet(p) == fenster), None)
        print('Fenster %#010x = Bit %s des Puffers (0 = erstes Bit des Startcodes)' % (fenster, start))
        if start is not None:
            pos, z0, ok_alle = start, reg.r(BSM + 0x0c), True
            for n in (8, 5, 3, 16, 24, 32, 1, 7):
                vorher = reg.r(BSM + 0x0c)
                bereit = bsm_springen(reg, n)
                pos += n
                bsm_bereit(reg)
                fenster = bsm_zeigen(reg, 32)
                nachher = reg.r(BSM + 0x0c)
                soll = erwartet(pos)
                ok = soll is not None and fenster == soll
                ok_alle &= ok
                print('  %2d Bit springen: Fenster %#010x, Soll %-10s %-4s | Bitzaehler %d -> %d (%+d)%s' % (
                    n, fenster, '%#010x' % soll if soll is not None else '-', 'OK' if ok else 'FALSCH',
                    vorher, nachher, nachher - vorher, '' if bereit else '  (nicht bereit)'))
            print('ERGEBNIS: %s; Bitzaehler gesamt %+d bei %d Bit gesprungen' % (
                'alle Spruenge stimmen' if ok_alle else 'ABWEICHUNG', reg.r(BSM + 0x0c) - z0, pos - start))
    print('Zustand: %s -> %s' % (zustand(reg), bus_frei(reg, fd)))
    reg.w(MMU_CFG, cfg_alt)
    ioctl(fd, VSP_FREE_IOVA, ctypes.addressof(kp))
    m.close()


VSP_COMPLETE = 0x6d07
W_B, W_H = 176, 144
W_Y = W_B * W_H
# Registerstand des I-Bildes (GLB-Versatz: Wert) aus dem Mitschnitt des Grundvideos (02.12.): der
# Startstand des folgenden Bildes = Endstand des I-Bildes. Ohne Adressen (eigene Puffer), ohne
# Steuer-/Statusregister und ohne 0x388-0x3fc (dort schreibt die Bibliothek nie).
W_REGS = {0x024: 0x0000090b, 0x03c: 0xb2000063, 0x048: 0x00001000, 0x04c: 0x000fffde,
          0x0c0: 0x00000400, 0x100: 0x00000a07, 0x108: 0x00700000, 0x10c: 0x00010000,
          0x110: 0x0018b000, 0x114: 0x18013000, 0x11c: 0x037912c0, 0x120: 0x0f080a08,
          0x124: 0x00080a20, 0x128: 0x0f000000, 0x130: 0x00f00000, 0x134: 0x00228100,
          0x180: 0x009000b0, 0x280: 0xffffffff}
# Register, die die Bibliothek je Bild schreibt und die beim I-Bild 0 sind (sonst bliebe Altes stehen)
W_NULL = [0x040, 0x044, 0x050, 0x054, 0x058, 0x05c, 0x060] + list(range(0x064, 0x080, 4)) + \
         list(range(0x160, 0x174, 4)) + [0x200, 0x204, 0x208]


def nal_einheiten(d):
    """(Anfang des Startcodes, Anfang der Nutzdaten, Ende) je NAL-Einheit (Annex B)."""
    i, idx = 0, []
    while i + 3 <= len(d):
        if d[i:i + 3] == b'\0\0\1':
            idx.append((i - 1 if i and d[i - 1] == 0 else i, i + 3))
            i += 3
        else:
            i += 1
    return [(a, b, idx[k + 1][0] if k + 1 < len(idx) else len(d)) for k, (a, b) in enumerate(idx)]


class Bits:
    def __init__(self, b):
        r, z = bytearray(), 0                   # Emulationsschutz-Bytes entfernen
        for x in b:
            if z >= 2 and x == 3:
                z = 0
                continue
            r.append(x)
            z = z + 1 if x == 0 else 0
        self.b, self.p = bytes(r), 0

    def u(self, n):
        v = 0
        for _ in range(n):
            v = (v << 1) | ((self.b[self.p >> 3] >> (7 - (self.p & 7))) & 1)
            self.p += 1
        return v

    def ue(self):
        z = 0
        while self.u(1) == 0:
            z += 1
        return (1 << z) - 1 + self.u(z)

    def se(self):
        k = self.ue()
        return (k + 1) // 2 if k & 1 else -(k // 2)


def idr_kopf_bits(d):
    """Laenge des Slice-Kopfes (Bit, nach dem NAL-Kopfbyte) der ersten IDR-Einheit (Baseline, CAVLC)."""
    sps, pps = {}, {}
    for a, b, e in nal_einheiten(d):
        t, br = d[b] & 0x1f, Bits(d[b + 1:e])
        if t == 7:
            br.u(24); br.ue(); sps['fn'] = br.ue() + 4; sps['poc'] = br.ue()
            if sps['poc'] == 0:
                sps['lsb'] = br.ue() + 4
        elif t == 8:
            br.ue(); br.ue(); br.u(1); br.u(1); br.ue(); br.ue(); br.ue(); br.u(1); br.u(2)
            br.se(); br.se(); br.se(); pps['dfc'] = br.u(1)
        elif t == 5:
            br.ue(); br.ue(); br.ue(); br.u(sps['fn']); br.ue()
            if sps['poc'] == 0:
                br.u(sps['lsb'])
            br.u(1); br.u(1)                    # dec_ref_pic_marking (IDR)
            br.se()                             # slice_qp_delta
            if pps['dfc'] and br.ue() != 1:
                br.se(); br.se()
            return a, b, e, br.p
    raise ValueError('keine IDR-Einheit gefunden')


def slice_koepfe(d):
    """Je Slice-Einheit (Typ 1/5): (Anfang Startcode, Anfang Nutzdaten, Ende, Kopflaenge in Bit nach dem NAL-Kopf)."""
    sps, pps, aus = {}, {}, []
    for a, b, e in nal_einheiten(d):
        t, ref, br = d[b] & 0x1f, d[b] >> 5, Bits(d[b + 1:e])
        if t == 7:
            br.u(24); br.ue(); sps['fn'] = br.ue() + 4; sps['poc'] = br.ue()
            if sps['poc'] == 0:
                sps['lsb'] = br.ue() + 4
        elif t == 8:
            br.ue(); br.ue(); br.u(1); br.u(1); br.ue(); br.ue(); br.ue(); br.u(1); br.u(2)
            br.se(); br.se(); br.se(); pps['dfc'] = br.u(1)
        elif t in (1, 5):
            br.ue(); st = br.ue() % 5; br.ue(); br.u(sps['fn'])
            if t == 5:
                br.ue()
            if sps['poc'] == 0:
                br.u(sps['lsb'])
            if st == 0:                         # P: Anzahl Referenzen, Listenaenderung
                if br.u(1):
                    br.ue()
                if br.u(1):
                    while br.ue() != 3:
                        br.ue()
            if ref:                             # dec_ref_pic_marking
                if t == 5:
                    br.u(1); br.u(1)
                elif br.u(1):
                    while True:
                        m = br.ue()
                        if m == 0:
                            break
                        if m in (1, 3):
                            br.ue()
                        if m == 2:
                            br.ue()
                        if m in (3, 6):
                            br.ue()
                        if m == 4:
                            br.ue()
            br.se()                             # slice_qp_delta
            if pps['dfc'] and br.ue() != 1:
                br.se(); br.se()
            aus.append((a, b, e, br.p))
    return aus


def wiedergabe(reg, fd, video, tabelle):
    d = open(video, 'rb').read()
    a, b, e, kopf = idr_kopf_bits(d)
    nal = b'\0\0\0\1' + d[b:e]
    tab = [int(x, 16) for x in open(tabelle).read().split()]
    if len(tab) != 0x12:
        sys.exit('%s: 18 Hex-Woerter erwartet, %d gefunden' % (tabelle, len(tab)))
    print('IDR-Einheit %d Bytes, Slice-Kopf %d Bit (nach dem NAL-Kopf); Tabelle %d Woerter' % (
        len(nal) - 4, kopf, len(tab)))

    heap = os.open('/dev/dma_heap/system', os.O_RDWR)
    puffer = []
    def neu(groesse, fuell, kopfdaten=b''):
        p = dma_puffer(heap, fd, groesse, fuell, kopfdaten)
        puffer.append(p)
        return p
    strom = neu(64 << 10, b'\x00', nal + b'\0\0\0\1')    # Endmarke selbst schreiben (DECODER.md)
    aus = neu(40 << 10, b'\x55')               # 0x55: unberuehrte Stellen erkennbar
    mbinfo = neu(12 << 10, b'\x00')
    ext = neu(48 << 10, b'\x00')               # Platzhalter-Bild fuer die (beim I-Bild leere) Referenzliste
    print('IOVA Strom %#x, Ausgabe %#x, mbinfo %#x, Platzhalter %#x' % (strom[0], aus[0], mbinfo[0], ext[0]))

    ioctl(fd, VSP_RESET)
    cfg_alt = reg.r(MMU_CFG)
    reg.w(MMU_CFG, cfg_alt | 1)
    reg.w(GLB + 0x10, 0xd0)
    reg.w(GLB + 0x28, 0)
    reg.w(GLB + 0x20, 0x11000004)               # I-Bild (P-Bild: 0x4) - wie die Bibliothek VOR der Suche
    for i, w in enumerate(tab):                 # Tabelle wie VSP_TABLE_TRANSFER
        reg.w(0x3000 + 4 * i, w)

    # 1. Startcode suchen, Kopf ueberspringen (Startcode 32 + NAL-Kopf 8 + Slice-Kopf)
    if not suche(reg, strom[0]):
        print('Startcode NICHT gefunden - Abbruch')
    else:
        print('Startcode gefunden (BSM+0x38 = %#x)' % reg.r(BSM + 0x38))
        rest = 32 + 8 + kopf
        while rest:
            n = min(rest, 32)
            bsm_springen(reg, n)
            rest -= n
        bsm_bereit(reg)
        print('Fenster nach dem Kopf: %#010x (erwartet: erste Makroblock-Bits)' % bsm_zeigen(reg, 32))

        # 2. Bildregister
        for off in W_NULL:
            reg.w(GLB + off, 0)
        for off, v in W_REGS.items():
            reg.w(GLB + off, v)
        reg.w(GLB + 0x34, len(nal) - 4)         # Slice-Laenge ohne Startcode (Mitschnitt: 0xb30)
        reg.w(GLB + 0x88, aus[0] >> 4)
        reg.w(GLB + 0x8c, (aus[0] + W_Y) >> 4)
        reg.w(GLB + 0x90, mbinfo[0] >> 4)
        for i in range(32):
            reg.w(0x2400 + 4 * i, (ext[0] + 0x120) >> 4)
            reg.w(0x2500 + 4 * i, (ext[0] + 0x6420) >> 4)
            reg.w(0x2600 + 4 * i, (ext[0] + 0x95a0) >> 4)

        # 3. Start wie die Bibliothek (DECODER.md "Bildstart")
        reg.w(GLB + 0x08, 0x7ff)
        reg.w(GLB + 0x04, 0x1035)
        reg.w(GLB + 0x38, 0xffffffff)
        reg.w(GLB + 0x28, 1)
        reg.w(GLB + 0x30, 0xa)
        status = ctypes.c_uint32(0)
        try:
            ioctl(fd, VSP_COMPLETE, ctypes.addressof(status))
            ok = 'Interrupt'
        except OSError as fehler:
            ok = 'KEIN Interrupt (%s)' % fehler
        print('%s: Status %#x, RAW %#x, +0x3c %#010x (MBs %d), %s' % (
            ok, status.value, reg.r(GLB + 0x0c), reg.r(GLB + 0x3c), reg.r(GLB + 0x3c) & 0xff, zustand(reg)))
        print('  danach: BSM+0x04 %#010x  BSM+0x00 %#010x  +0x100 %#x  +0x120 %#x  +0x124 %#x  +0x200 %#x %#x %#x' % (
            reg.r(BSM + 0x04), reg.r(BSM + 0x00), reg.r(GLB + 0x100), reg.r(GLB + 0x120), reg.r(GLB + 0x124),
            reg.r(GLB + 0x200), reg.r(GLB + 0x204), reg.r(GLB + 0x208)))

        dmabuf_sync(struct.unpack_from("<i", aus[2])[0], False)
        bild = bytes(aus[1][0:W_Y * 3 // 2])
        dmabuf_sync(struct.unpack_from("<i", aus[2])[0], True)
        open('/root/wiedergabe.nv12', 'wb').write(bild)
        y, uv = bild[:W_Y], bild[W_Y:]
        zeilen = [y[z * 16 * W_B:(z + 1) * 16 * W_B].count(0x55) for z in range(W_H // 16)]
        print('Ausgabe: Y %d/%d und UV %d/%d Bytes noch 0x55, Y-Mittel %.1f -> /root/wiedergabe.nv12' % (
            y.count(0x55), W_Y, uv.count(0x55), len(uv), sum(y) / W_Y))
        print('  0x55 je Makroblock-Zeile (von %d): %s' % (16 * W_B, ' '.join(str(z) for z in zeilen)))
        ref = '/srv/vsp-android/test/aus_hw/bild_000.nv12'
        if os.path.exists(ref):
            r = open(ref, 'rb').read()[:len(bild)]
            gleich = sum(1 for x, y in zip(bild, r) if x == y)
            print('Vergleich mit %s: %s (%d von %d Bytes gleich)' % (
                ref, 'BITGLEICH' if r == bild else 'verschieden', gleich, len(bild)))
            if r != bild:
                print('  gleich je Makroblock-Zeile (Y): %s' % ' '.join(
                    str(sum(1 for x, q in zip(y[z * 16 * W_B:(z + 1) * 16 * W_B], r[z * 16 * W_B:(z + 1) * 16 * W_B]) if x == q))
                    for z in range(W_H // 16)))
        else:
            print('kein Vergleichsbild %s' % ref)
    print('Zustand: %s -> %s' % (zustand(reg), bus_frei(reg, fd)))
    reg.w(MMU_CFG, cfg_alt)
    for p in puffer:
        ioctl(fd, VSP_FREE_IOVA, ctypes.addressof(p[3]))
        p[1].close()


def spur_lesen(pfad):
    """Schreibspur in Bloecke zerlegen: Liste von (art, versatz, wert)."""
    z = []
    for zeile in open(pfad):
        t = zeile.split()
        if len(t) == 3:
            z.append((t[0], int(t[1], 16), int(t[2], 16)))
    return z


def nachspielen(reg, fd, video, spurdatei, anzahl=10):
    d = open(video, 'rb').read()
    slices = slice_koepfe(d)
    sp = spur_lesen(spurdatei)
    istI = lambda o: o[0] == 'I'
    resets = [i for i, x in enumerate(sp) if istI(x) and x[1] == 0x6d08]
    oeffnen = sp[resets[0]:next(i for i in range(resets[0], len(sp)) if istI(sp[i]) and sp[i][1] == 0x6d04)]
    bilder = []
    for r in resets:
        ende = next(i for i in range(r, len(sp)) if istI(sp[i]) and sp[i][1] in (0x6d07, 0x6d04))
        blk = sp[r:ende + 1]
        if ('W', 0x1028, 1) in blk:
            bilder.append(blk)
    bilder = bilder[:min(anzahl, len(slices))]
    print('Spur: %d Eintraege, %d Bilder; Video: %d Slices; Kopflaengen %s Bit' % (
        len(sp), len(bilder), len(slices), [k for _, _, _, k in slices[:len(bilder)]]))

    heap = os.open('/dev/dma_heap/system', os.O_RDWR)
    puffer = []
    def neu(groesse, fuell, kopfdaten=b''):
        p = dma_puffer(heap, fd, groesse, fuell, kopfdaten)
        puffer.append(p)
        return p
    # Puffer der Bibliothek -> eigene (Werte >> 4); Ausgabe Y, UV = Y + 0x630, mbinfo, Platzhalter
    aus_map, mb_map = {}, {}
    for blk in bilder:
        w = {o: v for t, o, v in blk if t == 'W'}
        if w[0x1088] not in aus_map:
            aus_map[w[0x1088]] = neu(40 << 10, b'\x55')
        if w[0x1090] not in mb_map:
            mb_map[w[0x1090]] = neu(12 << 10, b'\x00')
    ext = neu(48 << 10, b'\x00')
    w0 = {o: v for t, o, v in bilder[0] if t == 'W'}
    lib_ext = w0[0x2400] - 0x12
    uv = W_Y >> 4

    def adresse(off, v):
        if off in (0x1088, 0x108c, 0x1090) or 0x2400 <= off < 0x2700:
            for basis, p in aus_map.items():
                if v in (basis, basis + uv):
                    return (p[0] >> 4) + (v - basis)
            if v in mb_map:
                return mb_map[v][0] >> 4
            return (ext[0] >> 4) + (v - lib_ext)
        return v

    def bsm_frei():
        t0 = time.monotonic()
        while reg.r(BSM + 0x18) & 0x08000000 and time.monotonic() - t0 < 0.01:
            pass

    def bsm_cfg(iova, off, suchen, laenge):
        """wie H264Dec_cfg_bsm: Basis (>>4), Befehl 6, Start (Bit 30 = suchen), Laenge; beim Suchen
        warten auf "gefunden" (BSM+0x1c Bit 2)."""
        bsm_frei()
        reg.w(GLB + 0x80, (iova & ~0xf) >> 4)
        reg.w(BSM + 0x08, 6)
        reg.w(BSM + 0x04, (0xC0000000 if suchen else 0x80000000) | ((iova & 0xf) + off))
        reg.w(BSM + 0x00, 0x80000000 | laenge)
        if not suchen:
            return True
        t0 = time.monotonic()
        while time.monotonic() - t0 < 0.05:
            if reg.r(BSM + 0x1c) & 4:
                return True
        return False

    def bitleser(strom, sc, kopf):
        """Ablauf der Bibliothek (Spur): Suche ab Pufferanfang, zweite Suche ab dem Startcode (liefert
        in BSM+0x38 die NAL-Laenge = Datenende), dann Lesemodus ab dem NAL-Kopf."""
        voll = 64 << 10
        if not bsm_cfg(strom[0], 0, True, voll):
            return False
        bsm_frei(); reg.w(BSM + 0x04, 0); bsm_frei()
        if not bsm_cfg(strom[0], sc, True, voll - sc):
            return False
        laenge = reg.r(BSM + 0x38)
        bsm_frei(); reg.w(BSM + 0x04, 0); bsm_frei()
        bsm_cfg(strom[0], sc, False, voll - sc)
        bsm_bereit(reg)
        erstes = bsm_zeigen(reg, 8)
        rest = 8 + kopf                         # NAL-Kopf + Slice-Kopf
        while rest:
            n = min(rest, 32)
            bsm_springen(reg, n)
            rest -= n
        bsm_bereit(reg)
        bitleser.info = 'BSM+0x38 %#x, erstes Byte %#04x' % (laenge, erstes)
        return True

    ioctl(fd, VSP_RESET)
    for t, off, v in oeffnen:
        if t == 'W' and off != 0x1080 and not 0x8000 <= off < 0x9000:
            reg.w(off, v)
    gleich_alle = 0
    for nr, blk in enumerate(bilder):
        a, b, e, kopf = slices[nr]
        sc = b - a                              # Startcode wie im Video, so bekam ihn auch die Bibliothek
        strom = neu(64 << 10, b'\x00', d[a:e] + b'\0\0\0\1')
        ioctl(fd, VSP_RESET)
        gesucht = ok = False
        for t, off, v in blk:
            if t != 'W':
                continue
            if off == 0x1080 or 0x8000 <= off < 0x9000:
                if not gesucht:
                    gesucht = True
                    ok = bitleser(strom, sc, kopf)
                continue
            reg.w(off, adresse(off, v))
        status = ctypes.c_uint32(0)
        try:
            ioctl(fd, VSP_COMPLETE, ctypes.addressof(status))
            irq = 'Interrupt'
        except OSError:
            irq = 'KEIN Interrupt'
        ende_mb = reg.r(GLB + 0x120)
        for off, v in ((0xa0, 0), (GLB + 0x04, 0), (GLB + 0x08, 0x1fff), (0xa4, 0xff), (GLB + 0x28, 0)):
            reg.w(off, v)
        wb = {o: v for tt, o, v in blk if tt == 'W'}
        a = aus_map[wb[0x1088]]
        afd = struct.unpack_from('<i', a[2])[0]
        dmabuf_sync(afd, False)
        bild = bytes(a[1][0:W_Y * 3 // 2])
        dmabuf_sync(afd, True)
        open('/root/wiedergabe_%03d.nv12' % nr, 'wb').write(bild)
        ref = '/srv/vsp-android/test/aus_hw/bild_%03d.nv12' % nr
        vgl = '-'
        if os.path.exists(ref):
            r = open(ref, 'rb').read()[:len(bild)]
            gleich = sum(1 for x, q in zip(bild, r) if x == q)
            vgl = 'BITGLEICH' if r == bild else '%d/%d gleich' % (gleich, len(bild))
            gleich_alle += r == bild
        print('Bild %d (%s, Startcode %d Byte, Kopf %d Bit): %s, %s, Status %#x, Ende-MB %#x -> %s' % (
            nr, 'I' if wb.get(0x1020) == 0x11000004 else 'P', sc, kopf,
            getattr(bitleser, 'info', '') if ok else 'Startcode NICHT gefunden',
            irq, status.value, ende_mb, vgl))
    print('ERGEBNIS: %d von %d Bildern bitgleich' % (gleich_alle, len(bilder)))
    print('Zustand: %s -> %s' % (zustand(reg), bus_frei(reg, fd)))
    for p in puffer:
        ioctl(fd, VSP_FREE_IOVA, ctypes.addressof(p[3]))
        p[1].close()


# coeff_token, H.264 Tabelle 9-5: je nC-Bereich eine Zeile je TotalCoeff 0..16,
# darin die Codewoerter fuer TrailingOnes 0..3 ('-' = gibt es nicht)
COEFF_TOKEN = (
    (  # 0 <= nC < 2
        '1 - - -',
        '000101 01 - -',
        '00000111 000100 001 -',
        '000000111 00000110 0000101 00011',
        '0000000111 000000110 00000101 000011',
        '00000000111 0000000110 000000101 0000100',
        '0000000001111 00000000110 0000000101 00000100',
        '0000000001011 0000000001110 00000000101 000000100',
        '0000000001000 0000000001010 0000000001101 0000000100',
        '00000000001111 00000000001110 0000000001001 00000000100',
        '00000000001011 00000000001010 00000000001101 0000000001100',
        '000000000001111 000000000001110 00000000001001 00000000001100',
        '000000000001011 000000000001010 000000000001101 00000000001000',
        '0000000000001111 000000000000001 000000000001001 000000000001100',
        '0000000000001011 0000000000001110 0000000000001101 000000000001000',
        '0000000000000111 0000000000001010 0000000000001001 0000000000001100',
        '0000000000000100 0000000000000110 0000000000000101 0000000000001000',
    ),
    (  # 2 <= nC < 4
        '11 - - -',
        '001011 10 - -',
        '000111 00111 011 -',
        '0000111 001010 001001 0101',
        '00000111 000110 000101 0100',
        '00000100 0000110 0000101 00110',
        '000000111 00000110 00000101 001000',
        '00000001111 000000110 000000101 000100',
        '00000001011 00000001110 00000001101 0000100',
        '000000001111 00000001010 00000001001 000000100',
        '000000001011 000000001110 000000001101 00000001100',
        '000000001000 000000001010 000000001001 00000001000',
        '0000000001111 0000000001110 0000000001101 000000001100',
        '0000000001011 0000000001010 0000000001001 0000000001100',
        '0000000000111 00000000001011 0000000000110 0000000001000',
        '00000000001001 00000000001000 00000000001010 0000000000001',
        '00000000000111 00000000000110 00000000000101 00000000000100',
    ),
    (  # 4 <= nC < 8
        '1111 - - -',
        '001111 1110 - -',
        '001011 01111 1101 -',
        '001000 01100 01110 1100',
        '0001111 01010 01011 1011',
        '0001011 01000 01001 1010',
        '0001001 001110 001101 1001',
        '0001000 001010 001001 1000',
        '00001111 0001110 0001101 01101',
        '00001011 00001110 0001010 001100',
        '000001111 00001010 00001101 0001100',
        '000001011 000001110 00001001 00001100',
        '000001000 000001010 000001101 00001000',
        '0000001101 000000111 000001001 000001100',
        '0000001001 0000001100 0000001011 0000001010',
        '0000000101 0000001000 0000000111 0000000110',
        '0000000001 0000000100 0000000011 0000000010',
    ),
)


def cavlc_tabelle():
    """Die 72 Woerter fuer +0x3000 aus der Norm (DECODER.md 03.12. nachts): je Wort 4 Bytes
    (TrailingOnes << 6 | TotalCoeff); Byte 0 = nC >= 8 (feste 6-Bit-Codes, Platz = (TC-1)*4 + T1),
    Byte 1/2/3 = VLC fuer 4<=nC<8 / 2<=nC<4 / 0<=nC<2. Die VLC-Tabellen sind nach Zahl der
    fuehrenden Nullen gruppiert; eine Gruppe liest k Bits nach der ersten 1 (k = laengster Code der
    Gruppe), hat 2^k Plaetze (kuerzere Codes mehrfach) und beginnt auf einem Vielfachen von 2^k."""
    def vlc(zeilen):
        codes = {}
        for tc, z in enumerate(zeilen):
            for t1, c in enumerate(z.split()):
                if c != '-':
                    codes[c] = (t1 << 6) | tc
        aus = []
        for lz in sorted({c.index('1') for c in codes}):
            gruppe = {c[lz + 1:]: v for c, v in codes.items() if c.index('1') == lz}
            k = max(len(s) for s in gruppe)
            while len(aus) % (1 << k):
                aus.append(0)
            for i in range(1 << k):
                rest = format(i, '0%db' % k) if k else ''
                aus.append(next((v for s, v in gruppe.items() if rest.startswith(s)), 0))
        return aus + [0] * (72 - len(aus))
    flc = [0] * 72
    for tc in range(1, 17):
        for t1 in range(min(tc, 3) + 1):
            flc[(tc - 1) * 4 + t1] = (t1 << 6) | tc
    b1, b2, b3 = vlc(COEFF_TOKEN[2]), vlc(COEFF_TOKEN[1]), vlc(COEFF_TOKEN[0])
    return [flc[i] | b1[i] << 8 | b2[i] << 16 | b3[i] << 24 for i in range(72)]


def strom_lesen(d):
    """SPS, PPS und je Slice: Startcode-Laenge, Nutzdaten, Kopffelder, Kopflaenge (Baseline, POC-Typ 2)."""
    sps, pps, aus = {}, {}, []
    for a, b, e in nal_einheiten(d):
        t, ref, br = d[b] & 0x1f, d[b] >> 5, Bits(d[b + 1:e])
        if t == 7:
            br.u(24); br.ue(); sps['fn'] = br.ue() + 4; sps['poct'] = br.ue()
            if sps['poct'] == 0:
                sps['lsb'] = br.ue() + 4
            sps['nref'] = br.ue(); br.u(1); sps['wmb'] = br.ue() + 1; sps['hmb'] = br.ue() + 1
        elif t == 8:
            br.ue(); br.ue(); br.u(1); br.u(1); br.ue(); pps['nref0'] = br.ue() + 1; br.ue(); br.u(1); br.u(2)
            pps['qp'] = 26 + br.se(); br.se(); br.se(); pps['dfc'] = br.u(1)
        elif t in (1, 5):
            x = {'t': t, 'ref': ref, 'a': a, 'b': b, 'e': e}
            x['fm'] = br.ue(); x['st'] = br.ue() % 5; br.ue(); x['fn'] = br.u(sps['fn'])
            if t == 5:
                br.ue()
            if sps['poct'] == 0:
                br.u(sps['lsb'])
            x['nact'] = pps['nref0']
            if x['st'] == 0:
                if br.u(1):
                    x['nact'] = br.ue() + 1
                if br.u(1):
                    while br.ue() != 3:
                        br.ue()
            if ref:
                if t == 5:
                    br.u(1); br.u(1)
                elif br.u(1):
                    while True:
                        m = br.ue()
                        if m == 0:
                            break
                        if m in (1, 3, 2, 6, 4):
                            br.ue()
                        if m == 3:
                            br.ue()
            x['qp'] = pps['qp'] + br.se()
            x['dbi'] = x['al'] = x['be'] = 0
            if pps['dfc']:
                x['dbi'] = br.ue()
                if x['dbi'] != 1:
                    x['al'] = 2 * br.se(); x['be'] = 2 * br.se()
            x['kopf'] = br.p
            aus.append(x)
    return sps, pps, aus


def slice_register(sps, x, slice_nr, poc, liste, im_speicher):
    """Alle je Slice geschriebenen Register (Generator, gegen 190 Slices aus 6 Spuren geprueft)."""
    w, p = {}, x['st'] == 0
    mbs = sps['wmb'] * sps['hmb']
    w[0x1020] = 0x11010004 if p else 0x11000004
    w[0x1034] = x['e'] - x['b']
    w[0x103c] = 0x80000000 | (x['qp'] << 25) | (slice_nr << 16) | mbs
    w[0x1040] = 0
    fm = x['fm']
    w[0x1044] = (fm << 16) | ((fm // sps['wmb']) << 8) | (fm % sps['wmb'])
    w[0x1048] = 0x1000 | (0x80000 if x['dbi'] == 1 else 0) | ((x['be'] & 0x1f) << 5) | (x['al'] & 0x1f)
    w[0x104c] = ((im_speicher << 20) | 0x0f8000 | ((len(liste) - 1) << 10) | 0x3de) if p else 0x0fffde
    for o in (0x1050, 0x1054, 0x1058):
        w[o] = poc
    w[0x105c] = w[0x1060] = 0
    w[0x1180] = ((sps['hmb'] * 16) << 16) | (sps['wmb'] * 16)
    w[0x1024] = (sps['hmb'] << 8) | sps['wmb']
    f = 0xffffffff if p else 0
    for o in (0x1064, 0x106c, 0x1070, 0x1074, 0x1078, 0x107c, 0x1160, 0x1164, 0x1168, 0x116c, 0x1170):
        w[o] = f
    v = 0
    for i in range(5):
        v |= ((liste[i][0] if i < len(liste) else 0x3f) & 0x3f) << (6 * i)
    w[0x1068] = (v | 0xc0000000) if p else 0
    for o in range(0x1184, 0x119c, 4):
        w[o] = 0
    for o in range(0x1200, 0x1284, 4):
        w[o] = 0
    for i, o in enumerate((0x1200, 0x1204, 0x1208)):
        w[o] = liste[i][1] if i < len(liste) else 0
    w[0x1280] = (~((1 << len(liste)) - 1)) & 0xffffffff
    w[0x1284] = 0
    for o in range(0x2000, 0x2088, 4):
        w[o] = 0
    w[0x2080] = 0xffffffff
    return w


def eigen(reg, fd, video, breite, hoehe, spurdatei):
    d = open(video, 'rb').read()
    sps, pps, sl = strom_lesen(d)
    tab = cavlc_tabelle()
    quelle = 'aus der Norm berechnet'
    if spurdatei and os.path.exists(spurdatei):   # nur zur Kontrolle, gebraucht wird die Spur nicht mehr
        alt = [v for t, o, v in spur_lesen(spurdatei) if t == 'W' and 0x3000 <= o < 0x3120][:0x48]
        quelle += ', gleich der Spur' if alt == tab else ', ABWEICHUNG zur Spur'
    groesse_y = breite * hoehe
    bildbytes = groesse_y * 3 // 2
    if sps['wmb'] * 16 != breite or sps['hmb'] * 16 != hoehe:
        print('Achtung: Video %dx%d, angegeben %dx%d' % (sps['wmb'] * 16, sps['hmb'] * 16, breite, hoehe))
    print('Video: %d Slices, %dx%d Makrobloecke, %d Referenzen; Tabelle %s' % (
        len(sl), sps['wmb'], sps['hmb'], sps['nref'], quelle))
    heap = os.open('/dev/dma_heap/system', os.O_RDWR)
    puffer = []
    def neu(groesse, fuell, kopfdaten=b''):
        p = dma_puffer(heap, fd, groesse, fuell, kopfdaten)
        puffer.append(p)
        return p
    seite = lambda n: (n + 0xfff) & ~0xfff
    ext = neu(seite(bildbytes + 2 * sps['wmb'] * sps['hmb'] * 64 + 0x200), b'\x00')
    platz = ((ext[0] + 0x120) >> 4, (ext[0] + 0x120 + groesse_y) >> 4, (ext[0] + 0x120 + bildbytes) >> 4)
    mbinfo_gr = seite(sps['wmb'] * sps['hmb'] * 128)

    def bsm_frei():
        t0 = time.monotonic()
        while reg.r(BSM + 0x18) & 0x08000000 and time.monotonic() - t0 < 0.01:
            pass

    def bsm_cfg(iova, off, suchen, laenge):
        bsm_frei()
        reg.w(GLB + 0x80, (iova & ~0xf) >> 4)
        reg.w(BSM + 0x08, 6)
        reg.w(BSM + 0x04, (0xC0000000 if suchen else 0x80000000) | ((iova & 0xf) + off))
        reg.w(BSM + 0x00, 0x80000000 | laenge)
        if not suchen:
            return True
        t0 = time.monotonic()
        while time.monotonic() - t0 < 0.05:
            if reg.r(BSM + 0x1c) & 4:
                return True
        return False

    def bitleser(strom, groesse, sc, kopf):
        if not bsm_cfg(strom[0], 0, True, groesse):
            return False
        bsm_frei(); reg.w(BSM + 0x04, 0); bsm_frei()
        if not bsm_cfg(strom[0], sc, True, groesse - sc):
            return False
        bsm_frei(); reg.w(BSM + 0x04, 0); bsm_frei()
        bsm_cfg(strom[0], sc, False, groesse - sc)
        bsm_bereit(reg)                         # erst warten, bis der Lesemodus steht (wie nachspielen)
        erstes = bsm_zeigen(reg, 8)
        bitleser.info = 'BSM+0x38 %#x, erstes Byte %#04x' % (reg.r(BSM + 0x38), erstes)
        rest = 8 + kopf
        while rest:
            n = min(rest, 32)
            bsm_springen(reg, n)
            rest -= n
        bsm_bereit(reg)
        return True

    # Oeffnen (wie die Bibliothek beim ersten Mal): IOMMU-Einstellung, Bus, Nullbloecke
    ioctl(fd, VSP_RESET)
    reg.w(0x04, 0xb)
    reg.w(GLB + 0x10, 0xd0)
    for o in list(range(0x1288, 0x1388, 4)) + list(range(0x2088, 0x2188, 4)) + list(range(0x1400, 0x1430, 4)) + \
            list(range(0x1440, 0x1470, 4)) + list(range(0x1480, 0x1500, 4)):
        reg.w(o, 0)

    speicher = []                               # Referenzbilder [(nummer, poc, puffer, mbinfo)], neueste zuerst
    bild = -1; offset = 0; vorher_fn = 0; nr_slice = 0; gleich_alle = 0; bilder_n = 0
    akt = None
    def bild_fertig():
        nonlocal gleich_alle, bilder_n
        if akt is None:
            return
        nr, poc, a, mb, ref = akt
        afd = struct.unpack_from('<i', a[2])[0]
        dmabuf_sync(afd, False)
        daten = bytes(a[1][0:bildbytes])
        dmabuf_sync(afd, True)
        open('/root/eigen_%03d.nv12' % nr, 'wb').write(daten)
        refd = '/srv/vsp-android/test/aus_hw/bild_%03d.nv12' % nr
        vgl = '-'
        if os.path.exists(refd):
            r = open(refd, 'rb').read()[:len(daten)]
            vgl = 'BITGLEICH' if r == daten else '%d/%d gleich' % (sum(1 for u, q in zip(daten, r) if u == q), len(daten))
            gleich_alle += r == daten
        bilder_n += 1
        print('Bild %d (POC %d): %s' % (nr, poc, vgl))
        if ref:
            speicher.insert(0, (nr % 63, poc, a, mb))
            del speicher[sps['nref']:]

    for x in sl:
        if x['fm'] == 0:                        # neues Bild
            bild_fertig()
            if x['t'] == 5:
                speicher.clear(); offset = 0
            elif x['fn'] < vorher_fn:
                offset += 1 << sps['fn']
            vorher_fn = x['fn']
            bild += 1; nr_slice = 0
            poc = 2 * (offset + x['fn']) - (0 if x['ref'] else 1)
            akt = (bild, poc, neu(seite(bildbytes), b'\x55'), neu(mbinfo_gr, b'\x00'), x['ref'])
        _, poc, a, mb, _ = akt
        sc = x['b'] - x['a']
        sgr = max(64 << 10, seite(x['e'] - x['a'] + 0x1000))   # wie nachspielen: 64 KB
        strom = neu(sgr, b'\x00', d[x['a']:x['e']] + b'\0\0\0\1')
        liste = [(n, rp) for n, rp, _, _ in speicher[:x['nact']]] if x['st'] == 0 else []
        ioctl(fd, VSP_RESET)
        reg.w(0x04, 0xb)
        reg.w(GLB + 0x10, 0xd0)
        reg.w(GLB + 0x28, 0)
        reg.w(GLB + 0x20, 4)
        ok = bitleser(strom, sgr, sc, x['kopf'])
        # Die Bibliothek schreibt die Tabelle nur beim ersten Slice eines Bildes (Spur v_slices9);
        # VSP_TAB_EINMAL=1 macht es genauso
        if x['fm'] == 0 or os.environ.get('VSP_TAB_EINMAL') != '1':
            for i, w in enumerate(tab):
                reg.w(0x3000 + 4 * i, w)
        reg.w(GLB + 0x28, 0)
        reg.w(GLB + 0x88, a[0] >> 4)
        reg.w(GLB + 0x8c, (a[0] + groesse_y) >> 4)
        reg.w(GLB + 0x90, mb[0] >> 4)
        for i in range(64):                     # alle 64 Plaetze wie die Bibliothek
            if x['st'] == 0 and i < len(speicher):
                _, _, ra, rmb = speicher[i]
                y, u, m_ = ra[0] >> 4, (ra[0] + groesse_y) >> 4, rmb[0] >> 4
            else:
                y, u, m_ = platz
            reg.w(0x2400 + 4 * i, y); reg.w(0x2500 + 4 * i, u); reg.w(0x2600 + 4 * i, m_)
        for o, v in slice_register(sps, x, nr_slice, poc, liste, len(speicher)).items():
            reg.w(o, v)
        reg.w(GLB + 0x08, 0x7ff); reg.w(GLB + 0x04, 0x1035); reg.w(0xa0, 0xff)
        reg.w(GLB + 0x38, 0xffffffff); reg.w(GLB + 0x28, 1); reg.w(GLB + 0x30, 0xa)
        status = ctypes.c_uint32(0)
        try:
            ioctl(fd, VSP_COMPLETE, ctypes.addressof(status))
            irq = 'Interrupt'
        except OSError:
            irq = 'KEIN Interrupt'
        print('  Bild %d Slice %d (%s, SC %d, Kopf %d Bit): %s, %s, Status %#x, Ende-MB %#x' % (
            bild, nr_slice, 'P' if x['st'] == 0 else 'I', sc, x['kopf'],
            getattr(bitleser, 'info', '') if ok else 'Startcode NICHT gefunden',
            irq, status.value, reg.r(GLB + 0x120)))
        reg.w(0xa0, 0); reg.w(GLB + 0x04, 0); reg.w(GLB + 0x08, 0x1fff); reg.w(0xa4, 0xff); reg.w(GLB + 0x28, 0)
        nr_slice += 1
    bild_fertig()
    print('ERGEBNIS: %d von %d Bildern bitgleich (alle Register und Tabelle selbst berechnet)' % (gleich_alle, bilder_n))
    print('Zustand: %s -> %s' % (zustand(reg), bus_frei(reg, fd)))
    for p in puffer:
        ioctl(fd, VSP_FREE_IOVA, ctypes.addressof(p[3]))
        p[1].close()


def ueberlauf(reg, fd):
    """Kleiner Puffer ohne Startcode: der Decoder sucht weiter, ueber das Pufferende hinaus.
    Zeigt, ob dann der IOMMU-Fehler (+0xac) und der Haenger kommen wie bei der Bibliothek."""
    print('IOMMU-Grundregister: ' + '  '.join('+%#04x=%x' % (o, reg.r(o)) for o in range(0, 0x40, 4)))
    heap = os.open('/dev/dma_heap/system', os.O_RDWR)
    for groesse, ende_startcode in ((64 << 10, False), (64 << 10, True), (1 << 20, False)):
        daten = bytearray(struct.pack('<QIIQ', groesse, 0, os.O_RDWR | os.O_CLOEXEC, 0))
        ap = (ctypes.c_char * len(daten)).from_buffer(daten)
        ioctl(heap, DMA_HEAP_ALLOC, ctypes.addressof(ap))
        dmafd = struct.unpack_from('<QIIQ', daten)[1]
        m = mmap.mmap(dmafd, groesse, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
        m[:] = b'\xff' * groesse
        if ende_startcode:                       # Startcode erst ganz am Ende des Puffers
            m[groesse - 16:groesse - 9] = MUSTER[:7]
        kd = bytearray(struct.pack('<iiQQB7x', dmafd, 0, groesse, 0, 0))
        kp = (ctypes.c_char * len(kd)).from_buffer(kd)
        ioctl(fd, VSP_GET_IOVA, ctypes.addressof(kp))
        iova = struct.unpack_from('<iiQQB7x', kd)[3]
        ioctl(fd, VSP_RESET)
        cfg_alt = reg.r(MMU_CFG)
        reg.w(MMU_CFG, cfg_alt | 1)
        vorher = iommu_status(reg)
        reg.w(GLB + 0x10, 0xd0)
        reg.w(GLB + 0x20, 0x4)
        reg.w(GLB + 0x134, reg.r(GLB + 0x134) | 0x00800000)
        reg.w(GLB + 0x80, iova >> 4)
        reg.w(BSM + 0x08, 6)
        reg.w(BSM + 0x04, 0xC0000000)
        reg.w(BSM + 0x00, 0xC0FFFFFC)
        t0 = time.monotonic()
        axi_max, gefunden, fehler_ms = 0, False, None
        while time.monotonic() - t0 < 0.5:
            axi_max = max(axi_max, reg.r(GLB + 0x1c))
            if fehler_ms is None and reg.r(0xac):
                fehler_ms = (time.monotonic() - t0) * 1000
            if reg.r(BSM + 0x1c) & 4:
                gefunden = True
                break
            time.sleep(0.0002)
        zeiger = reg.r(BSM + 0x04) & 0x3fffffff
        nachher = iommu_status(reg)
        z = zustand(reg)
        frei = bus_frei(reg, fd)
        reg.w(MMU_CFG, cfg_alt)
        reg.w(GLB + 0x134, reg.r(GLB + 0x134) & ~0x00800000)
        print('--- Puffer %4d KiB, Startcode %-9s IOVA %#x' % (
            groesse >> 10, 'am Ende' if ende_startcode else 'keiner', iova))
        print('    %s  Zeiger %#x (%s Pufferende)  AXI max %#x  IOMMU-Fehler %s' % (
            'STARTCODE' if gefunden else 'kein Startc.', zeiger,
            'hinter' if zeiger > groesse else 'vor', axi_max,
            'nach %.1f ms' % fehler_ms if fehler_ms is not None else 'keiner'))
        print('    %s -> %s' % (z, frei))
        print('    IOMMU-Status geaendert: %s' % iommu_diff(vorher, nachher))
        ioctl(fd, VSP_FREE_IOVA, ctypes.addressof(kp))
        m.close()
        os.close(dmafd)


def phys(adr):
    """Physische Adresse einer Seite des eigenen Speichers (root, /proc/self/pagemap)."""
    with open('/proc/self/pagemap', 'rb') as f:
        f.seek(adr // SEITE * 8)
        e = struct.unpack('<Q', f.read(8))[0]
    if not e >> 63 & 1:
        return None
    return (e & ((1 << 55) - 1)) * SEITE


def lesetest(reg, fd):
    ergebnisse = []
    # 1. wie die Bibliothek: Puffer aus dem DMA-Heap, ueber die IOMMU abgebildet
    heap = os.open('/dev/dma_heap/system', os.O_RDWR)
    daten = bytearray(struct.pack('<QIIQ', SEITE * 16, 0, os.O_RDWR | os.O_CLOEXEC, 0))
    puffer = (ctypes.c_char * len(daten)).from_buffer(daten)
    ioctl(heap, DMA_HEAP_ALLOC, ctypes.addressof(puffer))
    dmafd = struct.unpack_from('<QIIQ', daten)[1]
    m = mmap.mmap(dmafd, SEITE * 16, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
    m[:SEITE] = MUSTER
    karte_daten = bytearray(struct.pack('<iiQQB7x', dmafd, 0, SEITE * 16, 0, 0))
    kp = (ctypes.c_char * len(karte_daten)).from_buffer(karte_daten)
    ioctl(fd, VSP_GET_IOVA, ctypes.addressof(kp))
    iova = struct.unpack_from('<iiQQB7x', karte_daten)[3]
    print('--- ueber die IOMMU (wie die Android-Bibliothek)')
    ergebnisse.append(ein_versuch(reg, fd, iova, True, 'DMA-Heap, IOVA'))
    ioctl(fd, VSP_FREE_IOVA, ctypes.addressof(kp))

    # 2. ohne IOMMU, physische Adressen eigener Seiten aus moeglichst verschiedenen Bereichen
    print('--- ohne IOMMU, physische Adressen (Inhalt egal: gemessen wird, ob der Speicher antwortet)')
    anzahl = 2048
    anon = mmap.mmap(-1, anzahl * SEITE)
    basis = ctypes.addressof(ctypes.c_char.from_buffer(anon))
    for i in range(anzahl):
        anon[i * SEITE:i * SEITE + 7] = MUSTER[:7]
    libc.mlock(ctypes.c_void_p(basis), ctypes.c_size_t(anzahl * SEITE))
    seiten = sorted({phys(basis + i * SEITE) for i in range(anzahl)} - {None})
    if not seiten:
        print('  keine physischen Adressen lesbar (pagemap) - nur root kann das')
    else:
        # bis zu 8 Seiten, gleichmaessig ueber den gefundenen Bereich verteilt
        auswahl = [seiten[round(k * (len(seiten) - 1) / 7)] for k in range(8)] if len(seiten) >= 8 else seiten
        _ = bytearray(16 * 1024 * 1024)     # Caches verdraengen, damit das Muster im DDR steht
        for a in sorted(set(auswahl)):
            ergebnisse.append(ein_versuch(reg, fd, a, False, 'eigene Seite'))
    print('--- Ergebnis: %d von %d Versuchen mit Antwort' % (sum(ergebnisse), len(ergebnisse)))


def main():
    befehl = sys.argv[1] if len(sys.argv) > 1 else ''
    if befehl not in ('karte', 'lesetest', 'wie_bib', 'ueberlauf', 'abstand', 'bits', 'zweimal',
                      'satzende', 'springen', 'wiedergabe', 'nachspielen', 'eigen'):
        sys.exit('Aufruf: vsp_forscher.py karte|lesetest|wie_bib|ueberlauf|abstand|bits|zweimal|satzende|springen|wiedergabe|nachspielen|eigen')
    fd = os.open(GERAET, os.O_RDWR)
    ioctl(fd, VSP_ACQUAIRE)
    ioctl(fd, VSP_ENABLE)
    try:
        reg = Register(fd)
        if befehl == 'karte':
            karte(reg)
        elif befehl == 'eigen':
            print('Ruhezustand: %s' % zustand(reg))
            arg = sys.argv[2:]
            eigen(reg, fd, arg[0] if arg else '/root/slicekopf/v_grund.h264',
                  int(arg[1]) if len(arg) > 2 else 176, int(arg[2]) if len(arg) > 2 else 144,
                  arg[3] if len(arg) > 3 else '')
        elif befehl == 'nachspielen':
            print('Ruhezustand: %s' % zustand(reg))
            nachspielen(reg, fd, sys.argv[2] if len(sys.argv) > 2 else '/root/slicekopf/v_grund.h264',
                        sys.argv[3] if len(sys.argv) > 3 else '/srv/vsp-android/test/spur.txt',
                        int(sys.argv[4]) if len(sys.argv) > 4 else 10)
        elif befehl == 'wiedergabe':
            print('Ruhezustand: %s' % zustand(reg))
            wiedergabe(reg, fd, sys.argv[2] if len(sys.argv) > 2 else '/root/slicekopf/v_grund.h264',
                       sys.argv[3] if len(sys.argv) > 3 else '/root/vsp-tab3000.txt')
        elif befehl == 'springen':
            print('Ruhezustand: %s' % zustand(reg))
            springen(reg, fd)
        elif befehl == 'satzende':
            print('Ruhezustand: %s' % zustand(reg))
            satzende(reg, fd)
        elif befehl == 'zweimal':
            print('Ruhezustand: %s' % zustand(reg))
            zweimal(reg, fd)
        elif befehl == 'bits':
            print('Ruhezustand: %s' % zustand(reg))
            bits(reg, fd)
        elif befehl == 'abstand':
            print('Ruhezustand: %s' % zustand(reg))
            abstand(reg, fd)
        elif befehl == 'ueberlauf':
            print('Ruhezustand: %s' % zustand(reg))
            ueberlauf(reg, fd)
        elif befehl == 'wie_bib':
            print('Ruhezustand: %s' % zustand(reg))
            wie_bib(reg, fd)
        else:
            print('Ruhezustand: %s' % zustand(reg))
            lesetest(reg, fd)
    finally:
        ioctl(fd, VSP_DISABLE)
        ioctl(fd, VSP_RELEASE)
        os.close(fd)


main()
