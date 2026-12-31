# trusty-test – Etappe 1: trusty-Grundtreiber

Portierung von Unisocs trusty-Kerntreiber (`trusty-core.c`, `trusty-mem.c`, Google/Unisoc, GPL v2,
Quelle: mer-hybris/s19mps-kernel `drivers/trusty`) auf Kernel 7.1, zunächst als einzelnes Testmodul.

Änderungen gegenüber dem Original:
- `asm/compiler.h` und die Unisoc-Tracepoints entfernt (gibt es in 7.1 nicht)
- `remove` liefert in 7.1 `void`
- Prüfung auf fehlgeschlagenes `kmalloc` ergänzt
- Testbetrieb ohne Gerätebaum-Knoten: Ist kein `sprd,trusty-smc-v1`-Knoten da, legt das Modul selbst
  ein Gerät an; Unterknoten (irq, log, virtio) gibt es dann noch nicht
- Meldet trusty einen Absturz, gibt es nur eine Warnung statt `panic()` des ganzen Handys

Was das Modul beim Laden tut: nur **Fast-Calls** (Versionstext lesen, API-Version aushandeln).
Keine Standard-Calls, kein gemeinsamer Speicher, keine Dienste.

Bauen (gegen den Kernelbaum, der auf dem Testhandy läuft):

    make KDIR=~/ums9230-linux

Erwartet im `dmesg`:

    sprd-trusty-core: ... trusty version: Unisoc TEE v2.1.1 ...
    sprd-trusty-core: ... selected api version: 3 (requested 3)

## Etappe 2: Interrupts und Log

Neu: `trusty-irq.c` und `trusty-log.c` (gleiche Quelle, GPL v2). Anpassungen an 7.1: `remove` liefert
`void`, `vm_map_ram()` ohne Schutzbits, `panic_notifier_list` aus `linux/panic_notifier.h`.

Braucht den Knoten `/trusty` mit `irq` und `log` im Geraetebaum: `TRUSTY=1` in
`werkzeuge/pc/vendorboot_rezept.sh` (seit 24.11. im Repo).
Mit Knoten probt `trusty.ko` ueber den Geraetebaum und legt die Unterknoten an; `trusty-irq` fragt trusty,
welche Interrupts es braucht, `trusty-log` teilt trusty einen Speicherbereich fuer seine Meldungen zu.
Ab hier gibt es zum ersten Mal Standard-Calls (trusty rechnet auf einem Linux-Kern).

## Ergebnis (24.11., Handy 2, Kernel `g3815c63dc8c1`, vendor_boot mit `PANEL=c3z36 WCN=1 TRUSTY=1`)

| Schritt | Ergebnis |
|---|---|
| `trusty.ko` | „Unisoc TEE v2.1.1, qogirl6, Built: 01:20:24 Nov 28 2024, 921a4247“, API-Version **2** (trusty kann 3 nicht) |
| Bindung | `sprd-trusty-core` → `trusty`, `sprd-trusty-irq` → `trusty:irq`, `sprd-trusty-log` → `trusty:log` |
| `trusty-irq` | trusty fordert **SGI 13** an (per-CPU, `GICv3 13 Edge trusty`), einmal ausgelöst; Linux nutzt nur SGI 0–7 |
| `trusty-log` | Log-Version und Anmeldung des gemeinsamen Speichers (Standard-Calls) ohne Fehler; `trusty_loglevel` 2, `trusty_console` 0, `trusty_logsize` 0x4000 |
| Stabilität | Handy läuft weiter, keine Warnungen |

Das Log bleibt bei Stufe 2 ruhig, solange trusty nichts zu melden hat.

## Etappe 3: virtio und IPC

Neu: `trusty-virtio.c` und `trusty-ipc.c` (gleiche Quelle, GPL v2; `trusty-virtio.c` hat dort keinen
Dateikopf, nur `MODULE_LICENSE("GPL v2")`), dazu `include/linux/trusty/trusty_ipc.h`.
Braucht zusätzlich den Knoten `/trusty/virtio` (`TRUSTY=1` im Rezept, seit Etappe 3).

