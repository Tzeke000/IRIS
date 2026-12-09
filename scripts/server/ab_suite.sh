#!/bin/bash
# ab_suite.sh [--base REF] [--tip DIR_PAIR|main] [--n N] SUITE...  — is a red NEW or PRE-EXISTING? Run each suite on a BASE tree and a TIP
# tree, N times each, and print one table (pass/fail + the failing check ids per run).
# Why (12-08): I hand-rolled this A/B four times in one day (hf15dalab, powersab, npcab, hf16tri) — twice with bugs (a branch-only
# property on the base; a wrong vr.sh verb). Rule it serves: a red gets its A/B BEFORE anyone hears a theory about it.
#   --base REF   project commit for the base (default: the live main tip); a detached worktree pair wt_abbase_<sha8>_{project,harness}
#                is made once and reused (harness = master at the matching time unless --hbase REF)
#   --tip X      'main' (default) or a worktree prefix like /data/projects/vr_iris/wt_hf16int-1208 (uses X_project + X_harness)
#   SUITE        offline name | mp/NAME | xr/NAME | unit/NAME | perfgate
# Runs SERIALLY through vr.sh (honours the lane pause). Use from a bgjob for anything long:  bgjob.sh --serial ab1 …/ab_suite.sh …
# list: none
set -u
VR=/data/projects/vr_iris; BASE=""; HBASE=""; TIP=main; N=1; S=()
while [ $# -gt 0 ]; do case $1 in --base) BASE=$2; shift 2;; --hbase) HBASE=$2; shift 2;; --tip) TIP=$2; shift 2;; --n) N=$2; shift 2;; *) S+=("$1"); shift;; esac; done
[ ${#S[@]} -gt 0 ] || { sed -n '2,12p' "$0"; exit 2; }
export PATH=/home/iris/.local/bin:$PATH
[ -n "$BASE" ] || BASE=$(git -C $VR/project rev-parse main)
B8=${BASE:0:8}; BP=$VR/wt_abbase_${B8}_project; BH=$VR/wt_abbase_${B8}_harness
if [ ! -d "$BP" ]; then
  git -C $VR/project worktree add -q --detach "$BP" "$BASE" || exit 3
  [ -d $VR/project/.godot ] && cp -a $VR/project/.godot "$BP/" 2>/dev/null
  [ -n "$HBASE" ] || HBASE=$(git -C $VR/harness rev-list -1 --before="$(git -C $VR/project log -1 --format=%cI "$BASE")" master)
  git -C $VR/harness worktree add -q --detach "$BH" "$HBASE" || exit 3
fi
if [ "$TIP" = main ]; then TP=$VR/project; TH=$VR/harness; else TP=${TIP}_project; TH=${TIP}_harness; fi
verb() { case $1 in mp/*) echo "mp ${1#mp/}";; xr/*) echo "xr ${1#xr/}";; unit/*) echo "unitone ${1#unit/}";; perfgate) echo perfgate;; *) echo "test $1";; esac; }
run() { (cd "$3" && VR_PROJECT=$2 VR_HARNESS=$3 timeout 1800 bash vr.sh $(verb "$4") < /dev/null 2>&1) | awk -v s="${4##*/}" '
  /^[✓✗◐] / && index($0, s":") {v=$2" "$3" "$4" "$5" "$6} /^FAIL /{f=f" "$2} END{printf "%-30s %s\n", (v?v:"NO VERDICT"), f}'; }
printf '%-22s %-6s %-4s %s\n' SUITE SIDE RUN RESULT
for s in "${S[@]}"; do for side in base tip; do for i in $(seq 1 "$N"); do
  if [ $side = base ]; then r=$(run base "$BP" "$BH" "$s"); else r=$(run tip "$TP" "$TH" "$s"); fi
  printf '%-22s %-6s %-4s %s   (load1 %s)\n' "$s" $side $i "$r" "$(cut -d' ' -f1 /proc/loadavg)"
done; done; done
echo "# base $B8 ($BP) · tip $TIP · read: red on BOTH = PRE-EXISTING · red on tip only, every run = NEW · mixed = FLAKY (needs more runs)"
