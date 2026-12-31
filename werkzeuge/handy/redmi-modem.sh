#!/bin/sh
# redmi-modem.sh - LTE-Modem (PUBCP) beim Start hochfahren: Ottos remoteproc-Treiber + trusty (Redmi A5, 27.12.2026)
#
# Ablauf (siehe MODEM.md, "26.12.: Das Modem spricht"):
#   trusty-Module -> redmi-modem.py otto (Firmware-Dateien, UNLOCK_DDR, modprobe sprd_modem, cpcmdline, VERIFY_ALL)
#   -> AT-Kanaele lte_at0..5 als WWAN-Anschluesse /dev/wwan0at0..5 (Namen /dev/modem-at0..5) bereitstellen
# Das Funkteil bleibt aus (CFUN 0); dieses Skript schaltet es nie ein.
#
# Schalter: /etc/redmi/modem.conf  MODEM=an | MODEM=aus   (wirkt beim Start)
#
#   redmi-modem.sh an        Schalter auf an (gibt auch einen gesperrten Start wieder frei)
#   redmi-modem.sh aus       Schalter auf aus (wirkt ab dem naechsten Start)
#   redmi-modem.sh status    Schalter, Dienst, remoteproc, AT-Antwort, Funkteil
#
# Schutz gegen Aufhaenger wie beim Sensorhub: Marke vor dem Start, geloescht nach Erfolg oder sauberem Fehler.
# Steht sie beim naechsten Hochfahren noch da, wird der Start uebersprungen, bis "redmi-modem.sh an" ihn freigibt.
#
# Intern (vom Dienst benutzt): pruefen (Schalter an?), starten, stoppen.
CONF=/etc/redmi/modem.conf
MARKE=/var/lib/redmi/modem-start-laeuft
PY=/usr/local/lib/redmi/redmi-modem.py
TRUSTY="trusty trusty-irq trusty-log trusty-ipc trusty-virtio"

log() { echo "redmi-modem: $*"; logger -t redmi-modem "$*" 2>/dev/null; }
schalter() { [ -f $CONF ] && . $CONF; echo "${MODEM:-aus}"; }
setzen() {
    mkdir -p /etc/redmi
    if [ -f $CONF ] && grep -q '^MODEM=' $CONF; then sed -i "s/^MODEM=.*/MODEM=$1/" $CONF
    else echo "MODEM=$1" >> $CONF; fi
}
warte() { n=$1; shift; i=0; while [ $i -lt $n ]; do "$@" && return 0; sleep 1; i=$((i+1)); done; return 1; }
modem_rproc() { for r in /sys/class/remoteproc/remoteproc*; do [ "$(cat $r/name 2>/dev/null)" = modem ] && echo $r; done; }
modem_laeuft() { r=$(modem_rproc); [ -n "$r" ] && [ "$(cat $r/state)" = running ]; }
fehler() { log "FEHLER: $*"; rm -f $MARKE; exit 1; }

# AT-Kanaele als WWAN-AT-Anschluesse (31.12.): Ottos rpmsg_wwan_ctrl bindet sich ueber den Geraetebaum
# (sprd,spipe-at/-nv/-time/-diag) beim Modemstart selbst an alle Kanaele -> /dev/wwan0at0..5, wwan0sprdnv0,
# wwan0sprdtime0, wwan0sprddiag0. Der Treiber reicht nur durch und antwortet nichts selbst. Standardprogramme
# wie ModemManager erkennen die Anschluesse. /dev/modem-atN zeigt auf wwan0atN (die Ports entstehen in der
# Reihenfolge der Kanaele lte_at0..5). Ohne WWAN-Treiber wie bisher ueber rpmsg_char (/dev/rpmsgN).
at_kanaele() {
    modprobe rpmsg_wwan_ctrl 2>/dev/null
    warte 10 test -e /dev/wwan0at0
    n=0
    if [ -e /dev/wwan0at0 ]; then
        for g in $(ls /dev | grep '^wwan0at[0-9]*$'); do
            ln -sf /dev/$g /dev/modem-at${g#wwan0at} && n=$((n+1))
        done
    else
        modprobe rpmsg_char 2>/dev/null
        for d in /sys/bus/rpmsg/devices/remoteproc*:sipc.*.sbuf.lte_at*; do
            [ -e "$d" ] || continue
            k=$(basename $d); i=$(echo $k | sed 's/.*lte_at\([0-9]*\)\..*/\1/')
            if [ ! -d $d/rpmsg ]; then
                echo rpmsg_chrdev > $d/driver_override
                echo $k > /sys/bus/rpmsg/drivers/rpmsg_chrdev/bind 2>/dev/null
            fi
            g=$(ls $d/rpmsg 2>/dev/null | head -1)
            [ -n "$g" ] && ln -sf /dev/$g /dev/modem-at$i && n=$((n+1))
        done
    fi
    [ $n -gt 0 ]
}

case "$1" in
pruefen)
    [ "$(schalter)" = an ] && exit 0
    log "Schalter ist aus ($CONF) - Modem bleibt aus"; exit 1 ;;