Anpassungen an 7.1:
- `find_vqs()` bekommt die Namen und Rückrufe jetzt gesammelt als `struct virtqueue_info`
- `remove` liefert `void`, `class_create()` ohne Modulzeiger
- **virtio-ID:** trusty meldet seinen IPC-Kanal mit ID 13. Die ist in Mainline vergeben (Speicher-Ballon,
  bei uns fest eingebaut), der Ballon-Treiber würde sich das Gerät schnappen. `trusty-virtio` meldet das
  Gerät deshalb unter der privaten ID `0x7a5e` an, `trusty-ipc` bindet nur daran
- **Absturz behoben:** trusty kann schon während des Anlegens der Ringe einen Interrupt schicken; dann
  stieß `check_all_vqs()` auf einen noch leeren Ring (`vring_interrupt+0x0`). Jetzt wird der Ring erst
  vollständig gebaut und dann veröffentlicht (`WRITE_ONCE`), leere Ringe werden übersprungen

**Ladereihenfolge ist wichtig:** `trusty-ipc` **vor** `trusty-virtio` laden. trusty liest den Zustand
„Treiber bereit“ nur einmal, beim Start der Kanäle. Kommt `trusty-ipc` erst danach, bleibt der Kanal
offline und es entsteht keine Gerätedatei.

    for m in trusty trusty-irq trusty-log trusty-ipc trusty-virtio; do insmod $m.ko; done

## Ergebnis Etappe 3 (24.11., Handy 2, gleicher Kernel, vendor_boot mit `/trusty/virtio`)

| Schritt | Ergebnis |
|---|---|
| `trusty-virtio` | trusty liefert die Kanalbeschreibung, nimmt unseren gemeinsamen Speicher an (eigene Logzeile `sm_decode_ns_memory_attr ... mair=0xff, sharable=0x3`) |
| Ringe | zwei Ringe mit je 64 Einträgen (`notifyid 1` und `2`) |
| Kanal | `sprd-trusty-ipc virtio0: is online` |
| Gerätedatei | `/dev/trusty-ipc-dev0` (Zeichengerät 235,0) |
| Stabilität | kein Absturz, Handy läuft weiter |

Falsche Reihenfolge (zuerst `trusty-virtio`): Ringe werden angelegt, aber kein „is online“ und keine Gerätedatei.

## Etappe 4: `kernelbootcp` und Sensorhub-Start (25.–27.11.)

**Wachhalten während trusty arbeitet (`trusty-ipc.c`):** trusty legt bei manchen Anfragen eine Pause ein
(`kernelbootcp`: „sleep 50ms“). Sein Zeitgeber läuft auf einem CPU-Kern, und der Tiefschlaf `cpu-pd-lit`
schaltet den Kern ab – trusty wacht dann nie wieder auf. Unisocs Android-Kernel fragt trusty dafür vor jedem
Tiefschlaf (Android-eigener Haken im PSCI-Code). Hier stattdessen der normale Linux-Weg: Solange auf einem
Kanal von `/dev/trusty-ipc-devN` eine Anfrage (Verbinden oder Nachricht) unbeantwortet ist, setzt
`trusty-ipc` eine PM-QoS-Anforderung (CPU-Latenz 0) und hebt sie bei der Antwort, bei Verbindungsabbruch
oder beim Schließen wieder auf.

- Schalter `wach_halten` (Voreinstellung an), Zähler `wach_mal`, gerade wartende Kanäle `wach_offen`
  (`/sys/module/trusty_ipc/parameters/`) – **28.12.: wieder entfernt**, `trusty-pm` (unten) ersetzt es
- Gemessen: `UNLOCK_DDR` beantwortet, danach 285 Tiefschlaf-Phasen in 5 s, `wach_offen` = 0

**Werkzeuge für die Fehlersuche** (nicht für den Normalbetrieb):
- `trusty-core.c`: Schalter `spur=1` (jeder Aufruf an trusty mit Ergebnis ins Log) und
  `/sys/devices/platform/trusty/anklopfen` (`echo N` = NOP auf CPU N, `echo -1` = auf allen CPUs)
- `trusty-pm.c`: erster Versuch über die `cpu_pm`-Kette (`SMC_FC_CPU_CAN_DOWN`). Reichte damals nur mit `alle=1`.
  **27.12.:** Der Fehler war die Lesart der Antwort (0 heißt „resident“, nicht „darf“). Neu geschrieben nach
  Unisocs Original, jetzt die eigentliche Lösung (siehe unten) und wird **mitgeladen**.

