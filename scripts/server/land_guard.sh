#!/bin/bash
# land_guard.sh LAND_OUTPUT_FILE "ALLOW_REGEX" — may a ship go on after a `vr.sh land`? exit 0 = yes, 4 = STOP (prints why), 5 = no LAND line.
# One guard for every ship script (12-02 shipD deployed past a NEW land red; 12-03 shipE let `push: CRASHED` through because a crash
# writes no FAIL line and the only FAIL was allowlisted). Rules: a GREEN land passes; a RED land passes ONLY if it has FAIL lines and
# every one matches ALLOW (verified pre-existing reds) AND no suite CRASHED / was KILLED / printed no PASS/FAIL.
OUT=${1:?land output file}; ALLOW=${2:-'^$^'}
# (12-03) every ALLOW alternative must NAME a failure (≥ 12 chars of its text) — bare check ids like "T1 " or "D1 " matched unrelated
# suites' checks twice on 12-03 (T1 = 4 different checks). A loose allowlist is refused, not silently trusted.
SHORT=$(echo "$ALLOW" | sed 's/^\^FAIL (//; s/)$//' | tr '|' '\n' | awk 'length($0) < 12' | head -3)
[ -n "$SHORT" ] && [ "$ALLOW" != '^$^' ] && { echo "land_guard: ALLOW entries too short to name one failure: $(echo $SHORT | tr '\n' ' ')— STOP"; exit 4; }
L=$(grep '^LAND' "$OUT" | tail -1); [ -z "$L" ] && { echo "land_guard: NO LAND LINE — STOP"; tail -15 "$OUT"; exit 5; }
echo "$L" | grep -q ' RED ' || exit 0
LOG=$(echo "$L" | grep -o 'log [^ ]*' | cut -d' ' -f2)
FAILS=$(grep -h '^FAIL' "$LOG" 2>/dev/null | grep -v '^$')
NEW=$(echo "$FAILS" | grep -v '^$' | grep -Ev "$ALLOW")
CR=$(grep -hE '^✗ [^:]+: (CRASHED|KILLED)|no PASS/FAIL' "$LOG" 2>/dev/null)
[ -z "$FAILS" ] && [ -z "$CR" ] && CR="RED with no FAIL lines (read $LOG)"
[ -n "$NEW$CR" ] && { echo "land_guard: STOP — not verified pre-existing:"; printf '%s\n' "$NEW" "$CR" | grep -v '^$' | head -12; exit 4; }
# (12-08) a RED land STOPS at its stage, so every later stage never runs — HF16 shipped past a test-stage red with ~85 % of its
#   suites unrun. Count the suites the land PLANNED (its "suites for this land" + "smoke tier" lines) vs those that printed ✓/✗.
FULL=$(grep -o 'full log: [^ )]*' "$OUT" | tail -1 | cut -d' ' -f3)
PLAN=$(grep -hoE '(suites for this land|smoke tier \([0-9]+ from tiers.txt\)): .*' "$FULL" 2>/dev/null | sed 's/^[^:]*: //' | tr ' ' '\n' | grep -v '^$' | sort -u | wc -l)
RAN=$(grep -hcE '^[✓✗◐] ' "$LOG" 2>/dev/null)
[ "$PLAN" -gt 0 ] && [ "$RAN" -lt $(( PLAN * 9 / 10 )) ] && { echo "land_guard: STOP — the land stopped early: $RAN of $PLAN planned suites ran (a red stage skips every later stage). Run the rest (vr.sh regress --only …) or fix + re-land."; exit 4; }
echo "land_guard: RED only on allowlisted pre-existing fails — continuing ($RAN of $PLAN planned suites ran)"; exit 0
