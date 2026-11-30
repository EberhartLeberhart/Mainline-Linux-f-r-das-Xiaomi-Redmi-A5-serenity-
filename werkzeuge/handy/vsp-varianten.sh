#!/bin/sh
# vsp-varianten.sh – laesst mehrere Testvideos nacheinander vom Hardware-Decoder dekodieren und schneidet
# dabei die Register mit (Treiber redmi_vsp_drv mit mitschnitt=1 muss geladen sein). Jedes Video unterscheidet
# sich vom Grundvideo in genau einem Parameter; der Vergleich der Mitschnitte zeigt, welches Register welchen
# Parameter traegt. Zu jedem Video laeuft auch der Software-Decoder als Massstab (bitgleich?).
#
# Aufruf (Handy, als root):  vsp-varianten.sh /root/varianten      (Ordner mit v_*.h264, alle 176x144)
# Ergebnis: <ordner>/ms_<name>.txt (Mitschnitt) und eine Zeile je Video mit dem Vergleich hw/sw.
set -u
ORDNER=${1:-/root/varianten}
TEST=/srv/vsp-android/test

[ -c /dev/sprd_vsp ] || { echo "Treiber nicht geladen (insmod redmi_vsp_drv.ko selbsttest=0 mitschnitt=1)"; exit 1; }
[ "$(cat /sys/module/redmi_vsp_drv/parameters/mitschnitt)" = "Y" ] || { echo "mitschnitt ist aus"; exit 1; }
ls "$ORDNER"/v_*.h264 >/dev/null 2>&1 || { echo "keine v_*.h264 in $ORDNER"; exit 1; }

cp -n "$TEST/test.h264" "$TEST/test.h264.original"

for v in "$ORDNER"/v_*.h264; do
	name=$(basename "$v" .h264)
	name=${name#v_}
	cp "$v" "$TEST/test.h264"

	rm -f "$TEST"/aus_sw/bild_*.nv12 "$TEST"/aus_hw/bild_*.nv12

	# Software zuerst (Massstab), dann Hardware mit Mitschnitt
	timeout 120 redmi-vsp-lauf.sh sw >/dev/null 2>&1
	dmesg -C
	dmesg -w | grep --line-buffered " MS " > "$ORDNER/ms_$name.txt" &
	sleep 1
	ergebnis=$(timeout 120 redmi-vsp-lauf.sh hw 2>&1 | grep "^fertig")
	sleep 2
	pkill -x dmesg

	gleich=0; anders=0
	for f in "$TEST"/aus_hw/bild_*.nv12; do
		[ -e "$f" ] || continue
		b=$(basename "$f")
		if [ "$(md5sum < "$f")" = "$(md5sum < "$TEST/aus_sw/$b" 2>/dev/null)" ]; then
			gleich=$((gleich + 1))
		else
			anders=$((anders + 1))
		fi
	done
	echo "$name: $ergebnis | bitgleich $gleich, anders $anders | $(wc -l < "$ORDNER/ms_$name.txt") Zeilen Mitschnitt"
done

cp "$TEST/test.h264.original" "$TEST/test.h264"
echo "test.h264 wiederhergestellt"
