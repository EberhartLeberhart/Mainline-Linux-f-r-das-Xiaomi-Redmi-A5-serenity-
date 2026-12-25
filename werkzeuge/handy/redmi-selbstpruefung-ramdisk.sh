#!/bin/sh
# Redmi A5: Start-Ramdisk mit Selbstpruefung bauen (auf einem LAUFENDEN Redmi, als root).
#
#   redmi-selbstpruefung-ramdisk.sh        -> /root/selbstpruefung.cpio
#
# Die Ramdisk kommt dauerhaft in die vendor_boot (werkzeuge/pc/vendorboot_mit_ramdisk.sh).
# Bei jedem Start laeuft dann zuerst ihr /init:
#   1. userdata-Partition suchen (ueber PARTNAME, nicht ueber eine feste Nummer)
#   2. e2fsck -p: schnell; repariert nur, was ohne Rueckfrage sicher geht
#   3. nur wenn das nicht reicht: e2fsck -f -y, bei kaputtem Haupt-Superblock mit der Sicherung
#      (-b 32768 -B 4096), bis zu 3 Durchgaenge, jeweils mit Kontrolle (e2fsck -f -n)
#   4. nach einer echten Reparatur: Sensorhub-Schalter auf "aus" (Verdacht vom 25.12.)
#   5. Protokoll nach /var/log/redmi-selbstpruefung.log, dann switch_root nach Ubuntu
# Klappt etwas nicht, bleibt das Handy mit einer Meldung stehen (kein Neustart-Kreislauf).
#
# Vor dem Packen prueft das Skript die Reparatur-Logik an einer Test-Abbilddatei in /tmp
# (sauber + absichtlich zerstoerter Haupt-Superblock). Die echte userdata wird dabei NICHT beruehrt.
set -eu
R=/tmp/selbstpruefung
AUS=/root/selbstpruefung.cpio
rm -rf "$R"; mkdir -p "$R/dev" "$R/proc" "$R/sys" "$R/run" "$R/mnt" "$R/etc" "$R/bin"

kopiere() {
	p=$(command -v "$1") || { echo "fehlt: $1"; exit 1; }
	mkdir -p "$R$(dirname "$p")"; cp -L "$p" "$R$p"
	ldd "$p" 2>/dev/null | grep -o '/[^ ]*' | while read -r l; do
		mkdir -p "$R$(dirname "$l")"; cp -L "$l" "$R$l"
	done
}
for b in sh e2fsck dumpe2fs mount umount switch_root grep sed cat tail sleep sync mkdir date cut mv; do kopiere $b; done
[ -e "$R/bin/sh" ] || ln -s "$(command -v sh)" "$R/bin/sh"
ln -s /proc/mounts "$R/etc/mtab"     # sonst meckert e2fsck ("missing mtab")
# Uhr ist beim Start evtl. noch nicht gestellt: keine zeitabhaengigen Zwangspruefungen
printf '[options]\n\tbroken_system_clock = 1\n' > "$R/etc/e2fsck.conf"

# --- Die eigentliche Logik (wird von /init UND vom Test unten benutzt) -----------------
cat > "$R/selbstpruefung.sh" <<'LOGIK'
# braucht: meldung() ; setzt REPARIERT=0/1 ; Rueckgabe 0 = Dateisystem sauber
pruefe_und_repariere() {
	T=$1; REPARIERT=0
	e2fsck -p "$T" >> /tmp/e2.log 2>&1 && r=0 || r=$?
	meldung "e2fsck -p: Rueckgabe $r"
	[ $r -lt 4 ] && return 0
	REPARIERT=1; n=1
	while [ $n -le 3 ]; do
		if dumpe2fs -h "$T" > /dev/null 2>&1; then
			e2fsck -f -y "$T" >> /tmp/e2.log 2>&1 && r=0 || r=$?
			meldung "Durchgang $n: e2fsck -f -y: Rueckgabe $r"
		else
			e2fsck -f -y -b 32768 -B 4096 "$T" >> /tmp/e2.log 2>&1 && r=0 || r=$?
			meldung "Durchgang $n: Haupt-Superblock kaputt, Reparatur mit Sicherung: Rueckgabe $r"
		fi
		e2fsck -f -n "$T" >> /tmp/e2.log 2>&1 && r2=0 || r2=$?
		meldung "Kontrolle $n: Rueckgabe $r2"
		[ $r2 -eq 0 ] && return 0
		n=$((n+1))
	done
	return 1
}
LOGIK

