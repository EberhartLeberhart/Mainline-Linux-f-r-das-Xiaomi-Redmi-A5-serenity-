#!/bin/bash
# vendorboot_dt_aendern.sh - in einer FERTIGEN vendor_boot nur den Geraetebaum aendern (fdtput),
# alles andere (Ramdisk mit Selbstpruefung, Befehlszeile, bootconfig) bleibt Byte fuer Byte gleich.
#
#   vendorboot_dt_aendern.sh VORLAGE.img AUSGABE.img <knoten> <eigenschaft> <wert> [...]
#   Beispiel: vendorboot_dt_aendern.sh vb_h2_selbst.img vb_h2_modem.img /soc/modem@65003400 status okay
set -e
HIER=$(dirname "$(readlink -f "$0")")
VORLAGE=$1; AUS=$2; shift 2
[ -f "$VORLAGE" ] && [ -n "$AUS" ] && [ $(( $# % 3 )) -eq 0 ] && [ $# -gt 0 ] || { sed -n 2,7p "$0"; exit 1; }
MKB=${MKB:-$HOME/mkbootimg-aosp}
command -v fdtput >/dev/null || { echo "FEHLER: fdtput fehlt -> sudo apt install device-tree-compiler"; exit 1; }
W=$(mktemp -d)
python3 "$MKB/unpack_bootimg.py" --boot_img "$VORLAGE" --out "$W/aus" --format=mkbootimg > "$W/args"
# DT-Tabelle: 0x40 Byte Kopf + genau ein Eintrag (wrap_dtb.py); den Geraetebaum dahinter herausloesen
python3 - "$W/aus/dtb" "$W/alt.dtb" <<'PY'
import struct, sys
d = open(sys.argv[1], 'rb').read()
magie, gesamt, _, _, anzahl = struct.unpack_from('>5I', d, 0)
assert magie == 0xd7b7ab1e and anzahl == 1, 'unerwartete DT-Tabelle'
laenge, versatz = struct.unpack_from('>2I', d, 0x20)
assert d[versatz:versatz + 4] == b'\xd0\x0d\xfe\xed', 'kein FDT im Eintrag'
open(sys.argv[2], 'wb').write(d[versatz:versatz + laenge])
PY
python3 "$HIER/wrap_dtb.py" "$W/alt.dtb" "$W/pruef.dtb" > /dev/null
cmp -s "$W/pruef.dtb" "$W/aus/dtb" || { echo "FEHLER: Tabelle laesst sich nicht 1:1 nachbauen - Abbruch"; exit 1; }
cp "$W/alt.dtb" "$W/neu.dtb"
while [ $# -gt 0 ]; do
    echo ">>> $1  $2: $(fdtget "$W/neu.dtb" "$1" "$2" 2>&1) -> $3"
    fdtput -t s "$W/neu.dtb" "$1" "$2" "$3"; shift 3
done
python3 "$HIER/wrap_dtb.py" "$W/neu.dtb" "$W/aus/dtb" > /dev/null
eval "python3 \"$MKB/mkbootimg.py\" $(cat "$W/args") --vendor_boot \"$AUS\""
python3 "$MKB/unpack_bootimg.py" --boot_img "$AUS" --out "$W/pruef" > /dev/null
python3 "$MKB/unpack_bootimg.py" --boot_img "$VORLAGE" --out "$W/vorher" > /dev/null
cmp "$W/pruef/vendor_ramdisk00" "$W/vorher/vendor_ramdisk00" && echo "OK: Ramdisk unveraendert"
diff <(dtc -q -I dtb -O dts "$W/alt.dtb") <(dtc -q -I dtb -O dts "$W/neu.dtb") && echo "(keine DT-Aenderung?)" || true
ls -l "$AUS"; rm -rf "$W"
