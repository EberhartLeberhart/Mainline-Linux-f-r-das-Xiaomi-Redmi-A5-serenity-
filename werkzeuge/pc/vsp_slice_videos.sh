#!/bin/sh
# Redmi A5 / VSP: Testvideos fuer die Grenze bei kleinen Slices erzeugen und aufs Handy kopieren.
#
#   vsp_slice_videos.sh [HOSTKEY-ALIAS]      (Standard: redmi-a5-zwei; Handy per USB auf 192.168.7.2)
#
# 176x144 (11 x 9 = 99 Makrobloecke), 10 Bilder, Baseline, je Video eine feste Slice-Groesse
# (x264 slice-max-mbs). Die Groessen sind so gewaehlt, dass sie zwei Vermutungen trennen:
# Ergebnis 13.12.: beide Vermutungen falsch - siehe DECODER.md.
#   A: Slices kuerzer als 2 Bildzeilen (22 MB) gehen schief
#   B: schief geht es, wenn ein Slice in Spalte 1 beginnt (Nachbar oben fehlt, oben rechts nicht,
#      und links liegt der Bildrand)
#   10 -> nur A sagt Fehler voraus, 23 -> nur B; 25 und 99 sind die Gegenproben (gingen schon).
# Benoetigt: ffmpeg mit libx264.
set -eu
ALIAS=${1:-redmi-a5-zwei}
ZIEL=root@192.168.7.2
ORDNER=$HOME/vsp-grenze
mkdir -p "$ORDNER"
for n in 6 10 11 12 13 16 20 22 23 24 25 33 99; do
	ffmpeg -loglevel error -y -f lavfi -i testsrc2=size=176x144:rate=30 -frames:v 10 \
		-c:v libx264 -profile:v baseline -preset medium \
		-x264-params "slice-max-mbs=$n:keyint=10" -pix_fmt yuv420p \
		"$ORDNER/s$(printf %02d "$n").h264"
done
ls -l "$ORDNER"
ssh -o HostKeyAlias="$ALIAS" "$ZIEL" 'mkdir -p /root/grenze'
scp -o HostKeyAlias="$ALIAS" "$ORDNER"/s*.h264 "$ZIEL":/root/grenze/
echo "fertig: $(ls "$ORDNER" | wc -l) Videos nach $ZIEL:/root/grenze/ kopiert"
