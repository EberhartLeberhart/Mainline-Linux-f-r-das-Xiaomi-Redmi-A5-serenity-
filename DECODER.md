# Video-Decoder (VSP) – Stand 30.11.2026

Der UMS9230 hat einen eigenen Video-Block („VSP“, Video Signal Processor) für H.264, HEVC und weitere
Formate. Unter Linux gibt es dafür bisher keinen Treiber: Firefox dekodiert jedes Video mit der CPU,
was viel Last und Wärme macht. Diese Seite hält fest, was wir über den Block wissen, welche Quellen es
gibt und wie wir vorgehen.

**Keine Herstellerdateien im Repo:** Die Android-Bibliotheken und Kernel-Module stammen aus der
`super`-Partition des eigenen Handys und bleiben privat. Hier stehen nur Namen, Adressen und unsere
eigenen Messungen.

## Hardware

Aus Unisocs Gerätebaum für den UMS9230 (`qogirl6.dtsi`, Jolla-C2-Kernel) und Xiaomis `ums9230.dtsi`:

| Teil | Wert |
|---|---|
| VSP | `0x32000000`, Größe `0xc000`, Interrupt **SPI 34**, `sprd,video_ip_version = <20>`, kompatibel `"sprd,qogirl6-vsp", "sprd,sharkl5pro-vsp"` |
| Globale VSP-Register | VSP + `0x1000` (`VSP_INT_STS` 0x0, `_MASK` 0x4, `_CLR` 0x8, `_RAW` 0xc, `AXI_STS` 0x1c) |
| ARM-Interrupt | VSP + `0x10`–`0x1c` – nutzt Unisocs Treiber nur bei Chips **vor** SharkL3; bei uns (`video_ip_version 20` = `SHARKL6`) liegen dort IOMMU-Register |
| IOMMU | im selben Fenster `0x32000000`–`0x3200007f` (+ `0xa0`), kompatibel `sprd,iommuvaul6-vsp`, IOVA `0x20000000` + 256 MiB; Bauart **VAU** (`VERSION` = `0x100`), Register wie in mainline `sprd-iommu.c` (siehe unten) |
| Stromdomäne | PMU `0x64020000` + `0x314` (`PD_AP_VSP_CFG_0`): Bit 25 `FORCE_SHUTDOWN`, Bit 24 `AUTO_SHUTDOWN_EN`; Zustand in `+0x514` (`PWR_STATUS_DBG_9`) Bits 20:16, 0 = an |
| Freigaben | AON `0x64000000` + `0x4` Bit 5 `AP_SYST_EB`; AP-AHB `0x20400000` + `0x0` Bit 2 `VSP_EB`, Reset `+0x4` Bit 13 `VSP_SOFT_RST`, Bit 11 `VSP_GLOBAL_SOFT_RST` |
| Takte | AP-AHB-Tor `CLK_VSP_EB` (2), VSP-Takt `CLK_VSP` (28) mit Quellen 256 / 307,2 / 384 MHz – beide schon in Ottos `ums9230-clk.c` |
| Daneben | JPEG-Block `0x36000000` (SPI 42, eigene IOMMU) |

Einschalten (aus Unisocs `sprd_vsp_pw_domain.c`): `AUTO_SHUTDOWN_EN` und `FORCE_SHUTDOWN` löschen,
dann alle 300 µs den Zustand lesen, bis er 0 ist (höchstens 100 Versuche). Ausschalten:
`FORCE_SHUTDOWN` setzen.

## Erster Kontakt (22.11., Handy 2, Kernel #119)

Testmodule unter [`kernel/vsp-test/`](kernel/vsp-test/).

1. **Nur lesen:** VSP-Domäne zwangsweise aus (`FORCE_SHUTDOWN=1`, Zustand `0x07`), `AP_SYST_EB=1`,
   `VSP_EB=0`, kein Reset. Der Block ruht also sauber.
2. **Einschalten:** Strom nach **300 µs** da, Takt **384 MHz** über Ottos Takt-Treiber, kein Hänger beim
   Lesen, danach wieder Zustand `0x07`.
3. **Lebenszeichen:** Muster 1/5/a in `GLB VSP_INT_MASK` (+0x1004) und `ARM_INT_MASK` (+0x14)
   geschrieben → genau so zurückgelesen ✅. `MMU_INT_MASK` (+0x6c) bleibt 0 ❓ – die IOMMU braucht
   vermutlich noch einen eigenen Takt (Android nennt `clk_vsp_ahb_mmu_eb`, `clk_vsp_mq_ahb_eb`) oder
   muss erst selbst eingeschaltet sein.

**Strom, Takt und Registerzugriff funktionieren also unter Linux.**

Nachtrag: Die Stelle `+0x14` ist bei uns nicht `ARM_INT_MASK`, sondern `DEFAULT_PPN` der IOMMU (siehe
nächster Abschnitt) – die Schreibprobe hat also schon die IOMMU erreicht. `+0x6c` gibt es in Unisocs
Registerliste für die VAU-Bauart nicht; die Angabe im VSP-Treiber stammt vermutlich von der älteren
EX-Bauart ❓. Die zusätzlichen Takte `clk_vsp_ahb_mmu_eb`/`clk_vsp_mq_ahb_eb` holt Unisocs Treiber nur
für SharkL3 und Pike2 – für uns reichen `CLK_VSP_EB` und `CLK_VSP`.

## IOMMU (22.11., Handy 2, Kernel #119)

Testmodul `redmi_vsp_iommu.c`: VSP einschalten wie oben, dann die IOMMU-Register **nur lesen**.

| Register | Stelle | gelesen (Grundzustand) |
|---|---|---|
| `VERSION` | +0x00 | `0x00000100` → Bits 15:8 = **1 = VAU** |
| `CFG` | +0x04 | `0x00000008` (aus; Bit 3 unbekannt ❓, mainline lässt es unberührt) |
| `UPDATE`, `AUTH_CFG`, `FIRST_PPN`, `DEFAULT_PPN_RD/WR`, `FIRST_VPN` | +0x08–0x1c | 0 |
| `VPN_RANGE` | +0x20 | `0x000fffff` |
| `PPN1_RANGE`, `PPN2_RANGE` | +0x28, +0x30 | `0x0000ffff` |
| Fehleradressen | +0x44–0x68 | 0 |
| `MMU_INT_EN` | +0xa0 | 0 |

Damit passt der **mainline-Treiber `drivers/iommu/sprd-iommu.c`** (`sprd,iommu-v1`, läuft bei Otto
schon fürs Display): Er erkennt die Bauart an genau diesem Register und nutzt für VAU dieselben Stellen
wie Unisocs `sprd_iommuvau_hal_register.h`. Kleine Unterschiede ❓: mainline schreibt zusätzlich
`DEFAULT_PPN_WR` (+0x18), Unisoc setzt beim Einschalten noch Bit 4 (`VAOR_BYPASS`, `0x13` statt `0x3`).

**Hürde:** `sprd-iommu` liest `VERSION` einmal beim Start und kennt keine Stromdomäne. Die VSP-Domäne
muss also vorher als genpd-Treiber existieren und im Gerätebaum per `power-domains` an IOMMU und VSP
hängen – sonst liest der Treiber einen ausgeschalteten Block.

## Stromdomäne im Kernel (22.11., Handy 2, Kernel #120–#122)

Ottos Kernel hat schon einen Treiber für die PMU-Stromdomänen (`drivers/pmdomain/sprd/pm-domains.c`,
Knoten `pmu` im Gerätebaum). Die Nummer `UMS9230_POWER_DOMAIN_AP_VSP` (13) gab es, aber keinen Eintrag in
der Tabelle und keinen Knoten. Drei kleine Patches:

| Patch | Was | Beleg |
|---|---|---|
| 0060 | Eintrag `ap_vsp` (`pd_cfg_offs = 0x0314`) und Knoten `power-domain@UMS9230_POWER_DOMAIN_AP_VSP`, noch ohne Gerät | Domäne erscheint in `pm_genpd_summary`, keine Fehler |
| 0061 | Domänen mit ihrem echten Zustand anmelden (`pm_genpd_init(…, false)`): Der Treiber schaltet beim Start jede Domäne **ein**, meldete sie aber als **aus** | vorher: Kernel `off`, PMU Zustand `0x00` (an) |
| 0062 | Neues Kennzeichen `SPRD_PD_FORCE_OFF`: beim Ausschalten nur `FORCE_SHUTDOWN` (Bit 25) setzen, nicht auch `AUTO_SHUTDOWN_EN` (Bit 24); vorerst nur für `ap_vsp` | siehe unten |

Messung zu 0062 (Testmodul `redmi_vsp_auto.c`): Nach Ottos Ausschalten stand `CFG 0x03010404`
(`FORCE=1 AUTO=1`), Zustand `0x00` – **noch an**. Nur Bit 24 gelöscht → `0x02010404`, Zustand `0x07` nach
300 µs. `AUTO_SHUTDOWN_EN` lässt die Hardware also selbst entscheiden und hebt `FORCE_SHUTDOWN` auf ❓
(vermutlich: aus erst, wenn das ganze AP-System schläft). Unisocs eigener Treiber setzt beim Ausschalten
auch nur `FORCE_SHUTDOWN`.

