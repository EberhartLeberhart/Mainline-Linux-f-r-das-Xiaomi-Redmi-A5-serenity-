# Mobilfunk-Modem (LTE) des Redmi A5 – Stand der Untersuchung

Ziel: Das eingebaute LTE-Modem unter Mainline-Linux selbst starten und steuern (Ersatz-Internet).
Wie beim WCN: erst lesen und belegen, dann Schritt für Schritt starten. Regeln wie in STATUS.md.

**Keine Firmware, keine Dumps im Repo:** Hier stehen nur Namen, Adressen und Kennungen.

## Was im Chip steckt (aus FIRMWARE_ANALYSIS.md und Xiaomis Gerätebaum)

| Teil | Bedeutung | Gerätebaum |
|---|---|---|
| PUBCP / WTLCP | Modem-Kern(e): LTE/4G sowie 2G/3G (Sprache, SMS) | `modem@1` (`compatible = "unisoc,modem"`, `sprd,version = 2`, Alias `modem`) |
| pmsys | Stromspar-Hilfskern (`pm_sys.img`) | `modem@0` (Alias `pmsys`); läuft vermutlich schon ab Bootloader ❓ |
| sipc-lte | Nachrichtenweg AP ↔ Modem | `core@5`, Mailbox-Kanal 2, `sprd,smem-info = <0x8e000000 0x8e000000 0x900000>` |
| seth | Netzwerkschnittstellen des Modems | `seth0`–`seth13` = `/sipc-virt/core@5/channel@7…31` |

Steuerbits von `modem@1` (syscon-Phandles im Xiaomi-DT, aufgelöst 11.10.: `0x11` = **AON-APB** `0x64000000`,
`0x12` = **PMU-APB** `0x64020000` – dieselben Blöcke, die der WCN-Testtreiber schon nutzt):

| Name | syscon | Register | Maske | Adresse |
|---|---|---|---|---|
| shutdown | 0x12 | 0x330 | 0x2000000 | 0x64020330 |
| deepsleep | 0x12 | 0x818 | 0x02 | 0x64020818 |
| corereset | 0x11 | 0x174 | 0x400 | 0x64000174 |
| sysreset | 0x12 | 0xb98 | 0x800 | 0x64020b98 |
| getstatus | 0x11 | 0xff | 0x00 | – (ungültig) |
| dspreset | 0x12 | 0xb88 | 0x18 | 0x64020b88 |

Zusätzlich `sprd,decoup = "cproc-use-decoup"`. Bei `sprd,version = 2` stehen keine Ladeadressen im Gerätebaum;
unter Android lädt das Programm `modem_control` die Abbilder über den Treiber (Modul `sprd_modem_loader.ko`).

## Firmware-Abbilder (Stock-ROM A15.0.20.0.VGWMIXM, Ordner `images/`)

Geprüft 10.10. (am PC, nur gelesen):

| Datei | Größe | Anfang | `DHTB` irgendwo in der Datei |
|---|---|---|---|
| `l_modem.img` | 25 MB | `MECPV1.0` (Container, s. u.) | **0** |
| `l_ldsp.img` | 20 MB | `00 5A 5A 5A …` | **0** |
| `l_gdsp.img` | 10 MB | `.PSD88CS_S00.MSG` | **0** |
| `l_agdsp.img` | 6 MB | `SharkL5_AUDCP_2024Y_VER_5002 … AUDCP.SharkL6` (Audio-DSP) | **0** |
| `pm_sys.img` | 1 MB | – (enthält `GNSS_NAVCORE_VERSION`) | **0** |
| `qogirl6_pubcp_MHM_customer_nvitem.bin` | 875 KB | NV-Vorlage | – |
| `qogirl6_pubcp_MHM_customer_deltanv.bin` | 50 KB | Delta-NV | – |

**Keine Unisoc-Signatur (`DHTB`) gefunden** – wie bei `wcnmodem.bin`, die ohne trusty startet. Ob das Modem ohne
trusty-Freigabe läuft, zeigt erst ein Startversuch ❓.

Korrektur zu FIRMWARE_ANALYSIS.md: `l_gdsp` gehört nach dieser Tabelle zum **Modem** (lädt nach `0x89620000` im
Modem-Bereich), nicht zu GNSS. GNSS läuft auf dem WCN (`gnssmodem.bin`).

## Der MECP-Container (`l_modem.img`) = Ladeplan

Kopf `MECPV1.0`, danach Einträge zu je 0x30 Bytes: Name (16), u64 (immer 0), u64 Adresse, u64 Größe, u64 Art.

| Eintrag | Adresse | Größe | Art | Bedeutung |
|---|---|---|---|---|
| `sipc-mem` | `0x87800000` | 8 MB | – | sipc-Speicher (weicht vom Gerätebaum ab: dort `0x8e000000`, 9 MB ❓) |
| `cp-modem` | `0x89600000` | 73 MB | – | gesamter Modem-Speicher |
| *(Startcode bei Dateiversatz `0xD0`)* | – | – | – | ARM32-Code (Cache/MMU-Register), springt nach `0x8B001ACC` |
| `modem` | `0x8B000000` | 19,5 MB | 1 | Modem-Firmware |
| `cpcmdline` | `0x8AF20000` | 2 KB | 2 | Befehlszeile für das Modem |
| `deltanv` | `0x8AF30000` | 128 KB | 1 | NV-Daten (Partition `l_deltanv`) |
| `fixnv` | `0x8CEA0000` | 1 MB | 1 | NV-Daten (Partition `l_fixnv1/2`) |
| `runnv` | `0x8CFA0000` | 1,1 MB | 1 | NV-Daten (Partition `l_runtimenv1/2`) |
| `gdsp` | `0x89620000` | 4,25 MB | 1 | DSP (Partition `l_gdsp`) |
| `ldsp` | `0x89AA8000` | 11 MB | 1 | LTE-DSP (Partition `l_ldsp`) |
| `cp-mem` | `0x89600000` | 73 MB | – | wie `cp-modem` |
| `mini-dump` | `0x8D163B84` | 1 KB | – | Absturzinfo |

Vermutung: Art 1 = aus Partition laden, Art 2 = Text (Befehlszeile) ❓. Alle Ladeziele liegen im Bereich
`0x89600000–0x8DEFFFFF`.

**Speicher unter Mainline:** Der Gerätebaum (Patch 0001) reserviert schon `cp@89600000` (`0x4900000` = genau `cp-mem`)
und `sipc@8e000000` (`0x900000`). `0x87800000–0x87ffffff` (`sipc-mem` laut Container) ist **nicht** reserviert –
erst klären, ob das Modem diesen Bereich wirklich nutzt ❓.

## Der Kernel-Treiber (Realme `drivers/unisoc_platform/modem_loader/sprd_modem_loader.c`, 1 366 Zeilen)

Der Kernel-Teil ist **dünn**. Er legt je Modem ein Gerät an (`modem@0` → `pmsys`, sipc-Ziel PM_SYS;
`modem@1` → `modem`, sipc-Ziel PSCP) und bietet über ioctl nur an:
Ladeplan setzen/lesen (`MODEM_SET/GET_LOAD_INFO`), Schreib-/Lesebereich wählen, Speicher beschreiben (`write`),
Start/Stopp (`MODEM_START_CMD`/`MODEM_STOP_CMD`), Assert, Schlaf. **Das MECP-Format liest der Kernel nicht** – das macht
unter Android das (nicht freie) Programm `modem_control`: Es zerlegt `l_modem`, schreibt Firmware, DSPs, NV-Daten und
Befehlszeile an die Adressen aus der Tabelle und ruft dann START.

