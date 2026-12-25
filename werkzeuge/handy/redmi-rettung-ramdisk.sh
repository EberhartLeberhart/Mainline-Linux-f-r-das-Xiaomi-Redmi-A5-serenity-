#!/bin/sh
# Redmi A5: kleine Rettungs-Ramdisk bauen (auf einem LAUFENDEN Redmi, z. B. Handy 2, als root).
#
#   redmi-rettung-ramdisk.sh pruefen      -> /root/rettung-pruefen.cpio    (e2fsck -n, nur lesen)
#   redmi-rettung-ramdisk.sh reparieren   -> /root/rettung-reparieren.cpio (e2fsck -fy)
#
# Die Ramdisk kommt in die vendor_boot. Der Kernel startet dann statt Ubuntu dieses /init:
# es wartet auf die userdata-Partition, prueft bzw. repariert das ext4-Dateisystem darauf und
# zeigt das Ergebnis auf dem Bildschirm. Es haengt NICHTS ein und schreibt nur im Modus
# "reparieren" (durch e2fsck). Danach bleibt es stehen, bis das Handy ausgeschaltet wird.
set -eu
MODUS=${1:-pruefen}
case "$MODUS" in pruefen|reparieren) ;; *) echo "Modus: pruefen oder reparieren"; exit 1 ;; esac
R=/tmp/rettung-$MODUS
rm -rf "$R"; mkdir -p "$R/dev" "$R/proc" "$R/sys" "$R/bin" "$R/mnt"

# Programme samt Bibliotheken kopieren (Pfade bleiben gleich, damit der Lader sie findet)
kopiere() {
	p=$(command -v "$1"); mkdir -p "$R$(dirname "$p")"; cp -L "$p" "$R$p"
	ldd "$p" 2>/dev/null | grep -o '/[^ ]*' | while read -r l; do
		mkdir -p "$R$(dirname "$l")"; cp -L "$l" "$R$l"
	done
}
command -v cpio >/dev/null || { echo "cpio fehlt: apt install cpio"; exit 1; }
for b in sh e2fsck dumpe2fs grep sleep tail head cat ls mount umount sed sync; do kopiere $b; done
[ -e "$R/bin/sh" ] || ln -s "$(command -v sh)" "$R/bin/sh"

cat > "$R/init" <<INIT
#!/bin/sh
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
mount -t devtmpfs dev /dev; mount -t proc proc /proc; mount -t sysfs sys /sys
echo 1 > /proc/sys/kernel/printk 2>/dev/null
echo; echo "=== Redmi-Rettung, Modus: $MODUS ==="
T=/dev/mmcblk0p81; i=0
while [ ! -b \$T ] && [ \$i -lt 30 ]; do sleep 1; i=\$((i+1)); done
if [ ! -b \$T ]; then echo "FEHLER: \$T nicht gefunden"; ls /dev | grep mmcblk0p8; else
	echo "--- Superblock:"
	dumpe2fs -h \$T 2>&1 | grep -iE "state|magic|errors|mount count|last mount|last write|block count|free blocks|journal" | head -14
INIT
if [ "$MODUS" = pruefen ]; then
	echo '	echo "--- e2fsck -n (nur lesen):"; e2fsck -n -f $T > /e2.log 2>&1; r=$?; tail -22 /e2.log; echo "Rueckgabe von e2fsck: $r"' >> "$R/init"
else
	cat >> "$R/init" <<'REP'
	echo "--- e2fsck -fy (repariert):"; e2fsck -f -y $T > /e2.log 2>&1; r=$?; tail -22 /e2.log; echo "Rueckgabe von e2fsck: $r"
	if [ $r -lt 4 ]; then
		echo "--- zweiter Durchgang (soll sauber sein):"; e2fsck -f -n $T > /e2b.log 2>&1; r2=$?; tail -3 /e2b.log; echo "Rueckgabe: $r2"
		if [ $r2 -eq 0 ] && mount -t ext4 $T /mnt; then
			if [ -f /mnt/etc/redmi/sensorhub.conf ]; then
				sed -i "s/^SENSORHUB=.*/SENSORHUB=aus/" /mnt/etc/redmi/sensorhub.conf
				echo "Sensorhub-Schalter: $(grep ^SENSORHUB /mnt/etc/redmi/sensorhub.conf)"
			fi
			sync; umount /mnt && echo "Dateisystem sauber ausgehaengt"
		fi
	fi
REP
fi
cat >> "$R/init" <<'INIT'
fi
echo "=== fertig. Foto machen, dann Power lange druecken. ==="
while true; do sleep 20; echo; echo "=== Wiederholung ==="; tail -4 /e2.log 2>/dev/null; cat /e2b.log 2>/dev/null | tail -2; done
INIT
chmod 755 "$R/init"
cd "$R" && find . | cpio -o -H newc 2>/dev/null > /root/rettung-$MODUS.cpio
ls -l /root/rettung-$MODUS.cpio; echo "Inhalt:"; find . -type f | head -40
