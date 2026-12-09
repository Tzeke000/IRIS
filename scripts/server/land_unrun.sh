#!/bin/bash
# land_unrun.sh LAND_OUTPUT_OR_LOG [--run]  — which suites did a land PLAN but never RUN (a red stage skips every later stage)?
# Prints them; --run feeds them to `vr.sh regress --shards auto --only …` on live main (run it from a bgjob: bgjob.sh --serial NAME …).
# Why (12-08): HF16 shipped with 11/75 planned suites run and HF15 with its unit stage unrun; I rebuilt this list by hand twice.
# land_guard.sh now STOPs such a ship; this is the tool to finish the gate (or post-ship catch-up). list: none
set -u
IN=${1:?land output (scratch/jobs/shipX_land.out / shipX.out) or state/vr_regress/land_*.log}
if grep -q '^LAND ' "$IN"; then LOG=$(grep '^LAND ' "$IN" | tail -1 | grep -o 'log [^ ]*' | cut -d' ' -f2); else LOG=$IN; fi
STAMP=$(basename "$LOG" .log | sed 's/^land_//')
FULL=$(grep -o 'full log: [^ )]*' "$IN" 2>/dev/null | tail -1 | cut -d' ' -f3)   # the land output names it; its stamp can be 1 s off the summary's
[ -f "$FULL" ] || FULL=$(ls /data/projects/vr_iris/harness/run/land_${STAMP%??}*.log 2>/dev/null | head -1)
[ -f "$FULL" ] || { echo "land_unrun: no full log for $LOG (looked for harness/run/land_${STAMP}_*.log)"; exit 3; }
PLAN=$(grep -hoE '(suites for this land|smoke tier \([0-9]+ from tiers.txt\)): .*' "$FULL" | sed 's/^[^:]*: //' | tr ' ' '\n' | grep -v '^$' | sort -u)
RAN=$(grep -hE '^[✓✗◐] ' "$LOG" | sed -E 's/^[✓✗◐] ([^:]+):.*/\1/' | sort -u)
UNRUN=$(comm -23 <(echo "$PLAN") <(echo "$RAN") | tr '\n' ' ')
echo "land_unrun: $(echo "$RAN" | grep -c .) of $(echo "$PLAN" | grep -c .) planned suites ran · $(wc -w <<<"$UNRUN") never ran:"
echo "$UNRUN"
[ "${2:-}" = --run ] && [ -n "${UNRUN// }" ] && { export PATH=/home/iris/.local/bin:$PATH; cd /data/projects/vr_iris/harness && bash vr.sh regress --shards auto --only "$UNRUN" < /dev/null 2>&1 | tail -60; }
exit 0