Startfolge (`soc_modem_start`), die Bits kommen aus `syscon0…5` (Format `<regmap register maske>`, „löschen“ = Bits auf 0):

1. shutdown löschen (`0x12`:`0x330` Maske `0x2000000`)
2. deepsleep löschen (`0x12`:`0x818` Maske `0x02`)
3. 50 ms warten
4. sysreset löschen (`0x12`:`0xb98` Maske `0x800`)
5. corereset löschen (`0x11`:`0x174` Maske `0x400`)
6. 50 ms warten

Stopp (`soc_modem_stop`) genau umgekehrt (setzen statt löschen). `getstatus` hat Register `0xff` = „ungültig“ und wird
übersprungen; `dspreset` (`0x12`:`0xb88` Maske `0x18`) nutzt der Kernel-Treiber nicht selbst.

Was `modem_control` außer dem Laden noch tut (Reihenfolge, Wartezeiten, ob `dspreset` geschaltet wird, was in
`cpcmdline` steht, Umgang mit `sipc-mem`), ist **nicht** in der Quelle. Spur: das Programm und seine `.rc`-Datei aus der
`vendor`-Partition lesen (nur Texte/Aufrufe, ohne es auszuführen) ❓.

## Android-Seite: `modem_control` (aus `vendor_a`, gelesen 11.10., nur Texte/Konfiguration)

Dienst: `/vendor/etc/init/modem_control.rc` startet `/vendor/bin/modem_control` als root ohne Parameter (`class core`).
Ladeplan steht in **`/vendor/etc/modem_cp_info.xml`** (Modem) und **`/vendor/etc/modem_sp_info.xml`** (pmsys).

**Modem (`cp`)**, Gerät `/dev/modem`, Quelle `/dev/block/by-name/`:
`modem_range` = `0x89600000`/`0x4900000` (= `cp@89600000` im DT), `all_range` = `0x87800000`/`0x7100000`
(bis `0x8E8FFFFF`, schließt `sipc@8e000000` ein – damit erklärt sich `sipc-mem 0x87800000` im MECP-Kopf als Anfang
dieses Gesamtbereichs, nicht als eigener sipc-Speicher ❓).

| Teil | Partition | Flag | Bedeutung der Flag-Bits (laut XML-Kommentar) |
|---|---|---|---|
| modem | `l_modem` | `0x201` | sec + modem |
| deltanv | `l_deltanv` | `0x202` | nv + modem |
| gdsp, ldsp | `l_gdsp`, `l_ldsp` | `0x401` | sec + modem-dsp |
| cdsp, warm | `l_cdsp`, `l_warm` | `0x401` | wie oben (gibt es auf dem A5 vermutlich nicht ❓) |
| cpcmdline | (erzeugt) | `0x808` | cmdline + other modem |
| fixnv, runnv | `l_fixnv`, `l_runtimenv` | `0x802` | nv + other modem |
| modem_bootcode | – | `0x104` | boot iram + modem head: **`0x65003400`, 0x1000 Bytes** |

Der Startcode aus dem MECP-Kopf (Dateiversatz `0xD0`, springt nach `0x8B001ACC`) gehört also nach **`0x65003400`**
(iRAM); der Modem-Kern beginnt dort.

**pmsys (`sp`)**, Gerät `/dev/pmsys`: `pm_sys` nach `0x88040000` (0x200000), Startcode **direkt im XML** (32 Wörter
Thumb-Code) nach `0x62010000` (pmsys-iRAM, `modem_range` `0x62010000`/`0x4e000`). Android startet pmsys **vor** dem
Modem und setzt danach `vendor.modem.sp-boot=1`. Unter Mainline liegt `0x88040000` im schon reservierten
`sp-ddr@88000000` (0x300000).

**Sicherheit:** `modem_control` ruft über `libkernelbootcp.trusty.so` (trusty-Dienst `com.android.trusty.kernelbootcp`,
`/dev/trusty-ipc-dev0`) zwei Dinge auf: `kernel_bootcp_verify_all` (Abbilder prüfen; es gibt die Meldung
„skip cp image verify!“) und **`kernel_bootcp_unlock_ddr`** (vermutlich Freigabe der DDR-Schutzwand `dmc_mpu` für den
Modem-Bereich). Mainline hat keinen trusty-IPC-Treiber. Ob das Modem ohne `unlock_ddr` an seinen Speicher kommt, ist
**die entscheidende offene Frage** ❓ (beim WCN war keine Freigabe nötig).

**`cpcmdline`** baut `modem_control` aus `/proc/cmdline` bzw. `/proc/bootconfig` zusammen: `modem=`, `calibration=`,
`lcd_id=`, `rfboard.id=`, `hw_ver…`, Bootmodus, `modemboot=reset` (nach Neustart des Modems),
`log_chan=sblock,…` (Adresse aus `sipc-virt/core@5/channel@5/base_addr`), Abschluss `cpcmdline=end`.
Unter Mainline reicht der Bootloader davon **nichts** an `/proc/cmdline` weiter (geprüft 11.10.: nur `kvm-arm.mode=none`
passt), `/proc/bootconfig` gibt es nicht (Kernel ohne `CONFIG_BOOT_CONFIG`) ❓.

**Nach dem Start:** `modem_control` wartet auf „Modem Alive“, setzt `sipa_dele_reset` (IPA-Einheit für den
Datenweg) und bedient Assert/Neustart. Laufzeit-Kanäle (`vendor/build.prop`):

| Eigenschaft | Gerät | Zweck |
|---|---|---|
| `ro.vendor.modem.tty` | `/dev/stty_lte*` | AT-Befehle (`stty_lte2` u. a.) |
| `ro.vendor.modem.eth` | `seth_lte*` | Datenschnittstellen |
| `ro.vendor.modem.nv` | `/dev/spipe_lte1` | NV-Dienst: Modem liest/schreibt NV zur Laufzeit ❓ |
| `ro.vendor.modem.assert` | `/dev/spipe_lte2` | Absturzmeldungen |
| `ro.vendor.modem.loop` | `/dev/spipe_lte0` | Prüfschleife |
| `ro.vendor.modem.log`/`diag` | `/dev/slog_lte`, `/dev/sdiag_lte` | Log/Diagnose |
| `ro.vendor.modem.tmctl` | `/dev/sprd_time_sync` | Zeitabgleich (`refnotify`) |

Nebenprogramme: `refnotify` (Uhrzeit AP ↔ Modem), `modem_ctrl_dbg` (Start/Stopp über `modem_control`),
`nvmerge` (NV-Zusammenführung bei Updates, für uns unwichtig).

## Messung am Handy: Stufe 0 (11.10., Mainline, `modem_starttest.ko`, nur lesen)

Kein Absturz – **der AP darf Modem-DDR, pmsys-DDR, sipc und beide iRAMs ohne trusty lesen.**