Mit 0060–0062 (Kernel #122): `ap_vsp off-0`, PMU `FORCE_SHUTDOWN=1 AUTO_SHUTDOWN_EN=0`, Zustand `0x07` –
Kernel und Chip sind sich einig, ohne Zusatzmodul.

## IOMMU im Kernel (22.11., Handy 2, Kernel #123)

Patch 0063: Knoten `iommu_vsp: iommu@32000000` nach dem Muster von Ottos Display-IOMMU
(`sprd,iommu-v1`, `reg = <0x32000000 0x80>`, IOVA `0x20000000` + 256 MiB), dazu
`power-domains = <&pmu UMS9230_POWER_DOMAIN_AP_VSP>` und ein Takt `CLK_VSP_EB`. Ein Takt reicht: Im
Takt-Baum hängt `vsp-eb` unter `vsp-clk`, das Takt-Framework schaltet den VSP-Takt also mit ein.

Ergebnis: `32000000.iommu` erscheint unter `/sys/class/iommu/`, keine Meldung „IOMMU version … is
invalid“ (Bauart VAU erkannt), `ap_vsp on` mit dem Gerät `32000000.iommu` (Runtime-PM „unsupported“),
PMU-Zustand `0x00`. Display- und ISP-IOMMU unverändert.

Folge: Solange der IOMMU-Treiber läuft, bleibt die VSP-Domäne an (`sprd-iommu` kennt kein Runtime-PM);
die Takte schaltet der Treiber beim Start ein und nicht wieder aus. Der erste Map-Test braucht ein Gerät
mit `iommus = <&iommu_vsp>` und kommt deshalb mit dem VSP-Treiber (Etappe 3).

## Treiber, Etappe 3a (23.11., Handy 2, Kernel #124)

Patch 0064: Knoten `vsp: video-codec@32000000` (`sprd,ums9230-vsp`, Werte aus Unisocs `qogirl6.dtsi`: `reg`
`0x32000000` + `0xc000`, `GIC_SPI 34`), Takte `enable` (`CLK_VSP_EB`) und `core` (`CLK_VSP`), Stromdomäne
`ap_vsp`, `iommus = <&iommu_vsp>`. Treiber: [kernel/vsp/](kernel/vsp/) (`redmi_vsp_drv.c`).

| Prüfung | Ergebnis |
|---|---|
| Gerät | `32000000.video-codec: Adding to iommu group 1` beim Start |
| Strom/Takt | über Runtime-PM, `vsp-clk 384000000 Hz`; danach `video-codec suspended` in `pm_genpd_summary` |
| IOMMU nach dem Anbinden | `CFG = 0x0b` (an), `FIRST_PPN = 0x851c0` (Seitentabelle), `FIRST_VPN = 0x20000` (IOVA ab `0x20000000`, aus `sprd,iova-range`), `VPN_RANGE = 0xffff` (256 MiB), `DEFAULT_PPN_RD/WR` gesetzt |
| Abbildung | 64 KiB per `dma_alloc_coherent()`: IOVA `0x2fff0000` → phys `0x10520f000`, letzte Seite `0x2ffff000` → `0x105200000` |

Die echten Seiten liegen über 4 GB und verstreut (sogar rückwärts) – der 32-Bit-VSP sieht trotzdem einen
zusammenhängenden Puffer. Damit ist die IOMMU wirklich getestet.

## Treiber, Etappe 3b (23.11., Handy 2, Kernel #125)

Ottos Reset-Steuerung (`apahb_gate`, `ums9230_ap_ahb_resets`) kennt drei VSP-Resets:

| Reset | Bit (AP-AHB +0x4) | |
|---|---|---|
| `RESET_AP_AHB_VSP_SOFT_RST` | 13 | Rechenkern – genutzt („core“) |
| `RESET_AP_AHB_VSP_GLOBAL_SOFT_RST` | 11 | globaler Bereich – genutzt („global“) |
| `RESET_AP_AHB_VSP_VAU_SOFT_RST` | 10 | **die IOMMU** – bewusst nicht im VSP-Knoten |

Patch 0065 gibt dem Knoten die beiden ersten. Unisocs Treiber stellt nach einem VSP-Reset bei vielen Chips die IOMMU
wieder her (`sprd_iommu_restore`); SHARKL6 steht nicht auf der Liste – weil die IOMMU hier einen eigenen Reset hat.

| Prüfung | Ergebnis |
|---|---|
| Reset wirkt | Muster `0x31` in `VSP_INT_MASK` (+0x1004) → nach dem Reset `0x00000000` |
| IOMMU überlebt den Reset | `CFG 0x0b`, `FIRST_PPN 0x851c0`, `FIRST_VPN 0x20000` vorher und nachher gleich |
| Globale Register im Ruhezustand | `INT_STS`, `MASK`, `RAW`, `AXI_STS` (+0x101c) alle 0 |
| Interrupt | SPI 34 = Linux-IRQ 47, alle Quellen maskiert: 0 Auslösungen in 100 ms |
| Abbildung nach dem Reset | 64 KiB, IOVA `0x2fff0000` bzw. `0x2ffe0000` → abgebildet |

Der Handler darf die Register nur mit Takt lesen: Der Treiber schaltet den Interrupt ab, bevor die Takte ausgehen.

## Treiber, Etappe 3c (23.11., Handy 2, Kernel #126)

Gerätedatei `/dev/sprd_vsp` mit der Schnittstelle von Unisocs GPL-Treiber `sprd_vsp` (ioctl-Magie `'m'`, Nummern
1–18, `struct vsp_iommu_map_data`, `mmap` der Register), neu geschrieben für mainline: Strom über Runtime-PM,
Ottos Resets, Puffer als dma-buf über die DMA-Schnittstelle mit der IOMMU. Einzelheiten:
[kernel/vsp/README.md](kernel/vsp/README.md).

Patch 0066: `CONFIG_DMABUF_HEAPS` und `CONFIG_DMABUF_HEAPS_SYSTEM` – Programme holen Puffer aus
`/dev/dma_heap/system` (mainline-Gegenstück zu Androids ION/dmabuf-heap).

Testprogramm `redmi_vsp_test` (benutzt die Datei wie eine Bibliothek, schreibt nichts in die Register):

| Befehl | Ergebnis |
|---|---|
| `VSP_VERSION` | 20 |
| `VSP_ACQUAIRE` / `ENABLE` / `RESET` / `DISABLE` / `RELEASE` | OK |
| `mmap` (lesen) | `MMU VERSION 0x100`, `CFG 0x0b`, `GLB MASK 0` – dieselben Werte wie im Kernel |
| `VSP_GET_IOVA` | 1-MiB-Puffer aus dem System-Heap → IOVA `0x2ff00000`, 1048576 Bytes |
| `VSP_FREE_IOVA` | OK |
| `VSP_COMPLETE` ohne Auftrag | nach 200 ms `ETIMEDOUT`, Status `0x80000000` (wie Unisoc) |

Ergebnis: `bestanden (0 Fehler)`, `rmmod` sauber.

**Offen:** GPU, MM, PUBCP und WCN werden vermutlich ebenso nie wirklich abgeschaltet ❓ (gleiche Maske).
Einzeln testen, bevor sie das Kennzeichen bekommen. `pd_ignore_unused` und `clk_ignore_unused` stehen fest
in `CONFIG_CMDLINE` – davon unabhängig schaltet der Kernel unbenutzte Domänen über `sync_state` ab.

## Etappe 4: Android-Bibliothek in der Chroot (23.11., Handy 2)

**Aufbau:** Eine kleine Android-Umgebung unter `/srv/vsp-android` auf dem Handy: Bootstrap-`linker64` und
bionic aus `system`, dazu die Grundbibliotheken und die Herstellerbibliotheken aus `vendor` (alles aus der
eigenen `super`-Partition, privat). Ein eigenes Testprogramm (NDK r27c) lädt die Bibliothek per `dlopen`,
zerlegt ein H.264-Video (Annex B) in NAL-Einheiten und füttert sie einzeln. Die Puffer kommen aus
`/dev/dma_heap/system` oder `default_cma_region`. Testvideo: `testsrc`, 176×144, 10 Bilder, x264 Baseline,
Sollwerte je Bild als md5.

**Software-Zwilling (`libomx_avcdec_sw_sprd.so`): 10 von 10 Bildern bitgenau.** Damit sind die
Schnittstelle (Strukturen, Rückrufe, Ablauf) und das Testprogramm bewiesen.

**Hardware-Bibliothek (`libomx_avcdec_hw_sprd.so`):** `H264DecInit` und `GetCodecCapability` laufen,
`/dev/sprd_vsp` bedient alle ioctls (ACQUIRE, ENABLE, RESET, GET_IOVA …). Beim ersten `Decode` (der SPS)
meldet die Bibliothek „startcode found“-Zeitüberschreitung, danach bleibt der Bus belegt
(`AXIM_STS 0x55`); `Decode` liefert −7.

### Was die Bibliothek mit dem VSP macht (aus dem Maschinencode, Interoperabilität)

Die Bibliothek rechnet mit der gedachten Basis `0x61200000` (= Anfang unseres `mmap`, also `0x32000000`):
IOMMU ab `+0x0`, globaler Block ab `+0x1000`, Bitstrom-Einheit (BSM) ab `+0x8000`.

| Schritt | Register | Bedeutung ❓ |
|---|---|---|
| Öffnen | ioctl `VERSION` → 20 | wählt die Lage der IOMMU-Statusregister (`0x44`–`0x60`, `0xa0`–`0xac`) und `CFG` bei `0x04` – passt zu Xiaomis `video_ip_version = 20` |
| Reset | `GLB+0x10 = 0xd0` | Grundeinstellung |
| BSM einrichten | `GLB+0x80` = Stromadresse >> 4 (32 Bit) | Startadresse in 16-Byte-Schritten |
| | `BSM+0x08 = 6` | BSM leeren/vorbereiten |
| | `BSM+0x04 = 0x80000000` bzw. `0xC0000000` + Byte-Versatz | |
| | `BSM+0x00` = Länge \| Bit 31 | Start |
| | warten auf `BSM+0x1c` Bit 2 | „Startcode gefunden“ – hier die Zeitüberschreitung |
| Freigeben | `GLB+0x18 = 3`, warten auf `GLB+0x1c` (AXI) = 0 | Bus anhalten, dann `DISABLE`/`RELEASE`; bei Fehlern zusätzlich `GLB+0x18 = 4` und `RESET` |
| Tabellen laden | `GLB+0x1a0`–`0x1ac`, `GLB+0x20 = 0x140 \| …`, fertig = Rohbit 8 | DMA in den VSP |

Systemeigenschaften, die abgefragt werden: `ro.boot.ddrsize`, `ro.boot.auto.efuse`, `ro.boot.auto.lowv`,
`ro.vendor.build.date`, `vendor.h264dec.hw.trace` (Ersatz-`property_get` im Testprogramm beweist das; der
Mitschnitt-Schalter allein erzeugt keine Ausgabe, auch ungefiltert nicht).

### Zustand im Moment des Hängers

| Register | Wert | Deutung ❓ |
|---|---|---|
| `GLB+0x80` | `0x02fc0000` | richtige Stromadresse (`0x2fc00000`) |
| `GLB+0x20` | `0x4` | Betriebsart H.264 |
| `GLB+0x0c` (Roh-Interrupt) | `0x1` | Bit 0 |
| `GLB+0x1c` (AXI) | `0x55` | Leseanfragen offen |
| `BSM+0x18` | `0x78020080` | „Datenübertragung läuft“ (Bit 27), FIFO leer |
| `BSM+0x1c` | `0x1` | AXI-Lesepuffer leer |

Die Bitdeutung der BSM stammt aus der verwandten JPEG-Einheit des älteren SC8830 (nur gelesen) und ist
für unseren Chip nicht gesichert. Zusammen mit `AXI 0x55` heißt das: **Die BSM schickt eine Leseanfrage
an den Speicher und bekommt nie eine Antwort.**

### Was ausgeschlossen ist (je ein Versuch, Schalter im Testtreiber)

| Verdacht | Versuch | Ergebnis |
|---|---|---|
| Puffer über 4 GB | CMA-Heap (`0x855…`, am Stück) | gleich |
| Seitentabelle der IOMMU | GET_IOVA liefert die physische Adresse, IOMMU-Bypass für Adressen außerhalb des Fensters (`CFG` Bit 4, wie Unisoc) | gleich |
| IOMMU überhaupt | IOMMU ganz aus (`CFG` Bit 0 = 0) + physische Adressen | **gleich** |
| IOMMU nach VSP-Reset | Register zurückschreiben + `UPDATE` (wie Unisocs `sprd_iommu_restore`) | gleich; der Reset löscht die Register nicht |
| Cache | Strompuffer gecacht und ungecacht gelesen: beide `00 00 00 01 67 42 …` | Daten liegen richtig im Speicher |
| Startcode am Ende fehlt | `00 00 00 01` hinter jede Einheit (die Bibliothek tut das ohnehin selbst) | gleich |
| Takt/Spannung | VSP-Quelle von 384 auf 256 MHz umgeschaltet (Quellen: 256 / 307,2 / 384 MHz) | gleich |
| Stromdomäne | `PD_AP_VSP_CFG 0x00010404`, Zustand 0 = an | in Ordnung |
| Bus im AP-AHB | Takt-Zwang (`FRC_OFF/ON`) 0, LPC unauffällig, `SYS_RST` 0, `MTX_BUS_EN` 3, Brücken leerlaufend | in Ordnung |
| Resets in der PMU | `SYS_SOFT_RST_0 = 0x4000` (nur Modem), `OTHER_SYS_BLK_SRST = 0x1` (Bit 1 = VSP ist 0) | in Ordnung |
| Systemeigenschaften | Ersatz-`property_get`: Werte kommen an | ohne Wirkung auf den Hänger |

Nebenbefund: IOMMU-Register `0x54` steht immer auf `0x00030000`, schon vor dem ersten Bild – kein Hinweis
auf den Fehler.

**Stand:** Bibliothek, Adressen und Speicherinhalt sind richtig; der Lesezugriff des VSP auf den Speicher
wird nie beantwortet, mit und ohne IOMMU. Unter Android funktioniert dieselbe Bibliothek auf derselben
Hardware – Xiaomis Kernel macht also etwas, das in den vorhandenen Unterlagen nicht steht.

**Nächster Schritt:** Xiaomis eigene Kernel-Module aus `vendor_dlkm` (eigene `super`-Partition) als
Lehrer: welche Register `sprd_vsp`/`vpu.ko`, die Stromdomäne und ggf. DVFS beim Einschalten anfassen.

### Weitere Spuren (24.11.)

- ~~Xiaomis `vpu.ko` ist der Treiber einer anderen Chipfamilie~~ (Kopf: „QOGIRN6PRO VPU driver“). **Korrigiert
  am 25.11.:** Beim Tester bindet genau dieser Treiber an unseren VSP (`sprd_vpu 32000000.video-codec`). Der
  Kopf ist nur ein Überbleibsel, der Treiber deckt mehrere Chips ab. Ob dort Freigaben (`dec_eb`, Matrix-QoS,
  zusätzliche Takte) stecken, die uns fehlen, ist damit wieder offen ❓.
- **DMC-MPU (`0x60200000`) eher nicht die Ursache:** Im Original-Gerätebaum sind nur Regeln für die
  Modem-Anschlüsse eingetragen (WTLCP, PUBCP/AUDCP; Bereich `0x80002000`–`0x8e900000`). Für den Anschluss
  „AP/VSP/AON“ gibt es keine Regel. Die Einstellung macht unter Android ein Kernel-Treiber, den wir nicht
  haben. Registerstand nicht gelesen (Aufbau unbekannt).
- **trusty:** Beim Sensorhub gibt Android den Start über trusty frei (siehe [SENSORHUB.md](SENSORHUB.md)).
  Ob der VSP-Speicherzugriff ebenfalls an trusty hängt, ist offen ❓.
- **Vergleichsmessung unter Android:** Ein Tester mit gerootetem Android 17 hilft (Issue #26). Erste Runde:
  Kernel und Module, VSP-Knoten im Gerätebaum, `dmesg`/`logcat` während ein Video läuft.

### Vergleichsmessung des Testers (25.11., Android 17, Kernel 6.18 GKI)

- **Der Decoder arbeitet dort:** VSP-Interrupt `GICv3 66` (= SPI 34, derselbe wie bei uns) mit 106 674
  Auslösungen während ein Video läuft, laufend `vsp_get_dmabuf` (Puffer 488 KB aus `system`, 28 KB aus
  `system-uncached`).
- Gerätedatei `/dev/sprd_vsp` (misc 10,281), Module `vpu` ← `vdecsys_dvfs`, `apsys_dvfs`, `unisoc_iommu`,
  `bus_qos`, dazu `sprd_vpu_pw_domain`.
- **Neue Spur: `vdecsys_dvfs`** – eine eigene Takt-/Spannungssteuerung für den Decoder, von der `vpu`
  abhängt. Etwas Entsprechendes haben wir nicht. Wenn der VSP eine Einstellung braucht, die nur dieses
  Modul macht, wäre das ein Kandidat für „startet, rechnet aber nicht“ ❓.
- Registerwerte konnte er nicht auslesen. Nachfrage gestellt: vollständige Kernel-Warnungen aus seinem Log
  und der Zustand der devfreq-Geräte.

### Ausgeschlossen am 25.11.

| Verdacht | Ergebnis |
|---|---|
| trusty | `vpu.ko` hängt laut `modules.dep` nur an `apsys-dvfs` und `unisoc-iommu` (Display und GSP hängen an trusty, der VSP nicht) |
| CPU-Tiefschlaf | Lauf mit abgeschaltetem Tiefschlaf: gleicher Hänger |
| DVFS-Grundeinstellung wie Android | `apsys-dvfs` schreibt beim Start `clk_gate_ctrl` (+0x3c) = `0x2` und `wait_window` (+0x04) = `0x10080`; bei uns `0x1` / `0x400080`. Auf frisch gestartetem Handy gesetzt: gleicher Hänger. Hardware-DVFS ist ohnehin aus (`dfs_en_ctrl` = 0), VSP-Takt 384 MHz aus dem Taktbaum |
| VSP-QoS | Original-DT hat beim VSP kein `sprd,qos`, Android schreibt also nichts |
| Takte in `vpu.ko` | für unseren Chip (`sharkl5pro`-Daten, „lite“-Weg) nur `clk_ahb_gate_vsp_eb` und `clk_vsp` – wie bei uns. `dpu_vsp_eb` gehört zu einem anderen Chip im selben Modul |
| Domänen-Freigabe | `vsp-domain-eb-syscon` = AON `0x64000004` Bit 5: gesetzt (`0x001ebdf7`) |
| Stromsparen der Busbrücken | alle `…_SLICE_LP_EB` stehen auf `0xff`; `AP2DDR`, `DPU2DDR`, `AP2MM` ausgeschaltet: gleicher Hänger |

**27.11.: DMC-MPU ausgeschlossen.** Die Firewall im Speicher-Controller (`pub_apb` `0x60000000`, Aufbau aus
Unisocs `sprd_dmc_mpu_r3p0.c`) ist bei uns ganz aus: `MPU_SEL = 0`, vor und nach einem Decoder-Hänger keine
Verletzung (`VIO_ADDR`/`VIO_CMD`/`MPU_INT` = 0). trustys eigene Firewall (`SEC_FIREWALL_…`) ist von Linux aus
nicht lesbar – dafür geplant: alle Decoder-Puffer in einen eigenen reservierten Bereich legen und den
Bereich verschieben (innerhalb/außerhalb des DMC-MPU-Fensters `0x80002000`–`0x8e900000` aus dem Original-DT).

**Nächster Schritt:** Registervergleich mit dem Tester (regmap-Abzüge unter Android während ein Video
läuft, dieselben Blöcke bei uns) – Anfrage gestellt.

## 30.11.: Erste Bilder vom Hardware-Decoder – bitgenau ✅

![Bild 5 aus test.h264, dekodiert vom VSP unter Mainline-Linux](bilder/vsp-erstes-hardware-bild.png)

**Der VSP dekodiert unter Mainline-Linux:** `test.h264` (176×144, Baseline, 13 NAL-Einheiten) über Unisocs
Bibliothek in der Chroot, mit unserem Treiber `/dev/sprd_vsp` – **10 von 10 Bildern, jedes bitgleich mit dem
Software-Decoder** (`aus_hw` = `aus_sw`, md5). Kein Hänger, kein Bus-Fehler. Zwei Dinge fehlten nach den
Abhilfen vom 29.11. noch, beide im Testprogramm `kernel/vsp/vsp_h264test.c`:

| Schritt | Fehler vorher | Abhilfe |
|---|---|---|
| Kopfdaten bitweise lesen (`read_bits` wartet auf BSM+0x20 Bit 0 „Daten bereit“) | `read_bits … error_flag 8` mit Ende = NAL + 4 | Feld 196 = Größe des Strompuffers (`VSP_ENDE=puffer`, jetzt Standard). Danach SPS/PPS/SEI `Decode 0`, `GetInfo`: Profil 66, 176×144 |
| Bild anlegen (`H264Dec_init_picture`) | `VSP_mbinfoMemCb is NULL`, `error_flag 2` | Rückruf an Stelle 40 der Handle-Struktur: (Benutzerdaten, Größe, Zeiger auf IOVA) → Puffer anlegen, IOVA eintragen, ≥ 0. Je Bild 8944 Bytes |

Damit ist auch belegt, was im Treiber steckt (Schutzzone, Cache-Abgleich) und was im Testprogramm (Endmarke vor
dem Abgleich, Feld 196, Makroblock-Rückruf). **Nächster Schritt:** einen vollständigen Bilddurchlauf
mitschneiden – welche Register die Bibliothek für ein ganzes Bild schreibt. Das ist die Grundlage für den
eigenen, offenen V4L2-Treiber (Etappe 6).

### Erster Bild-Mitschnitt (30.11., `mitschnitt=1`, GLB bis `0x1434`)

Die Grenze `0x1434` stammt aus der Bibliothek selbst: `print_debug_register_all` liest IOMMU `0x0`–`0xa8` und
GLB `0x1000`–`0x1434`. Der Mitschnitt tastet alle ~0,1 ms ab – er zeigt die Werte je Bild, nicht die genaue
Reihenfolge. Das Dekodieren bleibt dabei bitgenau. Ablauf je Bild (ioctls): `RESET` (8) → `GET_IOVA` (11, der
Makroblock-Puffer) → `COMPLETE` (7, wartet auf den Interrupt – das Bild selbst läuft also über den Interrupt,
nicht über Abfragen) → `DISABLE` (4). Beim ersten Bild zusätzlich `GET_CODEC_COUNTER` (15).

Werte für `test.h264` (176×144 = 11×9 Makroblöcke). Deutung aus den Zahlen, je Zeile ein Beleg; ❓ = Vermutung:

| Register (GLB) | Wert | Deutung |
|---|---|---|
| `+0x1020` | `11000004` (I-Bild), `11010004` (P-Bild) | Bit 16 = P-Slice ❓, Rest Betriebsart |
| `+0x1024` | `0000090b` | Makroblöcke: 9 Zeilen, 11 Spalten |
| `+0x1034` | `a40`, `cf`, `8b`, … | Länge der Slice-Daten in Bytes ohne Startcode (NAL 3: 2627 − 3 = 2624 = `0xa40`; NAL 4: 211 − 4 = 207 = `0xcf`) – die Bibliothek schreibt hier BSM+0x38 hinein |
| `+0x103c` | `…000063` | untere Bits = 99 = dekodierte Makroblöcke (11×9) ✅; oberes Byte ändert sich ❓ |
| `+0x104c` | `000fffde` → `001f83de` → `002f87de` → `003f8bde` | wächst mit der Zahl der Referenzbilder (1, 2, 3, dann bleibt es) ❓ |
| `+0x1050`–`+0x107c` | ab dem ersten P-Bild belegt | Referenzlisten-Verwaltung ❓ |
| `+0x1088` / `+0x108c` | `02ddc000` / `02ddc630` | **Ausgabebild Y / UV, IOVA >> 4** (UV = Y + 176×144) – wechselt je Bild auf den nächsten Puffer |
| `+0x1090` | `02dcec00` | **Makroblock-Puffer, IOVA >> 4** (= IOVA aus `mbinfo_cb`) |
| `+0x1120` / `+0x1124` | `0f080a08` / `00080a20` | enthalten Breite − 1 = 10 und Höhe − 1 = 8 in Makroblöcken |
| `+0x1180` | `009000b0` | Höhe 144, Breite 176 in Pixeln |
| `+0x1200`–`+0x1284` | vor dem ersten Bild Zufallswerte, danach 0 bzw. `ffffffff` | Tabelle im internen Speicher ❓ |

**Referenzbilder (zweiter Mitschnitt, Block `0x2400`–`0x267c` dazu):** Laut Zerlegung schreibt
`H264DecDecode_NALU` je Eintrag *i* der Referenzliste drei Adressen (je IOVA >> 4); der Mitschnitt bestätigt es:

| Register | Inhalt | Beleg |
|---|---|---|
| `0x2400 + 4i` | Y-Ebene von Referenzbild *i* | beim 1. P-Bild steht in `0x2400` das I-Bild (`02ddc000` = dessen `+0x1088`) |
| `0x2500 + 4i` | UV-Ebene von Referenzbild *i* | `02ddc630` = Y + 176×144 |
| `0x2600 + 4i` | Makroblock-Puffer von Referenzbild *i* | `02dcec00` = dessen `+0x1090` |

Die Liste steht **neuestes Bild zuerst** und wächst bis 3 Einträge (so viele Referenzbilder erlaubt das SPS
von `test.h264`), danach rückt sie je Bild um eins weiter. Freie Plätze (und beim I-Bild alle 32) zeigen auf einen
Platzhalter im Zusatzspeicher der Bibliothek (`extmem_cb`, IOVA `0x2dcf0000`): Y `+0x120`, UV `+0x6420`,
Makroblöcke `+0x95a0` – vermutlich ein Ersatzbild für fehlerhafte Ströme ❓.

**Bildstart (Zerlegung von `H264DecDecode_NALU`, kurz vor `VSP_IRQ_MODE`):** Nach allen Bildparametern schreibt
die Bibliothek für unseren Chip (Version 20) in dieser Reihenfolge:

| Schritt | Register | Wert | Bedeutung |
|---|---|---|---|
| 1 | GLB `+0x08` (INT_CLR) | `0x7ff` | alle Interrupts löschen |
| 2 | GLB `+0x04` (INT_MASK) | `0x31 \| 0x1004` = `0x1035` | Fehler-Maske `0x31` + „vsp_int_mask“ `0x1004` (Text im Protokoll der Bibliothek) |
| 3 | IOMMU-Register aus der Versionstabelle | `0xff` | „mmu mask“ ❓ |
| 4 | GLB `+0x38` | `0xffffffff` | im Mitschnitt bestätigt |
| 5 | (`VSP_SCALER_CFG`, nur mit Skalierer) | | |
| 6 | **GLB `+0x28`** | **1** | **Start** – vorher setzt die Bibliothek es auf 0 |
| 7 | GLB `+0x30` | `0xa` | ❓ |
| 8 | ioctl `VSP_COMPLETE` | | wartet auf den Interrupt |

Damit kennen wir für ein Baseline-Bild: Größe, Makroblöcke, Slice-Länge, Ausgabebild, Makroblock-Puffer,
Referenzliste und den Start. **Noch offen:** die Slice-Kopf-Parameter (QP, Filter, Referenzanzahl u. a. –
vermutlich in `+0x1100`–`+0x1134` und `+0x1200`–`+0x13fc`).

**Variantenmessung (30.11., `werkzeuge/handy/vsp-varianten.sh`):** fünf Testvideos (176×144, Baseline, je 10
Bilder, mit FFmpeg/x264 erzeugt), die sich vom Grundvideo (QP 28, 3 Referenzen, Entblocken an) in genau einem
Wert unterscheiden; je Video Software-Decoder als Maßstab und Hardware mit Mitschnitt, dann Register verglichen:

| Unterschied | Register | Befund |
|---|---|---|
| 1 statt 3 Referenzbilder | `+0x104c` | `001f83de` statt `003f8bde` → Bits 20–21 = Zahl der Referenzen ✅ |
| Entblocken aus | `+0x1048` | `00081000` statt `00001000` → Bit 19 = Entblocken aus ✅; dazu `+0x13f4` = 0 statt `8a8aa26a` (Filtertabelle ❓) |
| QP 20 / 36 statt 28 | – | ~~**kein** mitgelesenes Register ändert sich~~ – falsch, der QP steht in `+0x103c` Bits 25–30 (Korrektur 02.12.) |
| je Bild | `+0x1050`–`+0x1058` | 2, 4, 6, … = Bildreihenfolge (POC) ✅ |

~~Dass der QP in keinem Register auftaucht, passt zu `+0x1034` … sie liest den Slice-Kopf offenbar selbst ❓~~ –
**widerlegt am 02.12.:** Die Bibliothek wertet den Slice-Kopf aus und trägt die Werte in Register ein (siehe unten). Grenze der Messung: Der Mitschnitt tastet alle ~0,1 ms ab, Werte, die innerhalb eines Bildes
gesetzt und wieder gelöscht werden, sieht er nicht.

**Größere Bilder (30.11.):** Erst scheiterten alle Größen ab 352×288 – nicht am VSP, sondern an unserem Treiber:
Der DMA-Kern teilt eine IOMMU-Abbildung standardmäßig in Abschnitte von höchstens 64 KiB, `GET_IOVA` verlangt
aber ein zusammenhängendes Stück („Puffer nicht zusammenhaengend abgebildet (65536 von 155648 Bytes)“; bei 720p
traf es den Makroblock-Puffer, die Bibliothek meldete dann „mbinfo memory is not enough“). Abhilfe:
`dma_set_max_seg_size(dev, UINT_MAX)` beim Laden. Danach, je 10 Bilder Baseline, QP 28:

| Größe | Ergebnis |
|---|---|
| 352×288 | 10/10 bitgleich ✅ |
| 1280×720 | 10/10 bitgleich ✅ |
| 1920×1080 | 10/10 im **sichtbaren** Bereich bitgleich ✅ (Y und UV). H.264 kodiert 1088 Zeilen und schneidet 8 ab; nur diese Füllzeilen (8 Zeilen Y, 4 Zeilen UV) füllen Hardware und Software verschieden – sie werden nie angezeigt |

Die Gesamtlaufzeiten (Programmstart, 13 NAL-Einheiten, Bilder als Dateien schreiben) sind für Hard- und Software
gleich groß (~1 s) und sagen über die Decoder-Geschwindigkeit nichts; dafür braucht es eine eigene Messung.

## 28./29.11.: Die drei Ursachen des Hängers (Handy 2, Kernel `7.1.0-rc1-g3815c63dc8c1`)

**Ergebnis:** Der VSP ist nicht gesperrt und nicht defekt. Lesen über die IOMMU, die Startcode-Suche der
Bitstrom-Einheit (BSM) und mehrere Suchen hintereinander funktionieren. Dass die Android-Bibliothek
nie ein Bild lieferte, hat drei Ursachen – zwei bewiesen und behoben bzw. umgangen, die dritte bewiesen,
die Abhilfe im Testprogramm ist geschrieben, aber noch nicht gebaut.

Gefunden mit `werkzeuge/handy/vsp_forscher.py` (steuert die BSM direkt über das `mmap` der Register) und
Messschaltern im Treiber (`kernel/vsp/redmi_vsp_drv.c`, siehe unten). Die Ebenen unter Linux wurden
vorher ausgeschlossen: kein Hypervisor (`hypervsior_a` leer, Linux startet in EL2), trustys
VSP-Anwendung `com.android.trusty.vsp` wird von keiner Bibliothek benutzt, die teecfg-Firewall deckt nur
Modem, Kamera und faceid ab (beide Speicherbereiche sind bei uns reserviert), `mmdvfs` ist nur Kamera.

### Was die Bibliothek beim Start der Suche schreibt (Mitschnitt und Zerlegung, Interoperabilität)

`H264Dec_cfg_bsm`: warten, bis BSM+0x18 Bit 27 frei ist; GLB+0x80 = Pufferadresse >> 4; BSM+0x08 = 6;
BSM+0x04 = `0xC0000000` | untere 4 Adressbits; BSM+0x00 = (Ende − Versatz) | `0x80000000`; dann
BSM+0x1c Bit 2 („gefunden“) abfragen, höchstens 262143-mal. Davor GLB+0x10 = `0xd0`, +0x28 = 0,
+0x20 = 4. Die Bibliothek sucht **zweimal**: in `H264Dec_get_startcode_len` den Anfang der NAL-Einheit,
in `H264Dec_get_nalu_info` ihr Ende. **Bit 30** in BSM+0x00/+0x04 ist Pflicht (ohne kein Fund,
`vsp_forscher.py bits`); GLB+0x1134 Bit 23 und der Befehl BSM+0x08 = 6 haben keine Wirkung.

### Ursache 1: Lesen hinter das Ende des IOMMU-Fensters – behoben

Das Fenster der VSP-IOMMU ist `0x20000000`–`0x2fffffff` (FIRST_VPN `0x20000`, VPN_RANGE `0xffff`). Linux
vergibt IOVAs von oben nach unten, die Puffer liegen also direkt unter `0x30000000`. Die BSM liest bis zur
eingestellten Länge voraus; jenseits des Fensters meldet die IOMMU einen Fehler (+0xac = 1,
+0x54 = `0x30000` = Seite `0x30000000`) und die AXI-Anfrage bleibt für immer offen (AXI_STS `0x55`).
Beweis (`vsp_forscher.py ueberlauf`, frisch gestartet, weil +0xac/+0x54 bis zum Neustart stehen bleiben):
Puffer bei `0x2fff0000` ohne Startcode → Fehler nach 0,3 ms; mit Schutzzone → kein Fehler. Innerhalb des
Fensters fängt die Ersatzseite (DEFAULT_PPN_RD/WR `0x87801`) Fehlzugriffe ab.
**Abhilfe:** Der Treiber belegt beim Laden die obersten 32 MiB des Fensters mit einer einzigen Nullseite
(`schutz_mib=32`). Später sauber: `.get_resv_regions` in `sprd-iommu` und `iommu-addresses` im DT.

### Ursache 2: Endmarke im CPU-Cache – umgangen

Das Testprogramm gibt die NAL-Einheiten einzeln. Die Bibliothek schreibt in `get_startcode_len` selbst
eine Endmarke `00 00 00 01` hinter die Einheit – per CPU, nachdem der Puffer abgeglichen wurde. Der
system-Heap ist gecacht, die vier Bytes liegen im Cache, der VSP sieht sie nicht und sucht ins Leere.
Unter Android sind diese Puffer vermutlich ungecacht. Beweis (`vsp_forscher.py satzende`): nur SPS im
Puffer, Endmarke ohne Abgleich → 2. Suche erfolglos; mit Abgleich oder vor dem Abbilden geschrieben →
gefunden. **Abhilfe:** `vsp_h264test` schreibt die Endmarke vor dem Abgleich selbst (Standard,
`VSP_NACHLAUF=0` schaltet ab); im Lauf sichtbar mit `strom_zeigen=1`.

### Ursache 3: Feld @196 der Eingabe („Ende“) – Abhilfe geschrieben, noch nicht gebaut

Die Länge in BSM+0x00 ist (Ende − Versatz) | `0x80000000`; „Ende“ kommt aus Byte 196 der Eingabestruktur
(`H264DecDecode` legt es nach Zustand +0x16a78). Unser Testprogramm ließ es 0: 1. Suche Länge
`0x80000000`, 2. Suche `0xfffffffc` – die BSM sucht ohne Grenze (Schnellmitschnitt `schnell=1`: Zeiger
läuft mit ~330 MB/s über Datei und Endmarke hinweg). Beweis (`gegenprobe2=1`, C-Probe im Tempo der
Bibliothek): Längen wie die Bibliothek → läuft weiter; Ende = NAL + 4 → steht an der Endmarke; Ende =
2 MiB → steht am Pufferende, auch ohne Endmarke. **Abhilfe:** `vsp_h264test.c` setzt das Feld
(`VSP_ENDE=nal` Standard, `puffer`, `0`). Bauen braucht das Android-NDK (siehe `kernel/vsp/README.md`).

### Widerlegt am 29.11. (je ein Versuch)

| Verdacht | Ergebnis |
|---|---|
| Cache allgemein | Puffer der Bibliothek ist für den VSP lesbar und richtig: Gegenprobe des Treibers (`gegenprobe=1`) findet im laufenden Betrieb den Startcode nach 1 µs |
| Interrupt-Bit muss quittiert werden | RAW lesen, STS lesen, INT_CLR: keine Wirkung auf die 2. Suche |
| Tempo der Bibliothek | Pausen 0–2000 µs nach dem Fund bzw. vor der 2. Suche: keine Wirkung |
| Ohne IOMMU | Puffer über 4 GiB sind ohne IOMMU nicht erreichbar – die IOMMU ist Pflicht |

### Messschalter im Treiber (alle Modulparameter, standardmäßig aus)

| Schalter | Was |
|---|---|
| `mitschnitt=1` | IOMMU, GLB `0x1000`–`0x11ff` und BSM alle ~0,1 ms; Änderungen und ioctls nach dmesg, dazu bei RESET alle Puffer mit den ersten 16 Bytes |
| `schnell=1` | ab dem 2. RESET (`sm_reset_nr`) 100 ms ohne Pause sechs Register; die ersten `sm_anzahl` (250) Änderungen mit ns |
| `gegenprobe=1` / `gegenprobe2=1` | bei RESET selbst eine bzw. zwei Suchen im Strompuffer der Bibliothek |
| `strom_zeigen=1` | bei RESET die ersten 48 Bytes des Strompuffers |
| `cache_abgleich` (an) | Puffer vor RESET zum Gerät, nach RELEASE/DISABLE zur CPU abgleichen |
| `schutz_mib` (32) | Schutzzone am Fensterende, 0 = aus |

**Nächster Schritt:** `vsp_h264test.c` mit dem NDK bauen und die Bibliothek mit Feld 196 laufen lassen –
erwartet wird das erste vom Hardware-Decoder dekodierte Bild unter Linux. Danach mit `mitschnitt`/`schnell`
einen vollständigen Bilddurchlauf aufzeichnen (Grundlage für den eigenen V4L2-Treiber).

## Android-Seite (eigene `super`-Partition, privat)

- `vendor/lib64/libomx_avcdec_hw_sprd.so` (H.264), `libomx_hevcdec_hw_sprd.so` (HEVC), dazu Codec2-Fassungen
  `libcodec2_unisoc_*`. Die Bibliothek braucht nur Grundbibliotheken (`libc`, `libm`, `libdl`, `libc++`,
  `liblog`, `libutils`, `libcutils`) – kein Grafiktreiber, kein Mediaserver.
- Schnittstelle: `H264DecInit` → `H264DecDecode` → `H264DecRelease` (siehe `SPRDAVCDecoder.cpp`,
  Apache 2.0, in `codeworkx/android_hardware_sprd`). Den H.264-Strom zerlegt die Bibliothek selbst in
  Software (Slice-Header, CABAC), die Hardware rechnet – das entspricht den „stateless“-Decodern in
  mainline (Cedrus, Hantro, RKVDEC).
- Kernel-Seite: Gerätedatei **`/dev/sprd_vsp`**, ioctl-Magie `'m'`, Nummern 1–18 (`VSP_CONFIG_FREQ`,
  `VSP_ENABLE`, `VSP_ACQUAIRE`, `VSP_COMPLETE`, `VSP_RESET`, `VSP_GET_IOVA`, `VSP_FREE_IOVA`, …). Die
  Bibliothek blendet sich den Registerblock per `mmap` ein und schreibt ihn selbst.
- Xiaomis Module: `vpu.ko` („UNISOC VPU Driver“, GPL, Quellpfad `bsp/modules/kernel5.15/video/sprd-vpu/`),
  `sprd-vsp-pw-domain.ko` (GPL v2), `jpg.ko` (GPL v2).

## Quellen (GPL bzw. Apache 2.0)

| Was | Wo |
|---|---|
| VSP-Treiber (`sprd_vsp.c`, `vsp_common.c`, `vsp_isr_func.c`), VPU-Treiber, Stromdomäne, JPEG | [mer-hybris/s19mps-kernel-modules](https://github.com/mer-hybris/s19mps-kernel-modules) `video/` – Jolla C2 = Reeder S19 Max Pro S, gleicher Chip, Kernel 5.4 |
| Gerätebaum und Register-Header für den UMS9230 | [mer-hybris/s19mps-kernel](https://github.com/mer-hybris/s19mps-kernel) `arch/arm64/boot/dts/sprd/qogirl6.dtsi`, `include/dt-bindings/soc/sprd,qogirl6-*.h` |
| OpenMAX-Hülle der Android-Bibliothek | [codeworkx/android_hardware_sprd](https://github.com/codeworkx/android_hardware_sprd) `omx_components/video/avc_sprd/` |
| Ältere VSP-Generation (SC8830, Registernamen) | ebenda `libcamera/sc8830/vsp/` – nur lesen, „All Rights Reserved“ |

## Vorgehen

**Weg B zuerst, als Werkzeug für Weg A:** Die Android-Bibliothek unter Linux zum Laufen bringen
(eigener Kernel-Treiber mit derselben Schnittstelle), dabei die Registerzugriffe mitschreiben, und
daraus später einen eigenen, offenen V4L2-Treiber bauen.

| Etappe | Stand | Was |
|---|---|---|
| 0. Bestandsaufnahme | ✅ | Hardware, Android-Bibliothek, Kernel-Module, GPL-Quellen (21./22.11.) |
| 1. Den Chip fragen | ✅ | Stromdomäne, Takte, Registerzugriff (22.11., siehe oben) |
| 2. IOMMU | ✅ | Bauart VAU, mainline `sprd-iommu` übernimmt sie; Stromdomäne `ap_vsp` (Patches 0060–0062), IOMMU-Knoten (0063), 22.11. |
| 3. Treiber | ✅ | 3a Knoten (Patch 0064), Strom über Runtime-PM, Takte, IOMMU-Abbildung; 3b Reset (Patch 0065, bewiesen), Interrupt; 3c `/dev/sprd_vsp` mit Unisocs Schnittstelle, Puffer per dma-buf (Patch 0066) – alles 23.11. |
| 4. Bibliothek laden | ✅ | 30.11.: **Hardware 10/10 Bilder bitgenau** wie die Software-Bibliothek (siehe oben); Ursachen und Abhilfen 28.–30.11. |
| 5. Mitschreiben | 🟡 | Mitschnitt und Schnellmitschnitt im Treiber (29.11.); vollständiger Bilddurchlauf steht aus |
| 6. Eigener Treiber | ❌ | V4L2-stateless-Treiber, erst H.264; Anbindung an GStreamer/FFmpeg ❓ |

**Nicht vergessen:** Kein Treiber auf instabilem Fundament – die Abstürze der Taktsteuerung sind seit
Patch 0059 behoben (siehe [FEHLT.md](FEHLT.md)).

**Geschwindigkeit messen (01.12.):** `vsp_h264test` hat einen Messmodus (`VSP_MESSEN=1`): Er misst jeden
`H264DecDecode`-Aufruf mit der monotonen Uhr, schreibt keine Bilddateien und unterdrückt die Ausgabe je Bild.
Das Startskript `werkzeuge/handy/redmi-vsp-lauf.sh` liegt jetzt im Repo und schaltet im Messmodus die
Kernel-Protokolle des Treibers ab:

```
VSP_MESSEN=1 VSP_B=1280 VSP_H=720 VSP_DATEI=/test/t720.h264 redmi-vsp-lauf.sh hw
```

Gemessen wird die Zeit je Slice-NAL-Einheit (Bibliothek + Hardware + Interrupt), nicht Programmstart und
Dateizugriff. Testvideos: `testsrc`, je 300 Bilder, x264 Baseline, QP 28, 3 Referenzen, `-pix_fmt yuv420p`.
VSP-Takt laut `clk_summary`: 384 MHz (vom Treiber nicht verändert). CPU: Regler `schedutil`, 1,04–1,23 GHz.

| Größe | Treiber mit Cache-Abgleich | Treiber ohne Cache-Abgleich |
|---|---|---|
| 1280×720 | 11,7 ms je Bild = 85 Bilder/s | **4,6 ms je Bild = 216 Bilder/s** |
| 1920×1080 | 25,5 ms je Bild = 39 Bilder/s | **10,4 ms je Bild = 96 Bilder/s** |

**Die Bremse war unser eigener Treiber:** Er glich bei jedem Bild *alle* abgebildeten Puffer mit dem Cache ab
(beim Start und noch einmal danach), bei 1080p über 50 MB – das kostete mehr als das Dekodieren. Ohne
Abgleich blieben 30 von 30 Bildern (1280×720) bitgleich mit dem Software-Decoder, weil das Testprogramm den
Strompuffer selbst abgleicht und die Endmarke selbst schreibt. `cache_abgleich` ist deshalb jetzt
standardmäßig aus (als Schalter bleibt er). Was übrig bleibt, wächst weiter mit der Zahl der Makroblöcke
(×2,25 Pixel → ×2,23 Zeit), das ist jetzt im Wesentlichen die Hardware: rund 1,3 µs je Makroblock.

Die Zahlen des Software-Decoders (2–3 ms je Aufruf) sind **nicht vergleichbar**: Die Bibliothek arbeitet intern
mit FFmpeg in mehreren Threads, der Aufruf kehrt zurück, bevor das Bild fertig ist (`no frame!`), und
`testsrc` ist fast ein Standbild. Dafür bräuchte es ein echtes Video und eine Messung bis zur Ausgabe.

## 02.12.: Wer liest den Slice-Kopf?

**Die Bibliothek, nicht die Hardware.** Fünf Testvideos (176×144, je 10 Bilder, Baseline), die sich nur im
Slice-Kopf unterscheiden, mit Mitschnitt (`vsp-varianten.sh`). Sollwerte aus den Videos selbst
(`werkzeuge/pc/h264_kopf.py`). Jeder Wert des Slice-Kopfes steht in einem Register:

| Wert im Slice-Kopf | Register | Beleg |
|---|---|---|
| Slice-QP | `+0x103c` Bits 25–30 | Grundvideo I 25 / P 28, CRF 17 … 18 – wie im Kopf ✅ |
| Nummer des Slice im Bild | `+0x103c` ab Bit 16 | 0, 1, 2, … ✅ |
| Makroblöcke im Bild | `+0x103c` Bits 0–7 | `0x63` = 99 bei 176×144 ✅ |
| erster Makroblock | `+0x1044` = MB-Nummer ≪ 16 \| Zeile ≪ 8 \| Spalte | z. B. `0c0101` = MB 12, Zeile 1, Spalte 1 ✅ (beim ersten Slice nicht geschrieben) |
| Ende des Slice | `+0x1120` = (Zeilen − 1) ≪ 16 \| letzte Spalte ≪ 8 \| letzte Zeile; `+0x1124` = letzte Zeile ≪ 16 \| letzte Spalte ≪ 8 \| `0x20` | 4 und 9 Slices ✅ |
| Entblock-Versatz Alpha/Beta | `+0x1048` Bits 0–4 / 5–9 (5 Bit mit Vorzeichen, Wert = 2 × `_div2`) | `0x346` = +6 / −6 bei `-deblock 3:-3` ✅ |
| Entblocken aus | `+0x1048` Bit 19 | 30.11. ✅ |

Die Bibliothek startet die Hardware **einmal je Slice** (4 Slices × 10 Bilder = 40 Starts, 9 Slices = 90).

| Video | Ergebnis |
|---|---|
| Grundvideo, CRF 28, Entblock-Versatz | je 10/10 bitgleich mit dem Software-Decoder ✅ |
| 4 Slices je Bild | 10/10 bitgleich mit **FFmpeg** (PC, ganzes Video am Stück) ✅ |
| 9 Slices je Bild | nicht gegen FFmpeg geprüft ❓ |

Bei mehreren Slices taugt der Software-Decoder **nicht** als Maßstab: Er gibt bei Einzelfütterung je Slice
ein eigenes (falsches) Bild aus – 40 statt 10. Die Hardware dagegen dekodiert richtig.

**Für einen eigenen V4L2-Treiber** passt das zur zustandslosen Schnittstelle (stateless): Das Programm liefert
den ausgewerteten Slice-Kopf, der Treiber trägt ihn in die Register ein. Offen ❓: Wie erfährt die Hardware,
wo hinter dem Kopf die Makroblock-Daten anfangen? Die Bibliothek liest den Kopf über den Bitleser des VSP
(`read_bits`, BSM+0x10/+0x20) – vermutlich macht die Hardware an dieser Bitstelle weiter.

## 02.12.: Der Bitleser (BSM) – wie der Slice-Kopf übersprungen wird

**Die Bibliothek liest den Slice-Kopf über den Bitleser des VSP; danach steht der Lesezeiger hinter dem
Kopf, und die Hardware dekodiert ab dort.** Ablauf der Lesefunktionen (aus dem Maschinencode
nachvollzogen, Interoperabilität):

| Funktion | Register |
|---|---|
| `show_bits(n)` | `BSM+0x08 = n ≪ 24`, Fenster `BSM+0x10` lesen |
| `read_bits(n)` | warten auf `BSM+0x20` Bit 0, `BSM+0x08 = n ≪ 24`, `BSM+0x10` lesen, dann `BSM+0x08 = (n ≪ 24) \| 1` = n Bit verbrauchen |
| `ue_v` / `se_v` | `BSM+0x24 = 1` bzw. `2`, Wert aus `BSM+0x28`; `BSM+0x24` Bit 2 = Fehler (die Hardware dekodiert Exp-Golomb selbst) |
| `flush_left_byte` | `BSM+0x08 = 8`, warten auf `BSM+0x20`, dann `BSM+0x0c` lesen |

**Beweis am Gerät** (`vsp_forscher.py springen`): Startcode-Suche wie die Bibliothek, danach zeigt das
Fenster `0x00000001` (Bit 0 = erstes Bit des Startcodes). Acht Sprünge (8, 5, 3, 16, 24, 32, 1, 7 Bit,
zusammen 96) – nach jedem zeigt `BSM+0x10` genau die erwarteten 32 Bit ✅. `BSM+0x0c` bleibt dabei 0: kein
laufender Bitzähler (Vermutung widerlegt); er gilt wohl nur nach dem Befehl `8`.

**Für einen eigenen V4L2-Treiber:** Startcode-Suche, dann Startcode + NAL-Kopf + Slice-Kopf überspringen
(V4L2 liefert die Länge als `header_bit_size`, in Schritten ≤ 32 Bit), Slice-Werte in die Register
(Tabelle oben), Hardware starten. Noch nicht geprüft ❓: ein ganzes Bild so zu dekodieren – das ist schon
der Treiber selbst.

## 02.12.: Die Tabelle bei VSP +0x3000

Neben den Registern schreibt die Bibliothek genau **eine Tabelle** per CPU in den VSP: ~~0x12 Wörter (72 Bytes)~~
**0x48 Wörter (288 Bytes, `+0x3000`–`+0x311c`; Korrektur 03.12., der Zähler wird intern mal 4 genommen)**
nach `+0x3000` (`VSP_TABLE_TRANSFER` aus `H264DecDecode_NALU`). Der Mitschnitt liest diese 18 Wörter jetzt mit
(`MS_TAB_N` im Treiber). Ergebnis mit dem Grundvideo: **bei jedem Bild gleich** – einmal laden reicht.
Aufbau: Zeilen zu 16 Bytes, jede beginnt mit einer laufenden Nummer 1…5; fast jedes Byte = 2 Bit Kennung +
Wert 0…8. Vermutung ❓: eine CAVLC-Dekodiertabelle aus der H.264-Norm in Unisocs Packweise. Die Bytes stehen
**nicht** im Repo (sie stammen aus der Bibliothek); für einen eigenen Treiber muss die Tabelle aus der Norm
selbst erzeugt werden, sobald die Packweise verstanden ist.

Nicht nötig für Baseline: CABAC-Kontexte (`+0x1800`, `init_contexts`) und Skalierungsmatrizen (`+0x1400`,
`H264Dec_Cfg_ScalingMatix`). `H264Dec_init_global_para` reserviert nur Speicher, schreibt keine Register.

**Nächster Schritt – Wiedergabe:** ein eigenes Programm setzt den vollständigen Registerstand eines Bildes
aus dem Mitschnitt (mit eigenen Pufferadressen), sucht den Startcode, überspringt den Slice-Kopf und startet.
Bitgleich mit dem Bild der Bibliothek → vollständiges Rezept ohne Bibliothek; dann Schritt für Schritt
kürzen, bis nur verstandene Register übrig sind.

## 03.12.: Erstes Bild ohne Android-Bibliothek – bitgleich

**Der VSP hat ein I-Bild (176×144) ganz ohne Android-Bibliothek dekodiert, alle 38016 Bytes gleich dem Bild
der Bibliothek.** Weg dorthin:

1. **Schreibspur** (`vsp_h264test`, `VSP_SPUR=Datei`): Das Testprogramm biegt in der Sprungtabelle (GOT) der
   Bibliothek `mmap`/`munmap`/`ioctl` auf eigene Funktionen um (unter Android greift das Überdecken per
   Symbolname nicht, die libc-Symbole sind versioniert). Die Bibliothek bekommt statt der Register einen
   gesperrten Bereich; jeder Zugriff löst SIGSEGV aus, der Behandler führt ihn auf den echten Registern aus und
   schreibt Art/Versatz/Wert mit (auch Register, die sich nicht zurücklesen lassen). Grundvideo: 5615 Zugriffe,
   davon 4579 Schreibzugriffe, 0 unbekannte Befehle. Die Spur selbst bleibt privat (enthält die Tabelle).
2. **Was die Spur zeigte** (gegenüber den Annahmen vom 02.12.):
   - Tabelle bei `+0x3000`: 72 statt 18 Wörter.
   - `0x10c0` und `0x1100`–`0x1134` schreibt die Bibliothek **nie** – Statusregister der Hardware.
   - Je Bild zusätzlich (nicht zurücklesbar): `0x1184`–`0x1198`, `0x1200`–`0x1284` (`0x1280 = 0xffffffff`,
     P-Bilder `…fe`/`…fc`/`…f8`), `0x2000`–`0x2084` (`0x2080 = 0xffffffff`); `0x1020 = 0x11000004` (I),
     `0x11010004` (P).
   - Beim Öffnen einmal Nullen nach `0x1288`–`0x14fc` und `0x2088`–`0x2184`.
   - Start: zusätzlich IOMMU `+0xa0 = 0xff` (die „mmu mask“), danach `+0xa0 = 0`, `+0xa4 = 0xff`.
   - Bitleser: zwei Suchen (`BSM+04 = 0xC…`), dann Lesemodus (`BSM+04 = 0x8…`, Länge bis Pufferende), dann liest
     die Bibliothek NAL-Kopf und Slice-Kopf (u. a. `ue_v` über `BSM+0x24`).
3. **Nachspielen** (`vsp_forscher.py nachspielen`): Öffnungsblock und alle Schreibzugriffe des I-Bildes aus der
   Spur in derselben Reihenfolge; ersetzt werden nur die Bitleser-Zugriffe (eigene Suche, Lesemodus,
   Kopf überspringen), die Pufferadressen und die ioctls.

| Versuch | Ergebnis |
|---|---|
| Registerstand aus dem Mitschnitt (02.12.) | Interrupt, aber nur 37 von 99 Makroblöcken, Inhalt falsch |
| Spur nachspielen, Startcode 4 Bytes | 97 von 99 Makroblöcken, alles Dekodierte bitgleich |
| Spur nachspielen, **Startcode 3 Bytes wie im Video** | **99/99, bitgleich** ✅ |

Die Slice-Länge `0x1034` (hier `0xb30`) gilt also ab dem Ende eines **3-Byte**-Startcodes; mit einem 4-Byte-
Startcode fehlt das letzte Byte und damit die letzten Makroblöcke. Eine Vermutung war falsch: Im Lesemodus
überspringt der Bitleser den Startcode **nicht** selbst (erstes Byte bleibt `0x00`).

**Nächste Schritte:** P-Bilder nachspielen (Referenzliste, mbinfo), dann die Spur auf verstandene Register
kürzen und die Tabelle aus der H.264-Norm selbst erzeugen – Grundlage für den eigenen V4L2-Treiber.

## 03.12. nachts: alle Register selbst berechnet – 720p 30/30 bitgleich

`vsp_forscher.py eigen VIDEO BREITE HOEHE SPUR` dekodiert ein ganzes Video ohne die Android-Bibliothek
**und ohne ihre Registerwerte**. SPS, PPS und Slice-Kopf werden selbst gelesen, alle Register daraus
berechnet (`slice_register`). Aus der privaten Spur kommt nur noch die Tabelle +0x3000 (72 Wörter,
in allen Bildern gleich).

| Prüfung | Ergebnis |
|---|---|
| Generator gegen 6 Spuren (176×144 mit 1/4/9 Slices, CRF, Deblocking, 720p) | 4940 Werte in 190 Slices, 0 Abweichungen |
| `eigen` gegen `nachspielen`, v_grund 176×144 | 10/10 Bilder byte-gleich |
| `eigen` gegen Android-Ausgabe, k720 1280×720 | **30/30 bitgleich** ✅ |

Erkenntnisse:

- **POC (Typ 2):** `POC = 2·(FrameNumOffset + frame_num)` (−1 für Nicht-Referenzbilder);
  FrameNumOffset wächst um MaxFrameNum = 2^log2_max_frame_num, wenn frame_num kleiner wird
  (Norm 8.2.1.3). Bei k720 läuft frame_num nach 15 über, die Bibliothek zählt POC 32, 34 … weiter ✅
- **Referenznummern in 0x1068:** frei wählbar (6 Bit, 0x3f = leer); die Bibliothek vergibt sie aus
  ihrem Pufferbestand neu, wenn ein Bild aus dem Speicher fällt. Wichtig ist nur, dass ein Bild seine
  Nummer behält, solange es Referenz ist, und dass die Plätze 0x2400/0x2500/0x2600 + 4·Nummer
  auf seine Puffer zeigen. Wir nehmen Bildnummer mod 63 ✅
- **Referenzplätze:** alle 64 Plätze schreiben (unbenutzte auf den Platzhalter).
- **Bitleser:** nach dem Umschalten in den Lesemodus `bsm_bereit` abwarten, dann erst NAL-Kopf +
  Slice-Kopf überspringen.
- Stolperfalle beim Test: `aus_hw/` enthält immer die Android-Ausgabe des **zuletzt** aufgezeichneten
  Videos (dort zuletzt k720) – ein Vergleich gegen falsche Referenzbilder sieht aus wie Müll (~5 %).

Offen: Tabelle +0x3000 aus der Norm erzeugen, dann ist die Spur ganz überflüssig; danach V4L2-Treiber.

## 03.12. nachts (2): Tabelle +0x3000 aus der Norm – Decoder komplett ohne Android

Die 72 Wörter bei +0x3000 sind die **coeff_token-Tabelle von CAVLC** (H.264 Tabelle 9-5). Jedes
Wort enthält 4 Bytes, jedes Byte ist `TrailingOnes << 6 | TotalCoeff` (0 = leer bzw. 0/0):

| Byte | nC-Bereich | Aufbau |
|---|---|---|
| 0 | nC ≥ 8 | feste 6-Bit-Codes, Platz = (TotalCoeff−1)·4 + TrailingOnes |
| 1 | 4 ≤ nC < 8 | VLC, gruppiert nach Zahl der führenden Nullen |
| 2 | 2 ≤ nC < 4 | ebenso |
| 3 | 0 ≤ nC < 2 | ebenso |

VLC-Gruppen: je Zahl führender Nullen liest die Hardware k Bits nach der ersten 1
(k = längster Code der Gruppe − Nullen − 1). Die Gruppe hat 2^k Plätze, kürzere Codes stehen
mehrfach darin, und sie beginnt auf einem Vielfachen von 2^k (dazwischen bleiben Lücken frei).

`cavlc_tabelle()` in `vsp_forscher.py` erzeugt die Tabelle aus den Codewörtern der Norm. Sie ist
gleich allen 90 aufgezeichneten Tabellen aus 6 Spuren.

| Prüfung | Ergebnis |
|---|---|
| k720 1280×720, 30 Bilder, **ohne Spur**: Register **und** Tabelle selbst berechnet | **30/30 bitgleich** ✅ |

Damit braucht der VSP-H.264-Decoder (Baseline/CAVLC, I und P) nichts mehr von Android.
Nächster Schritt: V4L2-Stateless-Treiber (`V4L2_PIX_FMT_H264_SLICE`).

## 03.–05.12.: V4L2-Stateless-Treiber `sprd-vsp-dec` (Kernel-Patches 0069, 0070) – läuft

Der Ablauf von `vsp_forscher.py eigen` als Kerneltreiber:
`drivers/media/platform/sprd/vsp/sprd-vsp-dec.c` (neben den Unisoc-Kameratreibern `camsys` und `isp`), Kconfig `VIDEO_SPRD_VSP`. Er bindet an
`sprd,ums9230-vsp` wie der Forschungstreiber `redmi_vsp_drv`; es darf immer nur einer geladen sein.

| Punkt | Umsetzung |
|---|---|
| Schnittstelle | V4L2 mem2mem, Request-API, `V4L2_PIX_FMT_H264_SLICE` → `NV12`, 16×16 bis 1920×1088 |
| Modus | slice-basiert (`DECODE_MODE_SLICE_BASED`), Annex-B-Startcode; mehrere Slices je Bild über `V4L2_BUF_FLAG_M2M_HOLD_CAPTURE_BUF` |
| Steuerungen | SPS, PPS, DECODE_PARAMS, SLICE_PARAMS; Profil Baseline/Constrained Baseline; CABAC, 8×8-Transformation, gewichtete Vorhersage, Halbbilder und Slice-Gruppen werden abgelehnt |
| Tabelle +0x3000 | beim Laden aus Norm-Tabelle 9-5 berechnet (in C gegen die aufgezeichnete Tabelle geprüft: 72/72) |
| Bitstrom | Slice wird in einen eigenen Puffer kopiert, dahinter `00 00 00 01` als Endmarke; NAL-Länge 0x1034 = BSM+0x38 nach der zweiten Suche (wie die Bibliothek) |
| Referenzen | Liste 0 aus `ref_pic_list0`; Platz *i* (0x2400/0x2500/0x2600) = *i*-ter Listeneintrag; Nummern in 0x1068 = Puffernummer des Capture-Puffers (höchstens 32 Puffer) |
| Makroblock-Puffer | je Capture-Puffer 128 Byte je Makroblock, vom Treiber angelegt |
| Energie | Runtime-PM mit 500 ms Nachlauf; nach jedem Einschalten einmal die Grundeinstellung (Nullblöcke) |
| Absicherung | Wachhund 1 s, Schutzzone am IOMMU-Fensterende wie im Forschungstreiber |

**Ergebnis 05.12.:** GStreamer 1.24 (`v4l2slh264dec`) mit k720 (1280×720, 30 Bilder):
**30/30 Bilder bitgleich** zur Android-Ausgabe ✅; `v4l2-compliance` 46/47.

Erkenntnisse aus dem ersten Lauf (Patch 0070):

- GStreamer setzt im Slice-Modus immer `PRED_WEIGHTS` (und `SCALING_MATRIX`, wenn der Strom eine
  hat); fehlt die Steuerung, wird die ganze Anfrage abgelehnt („Driver did not accept the bitstream
  parameters“). Beide sind jetzt angelegt, bei Baseline ungenutzt.
- `header_bit_size` zählt das NAL-Kopfbyte mit (GStreamer: `8 * header_bytes + header_size`,
  FFmpeg ebenso). Modulparameter `kopf_mit_nal` steht jetzt standardmäßig auf 1.

Offene Punkte:

- `v4l2-compliance`: 1 Fehler, noch nicht angesehen.
- Bilder mit mehreren Slices (v_slices4/9) über V4L2 noch nicht getestet.
- Mehr als 3 Referenzen (Listeneinträge 5+ in 0x106c…, POCs ab 0x120c) und eigene Listen-Umordnung
  sind aus dem Muster abgeleitet, aber noch nicht gegen die Bibliothek geprüft.
- POC 0x1050/54/58: bisher stets gleich; bei POC-Typ 0 mit getrennten Halbbild-POCs unbekannt.

Test: `werkzeuge/handy/redmi-vsp-v4l2-test.sh [VIDEO] [REFERENZ-ORDNER]` (GStreamer `v4l2slh264dec`).

## 05.12.: Mehrere Slices pro Bild, Software-Referenz, Grenze bei kleinen Slices

Unabhängige Referenz: `openh264dec` (GStreamer, plugins-bad). Gegenprobe k720: Software =
Android-Ausgabe 30/30, also bitgenau und als Referenz brauchbar.

| Video | Slices | Treiber (V4L2) | `eigen` | Bibliothek (`nachspielen`) | Software |
|---|---|---|---|---|---|
| k720 1280×720 | 1 | = Software 30/30 | = | = | Referenz |
| v_slices4 176×144 | 4 × 25 MB | = Software 10/10 ✅ | = | – | Referenz |
| v_slices9 176×144 | 9 × 12 MB | ≠ | ≠ | **= `eigen` 10/10**, ≠ Software | Referenz |

Bei v_slices9 macht schon die nachgespielte **Hersteller-Bibliothek** dieselben Fehler: ab Slice 1
ein Dreieck falscher Makroblöcke von rechts oben nach links unten (Intra-Vorhersage über eine
Slice-Grenze hinweg, Fortpflanzung über den Nachbarn „rechts oben“). Unser Ablauf ist also
richtig; das ist eine Grenze von VSP bzw. Bibliothek. Ein Slice pro Bild (Normalfall) und große
Slices sind bitgenau. Wo die Grenze genau liegt (Slice-Länge im Verhältnis zur Bildbreite?), ist
offen und ließe sich mit eigenen Testvideos eingrenzen.

Weitere Befunde dabei:

- Die Bibliothek schreibt die Tabelle +0x3000 nur beim ersten Slice eines Bildes; ob wir sie bei
  jedem Slice schreiben, ändert nichts (`VSP_TAB_EINMAL=1` in `eigen`).
- BSM+0x38 meldet auch bei kurzen Slices die richtige NAL-Länge (Patch 0071 rechnet sie trotzdem
  selbst aus; Modulparameter `protokoll=1` schreibt beide Werte je Slice ins Kernel-Protokoll).
- Slice-Kopflängen: GStreamer (`header_bit_size` − 8) und `eigen` gleich.
- `nachspielen VIDEO SPUR ANZAHL` spielt jetzt beliebig viele Slices nach (Ausgabe je Slice
  `/root/wiedergabe_NNN.nv12`).

## 13.12.: Grenze gefunden – Slices müssen am Zeilenanfang beginnen

Eigene Testvideos 176×144 (11 × 9 Makroblöcke), 10 Bilder, Baseline, je Video eine feste
Slice-Größe (`x264 slice-max-mbs`), erzeugt mit `werkzeuge/pc/vsp_slice_videos.sh`. Verglichen mit
`werkzeuge/handy/redmi-vsp-slice-grenze.sh`, `werkzeuge/pc/vsp_slice_gegenprobe.sh` und
`werkzeuge/pc/vsp_slice_bibliothek.sh` (Handy 2, Kernel `3815c63`, Treiber mit Patch 0071).

| Slice-Größe (MB) | 6 | 10 | 11 | 12 | 13 | 16 | 20 | 22 | 23 | 24 | 25 | 33 | 99 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Treiber = openh264 (von 10) | 0 | 0 | **10** | 0 | 0 | 0 | 0 | **10** | 0 | 0 | 0 | **10** | **10** |

Gegenproben:

| Video | Treiber = FFmpeg | openh264 = FFmpeg | Bibliothek live = FFmpeg | Treiber = Bibliothek |
|---|---|---|---|---|
| s12 | 0/10 | 10/10 | 0/10 | 9/10 |
| s22 | 10/10 | 10/10 | 10/10 | 10/10 |
| s25 | 0/10 | 10/10 | – | – |
| d12 (ohne Entblocken) | 0/10 | 10/10 | 0/10 | 9/10 |
| d25 (ohne Entblocken) | 0/10 | 10/10 | – | – |

Ergebnis:

- **Bitgleich nur, wenn jeder Slice am Anfang einer Makroblockzeile beginnt** (Slice-Größe ein
  Vielfaches der Bildbreite in MB, oder ein Slice je Bild). Die Länge der Slices spielt keine Rolle;
  die Vermutungen „kürzer als 2 Zeilen“ und „Beginn in Spalte 1“ sind widerlegt.
- Am Entblockungsfilter liegt es nicht (d12/d25 ohne Filter genauso falsch).
- openh264 stimmt mit FFmpeg überein und taugt als Referenz.
- **Die Hersteller-Bibliothek macht es live ebenso falsch** (nicht nur nachgespielt). Es ist also
  eine Grenze von VSP bzw. Bibliothek, kein Fehler unseres Treibers. Unser Treiber trifft die
  Bibliothek in 9 von 10 Bildern; das eine abweichende Bild ist noch nicht angesehen ❓.
- Die ersten falschen Makroblöcke liegen schon im Slice davor, immer in Spalte 0 ❓ – als schriebe
  der VSP den nächsten Slice ab Zeilenanfang statt ab seiner Spalte.
- Widerspruch zum 05.12.: v_slices4 war damals bitgleich. ❓ Vermutlich lagen dessen Slices doch
  auf Zeilengrenzen (x264 `slices=N` teilt nach Zeilen); die Angabe „4 × 25 MB“ war gerechnet,
  nicht gemessen.

Praktisch: Videos mit einem Slice je Bild oder zeilenweisen Slices (der Normalfall) dekodiert der
Treiber bitgenau. Für Slices mitten in einer Zeile soll der Treiber das erkennen und melden
(nächster Schritt), statt still falsche Bilder zu liefern.

### Patch 0072: Slices mitten in einer Zeile erkennen und melden

Beginnt ein Slice nicht am Anfang einer Makroblockzeile (`first_mb_in_slice % Breite ≠ 0`),
dekodiert der Treiber weiter, schreibt aber einmal eine Warnung ins Kernel-Protokoll und gibt das
fertige Bild als fehlerhaft zurück (`VB2_BUF_STATE_ERROR`, für Programme `V4L2_BUF_FLAG_ERROR`).

Test 13.12. (Handy 2): k720 weiter 30/30 ✅, s11/s22/s99 weiter 10/10 ✅, Warnung genau einmal ✅
(`Slice beginnt mitten in einer Makroblockzeile (MB 6, Breite 11) …`).

GStreamer 1.24 (`v4l2slh264dec`) gibt die markierten Bilder trotzdem aus, ohne Meldung: Es wertet
`V4L2_BUF_FLAG_ERROR` beim Abholen nicht aus (Quelle `gstv4l2decoder.c`, nur ein fehlgeschlagenes
`VIDIOC_DQBUF` gilt als Fehler). Das ist eine Lücke in GStreamer, nicht im Treiber. Nicht direkt
nachgemessen ist, dass die Markierung im Programm ankommt ❓ (kein Ftrace im Kernel); nach dem
Ablauf in `v4l2-mem2mem` muss sie es, weil GStreamer den letzten Slice eines Bildes ohne
`HOLD_CAPTURE_BUF` schickt.
