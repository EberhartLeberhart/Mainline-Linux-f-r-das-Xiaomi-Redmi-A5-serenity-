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
#   redmi-sensorhub.sh status   Schalter, Dienst, M4, Sensoren, Kalibrierung
#   redmi-sensorhub.sh kalibrieren
#                               Beschleunigungssensor in sechs Lagen messen und den Versatz in
#                               /etc/redmi/sensorhub.conf speichern (fragt vorher; braucht ein Terminal)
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
kal_wert() { [ -f $CONF ] && . $CONF; echo "$BESCHLEUNIGUNG_KAL"; }
accel_dir() { for d in /sys/bus/iio/devices/iio:device*; do [ "$(cat $d/name 2>/dev/null)" = sprd-shub-accel ] && echo $d; done; }
# kal_setzen "x y z": Versatz in m/s^2 an den Hub (er zieht ihn ab)
kal_setzen() {
    d=$(accel_dir); [ -n "$d" ] || return 1
    set -- $1
    [ $# -eq 3 ] || return 1
    echo "$1" > $d/in_accel_x_calibbias && echo "$2" > $d/in_accel_y_calibbias && echo "$3" > $d/in_accel_z_calibbias
}
# lies <Datei>: Wert lesen, bei Fehler (Sensor startet gerade) bis zu 5 Versuche
lies() {
    for t in 1 2 3 4 5; do
        v=$(cat "$1" 2>/dev/null) && [ -n "$v" ] && { echo "$v"; return 0; }
        sleep 1
    done
    return 1
}
# messen: Mittel aus 10 Werten, Ausgabe "x y z" in m/s^2; Rueckgabe 1, wenn kein Wert kam
messen() {
    d=$(accel_dir); sx=0; sy=0; sz=0
    for i in 1 2 3 4 5 6 7 8 9 10; do
        x=$(lies $d/in_accel_x_raw) && y=$(lies $d/in_accel_y_raw) && z=$(lies $d/in_accel_z_raw) || return 1
        sx=$((sx + x)); sy=$((sy + y)); sz=$((sz + z))
        sleep 0.3
    done
    awk -v a=$sx -v b=$sy -v c=$sz 'BEGIN { printf "%.4f %.4f %.4f", a/2560, b/2560, c/2560 }'
}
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

        # 27.12.: trusty-Aufrufe fest auf CPU 0 - sonst bleibt trusty gelegentlich in "sleep 50ms" haengen
        # (beim Modem gemessen: ohne etwa jeder 10.-20. Aufruf, mit taskset 90 von 90 ok; MODEM.md)
        timeout 30 taskset -c 0 python3 $KBC ddr >/dev/null || fehler "UNLOCK_DDR"
        log "UNLOCK_DDR ok"

        modprobe sprd_pmsys || fehler "modprobe sprd_pmsys"
        warte 15 pmsys_laeuft || fehler "sprd_pmsys hat nicht geladen"
        log "Startcode und pm_sys geladen"

        timeout 30 taskset -c 0 python3 $KBC pruefen >/dev/null || fehler "VERIFY_ALL"
        warte 5 python3 $KBC laeuft || fehler "M4 bleibt im Reset"
        log "VERIFY_ALL ok, M4 laeuft"
        # Die Firmware braucht nach dem Start etwas Zeit fuer ihre Kanaele. Ohne Pause lief das erste
        # Senden von sprd_shub nach 15 s in eine Zeitueberschreitung (-110, 29.11.).
        sleep 3
    fi

    # Zwei Anlaeufe: scheitert sprd_shub beim ersten Senden, nach einer Pause neu laden.
    for versuch in 1 2; do
        modprobe sprd_shub || fehler "modprobe sprd_shub"
        # Die Sensor-Module laedt udev, sobald der Hub seine Liste geschickt hat; zur Sicherheit auch hier.
        if warte 25 grep -qs '^sprd-shub-proximity$\|^sprd-shub-accel$' /sys/bus/iio/devices/iio:device*/name; then
            modprobe sprd_shub_accel 2>/dev/null; modprobe sprd_shub_magn 2>/dev/null
            break
        fi
        [ $versuch = 2 ] && fehler "Sensoren kamen nicht (Board-ID? siehe dmesg)"
        log "keine Sensorliste - zweiter Anlauf"
        rmmod sprd_shub_magn sprd_shub_accel sprd_shub 2>/dev/null
        sleep 5
    done
    warte 20 accel_da || fehler "Beschleunigungssensor kam nicht"
    rm -f $MARKE
    k=$(kal_wert)
    if [ -n "$k" ]; then kal_setzen "$k" && log "Kalibrierung gesetzt: $k" || log "FEHLER: Kalibrierung \"$k\" nicht gesetzt"; fi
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
    echo "Sensoren: $(cat /sys/bus/iio/devices/iio:device*/name 2>/dev/null | grep '^sprd-shub' | tr '\n' ' ')"
    d=$(accel_dir); [ -n "$d" ] && echo "Kalibrierung: $(cat $d/in_accel_x_calibbias) $(cat $d/in_accel_y_calibbias) $(cat $d/in_accel_z_calibbias) m/s^2 (Datei: \"$(kal_wert)\")" ;;
kalibrieren)
    [ -t 0 ] || { echo "braucht ein Terminal (ssh -t)"; exit 2; }
    [ -n "$(accel_dir)" ] || { echo "kein Beschleunigungssensor - erst: systemctl start redmi-sensorhub"; exit 1; }
    echo "Sechs Lagen, jeweils ruhig hinlegen oder an etwas Senkrechtes stellen, dann Enter."
    echo "Eine ebene, harte Unterlage; die Lagen 3 bis 6 moeglichst senkrecht."
    kal_setzen "0 0 0" || { echo "FEHLER: Kalibrierung nicht zurueckgesetzt"; exit 1; }
    # Sensor waehrend der Messung eingeschaltet lassen (sonst schaltet er sich nach 3 s ohne Lesen ab)
    NL=/sys/module/sprd_shub/parameters/nachlauf_s
    nl_alt=$(cat $NL 2>/dev/null); [ -n "$nl_alt" ] && echo 600 > $NL
    zurueck() { [ -n "$nl_alt" ] && echo $nl_alt > $NL; k=$(kal_wert); [ -n "$k" ] && kal_setzen "$k"; }
    sleep 1
    w=""
    # Lage, erwartete Achse (Feld 1-3 = x y z) und Vorzeichen
    for lage in "1 flach, Bildschirm OBEN:3:+" "2 flach, Bildschirm AUF DEM TISCH:3:-" "3 aufrecht auf der UNTERKANTE:2:+" \
                "4 kopfueber auf der OBERKANTE:2:-" "5 auf der LINKEN Laengskante:1:+" "6 auf der RECHTEN Laengskante:1:-"; do
        text=${lage%%:*}; achse=${lage#*:}; vz=${achse#*:}; achse=${achse%%:*}
        while :; do
            printf '%s - dann Enter ' "$text"; read x
            v=$(messen) || { echo "FEHLER: keine Messwerte vom Sensor - abgebrochen, nichts gespeichert"; zurueck; exit 1; }
            echo "   x y z = $v"
            # die erwartete Achse muss etwa +-9.8 zeigen (Versatz bis ~0.6 erlaubt), sonst diese Lage wiederholen
            echo "$v" | awk -v a=$achse -v s=$vz '{ g = $a; if (s == "-") g = -g; exit !(g > 9.0 && g < 10.6) }' && break
            echo "   Lage nicht richtig (Achse $(echo xyz | cut -c$achse) = $(echo $v | cut -d' ' -f$achse), soll etwa ${vz}9.8) - bitte noch einmal, ruhig und senkrecht"
        done
        w="$w $v"
    done
    erg=$(echo $w | awk '{ xo = ($13 + $16) / 2; yo = ($8 + $11) / 2; zo = ($3 + $6) / 2
        xg = ($13 - $16) / 2; if (xg < 0) xg = -xg; yg = ($8 - $11) / 2; zg = ($3 - $6) / 2
        printf "%.4f %.4f %.4f %.3f %.3f %.3f", xo, yo, zo, xg, yg, zg }')
    set -- $erg
    echo "Versatz      x=$1 y=$2 z=$3 m/s^2"
    echo "Verstaerkung x=$4 y=$5 z=$6 (soll etwa 9.81; deutlich anders = Lage war nicht richtig)"
    if ! awk -v a=$4 -v b=$5 -v c=$6 'BEGIN { exit !(a > 9.3 && a < 10.3 && b > 9.3 && b < 10.3 && c > 9.3 && c < 10.3) }'; then
        echo "Die Messung sieht falsch aus - nichts gespeichert, alte Kalibrierung wieder gesetzt."
        zurueck; exit 1
    fi
    printf 'In %s speichern und setzen? [j/N] ' "$CONF"; read x
    if [ "$x" = j ] || [ "$x" = J ]; then
        mkdir -p /etc/redmi
        if [ -f $CONF ] && grep -q '^BESCHLEUNIGUNG_KAL=' $CONF; then sed -i "s/^BESCHLEUNIGUNG_KAL=.*/BESCHLEUNIGUNG_KAL=\"$1 $2 $3\"/" $CONF
        else echo "BESCHLEUNIGUNG_KAL=\"$1 $2 $3\"" >> $CONF; fi
        [ -n "$nl_alt" ] && echo $nl_alt > $NL
        kal_setzen "$1 $2 $3" && log "Kalibrierung gespeichert und gesetzt: $1 $2 $3"
    else
        zurueck; echo "nicht gespeichert"
    fi ;;
*)
    echo "Aufruf: redmi-sensorhub.sh an|aus|status|kalibrieren"; exit 2 ;;
esac