| Was | gelesen | Deutung |
|---|---|---|
| shutdown PMU `0x330` | `0x00010101` → Bit 25 = 0 | Modem nicht abgeschaltet ❓ |
| deepsleep PMU `0x818` | `0x00000004` → Bit 1 = 0 | |
| sysreset PMU `0xb98` | `0x00004000` → Bit 11 = 0 | |
| dspreset PMU `0xb88` | `0x00000018` → gesetzt | DSPs im Reset |
| corereset AON `0x174` | `0x00000000` → Bit 10 = 0 | Kern nicht im Reset ❓ |
| pmsys-iRAM `0x62010000` | 1024/1024 Wörter ≠ 0, ungeordnet | kein Startcode aus der XML → pmsys vermutlich **nicht** gestartet ❓ |
| Modem-iRAM `0x65003400` | AArch64-Befehle (`mov`, `ldr`, `bl`) | Code des AP (Bootloader/ATF?), **nicht** der ARM32-Startcode des Modems – vor dem Beschreiben klären, ob der AP diesen Bereich noch braucht ❓ |
| pmsys-DDR `0x88040000`, Modem-DDR `0x89600000` | gleiches Streifenmuster (`0000ffff`), 467/1024 ≠ 0 | gleicher Inhalt an verschiedenen Adressen → Rest eines Speichertests, **nichts geladen** |
| Firmware `0x8B000000`, sipc `0x8E000000` | gleiches (anderes) Streifenmuster, 472/1024 ≠ 0 | ebenso |
| `cpcmdline` `0x8AF20000` | leer | |

Die Steuerbits stehen also auf „laufen“, obwohl nichts geladen ist. Ob der Kern dabei wirklich Strom hat und
was er ausführt, ist offen ❓.

## Messung am Handy: Stufe 1 (11.10., Schreibtest)

Je 16 Wörter geschrieben, zurückgelesen, alter Inhalt wiederhergestellt – kein Absturz:

| Seite | Ergebnis |
|---|---|
| WCN `0x87700000` (Vergleich) | 16/16 übernommen |
| pmsys-DDR `0x882FF000` | 16/16 übernommen |
| Modem-DDR `0x8DEFF000` | 16/16 übernommen |
| sipc `0x8E8FF000` | 16/16 übernommen |

**Die Firewall ist unter Mainline offen: Der AP darf den Modem-Speicher ohne trusty beschreiben.**
`kernel_bootcp_unlock_ddr` ist also (in diesem Zustand nach dem Bootloader) nicht nötig. Ob der *Modem-Kern* selbst
ohne trusty an seinen Speicher kommt, zeigt erst der Startversuch ❓.

## Aufbau von `l_modem.img` und pmsys-Steuerung (11.10., am PC, nur Struktur gelesen)

- Datei 25 MB (`0x1900000`), Daten bis `0xD57600`, danach leer (Ende ebenfalls leer).
- Kopf: `MECPV1.0`, Einträge ab `0x10` und ab `0x1A0` (je 0x30 Bytes); erstes Feld überall 0 – **kein Dateiversatz**.
  Am Kopfende zusätzlich `cp-mem`, `mini-dump` (`0x8D163AFC`, 0x400), `smem` (`0x87800000`, 8 MB) und `ring`.
- Bei `0xD0`: Anzahl `0x31` (49 Wörter), danach der ARM32-Startcode für den Modem-iRAM `0x65003400`.
- **Ladeweg:** Die Datei wird ab Versatz 0 (mit Kopf) nach `0x8B000000` geladen – bei Dateiversatz `0x1ACC`
  (= Sprungziel `0x8B001ACC` des Startcodes) stehen ARM32-Befehle.
- pmsys (`modem@0`) hat nur **ein** gültiges Steuerbit: corereset = AON `0x8c` Bit 0 (alle anderen `0xff`).
- iRAM `0x6500xxxx` wird geteilt: `0x65003400` Modem-Startcode, `0x65009400` Audio-DSP, `0x6500a400` sipc von
  pmsys (pmsys-Sicht `0x2000a400`, `sipc-pmsys`, Mailbox-Kanal 6).

## Der trusty-Weg (Stand 11.10.)

Die Steuerregister von Modem und pmsys sind für den normalen Kernel gesperrt (Stufe 4). Android öffnet sie über den
trusty-Dienst `com.android.trusty.kernelbootcp`. Was dafür bekannt ist:

- trusty selbst läuft auch unter Mainline (lk lädt `tos` vor dem Kernel) und antwortet auf Fast-Calls
  (Stufe 5, 11.10.: „Unisoc TEE v2.1.1“); es fehlt nur der Kernel-Treiber für die Kanäle (trusty-ipc).
- Treiber: AOSP `drivers/trusty` (GPL; trusty-core, -ipc, -virtio, -irq). Header liegen in der Realme-Quelle
  (`include/linux/trusty/smcall.h`, `trusty_ipc.h`).
- Protokoll des Dienstes (Realme `sprdwcn/platform/wcn_ca_trusty.[ch]`, GPL): Nachricht = `u32 cmd` + Nutzdaten,
  Antwort `cmd | 1`. Befehle: `VERIFY_ALL` = 0, `UNLOCK_DDR` = 2, `VERIFY_VDSP` = 4, `VERIFY_WCN` = 6, `VERIFY_GPS` = 8.
  Nutzdaten je Abbild `struct KBC_IMAGE_S` {u64 Adresse, u32 Länge, u32 Abbildlänge, 64 Byte AVB-Fußzeile,
  32 Byte Partitionsname}. Das Format der Tabelle für `VERIFY_ALL` (Modem) steht nur in der closed
  `libkernelbootcp.trusty.so` ❓.
- trusty prüft die Abbilder gegen AVB (`vbmeta`); mit unveränderten Stock-Abbildern sollte das bestehen ❓.

## Der gangbare Weg: Androids `modem_control` im chroot (Recherche 11.10.)

Das Projekt **mu300-linux** (ZTE F50 / MU300, Unisoc T760 = UMS9620, naher Verwandter) hat das Modem unter
Mainline 6.18/7.2 ans Laufen gebracht – **ohne trusty-Kernel-Treiber und ohne das `VERIFY_ALL`-Format
nachzubauen**. Statt die Register-Firewall selbst zu öffnen, läuft Androids eigenes (signiertes) `modem_control`
in einem chroot und macht den trusty-Handshake regulär selbst. Quelle:
`github.com/dikeckaan/mu300-linux`, `docs/FINDINGS.md`.

Das deckt sich mit unseren Funden:
- Firewall-Freigabe macht `modem_control` über trusty (`kbc_verify_all_avb2()` → `SEC_KBC_START_CP()`).
- Der PM-Watchdog kappt ~290 s nach Boot den Strom (unser pmsys-Fund). `sprd-pmic-wdt` schaltet ihn über eine
  sipc-sbuf ab – der Kanal wird erst bereit, nachdem `modem_control` pm_sys neu geladen hat.
- `sprd_modem_loader` nimmt ioctls/writes nur an, wenn `current->comm == "modem_control"` ist (die Prüfung aus
  unseren Strings). Ein eigener Testtreiber reicht deshalb nie – die echte Binärdatei muss laufen.
- Modem-Speicher muss **nicht gecacht** abgebildet werden (unser WCN-Treiber macht schon WC).

**Benötigter Kernel-Stack (GPL, aus der Realme-Quelle zu portieren):**
`sprd_modem_loader`, SIPC/sbuf/smsg, Mailbox (Fix: Deliver-Thread beim Einreihen wecken, nicht auf IRQ warten),
nicht-gecachte Abbildung der geteilten Bereiche, `sprd-pmic-wdt`. **Kein** trusty-Treiber nötig.

**Userspace (aus der vendor-Partition, bleibt auf dem Handy):** `modem_control` direkt ausführen (wegen der
`comm`-Prüfung), dazu ein Mini-chroot mit bionic-Linker/Libs, `/dev/__properties__` von einem laufenden Android,
`/dev/block/by-name`-Links, ein `/proc/cmdline` mit `androidboot.slot_suffix=_a`, ein logdw-Socket. Danach
`cp_diskserver` (NV) und `refnotify`. Steuern per AT (`/dev/stty_lte*`, `AT+SFUN=…`), Daten über die IPA/`seth`-
bzw. `sipa_eth`-Schnittstelle.