starten)
    if modem_laeuft; then log "Modem laeuft schon"; at_kanaele; exit 0; fi
    if [ -e $MARKE ]; then
        log "letzter Start ($(cat $MARKE)) wurde nicht fertig - uebersprungen. Freigeben: redmi-modem.sh an"
        exit 1
    fi
    mkdir -p "$(dirname $MARKE)" && date '+%d.%m. %H:%M:%S' > $MARKE && sync
    for m in $TRUSTY; do modprobe $m || fehler "modprobe $m"; sleep 1; done
    warte 10 test -e /dev/trusty-ipc-dev0 || fehler "/dev/trusty-ipc-dev0 kam nicht"
    # ohne trusty-pm bleibt trusty im Tiefschlaf haengen (MODEM.md, 27.12.) - dann lieber gar nicht starten
    test -d /sys/module/trusty_pm || fehler "trusty_pm nicht geladen (/etc/modprobe.d/redmi-trusty-pm.conf?)"
    warte 20 sh -c 'ls /dev/disk/by-partlabel/l_modem_* >/dev/null 2>&1' || fehler "Partition l_modem fehlt"
    timeout 120 python3 -u $PY otto > /run/redmi-modem-start.log 2>&1 || { tail -5 /run/redmi-modem-start.log; fehler "redmi-modem.py otto (Protokoll: /run/redmi-modem-start.log)"; }
    warte 10 modem_laeuft || fehler "remoteproc modem laeuft nicht"
    warte 20 at_kanaele || fehler "keine AT-Kanaele (lte_at*) - hat das Modem sich gemeldet?"
    rm -f $MARKE
    log "fertig: $(ls /dev/modem-at* | tr '\n' ' ')- $(python3 $PY at 'AT+CFUN?' 2>/dev/null | tr '\n' ' ')" ;;
stoppen)
    # beim Herunterfahren: Modem ueber trusty anhalten (die Startbits sind fuer Linux gesperrt), dann remoteproc stoppen
    modem_laeuft || exit 0
    # trusty-Aufruf kurz begrenzen. Haengt er trotzdem, ist corereset zu dem Zeitpunkt schon gesetzt
    # (27.12. beobachtet) - das Modem steht dann trotzdem.
    timeout 15 python3 $PY anhalten || log "WARNUNG: anhalten ueber trusty nicht bestaetigt"
    r=$(modem_rproc); [ -n "$r" ] && echo stop > $r/state 2>/dev/null
    log "angehalten" ;;
an)
    setzen an; rm -f $MARKE; log "an (wirkt beim naechsten Start; jetzt: systemctl start redmi-modem)" ;;
aus)
    setzen aus; log "aus (wirkt beim naechsten Start)" ;;
status)
    echo "Schalter:   $(schalter)"
    echo "Dienst:     $(systemctl is-active redmi-modem.service)"
    [ -e $MARKE ] && echo "Marke:      $(cat $MARKE) - Start laeuft gerade oder blieb haengen (dann gesperrt bis 'an')"
    r=$(modem_rproc); echo "remoteproc: ${r:-keiner} $( [ -n "$r" ] && cat $r/state)"
    echo "AT-Kanaele: $(for l in /dev/modem-at*; do [ -e $l ] && printf "%s->%s " $(basename $l) $(basename $(readlink $l)); done)"
    if [ -e /dev/modem-at0 ]; then python3 $PY at AT 'AT+CFUN?' | sed 's/^/            /'; fi ;;
*)
    echo "Aufruf: redmi-modem.sh an|aus|status"; exit 2 ;;
esac
