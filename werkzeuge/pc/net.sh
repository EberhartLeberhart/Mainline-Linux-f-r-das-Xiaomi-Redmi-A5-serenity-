#!/bin/bash
# USB-Netz zum Redmi einrichten (nach jedem Handy-Neustart), dazu Internet fuer das Handy ueber den PC (NAT).
#
# Auch als Starter auf dem Desktop nutzbar ("im Terminal ausfuehren"): am Ende wartet das Fenster
# auf Enter, damit man das Ergebnis lesen kann. Aus anderen Skripten: NET_SH_OHNE_PAUSE=1 net.sh
# Rueckgabe: 0 = Handy antwortet, 1 = kein Handy oder keine Antwort.
HANDY=192.168.7.2
PC=192.168.7.1

ende() {
    echo "$1"
    [ -t 0 ] && [ -z "$NET_SH_OHNE_PAUSE" ] && read -r -p "Enter zum Schliessen " _
    exit "${2:-0}"
}

echo ">>> warte auf Redmi-USB-Netz ..."
for i in $(seq 1 60); do
    IF=$(ip -br link | awk '/^(usb|enx)/{print $1; exit}')
    [ -n "$IF" ] && break
    sleep 1
done
[ -z "$IF" ] && ende "kein Redmi gefunden (60 s)" 1
echo ">>> Schnittstelle: $IF"

sudo nmcli dev set "$IF" managed no 2>/dev/null      # sonst nimmt NetworkManager die Adresse wieder weg
sudo ip addr replace $PC/24 dev "$IF"
sudo ip link set "$IF" up

# Internet fuer das Handy: ueber die Schnittstelle, die am PC die Standardroute hat (WLAN oder LAN)
RAUS=$(ip route show default | awk '{for (i = 1; i < NF; i++) if ($i == "dev") { print $(i + 1); exit }}')
if [ -n "$RAUS" ] && [ "$RAUS" != "$IF" ]; then
    sudo sysctl -qw net.ipv4.ip_forward=1
    sudo iptables -t nat -C POSTROUTING -s 192.168.7.0/24 -o "$RAUS" -j MASQUERADE 2>/dev/null ||
        sudo iptables -t nat -A POSTROUTING -s 192.168.7.0/24 -o "$RAUS" -j MASQUERADE
    sudo iptables -C FORWARD -i "$IF" -o "$RAUS" -j ACCEPT 2>/dev/null ||
        sudo iptables -A FORWARD -i "$IF" -o "$RAUS" -j ACCEPT
    sudo iptables -C FORWARD -i "$RAUS" -o "$IF" -m state --state RELATED,ESTABLISHED -j ACCEPT 2>/dev/null ||
        sudo iptables -A FORWARD -i "$RAUS" -o "$IF" -m state --state RELATED,ESTABLISHED -j ACCEPT
    echo ">>> Internet fuer das Handy ueber $RAUS"
else
    echo ">>> keine Standardroute am PC - das Handy bekommt kein Internet"
fi

echo ">>> warte auf Antwort vom Handy ..."
for i in $(seq 1 30); do
    ping -c 1 -W 1 $HANDY >/dev/null 2>&1 && ende ">>> Redmi erreichbar ueber $IF ($HANDY)" 0
done
ende ">>> $IF ist da, aber das Redmi antwortet nicht (30 s)" 1