**Offen bei mu300 (und damit auch bei uns zu erwarten):** Der AT-Kanal verstummt 20–60 s nach dem ersten Befehl;
Verdacht auf den `refnotify`-Zeitkanal. Also ein belastbarer Startpunkt, kein fertiges Rezept.

## 25.12.: Modem über trusty laden und freigeben (ohne `modem_control`)

Werkzeug `werkzeuge/handy/redmi-modem.py` (eigene Umsetzung, auf Handy 2 / Variante 6 getestet, **ohne SIM**):

| Befehl | Was es tut |
|---|---|
| `plan` | nur lesen: cpcmdline, MECP-Ladeplan, Fußzeilen, NV-Größen, reservierter Speicher, Prüftabelle |
| `laden` | Firmware, DSPs, cpcmdline, Startcode und NV 1:1 ins RAM, alles zurückgelesen (nur in erlaubte Fenster) |
| `zustand` | nur lesen: geladene Bereiche vs. Original, Steuerregister, trusty-Protokoll, fremde Blöcke |
| `starten` | trusty `UNLOCK_DDR` (Ladeart 2) → `laden` → trusty `VERIFY_ALL` |

**Erkenntnisse:**

- **cpcmdline** kommt vom Bootloader: Er schreibt alle Parameter nach `/chosen/bootargs` (unser Kernel ignoriert sie
  wegen `CMDLINE_FORCE=y`, lesbar bleiben sie). `modem_control` nimmt den Block von `modem=` bis einschließlich
  `cpcmdline=end` (Belege: einzige Meldungen `cmdline 'modem=' is not exist` / `'cpcmdline=end' is not exist`).
  Inhalt u. a. `ltemode=lcsfb rfboard.id=… rfhw.id=… crystal=6 pcbaconfig=… sku.name=…` – pro Handy verschieden.
- **Slot:** beide Handys laufen auf Slot `_b` (`sprdboot.slot_suffix`); Abbilder also aus `l_modem_b` usw.
- **NV-Format:** Kopf 0x200 Byte (`u32 0x4E56`, `u32 Länge`, `u32 Prüfsumme`, `u32 Version 0x65`), Daten ab 0x200,
  Prüfsumme = 16-Bit-Einerkomplement-Summe (wie IP). Ins RAM kommen nur die Daten (runtimenv-Länge `0x120000` = Fenster).
  Kopie 1 und 2 waren identisch. `deltanv` hat Abschnitte `hw_ver00`…`hw_ver06` (Text); die Modem-Firmware kennt
  `hw_ver`/`deltanv`/`rfboard` selbst – wir laden deltanv ganz (≈ 51 KB) ❓.
- **Speicher:** `sipc-mem 0x87800000` im MECP-Kopf ist nur die Untergrenze von `all_range`; Android reserviert dort
  nichts (`wcn-mem` = 8 MB). Kein Gerätebaum-Patch nötig.
- **trusty-Prüftabelle:** Einträge Modem/ldsp/gdsp je `Adresse, Länge = Abbildlänge = MECP-Fenster`, AVB-Fußzeile,
  Name `l_modem`/`l_ldsp`/`l_gdsp`. trusty prüft damit: `l_modem_avb_slot_verify result is OK`, danach ldsp und gdsp.
- **Freigabe:** `kbc_start_cp() enter MODEM_IMG` löst nacheinander (je 50 ms): shutdown (`0x330`: `3010101→1010101`),
  deepsleep (`0x818`: `86→84`), sysreset (`0xb98`: `4800→4000`), corereset (AON `0x174`: `400→0`) – genau die
  Startfolge des Kernel-Treibers. `SEC_KBC_START_CP ret = 0`, `SEC_PREPARE_FIREWALL_DATA ret = 0`. `dspreset` bleibt gesetzt.
- **Aber:** Der Kern führt danach offenbar **keinen Code** aus: geladene Bereiche unverändert, kein neuer Inhalt im
  73-MB-Bereich, SIPC-Speicher `0x8E000000` unberührt, kein neues rpmsg-Gerät.
- **Startcode** (49 Wörter, ARM32, Cortex-R): Caches/MPU aus, 3 MPU-Regionen (`0x80000000`/2 GB, `0`/2 GB, `0`/4 KB),
  MPU an (Caches bleiben aus!), `ldr pc` nach `0x8B001ACC` → dort Weiche nach `0x8B003DF8`. Kein Warten im Startcode.
  Da die Caches aus sind, wäre jeder Schreibzugriff der Firmware sofort im RAM sichtbar → Verdacht: Der Kern startet
  gar nicht bei unserem Startcode (Startadresse/Remap) ❓.

**Vorsicht:** Nach `starten` hängt ein Lesezugriff auf iRAM `0x65000000–0x650033FF` den AP-Kern auf; der Watchdog
startet das Handy neu (25.12., Handy 2; Selbstprüfung danach sauber). Diesen Bereich nicht lesen.
Bei `/dev/mem`-Zugriffen nur 16-Byte-ausgerichtet lesen/schreiben (Gerätespeicher, sonst Busfehler).

## 26.12.: Das Modem spricht 🎉

Mit **Ottos remoteproc-Treiber** (`drivers/remoteproc/sprd_modem.c`, `sprd,ums9230-modem`) **plus trusty** läuft die
Original-Firmware und antwortet über SIPC. Getestet auf Handy 2 (Variante 6), **ohne SIM, Funkteil aus (`CFUN: 0`)**.

**Warum es am 25.12. stumm blieb:** Der Modem-Knoten `/soc/modem@65003400` war `disabled` – damit gab es auf Linux-Seite
keinen SIPC-Partner auf Mailbox-Kanal 2, und der Cortex-R5 wartete im WFI (Takte der PUBCP-Peripherie aus,
`PCP_AON_EB = 0`). Mit aktivem Treiber: `PCP_AON_EB = 0xfdc`, SIPC-Kanäle entstehen, „Modem Alive“.

**Ottos Treiber** lädt den MECP-Kopf (Startcode nach `0x65003400`, Bereiche modem/deltanv/fixnv/runnv/gdsp/ldsp aus
Dateien in `/lib/firmware/sprd/`, cpcmdline nur Nullen), schaltet die Stromdomäne `pubcp` ein (löscht dabei auch
`AUTO_SHUTDOWN_EN`), löst `PUBCP_SOFT_RST` und corereset und startet den SIPC-Teil. Die gesperrten Steuerbits löst bei uns
trusty (`VERIFY_ALL` → `SEC_KBC_START_CP`).

**Einrichten (einmalig, Stand 27.12.):**

1. Kernel: Patch **0073** (`arm64: dts: sprd: serenity: enable the modem`, `&modem { status = "okay"; }`) und
   `CONFIG_SPRD_MODEM_REMOTEPROC=m` (in `kernel/redmi_a5_defconfig`). Wer nur das Modul nachbauen will:
   `make ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- M=drivers/remoteproc CONFIG_SPRD_MODEM_REMOTEPROC=m modules`,
   vermagic prüfen, `sprd_modem.ko` nach `/lib/modules/<version>/extra/`, `depmod -a`.
