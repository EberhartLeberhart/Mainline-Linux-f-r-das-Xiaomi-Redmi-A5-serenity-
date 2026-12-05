#!/bin/sh
# Redmi A5: den V4L2-Decoder sprd-vsp-dec testen (auf dem Handy als root).
#
#   redmi-vsp-v4l2-test.sh [VIDEO] [REFERENZ-ORDNER]
#
# Laedt den Treiber (der Forschungstreiber redmi_vsp_drv wird vorher entladen, beide wollen
# denselben VSP), dekodiert VIDEO mit GStreamer (v4l2slh264dec) und vergleicht jedes Bild mit
# REFERENZ-ORDNER/bild_NNN.nv12 (Android-Ausgabe). Klappt es nicht, wird die zweite Zaehlweise
# von header_bit_size versucht (kopf_mit_nal=1, wie FFmpeg).
# Benoetigt: gstreamer1.0-tools gstreamer1.0-plugins-bad (v4l-utils fuer v4l2-compliance).
# VSP_DEBUG=1 schaltet die Treiber-Meldungen je Slice ein (dmesg).
set -u
VIDEO=${1:-/root/spuren/k720.h264}
REF=${2:-/srv/vsp-android/test/aus_hw}
AUS=/root/v4l2_aus.nv12
PARAM=/sys/module/sprd_vsp_dec/parameters/kopf_mit_nal

if lsmod | grep -q '^redmi_vsp_drv'; then
	rmmod redmi_vsp_drv || exit 1
fi
modprobe sprd-vsp-dec || { echo "modprobe sprd-vsp-dec fehlgeschlagen"; exit 1; }
sleep 1
DEV=
for d in /sys/class/video4linux/video*; do
	[ "$(cat "$d/name" 2>/dev/null)" = sprd-vsp-dec ] && DEV=/dev/${d##*/}
done
if [ -z "$DEV" ]; then
	echo "kein Videogeraet sprd-vsp-dec"; dmesg | grep -i vsp | tail -5; exit 1
fi
echo "Geraet: $DEV"
dmesg | grep sprd-vsp-dec | tail -1
if [ "${VSP_DEBUG:-0}" = 1 ]; then
	echo 'module sprd_vsp_dec +p' > /sys/kernel/debug/dynamic_debug/control
fi
if command -v v4l2-compliance >/dev/null; then
	v4l2-compliance -d "$DEV" 2>&1 | tail -2
fi

vergleichen() {
	python3 - "$AUS" "$REF" <<'PY'
import sys, glob
aus = open(sys.argv[1], 'rb').read()
refs = sorted(glob.glob(sys.argv[2] + '/bild_*.nv12'))
if not refs or not aus:
    print('nichts zu vergleichen (Ausgabe %d Byte, %d Referenzbilder)' % (len(aus), len(refs)))
    sys.exit(1)
g = len(open(refs[0], 'rb').read())
n = len(aus) // g
gleich = 0
for i in range(n):
    b = aus[i * g:(i + 1) * g]
    r = open(refs[i], 'rb').read() if i < len(refs) else b''
    if b == r:
        gleich += 1
        print('Bild %d: BITGLEICH' % i)
    else:
        print('Bild %d: %d/%d gleich' % (i, sum(1 for x, y in zip(b, r) if x == y), g))
print('ERGEBNIS: %d von %d Bildern bitgleich (V4L2-Treiber)' % (gleich, n))
sys.exit(0 if n and gleich == n else 1)
PY
}

geklappt=
for nal in 1 0; do
	echo "$nal" > "$PARAM"
	echo "--- header_bit_size mit NAL-Kopf: $nal"
	rm -f "$AUS"
	gst-launch-1.0 -q filesrc location="$VIDEO" ! h264parse ! v4l2slh264dec ! \
		video/x-raw,format=NV12 ! filesink location="$AUS"
	if vergleichen; then
		echo "Treiber arbeitet mit kopf_mit_nal=$nal"
		geklappt=$nal
		break
	fi
	dmesg | grep sprd-vsp-dec | tail -5
done
# danach wieder den richtigen Wert (GStreamer/FFmpeg zaehlen das NAL-Kopfbyte mit)
echo "${geklappt:-1}" > "$PARAM"
