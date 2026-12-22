#!/usr/bin/env bash
# scripts/server/privacy.sh on|off|status — PRIVACY MODE (Zeke 12-15: the new room is shared with a roommate).
# ON  = my EYES parked (camera frames stop, no face study, no keyframes) + the ROOM MIC muted (ears loop sleeps).
#       Discord + typing still reach me; my VR voice is unaffected. It survives restarts and the morning
#       quiet-hours pass (tools/system/eyes_quiet_hours_tool.py honours state/privacy_mode.json).
# OFF = eyes + ears back. Only undoes what privacy itself did.
# Eyes follow within ≤5 min (the runtime thread); I can make it instant with eyes_quiet_hours action=enforce.
# The camera can also simply be UNPLUGGED — that always wins.
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
P="$ROOT/state/privacy_mode.json"; V="$ROOT/state/voice_deliberately_off.json"
case "${1:-status}" in
  on)  printf '{"on": true, "since": "%s"}\n' "$(date +%FT%T)" > "$P"
       grep -Eq '"off": *true' "$V" 2>/dev/null || printf '{"off": true, "why": "privacy mode", "since": "%s"}\n' "$(date +%FT%T)" > "$V"
       echo "privacy ON: room mic muted now; eyes park within 5 min" ;;
  off) rm -f "$P"
       grep -q '"privacy mode"' "$V" 2>/dev/null && rm -f "$V"   # the quiet-hours timer re-mutes at night by itself
       echo "privacy OFF: room mic back now; eyes reopen within 5 min" ;;
  status) if [ -f "$P" ]; then echo "privacy ON ($(cat "$P"))"; else echo "privacy OFF"; fi
          [ -f "$V" ] && echo "voice flag: $(cat "$V")" ;;
  *) echo "usage: privacy.sh on|off|status"; exit 2 ;;
esac