2. vendor_boot wie gewohnt: Hülle aus dem **neuen** Gerätebaum (`vendorboot_basis.sh <dtb> vendor_boot_basis.img` –
   die alte Hülle passt nicht mehr, das Rezept bricht dann ab), dann `vendorboot_rezept.sh`, dann
   `vendorboot_mit_ramdisk.sh` (Selbstprüfung). Handy 2 (Variante 6): `PANEL=c3z36 WCN=1 TRUSTY=1`.
   Gegenprobe 27.12.: Gerätebaum inhaltlich identisch mit dem per `fdtput` getesteten (0 Zeilen Unterschied),
   geflasht, Modem antwortet (`Modem Alive`, `OK`, `+CFUN: 0`).
   Ohne Neubau geht auch: `werkzeuge/pc/vendorboot_dt_aendern.sh vb_alt.img vb_modem.img /soc/modem@65003400 status okay`.
3. Automatisches Laden sperren (remoteproc startet sonst sofort, vor trusty):
   `echo "blacklist sprd_modem" > /etc/modprobe.d/redmi-modem.conf`

**Starten:** `python3 werkzeuge/handy/redmi-modem.py otto`

1. Firmware-Dateien nach `/lib/firmware/sprd/` – **1:1 aus den eigenen Partitionen, bleiben auf dem Handy**
   (Abbilder bis Ende vbmeta, fixnv/runtimenv nur Daten mit gültiger Prüfsumme, deltanv bis zum letzten belegten Byte)
2. trusty `UNLOCK_DDR` (Ladeart Modem)
3. `modprobe sprd_modem` → remoteproc `running`, 28 rpmsg-Kanäle
4. cpcmdline wie Android (Bootloader-Block aus `/chosen/bootargs`)
5. trusty `VERIFY_ALL` → `l_modem_avb_slot_verify result is OK`, `SEC_KBC_START_CP() ret = 0`

**Wichtig – `wach_halten`:** trusty bleibt bei `sleep 50ms` hängen, wenn die CPUs in den Tiefschlaf gehen (26.12.,
Handy 2, ohne Sensorhub-Dienst). `redmi-modem.py` schaltet deshalb bei jedem trusty-Aufruf cpuidle `state1+` kurz ab.

**Kanäle (rpmsg):** `lte_at0…5` (AT), `lte_nv`, `lte_time`, `lte_diag0`, `seth_lte0…13` (Daten), `imsbr_data/ctrl`.
AT-Kanal als Datei: `echo rpmsg_chrdev > …/remoteproc3:sipc.6.sbuf.lte_at0.0.0/driver_override` und an
`/sys/bus/rpmsg/drivers/rpmsg_chrdev/bind` binden → `/dev/rpmsg0`.

**Erste Antworten (nur Abfragen):**

```
(beim Öffnen)  Modem Alive
ATI        ->  +CME ERROR: 4          (Befehl nicht unterstützt)
AT         ->  OK
AT+CGMR    ->  Platform Version: MOCORTM_22B_W24.52.2_P16.3_Debug
               Project Version:  qogirl6_pubcp_MHM
               BASE Version:     4G_MODEM_22B_W24.52.2_P16.3
               HW Version:       qogirl6_modem
AT+CFUN?   ->  +CFUN: 0               (Funkteil aus)
```

**Regeln bleiben:** Firmware, NV und Kalibrierung unverändert; Funkteil bleibt aus (`CFUN` nicht ändern), bis das ein
eigener, bewusster Schritt ist; keine NV-Rückschreibung (`lte_nv` wird seit 1.1.2027 nur quittiert, nie geschrieben).

## 27.12.: Start als Dienst, und warum trusty manchmal hing

**Dienst** (Handy 2 getestet, dreimal Neustart): `redmi-modem.service` startet nach dem Sensorhub
`redmi-modem.sh starten` → `redmi-modem.py otto` → AT-Kanäle als **`/dev/modem-at0…5`** (feste Namen).
Etwa 30 s nach dem Dienststart fertig. Beim Herunterfahren hält `stoppen` das Modem über trusty an und stoppt
das remoteproc. Schalter `/etc/redmi/modem.conf` (`redmi-modem.sh an|aus|status`), Schutzmarke wie beim
Sensorhub (ein hängengebliebener Start sperrt den nächsten, bis `redmi-modem.sh an`).

`redmi-modem.py at BEFEHL…` lässt **nur Abfragen** durch (`AT`, `AT+CGMR`, alles mit `?`); `AT+CFUN=1` usw.
wird verweigert, 15-stellige Nummern (IMEI) werden maskiert.

**Einrichten:**
```
install -m 644 werkzeuge/handy/redmi-modem.py /usr/local/lib/redmi/
install -m 755 werkzeuge/handy/redmi-modem.sh werkzeuge/handy/redmi-sensorhub.sh /usr/local/sbin/
install -m 644 werkzeuge/handy/redmi-modem.service /etc/systemd/system/
install -m 644 werkzeuge/handy/redmi-modem-modprobe.conf /etc/modprobe.d/redmi-modem.conf
install -m 644 werkzeuge/handy/redmi-trusty-pm-modprobe.conf /etc/modprobe.d/redmi-trusty-pm.conf
install -m 644 kernel/trusty-test/trusty-pm.ko /lib/modules/$(uname -r)/extra/; depmod -a
install -m 644 werkzeuge/handy/modem.conf /etc/redmi/          # Schalter, Voreinstellung aus
install -m 644 werkzeuge/handy/10-redmi-wwan-aus.network /etc/systemd/network/   # wwan* bleibt unten
install -m 755 werkzeuge/handy/redmi-nvquittung.py /usr/local/lib/redmi/
install -m 644 werkzeuge/handy/redmi-nvquittung.service /etc/systemd/system/     # NV quittieren, nichts schreiben
systemctl enable redmi-nvquittung
install -m 755 werkzeuge/handy/redmi-zeitdienst.py /usr/local/lib/redmi/
install -m 644 werkzeuge/handy/redmi-zeitdienst.service /etc/systemd/system/     # Uhrzeit/Datum ans Modem
systemctl enable redmi-zeitdienst
install -m 644 werkzeuge/handy/77-redmi-mm-ignorieren.rules /etc/udev/rules.d/   # sprd-Kanäle nicht für ModemManager
systemctl mask ModemManager 2>/dev/null                         # vorerst gesperrt, siehe „ModemManager“ unten
# ModemManager installieren, ohne dass er sofort startet:
#   systemctl mask ModemManager; printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d; chmod 755 /usr/sbin/policy-rc.d
#   apt-get install -y --no-install-recommends modemmanager; rm /usr/sbin/policy-rc.d
systemctl daemon-reload; systemctl enable redmi-modem; redmi-modem.sh an
```
(Bis 27.12. mittags stand hier `redmi-kein-tiefschlaf.service`. Der ist durch `trusty-pm` ersetzt und seit 28.12.
aus dem Repo entfernt; wer ihn aktiviert hat: `systemctl disable redmi-kein-tiefschlaf;
rm /etc/systemd/system/redmi-kein-tiefschlaf.service`. `trusty-ipc.ko` neu bauen und einspielen – die alte Fassung
hat noch die PM-QoS-Sperre.)

**trusty hing zufällig in „sleep 50ms“** (etwa jeder 10.–20. Aufruf, Start oder Herunterfahren blieb stehen).
Gefunden über das Protokoll eines Hängers:

```
c0 kbc_start_cp() ... sleep 50ms start
c3 sleep end                         <- trustys Zeitgeber kam auf CPU 3 an, trusty laeuft dort weiter
c3 ... sleep 50ms start              <- und schlaeft dort wieder ein - fuer immer
```

**Ursache: der CPU-Tiefschlaf `cpu-pd`** (cpuidle state1; der Kern wird stromlos). Unisocs Android-Kernel fragt
trusty vor jedem Tiefschlaf (`SMC_FC_CPU_CAN_DOWN`), unser Kernel nicht – auf einem stromlos gewordenen Kern ist
trustys Zeitgeber verloren. Die Kerne schlafen ständig tief (hunderte Male in der ersten Minute).