**Ablauf für den Sensorhub** mit `werkzeuge/handy/kbc.py` (Nachrichtenformat siehe SENSORHUB.md):

    for m in trusty trusty-irq trusty-log trusty-ipc trusty-virtio; do insmod $m.ko; done
    python3 kbc.py ddr        # UNLOCK_DDR, Ladeart 1: trusty haelt den M4, oeffnet die DDR-Firewall
    modprobe sprd_pmsys       # Ottos Treiber laedt Startcode (IRAM) und pm_sys (ganze Partition) in den Speicher
    python3 kbc.py zustand    # nur lesen: Startbit, vbmeta "AVB0" bei 0xc9000, Fusszeile "AVBf" am Ende
    python3 kbc.py pruefen    # VERIFY_ALL: trusty prueft die Signatur und startet den M4

Ergebnis 27.11. auf Handy 2: `kbc_verify_all_avb2() ret = 0`, `SEC_KBC_START_CP`: Startbit `0x8c` 1 → 0,
Antwort `0x1`. Der M4 meldet sich danach aber noch nicht beim Sensorhub-Treiber (siehe SENSORHUB.md).

## 27.12.: `wach_halten` reicht nicht – CPU-Tiefschlaf ganz aus

Beim Modem-Start hing `kernelbootcp` trotz `wach_halten` etwa jeden 10.–20. Aufruf in „sleep 50ms“: trustys
Zeitgeber kommt auf einem anderen Kern an, trusty läuft dort weiter und schläft dort wieder ein – war dieser
Kern vorher stromlos (`cpu-pd`), wacht trusty nie wieder auf. Mit `cpu-pd` aus, bevor trusty geladen wird:
180 von 180 Aufrufen ok. Dienst `werkzeuge/handy/redmi-kein-tiefschlaf.service`, Einzelheiten in MODEM.md.
Unisocs `SMC_RESCHEDULE` (im Treiber nur für `CONFIG_64BIT_ONLY_CPU`) einzuschalten, machte es schlimmer.

## 27.12. abends: `trusty-pm` – die saubere Lösung

Unisocs `drivers/trusty/trusty-pm.c` (Realme-Kernel, GPL) fragt im PSCI-Aufruf `CPU_SUSPEND` über einen
Android-Haken:

    resident = !trusty_fast_call32(NULL, SMC_FC_CPU_CAN_DOWN, cpu, 0, 0);   /* resident -> -EPERM */

**0 heißt „trusty ist hier, Kern bleibt wach“**, alles andere „darf schlafen“. Unser Versuch vom November hat
genau andersherum gelesen. `trusty-pm.c` ist jetzt danach gebaut: in der `cpu_pm`-Kette (läuft in
`cpuidle-psci` unmittelbar vor dem PSCI-Aufruf), nur für den eigenen Kern, bei „resident“ WFI und Abbruch.

Gemessen auf Handy 2:

| Test | Ergebnis |
|---|---|
| nur zählen (`sperren=0`), 10 s Leerlauf mit Tiefschlaf | 304 Abfragen, alle Antwort `1` (darf), auf allen 8 Kernen |
| `sperren=1`, Tiefschlaf an, **ohne** `wach_halten`/Anklopfer/`taskset`, `trustytest 60` | **60 von 60 ok**, 2278 Tiefschlafphasen, 254 × „resident“ (CPU 0–7: 24, 13, 0, 25, 38, 4, 50, 100) |
| drei Neustarts mit Sensorhub und Modem, Tiefschlaf an | alle ok, 177–219 Tiefschlafphasen in 5 s, 28–71 × verhindert |

Parameter unter `/sys/module/trusty_pm/parameters/`: `sperren` (Voreinstellung an, im Betrieb umschaltbar),
`verhindert`, `erlaubt`, `antworten` (Anzahl 0 / 1 / >1 / <0), `letzte` und `pro_cpu` je Kern.
Geladen wird es per `werkzeuge/handy/redmi-trusty-pm-modprobe.conf` (`softdep trusty post: trusty_pm`)
automatisch direkt nach `trusty`. `trusty-pm.ko` gehört wie die anderen Module nach
`/lib/modules/$(uname -r)/extra/`.

