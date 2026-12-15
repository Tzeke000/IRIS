#!/usr/bin/env bash
# scripts/server/new_room_check.sh [snapshot] — "did the network change under me?" (Zeke 12-15: room move 12-16).
# snapshot = save today's facts to state/network_baseline.json (git-ignored; the repo is PUBLIC — no addresses here).
# (no arg)  = compare now vs the baseline and print plain-language lines for Zeke: what changed + what to do.
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
B="$ROOT/state/network_baseline.json"
facts() {
  local gw gwmac pub inet ts tower temple
  gw=$(ip route | awk '/^default/{print $3; exit}')
  gwmac=$(ip neigh show "$gw" 2>/dev/null | awk '{print $5; exit}')
  pub=$(timeout 8 curl -s https://api.ipify.org || echo "")
  inet=$(timeout 8 curl -s -o /dev/null -w '%{http_code}' https://api.anthropic.com/ || echo 000)
  ts=$(timeout 8 tailscale status --json 2>/dev/null | python3 -c 'import json,sys;print(json.load(sys.stdin).get("BackendState",""))' 2>/dev/null)
  tower=$(timeout 10 ssh -o BatchMode=yes -o ConnectTimeout=6 tower 'echo ok' 2>/dev/null | tr -d '\r')
  temple=$(grep -oE 'TEMPLE_HOST=[^ ]+' ~/.iris_private.env 2>/dev/null | cut -d= -f2 | xargs -r -I{} timeout 4 bash -c 'echo > /dev/tcp/{}/22' 2>/dev/null && echo ok)
  python3 - "$gw" "$gwmac" "$pub" "$inet" "$ts" "$tower" "$temple" <<'EOF'
import json, sys
k = ["gateway", "gateway_mac", "public_ip", "internet_http", "tailscale", "tower", "temple_ssh"]
print(json.dumps(dict(zip(k, sys.argv[1:]))))
EOF
}
now=$(facts)
if [ "${1:-}" = snapshot ]; then echo "$now" > "$B"; echo "baseline saved ($B)"; exit 0; fi
python3 - "$B" "$now" <<'EOF'
import json, sys
try: b = json.load(open(sys.argv[1]))
except Exception: b = {}
n = json.loads(sys.argv[2]); out = []
if n["internet_http"] in ("", "000"): out.append("✗ NO INTERNET — I can't think. Check the eero app / modem first.")
else: out.append("✓ internet OK")
if b and n["gateway_mac"] != b.get("gateway_mac"): out.append("⚠ different router than before — local addresses + the temple port-forward (UDP 7777) need redoing in the new router.")
elif b: out.append("✓ same router (eero) — local addresses + temple port-forward carry over")
if b and n["public_ip"] and n["public_ip"] != b.get("public_ip"): out.append("⚠ new public IP — friends' temple invites/join may need refreshing (I can do it).")
out.append("✓ Tailscale up" if n["tailscale"] == "Running" else f"⚠ Tailscale: {n['tailscale'] or 'not running'} — may need a re-login (that's yours)")
out.append("✓ tower reachable" if n["tower"] == "ok" else "⚠ can't reach the tower yet (is it on / on the same network?)")
out.append("✓ temple box reachable" if n["temple_ssh"] == "ok" else "⚠ temple box (CT 110) not answering — check Proxmox")
print("\n".join(out))
EOF