| Versuch | Ergebnis |
|---|---|
| ohne alles | Dauertest (`redmi-modem.py trustytest`) hängt spätestens beim 11. Lauf |
| auf allen Kernen „anklopfen“ (NOP) | hilft nicht |
| `taskset -c 0` | 90 von 90, aber ein Start beim Hochfahren hing trotzdem (auf c3) |
| Unisocs `SMC_RESCHEDULE` (trusty nur über CPU 0/1) | schlechter, hängt beim 2. Lauf – verworfen |
| `cpu-pd` aus, bevor trusty geladen wird | 180 von 180 ohne `taskset`, drei Neustarts ok, Anhalten beim Herunterfahren ok |
| **`trusty-pm.ko` (wie Unisoc), Tiefschlaf an** | **60 von 60 ohne jede andere Abhilfe**, drei Neustarts ok |

Das deckt sich mit dem Befund vom November (SENSORHUB.md, „trusty-pm“), nur reicht `wach_halten` (Tiefschlaf
nur während einer Anfrage gesperrt) nicht: Der Schaden entsteht auch zwischen den Anfragen.

**Erste Abhilfe (mittags):** `redmi-kein-tiefschlaf.service` schaltete `cpu-pd` beim Start ab. Kostet Strom im
Leerlauf; bleibt nur als Notlösung im Repo und wird nicht mehr aktiviert.

**Die saubere Lösung (abends): `trusty-pm.ko`, gebaut nach Unisocs `trusty-pm.c`.** Vor jedem Tiefschlaf fragt
der Kern trusty (`SMC_FC_CPU_CAN_DOWN`). Antwortet trusty mit **0** („ich bin hier“), bleibt der Kern wach.
Der Versuch vom November hatte die Antwort andersherum gelesen.

| Test (Handy 2) | Ergebnis |
|---|---|
| nur zählen, Leerlauf | trusty antwortet immer `1` (darf schlafen) |
| Tiefschlaf an, **alle anderen Abhilfen aus**, `trustytest 60` | **60 von 60 ok**, 2278 Tiefschlafphasen, 254 × „resident“ abgefangen |
| drei Neustarts mit Sensorhub und Modem, Tiefschlaf an | alle ok, je etwa 180–220 Tiefschlafphasen in 5 s |

Damit spart das Handy im Leerlauf wieder Strom. Einzelheiten: kernel/trusty-test/README.md, „27.12. abends“.

**28.12.: Die alten Abhilfen sind raus.** `taskset -c 0` (Skripte), `wach_halten` und der Anklopfer
(`redmi-modem.py`), die PM-QoS-Sperre `wach_halten` in `trusty-ipc` und `redmi-kein-tiefschlaf.service` sind
entfernt; `trusty-pm` macht das allein. Statt der Abhilfen prüfen `redmi-modem.sh` und `redmi-sensorhub.sh` vor
dem ersten trusty-Aufruf, ob `trusty_pm` geladen ist, und brechen sonst mit einer klaren Meldung ab.
Neustarts danach (Handy 2): Modem dreimal ok, trusty nie hängen geblieben. Beim dritten Start blieb der
**Sensorhub** stumm – das ist ein eigener, seltener Fehler des M4 (SENSORHUB.md, „Der M4 bleibt manchmal stumm“).
`trustytest N` gibt es weiter als Dauertest (vorher Modem anhalten, er schickt `UNLOCK_DDR`).

Dank: Das Vorgehen deckt sich mit dem unabhängigen Bring-up auf dem TECNO Spark Go 1 (KL4, ebenfalls UMS9230,
`KSN2redawew/mainline-KL4`) – dort mit den WWAN-Modulen (`/dev/wwan0at0`, `wwan0…13`), dem nächsten Schritt hier.

## 31.12.: Das Modem als WWAN-Gerät, und wer unter Android `lte_nv`/`lte_time` bedient

**WWAN:** Ottos Baum hat einen erweiterten `rpmsg_wwan_ctrl` (`drivers/net/wwan/`) mit Unisoc-Anschlusstypen
(`WWAN_PORT_SPRDNV`, `…SPRDDIAG`, `…SPRDTIME`). Er bindet sich über den Gerätebaum (`sprd,spipe-at`, `-nv`,
`-time`, `-diag`) beim Modemstart selbst an die Kanäle und reicht nur durch – er antwortet nichts selbst.
Mit `CONFIG_RPMSG_WWAN_CTRL=m` (neu in der defconfig) sieht Linux das Modem wie jedes andere WWAN-Modem:

```
/sys/class/wwan: wwan0  wwan0at0 … wwan0at5  wwan0sprdnv0  wwan0sprdtime0  wwan0sprddiag0
AT -> OK    AT+CFUN? -> +CFUN: 0    (ATI -> +CME ERROR: 4, kennt dieses Modem nicht)
```

`redmi-modem.sh` verknüpft `/dev/modem-atN` → `/dev/wwan0atN`; ohne WWAN-Treiber bleibt der alte Weg über
`rpmsg_char`. Nach Neustart getestet (Handy 2). **ModemManager bleibt vorerst gesperrt**
(`systemctl mask ModemManager`): Er würde das Modem sofort übernehmen und dabei CFUN verstellen. Das kommt erst
als bewusster eigener Schritt. Im Baum liegt auch schon `rpmsg_wwan_net.c` (Datenkanäle, wie beim KL4) – für später.

Zum Bauen nur dieser Module gegen einen laufenden Kernel muss der Versionsname stimmen (`modinfo -F vermagic`);
`modules_prepare` bildet ihn neu aus dem git-Stand des Baums.

**Mitgehört (nur gelesen, nichts gesendet):**

| Kanal | Inhalt |
|---|---|
| `lte_nv` | 6 264 Bytes, Kennung `VNMR`, danach eine Liste von Versätzen (`0x1fc00`, `0x200d4`, …) im Bereich **runnv** – das Modem will geändertes Laufzeit-NV gespeichert haben |
| `lte_time` | 28 Bytes, sieben Zahlen (`3, 8, 10, 12, 0x4c0, 4, 8`), Bedeutung offen |
| `lte_diag0` | nichts |

**Wer das unter Android bedient** (Texte aus `vendor_a`, nur gelesen, privat):
- `cp_diskserver` („nvitemd“): Pakete mit Kennung, Kopf, Gruppe/Unternummer/Größe; schreibt geänderte Teile
  nach `runtimenv1`/`runtimenv2` bzw. `fixnv1`/`fixnv2` (je mit Prüfsumme) und antwortet dem Modem. Die `.rc`
  startet ihn nur im Kalibrier-/Werkstest-Modus; im Alltag startet ihn `modem_control` selbst
  („control nvitemd! isStart“, `ctl.start vendor.cp_diskserver`). **Android schreibt Laufzeit-NV also zurück.**
- `refnotify` (`/dev/spipe_lte8` = unser `lte_time`): Zeit vom AP ans Modem, Zeitzone vom Netz, Geräteinfos;
  das Modem kann darüber sogar einen Neustart des AP anfordern.

**Unser Weg:** NV wird **nicht** zurückgeschrieben (bewusste Abweichung von Android). Das Modem startet dann
jedes Mal mit dem Original-NV, als wäre vor dem Speichern der Akku leer gewesen. Ob es ohne Antwort irgendwo
hängen bleibt, ist offen. Vor dem Funkteil klären: Antwortformat von `cp_diskserver` (eine Bestätigung ohne
Schreiben?) und `refnotify` (Uhrzeit liefern).

