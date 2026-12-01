#!/bin/bash
# redmi-vsp-lauf.sh - startet vsp_h264test in der Android-Chroot (Handy, als root).
#
#   redmi-vsp-lauf.sh sw      Software-Bibliothek (libomx_avcdec_sw_sprd.so, CPU)
#   redmi-vsp-lauf.sh hw      Hardware-Bibliothek (libomx_avcdec_hw_sprd.so, VSP)
#
# Umgebungsvariablen:
#   VSP_B, VSP_H       Bildgroesse (Standard 176x144)
#   VSP_DATEI          Video in der Chroot (Standard /test/test.h264)
#   VSP_HEAP           anderer Heap, z. B. /dev/dma_heap/default_cma_region
#   VSP_MESSEN=1       Geschwindigkeit messen: keine Bilddateien, keine Protokolle
#                      (Treiber-Protokoll und dynamic debug aus), nur die Zeile "MESSUNG ..."
#
# Beispiel Messung:  VSP_MESSEN=1 VSP_B=1280 VSP_H=720 VSP_DATEI=/test/t720.h264 redmi-vsp-lauf.sh hw
#
# Erwartet: /srv/vsp-android (Chroot, privat - nicht im Repo), darin /test/vsp_h264test und das Video;
# fuer "hw" ausserdem den geladenen Treiber (/dev/sprd_vsp).
set -u
C=/srv/vsp-android
ART=${1:-sw}
DATEI=${VSP_DATEI:-/test/test.h264}
MESSEN=${VSP_MESSEN:-0}
case "$ART" in
	sw|hw) ;;
	*) echo "Aufruf: $0 sw|hw"; exit 1 ;;
esac
[ -x $C/test/vsp_h264test ] || { echo "fehlt: $C/test/vsp_h264test"; exit 1; }
[ -e "$C$DATEI" ] || { echo "fehlt: $C$DATEI"; exit 1; }
[ "$ART" = hw ] && [ ! -e /dev/sprd_vsp ] && { echo "fehlt: /dev/sprd_vsp (insmod redmi_vsp_drv.ko)"; exit 1; }

mkdir -p $C/dev $C/proc
mountpoint -q $C/dev || mount --bind /dev $C/dev
mountpoint -q $C/proc || mount -t proc proc $C/proc
aufraeumen() { umount $C/proc 2>/dev/null; umount $C/dev 2>/dev/null; }
trap aufraeumen EXIT

P=/sys/module/redmi_vsp_drv/parameters
DD=/sys/kernel/debug/dynamic_debug/control

if [ "$MESSEN" = 1 ]; then
	# Messung: alles aus, was je Bild Kernel-Meldungen erzeugt
	[ -w $DD ] && echo "module redmi_vsp_drv -p" > $DD 2>/dev/null
	[ -w $P/protokoll ] && echo 0 > $P/protokoll
	for s in mitschnitt schnell gegenprobe gegenprobe2 strom_zeigen; do
		[ "$(cat $P/$s 2>/dev/null)" = Y ] && echo "WARNUNG: Treiber-Schalter $s ist an - Messung verfaelscht (Treiber neu laden)"
	done
	echo "Takt CPU0: $(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq 2>/dev/null) kHz," \
	     "Regler $(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor 2>/dev/null)"
	VSP_MESSEN=1 VSP_HEAP=${VSP_HEAP:-} chroot $C /test/vsp_h264test \
		/vendor/lib64/libomx_avcdec_${ART}_sprd.so "$DATEI" ${VSP_B:-176} ${VSP_H:-144} /test/aus_$ART \
		| grep -E "^(MESSUNG|fertig|NAL .*Decode -?[1-9])|Fehler"
	echo "=== Rueckgabe: ${PIPESTATUS[0]}"
	exit 0
fi

# ioctl-Aufrufe des Treibers mitprotokollieren (falls dynamic debug da ist)
[ -w $DD ] && echo "module redmi_vsp_drv +p" > $DD 2>/dev/null

rm -rf $C/test/aus_$ART
dmesg -C 2>/dev/null
# Mithoerer fuer Androids Log (die Bibliothek meldet Fehler ueber liblog)
LOGD=$(dirname "$0")/redmi-logd.py
if [ -x "$LOGD" ]; then
	"$LOGD" /tmp/vsp-android-log.txt &
	LOGD_PID=$!
	sleep 0.5
fi
[ -w $P/protokoll ] && echo 1 > $P/protokoll
VSP_HEAP=${VSP_HEAP:-} chroot $C /test/vsp_h264test /vendor/lib64/libomx_avcdec_${ART}_sprd.so "$DATEI" ${VSP_B:-176} ${VSP_H:-144} /test/aus_$ART
RC=$?
echo "=== Rueckgabe: $RC"
[ -n "${LOGD_PID:-}" ] && { sleep 0.3; kill $LOGD_PID 2>/dev/null; wait $LOGD_PID 2>/dev/null; }
echo "=== Android-Log der Bibliothek:"
grep -v "^$" /tmp/vsp-android-log.txt 2>/dev/null | head -60
echo "=== Kernel:"
dmesg | grep -iE "redmi-vsp|iommu|sprd" | head -60
echo "=== Bilder:"
ls $C/test/aus_$ART 2>/dev/null | wc -l
( cd $C/test/aus_$ART 2>/dev/null && md5sum bild_*.nv12 ) | head -30
