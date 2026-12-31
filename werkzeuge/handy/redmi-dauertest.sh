#!/bin/sh
# Redmi A5: Neustart-Dauertest fuer Sensorhub und Modem (1.1.2027).
# Wartet, bis beide Dienste fertig sind, und zeigt Mailbox und SIPC-Kanalaufbau des M4
# (die Kanalmeldungen gibt es nur mit dem Debug-Modul sprd_sipc). Sind beide Dienste aktiv,
# startet das Handy neu; sonst bleibt es stehen und zeigt, welcher Fehler es war.
#   redmi-dauertest.sh          ein Durchlauf (bei Erfolg Neustart)
#   redmi-dauertest.sh pruefen  nur anzeigen, kein Neustart
for i in $(seq 40); do
    [ "$(systemctl is-active redmi-sensorhub redmi-modem | grep -c activating)" = 0 ] && break
    sleep 5
done
S=$(systemctl is-active redmi-sensorhub); M=$(systemctl is-active redmi-modem)
echo "Start $(uptime -s)  Sensorhub: $S  Modem: $M  Mailbox: $(grep 641c0000.mailbox /proc/interrupts | awk '{printf "%s ", $2}')"
K=$(dmesg | grep remoteproc2 | grep -E 'opening channel|: opened')
echo "M4 oeffnet: $(echo "$K" | grep -o 'opening channel [0-9]*' | awk '{print $3}' | tr '\n' ' ')  Linux offen: $(echo "$K" | grep -o 'channel [0-9]*: opened' | awk '{print $2}' | tr -d ':' | tr '\n' ' ')"
if [ "$S" = active ] && [ "$M" = active ]; then
    [ "$1" = pruefen ] && { echo ">>> beide ok"; exit 0; }
    echo ">>> beide ok - Neustart"; sync; reboot; exit 0
fi
echo ">>> NICHT ok - kein Neustart"
if dmesg | grep -q 'Der Hub meldet'; then echo "ART: Hub hat geantwortet (Skript/Linux-Seite)"
elif dmesg | grep -q 'failed to send command header: -110'; then echo "ART: ECHTER STUMMER M4 (-110)"
else echo "ART: unklar"; fi
echo "== Kanalaufbau und Sensorhub:"
dmesg | grep remoteproc2 | grep -E 'sipc|shub' | grep -v 'gesendet\|empfangen' | tail -20
journalctl -b -u redmi-sensorhub --no-pager | tail -3
journalctl -b -u redmi-modem --no-pager | tail -2
exit 1
