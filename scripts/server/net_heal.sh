#!/bin/bash
# net_heal.sh — root timer (iris-net-heal.timer, every 30 s). 12-11 outage: networkd hit a netlink timeout at 15:52
# ("Could not set route: Connection timed out" ⇒ eth0 Failed), stopped renewing DHCP, and the 4 h lease expired at
# 18:41 — VM alive but unreachable (no ssh/Discord/app) until Zeke power-cycled it. Guard: eth0 failed / no IPv4 /
# no default route ⇒ `networkctl reconfigure eth0`. Logs to the journal (tag iris-net-heal).
IF=${1:-eth0}
state=$(networkctl list --no-legend "$IF" 2>/dev/null | awk '{print $5}')
ip -4 -o addr show dev "$IF" | grep -q inet && ip -4 route show default dev "$IF" | grep -q . && [ "$state" != failed ] && exit 0
logger -t iris-net-heal "$IF unhealthy (setup=$state, ipv4=$(ip -4 -o addr show dev "$IF" | wc -l), defroute=$(ip -4 route show default dev "$IF" | wc -l)) ⇒ networkctl reconfigure"
networkctl reconfigure "$IF"
