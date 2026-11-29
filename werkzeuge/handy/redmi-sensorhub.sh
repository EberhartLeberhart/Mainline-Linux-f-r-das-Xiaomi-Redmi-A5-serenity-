#!/bin/sh
# redmi-sensorhub.sh - Sensorhub (PMSYS, Cortex-M4) in Androids Reihenfolge starten (Redmi A5, 29.11.2026)
#
# Ablauf (siehe SENSORHUB.md, Etappe 6):
#   trusty-Module -> UNLOCK_DDR (kbc.py ddr) -> sprd_pmsys (laedt Startcode und pm_sys)
#   -> VERIFY_ALL (kbc.py pruefen, trusty prueft die Signatur und loest den Reset) -> sprd_shub
# Jeder Schritt wird geprueft; bei einem Fehler bricht das Skript ab, ohne weiterzumachen.
# Das Modem wird nie angefasst (kbc.py setzt nur das Sensorhub-Bit).
#
# Schalter: /etc/redmi/sensorhub.conf  SENSORHUB=an | SENSORHUB=aus   (wirkt beim Start)
#
#   redmi-sensorhub.sh an       Schalter auf an (gibt auch einen gesperrten Start wieder frei)
#   redmi-sensorhub.sh aus      Schalter auf aus (wirkt ab dem naechsten Start)
#   redmi-sensorhub.sh status   Schalter, Dienst, M4, Sensoren
#
# Schutz gegen Aufhaenger: Vor dem Start wird eine Marke geschrieben und erst nach Erfolg
# oder sauberem Fehler geloescht. Steht sie beim naechsten Hochfahren noch da (das Handy ist
# waehrend des Starts haengen geblieben oder wurde ausgeschaltet), wird der Start
# uebersprungen, bis "redmi-sensorhub.sh an" ihn wieder freigibt.
#
# Intern (vom Dienst benutzt): pruefen (Schalter an?), starten.
CONF=/etc/redmi/sensorhub.conf
MARKE=/var/lib/redmi/sensorhub-start-laeuft
KBC=/usr/local/lib/redmi/kbc.py
TRUSTY="trusty trusty-irq trusty-log trusty-ipc trusty-virtio"   # ipc vor virtio

log() { echo "redmi-sensorhub: $*"; logger -t redmi-sensorhub "$*" 2>/dev/null; }
schalter() { [ -f $CONF ] && . $CONF; echo "${SENSORHUB:-aus}"; }
setzen() {
    mkdir -p /etc/redmi
    if [ -f $CONF ] && grep -q '^SENSORHUB=' $CONF; then sed -i "s/^SENSORHUB=.*/SENSORHUB=$1/" $CONF
    else echo "SENSORHUB=$1" >> $CONF; fi
}
# warte <Sekunden> <Befehl...>: bis der Befehl gelingt
warte() { n=$1; shift; i=0; while [ $i -lt $n ]; do "$@" && return 0; sleep 1; i=$((i+1)); done; return 1; }
pmsys_rproc() { for r in /sys/class/remoteproc/remoteproc*; do [ "$(cat $r/name 2>/dev/null)" = pmsys ] && echo $r; done; }
pmsys_laeuft() { r=$(pmsys_rproc); [ -n "$r" ] && [ "$(cat $r/state)" = running ]; }
accel_da() { grep -qs '^sprd-shub-accel$' /sys/bus/iio/devices/iio:device*/name; }
fehler() { log "FEHLER: $*"; rm -f $MARKE; exit 1; }

case "$1" in
pruefen)
    [ "$(schalter)" = an ] && exit 0
    log "Schalter ist aus ($CONF) - Sensorhub bleibt aus"; exit 1 ;;
starten)
    if accel_da; then log "Sensoren sind schon da"; exit 0; fi
    if [ -e $MARKE ]; then
        log "letzter Start ($(cat $MARKE)) wurde nicht fertig - uebersprungen. Freigeben: redmi-sensorhub.sh an"
        exit 1
    fi
    mkdir -p "$(dirname $MARKE)" && date '+%d.%m. %H:%M:%S' > $MARKE && sync

    # Laeuft der M4 schon (zweiter Aufruf), nicht noch einmal UNLOCK_DDR schicken: das haelt ihn an.
    if pmsys_laeuft && python3 $KBC laeuft; then
        log "M4 laeuft schon - nur noch die Sensoren"
    else
        for m in $TRUSTY; do modprobe $m || fehler "modprobe $m"; sleep 1; done
        warte 10 test -e /dev/trusty-ipc-dev0 || fehler "/dev/trusty-ipc-dev0 kam nicht"
        warte 20 test -e /dev/disk/by-partlabel/pm_sys_a || fehler "Partition pm_sys_a fehlt"

        timeout 30 python3 $KBC ddr >/dev/null || fehler "UNLOCK_DDR"
        log "UNLOCK_DDR ok"

        modprobe sprd_pmsys || fehler "modprobe sprd_pmsys"
        warte 15 pmsys_laeuft || fehler "sprd_pmsys hat nicht geladen"
        log "Startcode und pm_sys geladen"

        timeout 30 python3 $KBC pruefen >/dev/null || fehler "VERIFY_ALL"
        warte 5 python3 $KBC laeuft || fehler "M4 bleibt im Reset"
        log "VERIFY_ALL ok, M4 laeuft"
    fi

    modprobe sprd_shub || fehler "modprobe sprd_shub"
    # Die Sensor-Module laedt udev, sobald der Hub seine Liste geschickt hat; zur Sicherheit auch hier.
    warte 10 grep -qs '^sprd-shub-proximity$\|^sprd-shub-accel$' /sys/bus/iio/devices/iio:device*/name
    modprobe sprd_shub_accel 2>/dev/null; modprobe sprd_shub_magn 2>/dev/null
    warte 20 accel_da || fehler "Sensoren kamen nicht (Board-ID? siehe dmesg)"
    rm -f $MARKE
    log "fertig: $(cat /sys/bus/iio/devices/iio:device*/name | grep '^sprd-shub' | tr '\n' ' ')" ;;
an)
    setzen an; rm -f $MARKE; log "an (wirkt beim naechsten Start; jetzt: systemctl start redmi-sensorhub)" ;;
aus)
    setzen aus; log "aus (wirkt beim naechsten Start)" ;;
status)
    echo "Schalter: $(schalter)"
    echo "Dienst:   $(systemctl is-active redmi-sensorhub.service)"
    [ -e $MARKE ] && echo "Marke:    $(cat $MARKE) - Start laeuft gerade oder blieb haengen (dann gesperrt bis 'an')"
    if pmsys_laeuft && python3 $KBC laeuft; then echo "M4:       laeuft"; else echo "M4:       aus"; fi
    echo "Sensoren: $(cat /sys/bus/iio/devices/iio:device*/name 2>/dev/null | grep '^sprd-shub' | tr '\n' ' ')" ;;
*)
    echo "Aufruf: redmi-sensorhub.sh an|aus|status"; exit 2 ;;
esac