# --- /init ---------------------------------------------------------------------------
cat > "$R/init" <<'INIT'
#!/bin/sh
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
mount -t devtmpfs dev /dev; mount -t proc proc /proc; mount -t sysfs sys /sys
mount -t tmpfs tmp /tmp 2>/dev/null || mkdir -p /tmp
exec < /dev/console > /dev/console 2>&1
meldung() { echo "[selbstpruefung] $*"; echo "$(cut -d' ' -f1 /proc/uptime)s $*" >> /tmp/protokoll; }
stehenbleiben() {
	meldung "FEHLER: $*"
	echo; echo "=== Selbstpruefung gescheitert. Ubuntu wird NICHT gestartet. ==="
	echo "=== Foto machen. Rettung: vendor_boot mit Rettungs-Ramdisk flashen. ==="
	while true; do sleep 30; echo; echo "=== FEHLER: $* ==="; tail -6 /tmp/e2.log 2>/dev/null; done
}
finde() {
	for u in /sys/class/block/*/uevent; do
		grep -qx PARTNAME=userdata "$u" && { echo "/dev/$(grep ^DEVNAME= "$u" | cut -d= -f2)"; return 0; }
	done; return 1
}
. /selbstpruefung.sh
meldung "Start"
T=""; i=0
while [ $i -lt 30 ]; do T=$(finde) && [ -b "$T" ] && break; T=""; sleep 1; i=$((i+1)); done
[ -n "$T" ] || stehenbleiben "userdata-Partition nach 30 s nicht gefunden"
meldung "userdata = $T"
pruefe_und_repariere "$T" || stehenbleiben "Dateisystem nach 3 Durchgaengen nicht sauber"
mount -t ext4 -o rw "$T" /mnt || stehenbleiben "userdata laesst sich nicht einhaengen"
if [ $REPARIERT = 1 ] && [ -f /mnt/etc/redmi/sensorhub.conf ]; then
	sed -i "s/^SENSORHUB=.*/SENSORHUB=aus/" /mnt/etc/redmi/sensorhub.conf
	meldung "nach Reparatur: $(grep ^SENSORHUB= /mnt/etc/redmi/sensorhub.conf)"
fi
ZIEL=/sbin/init
for a in $(cat /proc/cmdline); do case $a in init=*) ZIEL=${a#init=} ;; esac; done
[ -x /mnt$ZIEL ] || [ -L /mnt$ZIEL ] || stehenbleiben "$ZIEL fehlt auf userdata"
meldung "alles sauber, weiter mit Ubuntu ($ZIEL)"
P=/mnt/var/log/redmi-selbstpruefung.log
mkdir -p /mnt/var/log
{ echo "=== Start $(date '+%F %T') (Uhr evtl. noch nicht gestellt)"; cat /tmp/protokoll
  [ $REPARIERT = 1 ] && { echo "--- e2fsck-Ausgabe:"; cat /tmp/e2.log; }; } >> $P
tail -n 2000 $P > $P.neu && mv $P.neu $P
sync
mount -o remount,ro /mnt || stehenbleiben "userdata laesst sich nicht auf nur-lesen umstellen"
umount /tmp 2>/dev/null
exec switch_root /mnt $ZIEL
stehenbleiben "switch_root gescheitert"
INIT
chmod 755 "$R/init"

# --- Test an einer Abbilddatei (echte userdata wird nicht beruehrt) ---------------------
echo ">>> Test der Reparatur-Logik an /tmp/sp-test.img"
I=/tmp/sp-test.img; rm -f $I /tmp/e2.log
truncate -s 300M $I && mkfs.ext4 -q -F -b 4096 $I
meldung() { echo "    $*"; }
. "$R/selbstpruefung.sh"
echo "  Fall 1: sauberes Dateisystem (erwartet: 0, nicht repariert)"
pruefe_und_repariere $I && e=0 || e=1
[ $e = 0 ] && [ $REPARIERT = 0 ] && echo "  -> OK" || { echo "  -> FALSCH"; exit 1; }
echo "  Fall 2: Haupt-Superblock zerstoert (erwartet: 0, repariert)"
dd if=/dev/zero of=$I bs=1024 seek=1 count=1 conv=notrunc 2>/dev/null
dumpe2fs -h $I > /dev/null 2>&1 && { echo "  -> Zerstoerung hat nicht geklappt"; exit 1; }
pruefe_und_repariere $I && e=0 || e=1
[ $e = 0 ] && [ $REPARIERT = 1 ] && dumpe2fs -h $I > /dev/null 2>&1 && echo "  -> OK" || { echo "  -> FALSCH"; tail -20 /tmp/e2.log; exit 1; }
rm -f $I /tmp/e2.log

# --- cpio (newc) mit Python packen, damit kein cpio-Paket noetig ist ---------------------
python3 - "$R" "$AUS" <<'PY'
import os, sys, stat
wurzel, aus = sys.argv[1], sys.argv[2]
ino = [100]
def eintrag(f, name, mode, daten=b'', rmaj=0, rmin=0):
    n = name.encode() + b'\0'; ino[0] += 1
    kopf = '070701' + ''.join('%08x' % v for v in
        (ino[0], mode, 0, 0, 1, 0, len(daten), 0, 0, rmaj, rmin, len(n), 0))
    f.write(kopf.encode() + n); f.write(b'\0' * ((4 - (110 + len(n)) % 4) % 4))
    f.write(daten); f.write(b'\0' * ((4 - len(daten) % 4) % 4))
with open(aus, 'wb') as f:
    for d, dirs, files in os.walk(wurzel):
        dirs.sort(); rel = os.path.relpath(d, wurzel)
        if rel != '.': eintrag(f, rel, stat.S_IFDIR | 0o755)
        for x in sorted(files):
            p = os.path.join(d, x); r = os.path.normpath(os.path.join(rel, x)); st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode): eintrag(f, r, stat.S_IFLNK | 0o777, os.readlink(p).encode())
            else: eintrag(f, r, stat.S_IFREG | (st.st_mode & 0o777), open(p, 'rb').read())
        for x in sorted(dirs):  # symlinks auf Verzeichnisse
            p = os.path.join(d, x)
            if os.path.islink(p): eintrag(f, os.path.normpath(os.path.join(rel, x)), stat.S_IFLNK | 0o777, os.readlink(p).encode())
    eintrag(f, 'dev/console', stat.S_IFCHR | 0o600, rmaj=5, rmin=1)
    eintrag(f, 'TRAILER!!!', 0)
PY
ls -l "$AUS"; md5sum "$AUS"
echo ">>> fertig. Inhalt:"; (cd "$R" && find . -type f | sort | head -50)
