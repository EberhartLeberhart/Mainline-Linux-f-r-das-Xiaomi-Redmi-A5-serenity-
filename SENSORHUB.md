# Sensorhub (PMSYS) – Stand 28.11.2026

Lage-, Beschleunigungs-, Licht- und Annäherungssensoren hängen beim UMS9230 nicht am normalen I2C des
Hauptprozessors, sondern an einem eigenen kleinen Prozessor im Always-on-Bereich: dem **PMSYS** bzw.
„SP“ (Sensor-Prozessor), einem **Cortex-M4**. Linux redet mit ihm über SIPC und Mailbox, genau wie mit
dem WCN-Kern (WLAN/Bluetooth). Diese Seite hält fest, was wir darüber wissen und wo es hängt.

**Keine Herstellerdateien im Repo:** Die Firmware (`pm_sys`), der Startcode und die Android-Programme
stammen aus den Partitionen des eigenen Handys und bleiben privat. Hier stehen nur Adressen, Abläufe und
eigene Messungen.

## Kurzfassung

**Stand 28.11.: Die Sensoren laufen.** trusty prüft und startet den M4 über unseren eigenen Treiber, die
Firmware meldet sich (Version 20260128) und nennt nach der **Board-ID** ihre drei Sensoren:
Beschleunigung Bosch **BMA510**, Magnetfeld QST **QMC6308** und eine virtuelle Annäherung von Xiaomi.
Beschleunigung und Kompass liefern Messwerte, `iio-sensor-proxy` erkennt die Lage richtig (`normal`,
`left-up`, `bottom-up`, `right-up`) – damit kann jeder Desktop den Bildschirm drehen. Details:
[Etappe 6](#etappe-6-die-sensoren-melden-sich-2811).

Bis 27.11.:

- Laden klappt: Startcode und Firmware liegen nachweislich richtig im Speicher, genau wie unter Android.
- **Starten klappt nicht:** Das Startbit (AON `0x8c` Bit 0) lässt sich vom normalen Kernel nicht löschen.
  Das passt zu MODEM.md, Stufe 4 (11.10.): Die Steuerregister von Modem **und** PMSYS sind gesperrt.
- Android gibt den Start über **trusty** frei: `modem_control` lässt die Firmware vom trusty-Dienst
  `kernelbootcp` prüfen und den Speicher freigeben, erst dann wird gestartet.
- **Entscheidung 24.11.:** trusty bleibt als Sicherheitseinrichtung erhalten. Wir bauen einen eigenen
  trusty-Treiber nach dem Vorbild von Androids GPL-Treiber und benutzen trusty über seine offizielle
  Schnittstelle, mit der unveränderten Original-Firmware. An trusty und an den Prüfungen wird nichts
  verändert oder umgangen. **Das Modem bleibt außen vor** (siehe [MODEM.md](MODEM.md)).

## Hardware und Speicher

| Teil | Wert | Quelle |
|---|---|---|
| Kern | Cortex-M4 („cm4“, „sp“) | u-boot-Meldungen, Android-Konfiguration |
| Startbit | AON-APB `0x64000000` + `0x8c`, Bit 0 (1 = im Reset) | Original-Gerätebaum `modem@0` (`corereset`), Ottos `sprd_pmsys.c` |
| M4-Speicher (iRAM) | `0x62010000`, Größe `0x4e000` (312 KB); aus M4-Sicht ab Adresse 0 | Android-Konfiguration, u-boot-Minidump |
| Firmware im DDR | `0x88040000` (Bereich bis `0x88300000`); aus M4-Sicht `0x10040000` | Android-Konfiguration, Startcode |
| SIPC im DDR | `0x88000000`, `0x40000` groß; aus M4-Sicht `0x18000000` | Original-Gerätebaum `sipc-pmsys` |
| SIPC im SRAM | `0x6500a400`, `0x2000` groß; aus M4-Sicht `0x2000a400` | Original-Gerätebaum `sipc-pmsys` |
| Mailbox | Kanäle 1 und 6 | Original-Gerätebaum |
| Kanäle | 4 `spipe_pm` (Sensoren), 5 `slog_pm` (Log), 6 `sctl_pm`, 7 `data0_gnss`, 41 `stime_pm` | Original-Gerätebaum |

**Hinweis für später:** Ottos Gerätebaum kennt nur den DDR-Teil der SIPC-Verbindung. Ob die Firmware den
SRAM-Teil braucht, zeigt sich erst, wenn der M4 läuft ❓.

## Der Startcode

Der M4 braucht vor seiner Firmware ein kleines Startprogramm (124 Bytes): eine Vektortabelle mit
Stapelzeiger `0x3800`, dann richtet es zwei Adressfenster ein (Bausteine bei `0x61600000` und
`0x61400000`) und springt nach `0x10040000`, also an den Anfang von `pm_sys`. Das passt zu den
`0x100…`-Adressen im Startcode der Firmware, die selbst keine Vektortabelle hat.

Woher er kommt (24.11.):
- Er steht **im u-boot** als festes Feld; u-boot hängt ihn als `sprd,iram-data` an einen Knoten mit
  `sprd,name = "pmic"` im Kernel-Gerätebaum. Den Knoten gibt es aber weder in Xiaomis noch in unserem
  Gerätebaum – dieser Weg läuft also auch unter Android ins Leere.
- Unter Android lädt ihn `modem_control` aus seiner Konfiguration (`/vendor/etc/modem_sp_info.xml`).
  Inhalt dort und im u-boot: **Wort für Wort gleich.**

Ottos Treiber erwartet ihn als `sprd/pm_bootcode.bin`. Für den späteren Installer: aus der eigenen
`uboot`-Partition des Nutzers herausschneiden (Suche nach der Signatur am Anfang), nicht ins Repo legen.

## So startet Android den Sensor-Prozessor

1. `modem_control` liest `modem_sp_info.xml`: zwei Teile, Firmware (`pm_sys`, Ziel `0x88040000`) und
   Startcode (Ziel `0x62010000`). Die Firmware ist mit dem Merkmal **„sec“** gekennzeichnet.
2. Es schreibt beides über `/dev/pmsys` (Kernel-Modul `sprd_modem_loader`, GPL v2) in den Speicher.
3. Es lässt die Abbilder von **trusty** prüfen und den Speicher freigeben (`secure_boot_verify_all`,
   `secure_boot_unlock_ddr` über `libkernelbootcp.trusty.so`, Dienst `com.android.trusty.kernelbootcp`).
4. Es startet über `/dev/pmsys`. Der Kernel-Treiber macht dabei **nur** eines: AON `0x8c` Bit 0 löschen
   (`regmap_update_bits`, dazu 2 × 50 ms Wartezeit). Alle anderen Steuerbits sind bei PMSYS nicht belegt.

Schritt 4 ist also genau das, was Ottos Treiber auch tut. Der Unterschied ist Schritt 3.

## Versuch auf Handy 2 (24.11., Kernel `g3815c63dc8c1`)

Ottos Treiber `SPRD_PMSYS_REMOTEPROC` und `IIO_SPRD_SHUB` (mit allen Unteroptionen) als Module gebaut,
Firmware aus der eigenen Partition `pm_sys_a`, Startcode aus dem eigenen u-boot.

| Schritt | Ergebnis |
|---|---|
| Modul laden | `remoteproc2: pmsys`, „remote processor pmsys is now up“, Handy stabil |
| Startcode im M4-Speicher | richtig (`00003800 00000009 …`) ✅ |
| Firmware im DDR | richtig (`d094f8df …`) ✅ |
| SIPC-Speicher | Kopf von Kanal 4 von Linux angelegt (2 Puffer, `0x180`/`0xb00`), M4-Seite unverändert |
| Mailbox | keine einzige Nachricht vom M4 |
| Startbit AON `0x8c` | **bleibt 1** – weder der Treiber noch ein direkter Schreibzugriff noch die Lösch-Spiegeladresse (`+0x2000`) ändern es |

remoteproc meldet „running“, weil es den Schreibzugriff nicht zurückliest. **Der M4 steht weiter im Reset.**

## Was ausgeschlossen ist

| Verdacht | Prüfung | Ergebnis |
|---|---|---|
| falsches Register auf dem UMS9230E | Original-Gerätebaum `modem@0`: `corereset = <&aon_apb 0x8c 0x1>` | Register stimmt |
| Startbit nur über Spiegeladresse schreibbar | Lösch-Adresse `0x6400208c` | keine Wirkung |
| AON-Sperre mit Magie `0x6896` (`aon-apb-prot`) | Suche in SPL, ATF (`sml`), trusty (`tos`), `teecfg`, u-boot | Wert kommt nirgends vor; Android lädt auch keinen Treiber dafür |
| zusätzliche Busfreigabe | `sprd,sys-bus-ctrl` im Android-Treiber | PMSYS-Knoten hat keine |
| Startcode oder Adressen falsch | Vergleich mit Android-Konfiguration | identisch |
| trusty über SMC unerreichbar | MODEM.md, Stufe 5 (11.10.) | trusty antwortet dem Mainline-Kernel |

## Plan: eigener trusty-Treiber

trusty läuft schon (lk lädt es vor dem Kernel) und antwortet auf Fast-Calls. Es fehlt die Verbindung für
die Kanäle (trusty-IPC). Vorbild ist Androids `drivers/trusty` (GPL) bzw. Unisocs Fassung
(`sprd,trusty-smc-v1`, `-irq-v1`, `-virtio-v1`, `-log-v1`, `sprd,tshm`).

| Etappe | Ziel | Sichtbares Ergebnis |
|---|---|---|
| 0 | Bestandsaufnahme ✅ 24.11. | Androids trusty-Module (`trusty`, `-irq`, `-log`, `-virtio`, `-ipc`, `-pm`, `-tui`, `ion_ipc_trusty`) alle **GPL v2**; Quelltext für genau unseren Chip offen bei mer-hybris/s19mps-kernel `drivers/trusty`; trusty-Speicher `0xb0000000`–`0xb60fffff` ist bei uns reserviert |
| 1 | Grundtreiber ✅ 24.11. | „Unisoc TEE v2.1.1“, API-Version 2 (Testmodul `kernel/trusty-test`) |
| 2 | Interrupts und Log ✅ 24.11. | Knoten `/trusty` (`TRUSTY=1` im Rezept), trusty-irq meldet SGI 13 an, trusty-log teilt 16 KB Log-Speicher; erste Standard-Calls laufen sauber |
| 3 | IPC ✅ 24.11. | Knoten `/trusty/virtio`, Kanal „is online“, `/dev/trusty-ipc-dev0` da; virtio-ID 13 auf private ID umgelegt (13 ist in Mainline der Speicher-Ballon); `trusty-ipc` muss vor `trusty-virtio` geladen werden |
| 4 | `kernelbootcp` ✅ 27.11. | Verbindung, Nachrichtenformat, `UNLOCK_DDR`, `VERIFY_ALL` mit pm_sys; Tiefschlaf-Problem stromsparend gelöst (`trusty-ipc` hält die CPUs nur während offener Anfragen wach) |
| 5 | Sensorhub starten | Sensoren als IIO-Geräte |

Grundsätze: offizielle Schnittstelle, unveränderte Original-Firmware, trusty entscheidet selbst. Kein
Eingriff in trusty, ATF oder die Prüfungen. Das Modem wird dabei nicht gestartet.

**Offene Frage ❓:** Ob auch der Decoder (siehe [DECODER.md](DECODER.md)) an einer trusty-Freigabe hängt,
ist nicht bewiesen. `modem_control` greift zusätzlich auf `/dev/dmc_mpu` zu; das ist eine Spur für später.


## Etappe 4: `kernelbootcp` (25.11.)

### Nachrichtenformat

Nachvollzogen aus Androids `libkernelbootcp.trusty.so` und `modem_control` (aus der eigenen
`vendor_a`-Partition, privat, nur gelesen). Eigene Umsetzung als Python-Testprogramm (`kbc.py`).

- Verbindung: `/dev/trusty-ipc-dev0` öffnen, ioctl `TIPC_IOC_CONNECT` (`0x40087280`) mit dem Dienstnamen
  `com.android.trusty.kernelbootcp`.
- Nachricht: `u32` Befehl + Tabelle (464 Byte). Antwort: `u32` = Befehl | 1.
- Befehle: `VERIFY_ALL` = 0, `UNLOCK_DDR` = 2.
- Tabelle: 4 Einträge zu 112 Byte (Modem, ldsp, gdsp, **pmsys bei 0x150**), danach Ladeart bei `0x1c0`
  (Bit 0 = Sensorhub, Bit 1 = Modem), `0x1c4` „is_packed“, Ladeversatz bei `0x1c8`.
- Eintrag: `u64` Adresse, `u32` Länge, `u32` Abbildlänge, 64 Byte AVB-Fußzeile (die letzten 64 Byte der
  Partition), 32 Byte Partitionsname ohne `_a`/`_b`.
- Androids Ablauf für den Sensorhub: Ladeart = 1 → `UNLOCK_DDR` → pm_sys laden, pmsys-Eintrag füllen →
  `VERIFY_ALL` → M4 loslassen.

Das Testprogramm prüft vor dem Senden, dass nur das Sensorhub-Bit gesetzt ist und die Modem-/DSP-Einträge
leer sind. **Das Modem-Bit wird nie gesetzt.**

### Ergebnisse auf Handy 2

| Test | Ergebnis |
|---|---|
| Verbinden und trennen | ✅ trusty nimmt die Verbindung an |
| Fußzeile `pm_sys_a` (1 MB) | ✅ `AVBf` 1.0, Abbild `0xc812b` Byte, vbmeta direkt dahinter |
| `UNLOCK_DDR`, Ladeart 1 | ✅ Antwort `0x3`. trusty liest die Tabelle genau so wie gebaut (`flag = 1`, Einträge leer), hält den M4 im Reset (`SEC_KBC_STOP_CP`, Register `0x8c` bleibt 1) und wartet 50 ms |

### Gefunden: CPU-Tiefschlaf verschluckt trustys Zeitgeber

Der erste `UNLOCK_DDR` blieb nach „sleep 50ms“ ewig stehen. Eingegrenzt mit einem Protokollschalter
(`spur=1`) und einem Knopf zum Anstoßen von Hand (`anklopfen`) im Testtreiber:

- Linux hatte nichts falsch gemacht: Der Aufruf kehrte normal zurück, alle CPUs gingen in den Leerlauf.
- Anstoßen auf allen 8 CPUs ergab überall `SM_ERR_NOP_DONE` – trustys 50-ms-Zeitgeber war nie abgelaufen.
- Ursache: Der Tiefschlaf `cpu-pd-lit` schaltet den CPU-Kern ab, und damit trustys Zeitgeber auf diesem
  Kern. Unisocs Android-Kernel fragt trusty vor jedem Tiefschlaf (`SMC_FC_CPU_CAN_DOWN`, über einen
  Android-eigenen Haken in `trusty-pm.c`); unser Linux fragt nicht.
- Beweis: Tiefschlaf abgeschaltet (`cpuidle/state1/disable`) → Antwort nach dem Neustart sofort, ganz ohne
  Anstoßen, und trustys Weckruf (SGI 13) kommt an.

**Behelf beim Testen:** `for d in /sys/devices/system/cpu/cpu*/cpuidle/state1/disable; do echo 1 > $d; done`
vor dem Laden der Module.

### `trusty-pm`: Tiefschlaf-Abfrage mit Mainline-Mitteln (26.11.)

Android hängt sich mit einem Android-eigenen Haken in den PSCI-Aufruf. Mainline-Entsprechung ohne
Kernel-Patch: `cpuidle-psci` ruft vor jedem Tiefschlaf `cpu_pm_enter()` auf und bricht ab, wenn ein
Teilnehmer der `cpu_pm`-Kette einen Fehler meldet. Testmodul `trusty-pm.ko` fragt dort
`SMC_FC_CPU_CAN_DOWN` (Schnellaufruf, im Leerlauf-Pfad erlaubt; 0 = darf, > 0 = trusty „resident“).

| Fassung | Ergebnis |
|---|---|
| nur eigene CPU, normale Priorität | Veto greift, aber Dauerschleife (5,7 Mio. Vetos in 20 s, kein WFI) und GIC schon halb abgeschaltet → keine Antwort |
| + höchste Priorität, beim Veto selbst `WFI` | keine Dauerschleife mehr (344 Vetos), trotzdem keine Antwort |
| `alle=1`: jede CPU fragt für alle CPUs | **Antwort `0x3`**, ganzer Ablauf sichtbar: `sleep end` → `SEC_KBC_STOP_CP` → `SEC_FIREWALL_UNLOCK_CP_DDR() ret = 0` → `kbc_send_response` |

Aber: Für **fremde** CPUs meldet trusty immer „resident“ (CPUs 1–7 bei jeder Abfrage, CPU 0 nie), auch
ohne Auftrag. `alle=1` heißt damit in Wahrheit „Tiefschlaf immer aus“ – wirkt wie der Handbehelf und
kostet genauso Strom. **Offen:** stromsparende Lösung, z. B. Tiefschlaf per PM-QoS nur sperren, solange
eine Anfrage an trusty unbeantwortet ist.

**Berichtigung 27.12.:** Die Antwort war falsch herum gelesen. Laut Unisocs `trusty-pm.c` heißt **0 „resident“**
und alles andere „darf schlafen“. Die Vetos oben trafen also genau die falschen Fälle. Mit richtiger Lesart
wirkt `trusty-pm` (kernel/trusty-test/README.md, „27.12. abends“).

### Offen: Absturz im I2C (26.11.)

Zweimal mit geladenem `trusty-pm alle=1`: `synchronous external abort` in `sprd_i2c_isr` (I2C
`200f0000`, daran nur der Ladechip `sgm41513`, Interrupt 22) – einmal ~90 s nach `UNLOCK_DDR`, einmal
16 s nach dem Laden ohne `UNLOCK_DDR`. `UNLOCK_DDR` ist also nicht die Ursache. Zwei Läufe à 5 Minuten
(ohne trusty / mit `trusty-pm alle=1`) ohne Absturz. Zusammenhang mit trusty noch unklar ❓ – längere
Läufe nötig. Der CPU-Fix (Patch 0059, `couple_clusters = Y`) ist auf dem Testkernel aktiv.

### `wach_halten` statt `trusty-pm` (27.11.)

`trusty-ipc` setzt eine PM-QoS-Anforderung (CPU-Latenz 0), solange auf einem Kanal eine Anfrage an trusty
unbeantwortet ist, und hebt sie bei der Antwort wieder auf. Ergebnis: `UNLOCK_DDR` beantwortet ohne
`trusty-pm` und ohne Handbehelf, `wach_mal 2` (Verbinden + Nachricht), `wach_offen 0` danach, im Leerlauf
285 Tiefschlaf-Phasen in 5 s. ~~`trusty-pm` ist damit überholt.~~ 27.12.: `wach_halten` reichte beim Modem
nicht; die Lösung ist das berichtigte `trusty-pm` (s. o.). 28.12.: `wach_halten` aus `trusty-ipc` entfernt.

## Etappe 5: Sensorhub starten (27.11.)

Ablauf wie Android: `UNLOCK_DDR` → Ottos `sprd_pmsys` lädt Startcode (IRAM) und `pm_sys.bin` (die **ganze**
Partition, 1 MB, mit vbmeta bei `0xc9000` und Fußzeile am Ende) → `VERIFY_ALL` mit dem pmsys-Eintrag
(`0x88040000`, Länge `0x200000` aus `modem_sp_info.xml`, AVB-Fußzeile, Name `pm_sys`).

| Schritt | Ergebnis |
|---|---|
| Speicher vor der Prüfung | Startcode im IRAM richtig, `AVB0` bei `0xc9000`, `AVBf` am Ende |
| `VERIFY_ALL` | `kbc_verify_all_avb2() ret = 0` – Signatur gültig |
| danach in trusty | `SEC_KBC_START_CP`: Startbit `0x8c` 1 → 0 (trusty selbst löst den Reset), `SEC_PREPARE_FIREWALL_DATA() ret = 0`, Antwort `0x1` |
| Sensorhub-Treiber | **keine Antwort**: auch nach Neuladen von `sprd_shub` (fragt `GET_FWVERSION`, erst die Antwort löst die Sensorliste aus) keine Sensoren, Mailbox still |
| danach | Handy hing sich später auf (Bericht noch nicht ausgewertet) |

**Geklärt am 28.11. (Etappe 6):** Der M4 lief, hat auch geantwortet – es fehlte die Board-ID.

~~**Offen ❓:** Warum meldet sich der M4 nicht? Kandidaten: Startcode wurde bei uns **vor** `UNLOCK_DDR`
geschrieben (Android: danach); SIPC-Kanäle von Linux beim Hochfahren angelegt, als der M4 noch im Reset war;
Mailbox-Kanal. Nächster Schritt: Ottos Treiber erst nach `UNLOCK_DDR` laden, SIPC-Kopf vor/nach dem Start
vergleichen, Absturzbericht auswerten.~~

## Etappe 6: Die Sensoren melden sich (28.11.)

### Reihenfolge wie Android

`sprd_pmsys` lädt beim Start von selbst (Gerätebaum-Alias), also zu früh. Für den Test per
`/etc/modprobe.d/` gesperrt (`blacklist sprd_pmsys`, `blacklist sprd_shub`) und von Hand geladen:

1. trusty-Module (`trusty`, `trusty-irq`, `trusty-log`, `trusty-ipc`, `trusty-virtio`)
2. `kbc.py ddr` (`UNLOCK_DDR`)
3. `modprobe sprd_pmsys` – Startcode ins IRAM, `pm_sys` nach `0x88040000` (Inhalt geprüft: `AVB0`, `AVBf`)
4. `kbc.py pruefen` (`VERIFY_ALL`) – trusty löst den Reset (`0x8c` → 0)
5. `sprd_shub` und die Sensor-Module

### Der M4 hat geantwortet – Beweis aus dem gemeinsamen Speicher

Die Mailbox-Zähler blieben danach stehen, und `sprd_shub` schrieb nichts ins Protokoll. Der Kopf der
SIPC-Ringe bei `0x88000000` zeigte aber: In Richtung M4 lagen 78 Bytes (drei Pakete `SET_TIMESYNC`,
`GET_FWVERSION`, `GET_SENSOR_INFO`), **alle abgeholt**; in Gegenrichtung 16 Bytes, ebenfalls gelesen –
die Antwort auf `GET_FWVERSION`. Ottos Treiber schickt `GET_SENSOR_INFO` erst nach dieser Antwort. Der
M4 lief also und sprach das Protokoll; nur auf die Sensorliste kam nichts.

Paketformat (Ottos `shub_msg_hdr`): 4 × `~` (`0x7e`), Sensor, Typ, Länge (BE16), Prüfsumme (BE16),
Daten, Prüfsumme der Daten. Antwort: `7e7e7e7e ff cd 0004 0331 20 25 35 01` → Version **20260128**.

### Was fehlte: die Board-ID

| Quelle | Befund |
|---|---|
| Realme-C33-Treiber (Android, gleiche Familie) | Ablauf `BOOT` → `OPDOWNLOAD` → `NORMAL`; lädt Chipdateien `shub_fw_<chip>`. Im Redmi-Vendor gibt es diese Dateien **nicht**, der Sensordienst (`sensors.unisoc.so`) lädt auch keine – die Chiptreiber stecken in `pm_sys`. |
| Versuche über eine Rohbefehl-Datei | `SET_HOST_STATUS` (`0xc5`), erneutes `SET_TIMESYNC`, erneutes `0x09`: keine Antwort |
| Xiaomis `sensorhub.ko` (vendor_boot, privat, nur gelesen) | Liest beim Start `rfboard.id=` aus `/chosen/bootargs` (**ein** Zeichen) und schickt es nach der Version mit **Befehl `0xd5`** (2 Bytes: Zeichen + Null). Die Sensorliste holt er mit `0xcf` (Anzahl, 4 Bytes) und `0x09` (alle Einträge in **einem** Paket, je 76 Bytes). |

Der Bootloader schreibt `rfboard.id=6` auch bei unserem Kernel in `/chosen/bootargs`. Von Hand
geschickt (`ff d5 36 00`, dann `ff cf`, dann `ff 09`):

| Antwort | Inhalt |
|---|---|
| `0xcf` | `03 00 00 00` – **3 Sensoren** |
| `0x09`, 228 Bytes | `acc_bma510` (bosch), Handle 1 · `mag_qmc6308` (QST), Handle 2 · `Virtual_Prox` (xiaomi), Handle 8 |

Der Hub bedient offenbar mehrere Hardware-Varianten mit einer Firmware und meldet ohne Board-ID keinen
Sensor. Einen Gyro und einen echten Lichtsensor hat dieses Gerät nicht; die Annäherung ist virtuell
(über den Touchscreen, vgl. `tp_proximity_switch` im Sensordienst).

### Treiber (Patch 0067)

[`kernel/patches/0067-…`](kernel/patches/) ergänzt Ottos `sprd_shub`:

- Board-ID aus `rfboard.id=` an den Hub (`0xd5`), dann `0xcf` und `0x09`; alle Einträge der Liste werden
  angelegt. Überschreiben mit `board_id=`.
- `in_*_raw` für Beschleunigung und Kompass: Das erste Lesen schaltet den Sensor ein, `nachlauf_s`
  Sekunden (Standard 3) nach dem letzten Lesen geht er wieder aus (gemessen: `ENABLE`, gut 3 s nach der
  letzten Abfrage `DISABLE`). Damit nutzt `iio-sensor-proxy` seinen Abfrage-Treiber; einen IIO-Trigger
  hat der Hub nicht.
- Einbaulage aus `mount-matrix` am Knoten `/soc/pmsys@62010000/sipc/channel@4/rpmsg@0`, sonst Ottos
  Standard. **Ottos Standard `-1,0,0; 0,-1,0; 0,0,1` ist für das Redmi richtig:** Der Hub liefert
  Android-Achsen (hochkant y ≈ +g), `iio-sensor-proxy` wertet ein positives y als „kopfüber“. Mit der
  Einheitsmatrix stand die Lage auf dem Kopf (ausprobiert), mit dem Standard stimmt sie.
- Zur Fehlersuche: `protokoll=1` (alle Befehle ins dmesg) und die root-Datei `befehl` am
  `shub_main`-Gerät (`echo "ff cf" > …/befehl`).

### Messwerte

| Sensor | Lage | Wert |
|---|---|---|
| BMA510 | flach, Display oben | z ≈ 9,36 m/s² |
| BMA510 | hochkant | y ≈ +10 m/s² |
| QMC6308 | beim Drehen | Werte ändern sich, Betrag aber zu groß (fester Versatz) |

Beides ist **unkalibriert**: Android lädt Kalibrierdaten (`prodnv`: `productinfo/sensor_calibration_data`)
in den Hub; das machen wir noch nicht. Für die Lage-Erkennung reicht es.

`iio-sensor-proxy` 3.5 (Ubuntu 24.04, braucht `polkitd`), `monitor-sensor` beim Drehen:
`normal` → `right-up` → `bottom-up` → `left-up` → `normal` ✅

### Automatischer Start (29.11.)

`werkzeuge/handy/redmi-sensorhub.sh` mit `redmi-sensorhub.service` macht den Ablauf oben beim Hochfahren
und prüft jeden Schritt (trusty-Gerät da, Antwort von `UNLOCK_DDR` und `VERIFY_ALL`, remoteproc
„running“, Startbit gelöst, Beschleunigungssensor angelegt). Die Lade-Sperre
(`/etc/modprobe.d/redmi-sensorhub.conf`) verhindert, dass `sprd_pmsys`, `sprd_shub` oder die
trusty-Module von selbst in falscher Reihenfolge laden. Schalter `/etc/redmi/sensorhub.conf`.
Schutz: Bleibt das Handy beim Start hängen, überspringt der nächste Start den Sensorhub, bis
`redmi-sensorhub.sh an` ihn freigibt (die Tests am 27.11. endeten einmal mit einem Aufhänger).

### Kalibrierung (29.11., Patch 0068)

Android legt die Werkskalibrierung in `prodnv` ab (`productinfo/sensor_calibration_data/acc`, 30 Bytes;
für den Kompass keine Datei). Xiaomis Kerneltreiber schickt sie mit **`0xc2`** an den Sensor selbst
(Absender = Handle, nicht 100 + Handle), 30 Bytes. Der Hub zieht die ersten drei Werte (s32, 1/10 000 m/s²)
von x, y, z ab – nachgemessen: Datei −689/−1548/+1913 → Änderung +0,069/+0,155/−0,198 m/s².

Sechs-Lagen-Messung (jede Achse nach oben und nach unten, Mittelwert = Versatz, halbe Differenz =
Verstärkung; eine Schräglage der Unterlage hebt sich im Mittelwert auf):

| | x | y | z |
|---|---|---|---|
| Versatz ohne Kalibrierung | +0,028 | +0,098 | **−0,469** |
| Verstärkung | 9,821 | 9,826 | 9,827 |

Die **Werkskalibrierung verschlechtert z** (Versatz −0,47 → −0,66), sie wird darum nicht benutzt. Mit den
eigenen Werten: Bildschirm oben/unten **+9,826…9,831 / −9,823…−9,829**, Betrag 9,824…9,832 (vier
Durchgänge). Patch 0068 schickt `in_accel_*_calibbias` im Format der Firmware (vorher 128 Bytes an
100 + Handle, Nachkommastellen gingen beim Schreiben verloren). `redmi-sensorhub.sh kalibrieren` führt
die Messung geführt durch und speichert den Versatz in `/etc/redmi/sensorhub.conf`
(`BESCHLEUNIGUNG_KAL`), das Startskript setzt ihn bei jedem Start. `prodnv` wird nur gelesen.

### Offen

- Kompass kalibrieren (fester Versatz durch Magnete im Gehäuse; Android rechnet ihn im Betrieb heraus).
- Annäherung (`Virtual_Prox`): braucht vermutlich den Touch-Treiber ❓
- Gelegentlich liefert die erste Einzelabfrage `EAGAIN`, wenn gleichzeitig ein anderer Leser den Sensor
  einschaltet ❓
- Ob die Mailbox-Zähler bei `641c0000` überhaupt zu diesem Kanal gehören ❓

## Der M4 bleibt manchmal stumm (27.–30.12.)

Etwa bei jedem 5.–10. Start kommt die Sensorliste nicht. Befund (Handy 2, 27.12.):

| | Fehlerfall | Gesund |
|---|---|---|
| Startbit (AON `0x8c`) | läuft | läuft |
| erste Anfrage von `sprd_shub` (`0xc4`) | nach 15 s `-110`, auch nach 18 s keine Antwort | Antwort |
| Mailbox-Leitung 26 / 27 | 49 / 57, beide stehen | 68 / 56 → 57 → 58 (etwa alle 10 s ein Lebenszeichen) |
| `pm_log0` | 0 Bytes | 0 Bytes (sagt also nichts) |

Der M4 ist also aus dem Reset, kommt aber nicht richtig hoch oder bleibt früh stehen.

- **Der alte zweite Anlauf half nie:** `sprd_shub` neu laden scheitert an `channel 0 is in use` (`-12`), der
  Kanal des ersten Versuchs bleibt belegt. Entfernt.
- **Den M4 im laufenden Betrieb neu starten hängt das Handy auf** (29.12.: `sprd_shub` und `sprd_pmsys`
  entladen, `UNLOCK_DDR` ok, beim erneuten Laden von `sprd_pmsys` riss die Verbindung ab, Neustart nur per
  Ein-/Aus-Taste). Nicht wiederholen.
- **Ausgeschlossen:** Linux schaltet nichts ab (`clk_ignore_unused`, `pd_ignore_unused`, kein Regler wird
  abgeschaltet, eine Stromdomäne für den M4 kennt Linux gar nicht). Sperren: Unser Gerätebaum hat
  `hwspinlock@64910000` wie Android, ADC (Sperre 4) und eFuse (12) nutzen sie; der ADI-Bus selbst hat auch
  bei Android keine (`no hardware spinlock supplied` ist dort genauso).
- **Aus der Firmware (nur gelesen, privat):** `pm_sys` enthält neben dem Sensorhub einen großen GNSS-Teil,
  läuft auf ThreadX mit Watchdog („SP Alive“), schreibt bei Fehlern Assert-Zeilen und einen Registerauszug.
  Treiber für mehrere Bestückungen (Beschleunigung `stk8327`/`bma510`/`mir3da`, Kompass
  `af6133e`/`qmc6308`/`mmc5603`, SAR `hx9034`); beim Start probiert sie alle durch, die I2C-Fehler der nicht
  verbauten Chips sind normal.
- **Das Log des M4 steht im Klartext in seinem Speicher** (Bereich ab `0x88000000`, Zeilen
  `0x<Zeitstempel>:<Text>`, z. B. `sensorhub_main: start!`, `mag_qmc6308_sensor_check_id: check id successed!`).

**31.12.: erster gesicherter Fehlerfall.** Das Log im Fehlerfall ist **Zeile für Zeile gleich** mit dem gesunden:
beide genau 225 Zeilen – das ist der feste **Init-Log-Puffer** der Firmware („init log buffer is full“), er zeigt
nur den Start, nicht wo der M4 später stehen bleibt. Der SAR-Chip `hx9034` (`bus_id=0`, Adresse `0x1B`)
antwortet **auch im gesunden Fall nicht** (`UNKNOW_CHIP_ID`) – auf dieser Variante nicht erreichbar, also
nicht die Ursache. Der M4 kommt im Fehlerfall durch die ganze Sensorsuche; Mailbox diesmal nur 8/8 (gesund
68/56, erster Fehler 49/57).

Im Log stehen außerdem `smsg: smsg_ch_open 0-4 waiting other core` (ebenso 0-5, 0-6, 0-22): Der M4 öffnet
seine Kanäle zu Linux und wartet auf die Antwort. Ottos SIPC-Treiber antwortet auf ein „Öffnen“ nur, wenn der
Kanal in dem Moment angemeldet ist (`xa_load`), sonst wird die Nachricht verworfen, ohne zweiten Versuch.
❓ **Verdacht: Wettlauf beim Kanalaufbau** – geht das Öffnen von Kanal 4 (`shub_main`) verloren, wartet der M4
ewig, und Linux hält den Kanal für offen. Nächster Schritt: die vorhandenen `dev_dbg`-Meldungen von
`sprd_sipc` („remote side is opening channel %d“) einschalten und beim nächsten Fehler vergleichen.

**1.1.2027: zwei verschiedene Fehler.** Mit eingeschalteten `dev_dbg`-Meldungen von `sprd_sipc_core.c`
(`CFLAGS_sprd_sipc_core.o += -DDEBUG`, nur diese Datei – sonst meldet `sbuf` jede Sensormessung) zeigt jeder Start
den Kanalaufbau: Der M4 öffnet 22, 6, 5, 4, 7, Linux beantwortet 6, 5, 4, 7 innerhalb weniger Millisekunden.
Kanal 22 bleibt **immer** unbeantwortet, auch bei gesunden Starts (Linux kennt ihn nicht, vermutlich GNSS) –
also nicht die Ursache.

1. **Fehlalarm im Skript (behoben):** `warte 25 grep … /sys/bus/iio/devices/iio:device*/name` – die Shell erweitert
   das Muster nur **einmal** beim Aufruf. Erscheinen die Sensor-Geräte einen Augenblick nach `modprobe sprd_shub`,
   prüfte `grep` 25 s lang nur `iio:device0`, und ein gesunder Start galt als „M4 stumm“ (Hub hatte geantwortet,
   alle Sensoren da). Jetzt `warte 25 sensoren_da` (Funktion, Muster bei jedem Versuch neu).
2. **Der echte stumme M4** (27.12., 31.12.): `failed to send command header: -110`, keine Versionsantwort, Mailbox
   steht. Danach mehrere saubere Starts; noch nicht wieder aufgetreten. Das Debug-Modul bleibt drauf.

`redmi-dauertest.sh` macht den Neustart-Test in einer Zeile (bei Erfolg Neustart, sonst Stehenbleiben mit
Einordnung „Hub hat geantwortet“ / „echter stummer M4 (-110)“); `redmi-dauertest.sh pruefen` nur anzeigen.

**Jetzt:** Bleibt der M4 stumm, sichert `redmi-sensorhub.sh` seinen Speicher (3 MB), Mailbox-Zähler, `dmesg`
und das Startbit nach `/var/lib/redmi/sensorhub-fehler/<Zeit>/` (die letzten 5 Fälle) und meldet den Fehler –
kein zweiter Anlauf. Von Hand: `redmi-sensorhub.sh sichern`. Beim nächsten Fehler zeigt das Log, wie weit der
M4 gekommen ist. Bis dahin hilft bei fehlenden Sensoren ein Neustart.
