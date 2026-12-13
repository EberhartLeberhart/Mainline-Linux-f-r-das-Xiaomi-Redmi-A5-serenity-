#!/bin/sh
# Redmi A5: Wo liegt die Grenze bei kleinen Slices? (auf dem Handy als root)
#
#   redmi-vsp-slice-grenze.sh [ORDNER]      (Standard: /root/grenze, Videos s06.h264 ... s99.h264)
#
# Dekodiert jedes Video mit dem V4L2-Treiber (v4l2slh264dec) und mit der Software (openh264dec)
# und vergleicht Bild fuer Bild. Fuer das erste falsche Bild werden die falschen Makrobloecke
# (Nummer, Zeile/Spalte) und der Slice, in dem der erste liegt, ausgegeben.
# Nur Lesen und Dekodieren, keine Registeraenderung ausser dem normalen Treiberbetrieb.
set -u
ORDNER=${1:-/root/grenze}
ARB=/root/grenze_aus
mkdir -p "$ARB"

if lsmod | grep -q '^redmi_vsp_drv'; then
	rmmod redmi_vsp_drv || exit 1
fi
modprobe sprd-vsp-dec || { echo "modprobe sprd-vsp-dec fehlgeschlagen"; exit 1; }
sleep 1
echo 1 > /sys/module/sprd_vsp_dec/parameters/kopf_mit_nal

for v in "$ORDNER"/s*.h264; do
	name=$(basename "$v" .h264)
	n=$(echo "$name" | sed 's/^s0*//')
	rm -f "$ARB/hw.nv12" "$ARB/sw.nv12"
	gst-launch-1.0 -q filesrc location="$v" ! h264parse ! v4l2slh264dec ! \
		video/x-raw,format=NV12 ! filesink location="$ARB/hw.nv12"
	gst-launch-1.0 -q filesrc location="$v" ! h264parse ! openh264dec ! videoconvert ! \
		video/x-raw,format=NV12 ! filesink location="$ARB/sw.nv12"
	python3 - "$ARB/hw.nv12" "$ARB/sw.nv12" "$n" <<'PY'
import sys
W, H = 176, 144
MBW = W // 16
G = W * H * 3 // 2
hw = open(sys.argv[1], 'rb').read()
sw = open(sys.argv[2], 'rb').read()
n = int(sys.argv[3])
bilder = min(len(hw), len(sw)) // G
if bilder == 0:
    print('s%02d: keine Ausgabe (hw %d Byte, sw %d Byte)' % (n, len(hw), len(sw)))
    sys.exit(0)
gleich = 0
erstes = None
for i in range(bilder):
    a = hw[i * G:(i + 1) * G]
    b = sw[i * G:(i + 1) * G]
    if a == b:
        gleich += 1
        continue
    if erstes is None:
        falsch = []
        for mb in range(MBW * (H // 16)):
            zy, sx = divmod(mb, MBW)
            ok = True
            for y in range(16):
                o = (zy * 16 + y) * W + sx * 16
                if a[o:o + 16] != b[o:o + 16]:
                    ok = False
                    break
            if ok:
                for y in range(8):
                    o = W * H + (zy * 8 + y) * W + sx * 16
                    if a[o:o + 16] != b[o:o + 16]:
                        ok = False
                        break
            if not ok:
                falsch.append(mb)
        erstes = (i, falsch)
zeile = 's%02d: %d/%d bitgleich' % (n, gleich, bilder)
if erstes:
    i, f = erstes
    zeile += ' | erstes falsches Bild %d: %d MB falsch, erster MB %d (Zeile %d, Spalte %d) in Slice %d, Liste %s' % (
        i, len(f), f[0], f[0] // MBW, f[0] % MBW, f[0] // n, f[:12])
print(zeile)
PY
done
