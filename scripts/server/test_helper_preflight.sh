#!/bin/bash
# Guard for helper_preflight.py (12-08): a brief naming a tool that does not parse MUST print "PRE-FLIGHT FAILED"; a clean one must not.
# Repro = the real npc_wall_video.gd parse error (`:=` on an Array element) that hid the NPC video for four rounds.
T=$(mktemp -d); trap 'rm -rf $T' EXIT; PY=/home/iris/venvs/iris-v100/bin/python; S=/home/iris/IRIS/scripts/server/helper_preflight.py
printf 'extends SceneTree\nfunc _init():\n\tvar a = [Vector3.UP]\n\tvar side := a[0].cross(Vector3.RIGHT)\n\tquit()\n' > $T/bad.gd
printf 'run %s/bad.gd\n' $T > $T/b1.md; printf 'run %s\n' $S > $T/b2.md
$PY $S $T/b1.md | grep -q "PRE-FLIGHT FAILED" && echo "PASS P1 a tool that does not parse is flagged" || { echo "FAIL P1"; exit 1; }
$PY $S $T/b2.md | grep -q "PRE-FLIGHT FAILED" && { echo "FAIL P2 clean brief flagged"; exit 1; } || echo "PASS P2 a clean brief passes"
