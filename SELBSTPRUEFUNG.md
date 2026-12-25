# Selbstprüfung beim Start (userdata reparieren statt Boot-Schleife)

Stand 25.12.2026, auf **beiden** Handys (Variante 1 und 6) eingerichtet und getestet.

## Warum

Am 25.12. hing Handy 1 in einer Boot-Schleife: Kernel-Panic „VFS: Unable to mount root fs on
PARTLABEL=userdata“, weil der **Haupt-Superblock** von userdata kaputt war (vermutlich durch den hängenden
Sensorhub-M4 beim Herunterfahren ❓). Der Kernel hängt `root=` selbst ein – kann er das nicht, gibt es keine
Chance mehr für `fsck.repair=yes`, und `panic=5` startet endlos neu. Gerettet wurde es von Hand mit einer
Rettungs-Ramdisk (`e2fsck` mit Sicherungs-Superblock, zwei Durchgänge).

## Was die Selbstprüfung macht

Eine kleine Ramdisk (≈ 6 MB) liegt dauerhaft in der `vendor_boot`. Ihr `/init` läuft bei **jedem** Start vor Ubuntu:

1. `userdata` über den Partitionsnamen suchen (`PARTNAME=userdata`, keine feste Nummer), bis zu 30 s.
2. `e2fsck -p` – bei sauberem Dateisystem in Millisekunden fertig.
3. Nur wenn das nicht reicht: `e2fsck -f -y`, bei kaputtem Haupt-Superblock mit der Sicherung
   (`-b 32768 -B 4096`); bis zu 3 Durchgänge, jeder mit Kontrolle (`e2fsck -f -n`).
4. Nach einer echten Reparatur: Sensorhub-Schalter (`/etc/redmi/sensorhub.conf`) auf `aus`.
5. Protokoll nach `/var/log/redmi-selbstpruefung.log` (höchstens 2000 Zeilen), userdata wieder nur-lesen,
   dann `switch_root` nach `/sbin/init`. systemd macht danach wie bisher `rw`.
6. Klappt etwas nicht: Meldung auf dem Bildschirm, **kein** Neustart-Kreislauf.

Gemessen: die ganze Prüfung kostet ≈ 1,3 s (Handy 1 und 2).

```
=== Start 2026-12-25 16:44:58
0.97s Start
2.22s userdata = /dev/mmcblk0p81
2.24s e2fsck -p: Rueckgabe 0
2.28s alles sauber, weiter mit Ubuntu (/sbin/init)
```

## Einrichten

**Handy** (laufendes Ubuntu, als root) – baut `/root/selbstpruefung.cpio` aus den Programmen des Handys
(`e2fsck`, `mount`, `switch_root` … samt Bibliotheken). Vorher testet das Skript die Reparatur-Logik an einer
Abbilddatei in `/tmp` (sauber und mit absichtlich zerstörtem Haupt-Superblock); schlägt das fehl, wird nichts gepackt.
Gepackt wird mit Python, das `cpio`-Paket ist nicht nötig.

```
sh werkzeuge/handy/redmi-selbstpruefung-ramdisk.sh
```

**PC** – aktuelle `vendor_boot` des Handys sichern, Ramdisk einsetzen, flashen:

```
ssh root@192.168.7.2 'cat /dev/disk/by-partlabel/vendor_boot_b' > vb_orig.img
ssh root@192.168.7.2 'reboot bootloader'
sh werkzeuge/pc/vendorboot_mit_ramdisk.sh vb_orig.img selbstpruefung.cpio vb_selbst.img
fastboot getvar current-slot
fastboot flash vendor_boot_b vb_selbst.img && fastboot reboot
```

`vendorboot_mit_ramdisk.sh` ersetzt **nur** die Ramdisk; Gerätebaum, Befehlszeile und bootconfig bleiben
gleich (wird mit `cmp` geprüft, Meldung „OK: …“). Rückweg: `vb_orig.img` wieder flashen.
Den Slot nach `fastboot getvar current-slot` anpassen.

## Hinweise

- `reboot bootloader` aus Ubuntu landet direkt in fastboot (getestet 25.12.). Besser als `poweroff` +
  Tasten: Mit USB-Kabel startet das Handy nach `poweroff` von selbst wieder, und ein dabei abgebrochener
  Sensorhub-Start löst dessen Schutzsperre aus (`/var/lib/redmi/sensorhub-start-laeuft`).
- Wer `vendorboot_rezept.sh` neu laufen lässt, bekommt eine `vendor_boot` **ohne** Selbstprüfung –
  danach `vendorboot_mit_ramdisk.sh` erneut anwenden.
- `werkzeuge/handy/redmi-rettung-ramdisk.sh` (Modi `pruefen`/`reparieren`) ist die Einmal-Rettung vom 25.12.:
  sie startet kein Ubuntu, sondern zeigt nur das Ergebnis. Braucht `cpio` auf dem Handy.

## Offen

- Rettungsmodus bei Fehlschlag: USB-Netz + SSH aus der Ramdisk heraus (bisher nur Bildschirmmeldung).
- In den Installer übernehmen.
