#!/bin/sh
# Redmi A5 / VSP: Macht die Hersteller-Bibliothek *live* (nicht nachgespielt) Slices mitten in
# einer Zeile richtig? (auf dem PC)
#
#   vsp_slice_bibliothek.sh [HOSTKEY-ALIAS]      (Standard: redmi-a5-zwei)
#
# Laesst s12, s22, d12 in der privaten Android-Chroot (/srv/vsp-android) mit der Hardware-
# Bibliothek ueber den Forschungstreiber dekodieren und vergleicht mit FFmpeg.
#   Bibliothek richtig -> ihr fehlt in unserem Mitschnitt ein Registerwert je Slice
#   Bibliothek falsch  -> echte Grenze der Hardware
# Die Bilder in /srv/vsp-android/test/aus_hw werden vorher gesichert und danach zurueckgelegt.
# Nur Messen. Voraussetzung: vsp_slice_gegenprobe.sh lief schon (~/vsp-grenze/aus/*.ff.nv12).
set -eu
ALIAS=${1:-redmi-a5-zwei}
H=root@192.168.7.2
O=$HOME/vsp-grenze
REPO=$HOME/Mainline-Linux-f-r-das-Xiaomi-Redmi-A5-serenity-
LISTE="s12 s22 d12"
cd "$O"
scp -q -o HostKeyAlias="$ALIAS" "$REPO/werkzeuge/handy/redmi-vsp-lauf.sh" "$H":/root/
scp -q -o HostKeyAlias="$ALIAS" s12.h264 s22.h264 d12.h264 "$H":/srv/vsp-android/test/
ssh -o HostKeyAlias="$ALIAS" "$H" "LISTE='$LISTE' sh -s" <<'HANDY'
C=/srv/vsp-android
[ -x $C/test/vsp_h264test ] || { echo "Handy: keine Chroot mit vsp_h264test auf diesem Handy"; exit 1; }
if lsmod | grep -q '^sprd_vsp_dec'; then rmmod sprd_vsp_dec; fi
lsmod | grep -q '^redmi_vsp_drv' || modprobe redmi_vsp_drv || { echo "Handy: redmi_vsp_drv laedt nicht"; exit 1; }
sleep 1
if [ -d $C/test/aus_hw ] && [ ! -e $C/test/aus_hw.sicherung ]; then mv $C/test/aus_hw $C/test/aus_hw.sicherung; fi
mkdir -p /root/grenze_bib
rm -f /root/grenze_bib/*
for v in $LISTE; do
	VSP_DATEI=/test/$v.h264 bash /root/redmi-vsp-lauf.sh hw > /root/grenze_bib/$v.log 2>&1
	echo "Handy: $v $(grep 'Rueckgabe' /root/grenze_bib/$v.log), $(ls $C/test/aus_hw 2>/dev/null | wc -l) Bilder"
	cat $C/test/aus_hw/bild_*.nv12 > /root/grenze_bib/$v.bib.nv12 2>/dev/null || true
done
rm -rf $C/test/aus_hw
if [ -d $C/test/aus_hw.sicherung ]; then mv $C/test/aus_hw.sicherung $C/test/aus_hw; fi
rmmod redmi_vsp_drv
HANDY
scp -q -o HostKeyAlias="$ALIAS" "$H:/root/grenze_bib/*" "$O/aus/"
python3 -I - "$O/aus" $LISTE <<'PY'
import sys
G = 176 * 144 * 3 // 2
d = sys.argv[1]
def bilder(p):
    try:
        b = open(p, 'rb').read()
    except OSError:
        return []
    return [b[i:i + G] for i in range(0, len(b) - G + 1, G)]
print('Video  Bibliothek=FFmpeg  Treiber=FFmpeg  Treiber=Bibliothek')
for v in sys.argv[2:]:
    bib, hw, ff = (bilder('%s/%s.%s.nv12' % (d, v, t)) for t in ('bib', 'hw', 'ff'))
    g = lambda a, b: '%d/%d' % (sum(1 for x, y in zip(a, b) if x == y), max(len(a), len(b)))
    print('%-6s %-18s %-15s %s' % (v, g(bib, ff), g(hw, ff), g(hw, bib)))
PY
