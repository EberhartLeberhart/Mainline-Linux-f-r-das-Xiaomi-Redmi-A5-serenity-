#!/bin/sh
# Redmi A5: eine vendor_boot nehmen und nur ihre Ramdisk ersetzen (auf dem PC).
#
#   vendorboot_mit_ramdisk.sh VORLAGE.img RAMDISK.cpio AUSGABE.img
#
# Gerätebaum, Befehlszeile und bootconfig bleiben exakt wie in der Vorlage.
set -eu
VORLAGE=$1; RD=$2; AUS=$3
MKB=${MKB:-$HOME/mkbootimg-aosp}
W=$(mktemp -d)
python3 "$MKB/unpack_bootimg.py" --boot_img "$VORLAGE" --out "$W/aus" --format=mkbootimg > "$W/args"
cp "$RD" "$W/aus/vendor_ramdisk00"
eval "python3 \"$MKB/mkbootimg.py\" $(cat "$W/args") --vendor_boot \"$AUS\""
python3 "$MKB/unpack_bootimg.py" --boot_img "$AUS" --out "$W/pruef" > /dev/null
cmp "$W/pruef/dtb" "$W/aus/dtb" && cmp "$W/pruef/vendor_ramdisk00" "$RD" && echo "OK: Geraetebaum unveraendert, Ramdisk ersetzt"
ls -l "$AUS"; rm -rf "$W"
