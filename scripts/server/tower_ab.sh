#!/bin/bash
# tower_ab.sh — A/B the SAME suites on Zeke's tower at two PINNED revisions (e.g. live vs a branch), one lane, back to back.
# (11-25: "is this red real or load?" — the tower is the quiet box. Built after two of my own tower jobs went wrong:
#  tower9b4 synced from a worktree a helper kept committing to ⇒ the copy went stale ⇒ every later suite REFUSED;
#  tower9b5 synced pinned revs but `run` compared them to the checkouts ⇒ REFUSED. This does both right.)
#
#   tower_ab.sh NAME A_PROJ A_HARN B_PROJ B_HARN "suite1" "suite2" ...   [env: AB_N=2 runs each, AB_STOP=1245 HHMM]
#   e.g. tower_ab.sh ab9b fe4c3120 c5959216 int9b-1125 int9b-1125 "mp holdset" "mp steal"
#
# Revs may be SHAs or branch names (resolved once at start, so later commits can't move them).
# Runs as a tower_job (admission: Zeke not playing; reserve honoured; wakes me with job_done). Output: state/tower_jobs/NAME.out
# Helpers CAN'T use this (no ssh) — only Iris's session.
set -u
NAME=${1:?NAME}; AP=${2:?A_PROJ}; AH=${3:?A_HARN}; BP=${4:?B_PROJ}; BH=${5:?B_HARN}; shift 5
[ $# -ge 1 ] || { echo "usage: tower_ab.sh NAME A_PROJ A_HARN B_PROJ B_HARN \"suite\" ..." >&2; exit 2; }
P=/data/projects/vr_iris/project; H=/data/projects/vr_iris/harness
r(){ git -C "$1" rev-parse --short "$2" 2>/dev/null || { echo "✗ unknown rev $2 in $1" >&2; exit 2; }; }
AP=$(r $P $AP); AH=$(r $H $AH); BP=$(r $P $BP); BH=$(r $H $BH)
[ -n "$AP" ] && [ -n "$AH" ] && [ -n "$BP" ] && [ -n "$BH" ] || { echo "✗ a revision did not resolve — nothing started" >&2; exit 2; }
J=/home/iris/IRIS/scratch/jobs/$NAME.sh
{
  echo '#!/bin/bash'
  echo "export PATH=/home/iris/.local/bin:\$PATH TL_OWNER=$NAME TL_NO_SYNC_CHECK=1 VR_PROJECT=$P VR_HARNESS=$H"
  echo "TL=$H/tools/tower_lane.sh; N=\${AB_N:-${AB_N:-2}}; STOP=${AB_STOP:-2359}"
  echo "for side in \"A $AP $AH\" \"B $BP $BH\"; do set -- \$side"
  echo '  echo "#### sync $1 project=$2 harness=$3 $(date +%H:%M)"'
  echo '  TL_FORCE_SYNC=1 timeout 900 bash $TL sync --project-rev $2 --harness-rev $3 2>&1 | tail -1'
  echo "  for s in$(printf ' "%s"' "$@"); do for i in \$(seq 1 \$N); do"
  echo '    [ "$(date +%H%M)" -ge "$STOP" ] && { echo "STOP $STOP"; break 3; }'
  echo '    echo "== $1 $s #$i $(date +%H:%M)"'
  echo '    timeout 2400 bash $TL run --lane 1 --mem 12 $s </dev/null 2>&1 | grep -E "^(✓|✗)|^FAIL|SCRIPT ERROR|REFUSED" | head -5'
  echo '  done; done'
  echo 'done; echo "DONE $(date +%H:%M)"'
} > $J
chmod +x $J
exec bash /home/iris/IRIS/scripts/server/tower_job.sh run "$NAME" --ram 12 --timeout ${AB_TIMEOUT:-10800} -- bash $J
