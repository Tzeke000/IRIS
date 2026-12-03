#!/bin/bash
# land_guard.sh LAND_OUTPUT_FILE "ALLOW_REGEX" — may a ship go on after a `vr.sh land`? exit 0 = yes, 4 = STOP (prints why), 5 = no LAND line.
# One guard for every ship script (12-02 shipD deployed past a NEW land red; 12-03 shipE let `push: CRASHED` through because a crash
# writes no FAIL line and the only FAIL was allowlisted). Rules: a GREEN land passes; a RED land passes ONLY if it has FAIL lines and
# every one matches ALLOW (verified pre-existing reds) AND no suite CRASHED / was KILLED / printed no PASS/FAIL.
OUT=${1:?land output file}; ALLOW=${2:-'^$^'}
L=$(grep '^LAND' "$OUT" | tail -1); [ -z "$L" ] && { echo "land_guard: NO LAND LINE — STOP"; tail -15 "$OUT"; exit 5; }
echo "$L" | grep -q ' RED ' || exit 0
LOG=$(echo "$L" | grep -o 'log [^ ]*' | cut -d' ' -f2)
FAILS=$(grep -h '^FAIL' "$LOG" 2>/dev/null | grep -v '^$')
NEW=$(echo "$FAILS" | grep -v '^$' | grep -Ev "$ALLOW")
CR=$(grep -hE '^✗ [^:]+: (CRASHED|KILLED)|no PASS/FAIL' "$LOG" 2>/dev/null)
[ -z "$FAILS" ] && [ -z "$CR" ] && CR="RED with no FAIL lines (read $LOG)"
[ -n "$NEW$CR" ] && { echo "land_guard: STOP — not verified pre-existing:"; printf '%s\n' "$NEW" "$CR" | grep -v '^$' | head -12; exit 4; }
echo "land_guard: RED only on allowlisted pre-existing fails — continuing"; exit 0