## 1.1.2027: Die Datenkanäle als Netzwerkgeräte

Ottos `rpmsg_wwan_net` (`drivers/net/wwan/rpmsg_wwan_net.c`, 132 Zeilen, `CONFIG_RPMSG_WWAN_NET=m`, neu in der
defconfig) bindet sich über den Gerätebaum (`sprd,seth`) an die 14 Datenkanäle und legt je ein
Raw-IP-Netzwerkgerät an. Er sendet nur, wenn Linux ein Paket über eine **aktive** Schnittstelle verschickt;
beim Laden schickt er nichts. Er wird beim Modemstart automatisch geladen.

```
wwan0 -> seth_lte0  …  wwan13 -> seth_lte13      alle DOWN, networkd: unmanaged
```

(Nicht verwechseln: das WWAN-Gerät `/sys/class/wwan/wwan0` mit den AT-Anschlüssen ist ein anderer Namensraum.)

`systemd-networkd` läuft auf dem Handy. Damit keine Platzhalter-Regel die Geräte hochfährt und Pakete schickt,
sperrt `10-redmi-wwan-aus.network` alle `wwan*` (`Unmanaged=yes`). Handy 2 nach Neustart: Modul geladen,
14 Geräte, keines oben, Sensorhub und Modem ok.

Zum Bauen nur dieses Moduls ohne den Versionsnamen zu verschieben (kein `modules_prepare`):
`make ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- M=drivers/net/wwan CONFIG_RPMSG_WWAN_NET=m modules`.

## 1.1.2027: NV-Wünsche quittieren, ohne zu schreiben

Aus `cp_diskserver` gelesen (Maschinencode, nur zur Interoperabilität; nichts davon im Repo):

- **Paket** = 20 Bytes Kopf (Kennung `VNMR`, 0, Gruppe, Teilnummer, Länge) + Daten. Eine Gruppe beginnt mit
  Teilnummer 0, jedes weitere Paket zählt eins hoch.
- Im Datenstrom stehen **Einträge** zu 20 Bytes: Typ 0 = Anfang (Startnummer, Bereich), Typ 1 = Daten (ab Sektor,
  Anzahl Sektoren zu 512 Bytes, danach die Rohdaten), Typ 2 = Schluss. Die Nummern laufen lückenlos.
- **Antwort** = 36 Bytes: Kopf des letzten Pakets mit Länge 1 + Statusbyte (1 = weiter bzw. gespeichert,
  0 = Fehler). Sie kommt, wenn ein Paket mitten in einem Eintrag endet, am Schluss und bei Fehlern.

Ohne Antwort fängt das Modem alle 10–12 s mit einer neuen Gruppe von vorn an. **`redmi-nvquittung.py`** spielt
den Protokoll-Teil nach, **verwirft die Daten** und antwortet wie das Original. Es öffnet nur
`/dev/wwan0sprdnv0`, kein Blockgerät, keine Partition – einen Schreibweg gibt es nicht. Protokolliert wird nur,
welche Stellen das Modem speichern wollte. Handy 2, nach Neustart als Dienst:

```
Schluss: Bereich 2 wollte 3 Stuecke speichern: 0x400+0x200, 0x10000+0x200, 0x21200+0x200
-> NICHTS geschrieben, quittiert
```

Danach keine neuen Versuche mehr; `AT` → `OK`, `AT+CFUN?` → 0. Die NV-Partitionen bleiben unverändert, das Modem
startet jedes Mal mit dem Original. `redmi-nvquittung.py lauschen 30` zeigt nur, was beantwortet würde.
`redmi-nvquittung.service` läuft nach dem Modem-Dienst; ist das Modem aus, beendet er sich still.

## 2.1.2027: Das Modem bekommt Uhrzeit und Datum

Aus `refnotify` gelesen (nur zur Interoperabilität): Nachrichten auf `lte_time` (`/dev/wwan0sprdtime0`) haben
8 Bytes Kopf (Typ, Gesamtlänge) und danach Nutzdaten. Das Modem schickt **einmal kurz nach dem Start** drei:

| Typ | Bedeutung | Antwort (wie `refnotify`) |
|---|---|---|
| 3 | Uhrzeit? | 12 Bytes: 3, 12, Sekunde, Minute, Stunde, Zeitzone |
| 10 | Laufzeitzähler des Modems | keine (Android reicht ihn nur an lokale Programme weiter) |
| 4 | Datum? | 14 Bytes: 4, 14, Tag, Monat 1–12, Jahr (u16), Wochentag (0 = Sonntag), Zeitzone |

Android nimmt `/dev/rtc0` (UTC), die Zeitzone kommt aus `persist.vendor.sys.modemtz` (meist leer → 0).
Über denselben Kanal kann das Modem auch einen **Neustart des AP** verlangen (Typ 5 und 8) – bei uns wird das
**nur protokolliert, nie ausgeführt**.

`redmi-zeitdienst.py` beantwortet Typ 3 und 4 mit der Systemzeit in UTC, Zeitzone 0 (`lauschen [s]` zeigt nur).
Als Dienst nach Neustart (Handy 2):

```
Modem: Typ 3 (Uhrzeit)          Antwort 030000000c0000002f1c1700   (23:28:47 UTC)
Modem: Typ 10 (Laufzeitzaehler) Daten be040000
Modem: Typ 4 (Datum)            Antwort 040000000e0000000101eb070500   (1.1.2027, Freitag)
```

Danach `AT` → `OK`, `AT+CFUN?` → 0. Zusammen mit der NV-Quittung bekommt das Modem damit alles, was es unter
Android vom AP erwartet. Die Uhr des Handys muss dafür stimmen (Handy 2: stimmte auf die Sekunde).

## 2.1.2027: ModemManager erkennt das Modem

ModemManager 1.23.4 (Ubuntu 24.04), installiert mit `systemctl mask` und einer vorübergehenden `policy-rc.d`,
damit er nicht von selbst startet. Test von Hand: `ModemManager --debug` für 70 s, ohne „Enable“, SIM draußen.

**1. Lauf – Problem:** ModemManager hielt die Unisoc-Kanäle `wwan0sprdnv0`, `wwan0sprdtime0` und
`wwan0sprddiag0` für AT-Anschlüsse und schickte `AT^SQPORT?` und alle 3 s `AT` hinein. Weil sie nie als AT
antworten, wurde er mit dem Untersuchen nicht fertig und legte kein Modem an. Das Modem antwortete danach normal.
**Abhilfe:** `77-redmi-mm-ignorieren.rules` setzt für `wwan*sprd*` `ID_MM_PORT_IGNORE=1`.

**2. Lauf – erkannt:**

```
Modem/0 [Spreadtrum Communication CO.] V1.0.1-B7, plugin generic, primary port wwan0at4
ports: wwan0at0…5 (at), wwan0sprddiag0/nv0/time0 (ignored)
state: failed (sim-missing)   power state: off
```

In die sprd-Kanäle geschrieben: 0. **CFUN-Befehle: 0** – nur `AT+CFUN?` (→ 0). Sonst nur Einstellungen für die
eigene Verbindung (`ATE0`, `ATV1`, `AT+CMEE=1`, `AT&C1`, `AT+CSCS="UCS2"`) und Abfragen (`AT+CGMI/CGMM/CGMR/CGSN`,
`AT+GCAP` → `+CGSM`, `AT+CGDCONT=?` → 11 Profile IPv4/IPv6, `AT+CPIN?` → `+CME ERROR: 10` = keine SIM,
`AT+CLCK`-Abfragen). Ohne SIM bleibt ModemManager bei „failed“ stehen und schaltet nichts.

