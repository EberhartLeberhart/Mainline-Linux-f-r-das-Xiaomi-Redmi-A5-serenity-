#!/bin/sh
# Redmi A5 / VSP: Gegenprobe zur Slice-Grenze mit FFmpeg als dritter Referenz (auf dem PC).
#
#   vsp_slice_gegenprobe.sh [HOSTKEY-ALIAS]      (Standard: redmi-a5-zwei)
#
# 1. erzeugt d12/d25 = wie s12/s25, aber ohne Entblockungsfilter (no-deblock)
# 2. dekodiert s12 s22 s25 d12 d25 auf dem Handy mit dem Treiber (hw) und openh264 (sw)
# 3. holt die Bilder zurueck, dekodiert dieselben Videos mit FFmpeg (ff) und vergleicht
# Nur Messen, keine Treiberaenderung. Voraussetzung: vsp_slice_videos.sh lief schon (~/vsp-grenze).
set -eu
ALIAS=${1:-redmi-a5-zwei}
H=root@192.168.7.2
O=$HOME/vsp-grenze
LISTE="s12 s22 s25 d12 d25"
cd "$O"
for n in 12 25; do
	ffmpeg -loglevel error -y -f lavfi -i testsrc2=size=176x144:rate=30 -frames:v 10 \
		-c:v libx264 -profile:v baseline -preset medium \
		-x264-params "slice-max-mbs=$n:keyint=10:no-deblock=1" -pix_fmt yuv420p "d$n.h264"
done
scp -q -o HostKeyAlias="$ALIAS" d12.h264 d25.h264 "$H":/root/grenze/
ssh -o HostKeyAlias="$ALIAS" "$H" "LISTE='$LISTE' sh -s" <<'HANDY'
cd /root/grenze
mkdir -p /root/grenze_aus
rm -f /root/grenze_aus/*.nv12
if lsmod | grep -q '^redmi_vsp_drv'; then rmmod redmi_vsp_drv; fi
modprobe sprd-vsp-dec
sleep 1
echo 1 > /sys/module/sprd_vsp_dec/parameters/kopf_mit_nal
for v in $LISTE; do
	gst-launch-1.0 -q filesrc location=$v.h264 ! h264parse ! v4l2slh264dec ! \
		video/x-raw,format=NV12 ! filesink location=/root/grenze_aus/$v.hw.nv12 2>/dev/null
	gst-launch-1.0 -q filesrc location=$v.h264 ! h264parse ! openh264dec ! videoconvert ! \
		video/x-raw,format=NV12 ! filesink location=/root/grenze_aus/$v.sw.nv12 2>/dev/null
	echo "Handy: $v dekodiert"
done
HANDY
mkdir -p "$O/aus"
scp -q -o HostKeyAlias="$ALIAS" "$H:/root/grenze_aus/*.nv12" "$O/aus/"
for v in $LISTE; do
	ffmpeg -loglevel error -y -threads 1 -i "$v.h264" -pix_fmt nv12 -f rawvideo "aus/$v.ff.nv12"
done
python3 -I - "$O/aus" $LISTE <<'PY'
import sys
G = 176 * 144 * 3 // 2
d = sys.argv[1]
def bilder(p):
    b = open(p, 'rb').read()
    return [b[i:i + G] for i in range(0, len(b) - G + 1, G)]
def gleich(a, b):
    return '%d/%d' % (sum(1 for x, y in zip(a, b) if x == y), max(len(a), len(b)))
print('Video  Treiber=FFmpeg  openh264=FFmpeg  Treiber=openh264')
for v in sys.argv[2:]:
    hw, sw, ff = (bilder('%s/%s.%s.nv12' % (d, v, t)) for t in ('hw', 'sw', 'ff'))
    print('%-6s %-15s %-16s %s' % (v, gleich(hw, ff), gleich(sw, ff), gleich(hw, sw)))
PY