**ModemManager bleibt vorerst gesperrt.** Mit SIM liefe er bis „disabled“ weiter und dürfte dabei laut Doku den
Flugmodus (`CFUN=4`, Funk aus) setzen; Funk an (`CFUN=1`) kommt erst mit „Enable“ (`mmcli -m 0 -e`). Das ist der
nächste bewusste Schritt, zusammen mit der SIM. Von Hand testen (IMEI maskieren!):
`udevadm trigger --action=add --subsystem-match=wwan; timeout 70 /usr/sbin/ModemManager --debug`, daneben
`mmcli -m any`.

## 2.1.2027: SIM entsperrt – ohne Funk

SIM bei ausgeschaltetem Handy eingelegt (Achtung: mit Ladekabel startet das Handy nach `poweroff` sofort neu –
vorher abziehen). Das Modem startet wie immer in `CFUN=0`, und **die SIM ist schon dort ansprechbar**:
`AT+CPIN?` → `SIM PIN`, Versuchszähler über `AT+CPINR="SIM PIN"` → `SIM PIN,3,3` (ohne Argument und `AT+CPINR?`
→ Fehler). Der Flugmodus (`CFUN=4`) ist für die PIN also nicht nötig.

Neues Werkzeug **`redmi-modem.py pin`** (Aufruf mit `ssh -t`):

- prüft `AT+CPIN?` – bei `READY` nichts zu tun, bei `PUK` verweigert es;
- zeigt die verbleibenden Versuche und **sendet nicht, wenn nur noch einer übrig ist**;
- fragt die PIN verdeckt ab (`getpass`), prüft 4–8 Ziffern, schaltet vorher das Echo ab (`ATE0`) und zeigt
  nur `OK`/Fehlercode – die PIN erscheint nirgends, auch nicht in Logs. Genau ein Versuch pro Aufruf.

Ergebnis: `PIN gesendet -> OK`, `+CPIN: READY`, Zähler wieder `3,3`, **`CFUN: 0` die ganze Zeit**.
Nach jedem Neustart will die SIM die PIN erneut (normal).

Außerdem: `redmi-modem.py flugmodus` / `minimal` setzen `CFUN=4` bzw. `0` (Funk bleibt in beiden aus); Funk an
gibt es im Werkzeug absichtlich nicht. Die Maskierung erfasst jetzt jede Ziffernfolge ab 10 Stellen (IMEI, IMSI,
ICCID, Rufnummern).

Erste Blicke auf die SIM, ohne Funk: SMS-Speicher `+CPMS: "SM",0,10,…` (leer, 10 Plätze), `+CMGF: 0` (PDU-Modus),
SMS-Zentrale hinterlegt (`AT+CSCA?`, UCS2-Hex).

## Offen / nächste Schritte

1. ~~Dateiversatz der `modem`-Daten~~ ✅ 11.10.: ganze Datei ab 0 nach `0x8B000000` (s. o.).
2. ~~Treiber `unisoc,modem` (v2) und `modem_control` lesen~~ ✅ (s. o.). Offen: Werte für `cpcmdline` (was der Bootloader
   unter Android übergibt), DDR-Freigabe ohne trusty, NV-Dienst auf `spipe_lte1`.
3. ~~Phandles `0x11`/`0x12` auflösen~~ ✅ 11.10.: AON-APB / PMU-APB (s. o.).
4. Stufenweiser Testtreiber `kernel/modem-test/modem_starttest.c` (wie beim WCN): Stufe 0 = lesen ✅ 11.10.
   (s. o.), Stufe 1 = Schreibtest ✅ 11.10. Stufe 2 = pmsys starten (Startcode aus `modem_sp_info.xml` per
   `werkzeuge/analyse/pmsys_bootcode.py`, erste zwei Wörter = SP und Reset-Vektor eines Cortex-M). 11.10. 1. Versuch:
   pm_sys und Startcode geschrieben und verglichen ✅, aber direktes Schreiben auf AON `0x8c` wirkungslos
   (`0x1 -> 0x1`), pmsys also nicht losgelassen; Mailbox-Zähler 0. 2. Versuch über CLR-Spiegel `+0x2000`:
   ebenfalls `0x1 -> 0x1`. Die Spiegel funktionieren sonst (WCN, AON `0x234c`) → Vermutung: **Register-Firewall**
   (lk `tzfw`, trusty `TA_FIREWALL_CLR`/`SEC_KBC_START_CP` geben das Bit erst nach der Prüfung frei) ❓.
   Stufe 4 = Schreibprobe aller Steuerbits ✅ 11.10.: **nur `dspreset` schaltbar** – shutdown, deepsleep, sysreset,
   corereset (Modem) und pmsys-corereset sind **gesperrt** (SET/CLR ohne Wirkung). Damit ist klar: Modem und pmsys
   lassen sich vom normalen Kernel nicht loslassen, solange trusty die Register-Firewall nicht öffnet.
   Stufe 5 = trusty fragen ✅ 11.10.: **trusty antwortet dem Mainline-Kernel** (SMC `0xbc00000a`):
   „Unisoc TEE v2.1.1, qogirl6, Built: 01:20:24 Nov 28 2024, 921a4247“. Danach Speicher/Firmware → Kern loslassen → sipc core@5.
5. NV-Daten: enthalten u. a. Kalibrierung und Gerätekennungen; sie bleiben auf dem Handy und gehören nicht ins Repo.
6. **Empfohlener Weg (s. o.):** GPL-Treiberstack portieren und Androids `modem_control` im chroot nutzen, statt
   trusty selbst nachzubauen. Die gesperrten Steuerbits (Stufe 4) löst dann `modem_control` über trusty.
7. 25.12.: Laden und Freigabe über trusty funktionieren ohne `modem_control` (s. o.). Offen: Warum läuft der Kern
   nach der Freigabe nicht los? Kandidaten: Startadresse/Remap des Kerns (wo liegt für ihn Adresse 0?), ein Schritt,
   den Android vorher macht (z. B. über `/dev/modem`, Reihenfolge pmsys/Modem, `dspreset`) ❓.
8. 26.12.: ✅ Modem läuft und antwortet (s. o.). 27.12.: ✅ Gerätebaum-Patch 0073 und Modul in der Config.
   27.12.: ✅ Start als Dienst, trusty-Hänger behoben – sauber mit `trusty-pm.ko`, Tiefschlaf bleibt an.
   28.12.: ✅ alte Abhilfen (`taskset`, `wach_halten`, Anklopfer) entfernt.
   31.12.: ✅ WWAN-Gerät (`/dev/wwan0at0…5`), `lte_nv`/`lte_time` mitgehört und ihre Android-Dienste gelesen.
   1.1.2027: ✅ `seth_lte0…13` als Netzwerkgeräte `wwan0…13` (unten, von networkd ausgenommen).
   1.1.2027: ✅ `lte_nv` wird quittiert, ohne zu schreiben (`redmi-nvquittung`).
   2.1.2027: ✅ `lte_time` beantwortet (`redmi-zeitdienst`).
   2.1.2027: ✅ ModemManager erkennt das Modem (von Hand, ohne SIM; sprd-Kanäle per udev ausgenommen).
   2.1.2027: ✅ SIM bei `CFUN=0` entsperrt (`redmi-modem.py pin`).
   Offen: ModemManager freigeben und Funk an (`CFUN=1`) – bewusst, eigene Entscheidung; PIN-Fenster am Desktop,
   Test auf Handy 1.

