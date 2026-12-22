#!/usr/bin/env bash
# bgjob.sh NAME SCRIPT_OR_CMD... — start a long job in ITS OWN systemd user unit (iris-NAME) that survives a stack
# restart, logs to scratch/jobs/NAME.out and wakes me with job_done when it exits (via job_notify.sh).
# Why (11-11): I started `systemd-run … bash scripts/server/job_notify.sh …` from a cwd outside the repo TWICE in a
# day — systemd-run's cwd is $HOME, the RELATIVE path failed (status 127), and the job "ran" for 0 s while I waited
# on it. Everything here is resolved to ABSOLUTE paths; a relative SCRIPT arg is resolved against the CALLER's cwd.
#   bgjob.sh rerun8 /home/iris/IRIS/scratch/lands_1110/rerun8.sh      (a script: run with bash)
#   bgjob.sh flyre -- bash vr.sh mp flycarmp                           (any command; runs in the caller's cwd)
#   bgjob.sh --serial NAME SCRIPT…   (11-26) queue behind every other --serial job (one flock): lane-hungry checks
#                                    (lands, owed suites, A/Bs, parity) run ONE AT A TIME instead of starving each other
set -euo pipefail
# (hfleet-1122) a locked-down helper has no user bus, so systemd-run cannot work there - and a unit it COULD start would
# outlive the helper. Say so up front instead of a cryptic "Failed to connect to bus".
if [ -n "${IRIS_LOCKDOWN:-}" ]; then
  echo "bgjob.sh: refused inside a locked-down helper (no user bus; nothing may outlive the helper). Run the command in the FOREGROUND (it is capped by your own unit), or give Iris the exact command to run from her session." >&2
  exit 77
fi
SERIAL=; [ "${1:-}" = --serial ] && { SERIAL=1; shift; }
NAME=${1:?NAME}; shift
IRIS=/home/iris/IRIS; OUT=$IRIS/scratch/jobs/$NAME.out; mkdir -p "$IRIS/scratch/jobs"
if [ "${1:-}" = "--" ]; then shift; CMD=("$@"); else S=$(readlink -f "$1"); shift; [ -f "$S" ] || { echo "no such script: $S"; exit 2; }
  # (12-03) run a PRIVATE SNAPSHOT: bash reads a script as it runs, so editing the original mid-run (done twice on 12-03: abC2web, shipF)
  # makes the running job execute half-old/half-new bytes. Now the original is free to edit; only the snapshot runs.
  SNAP="$IRIS/scratch/jobs/.run/$NAME.$(date +%s).sh"; mkdir -p "$(dirname "$SNAP")"; cp "$S" "$SNAP"; CMD=(bash "$SNAP" "$@"); fi
[ -n "$SERIAL" ] && CMD=(flock /data/projects/vr_iris/.iris_serial.lock "${CMD[@]}")
systemctl --user is-active -q "iris-$NAME" && { echo "iris-$NAME is already running"; exit 1; }
# (11-19) systemd-run does NOT inherit the caller's env: `RB_TAGS=… RB_ATTR=1 bgjob.sh …` ran a plain 27-min renderbudget and
# `VR_PROJECT=<wt> bgjob.sh …` would have tested MAIN, not the worktree. Pass the harness knobs through (and say so).
ENVARGS=()
while IFS='=' read -r k _; do
  case "$k" in VR_SUITE_OWNER|VR_IN_LANE|VR_LANE|VR_FGLOG|VR_BG|VR_LOG|VR_QUIET_HELD) continue;; esac   # vr.sh's INTERNAL state (test_opsguard's unset list) — never leak a caller's
  case "$k" in VR_*|RB_*|TL_*|CLIENTSMOKE_*|GATE_*|REGRESS_*|LIVE_*|ZFIGHT_*|MP_*|XR_*) ENVARGS+=(--setenv="$k=${!k}");; esac
done < <(env)
# (12-19) the user manager's PATH lacks ~/.local/bin ⇒ a bare `vr.sh` in a job died rc 127 (hf25). Always carry it.
ENVARGS+=(--setenv="PATH=$HOME/.local/bin:$PATH")
[ ${#ENVARGS[@]} -gt 0 ] && echo "env → job: ${ENVARGS[*]//--setenv=/}"
# (loadproof-1124) start on the POOL cores (harness tools/cpuplan.sh; a sched affinity, not a cpuset): lanes it starts re-pin
CPUPOOL=$(bash /data/projects/vr_iris/harness/tools/cpuplan.sh pool 2>/dev/null); [ -n "$CPUPOOL" ] && [ "${IRIS_CPU_POOL:-1}" != 0 ] && ENVARGS+=(-p "CPUAffinity=$CPUPOOL")
# (12-21) OOMPolicy=continue: the default (stop) killed the WHOLE unit, job_notify.sh included, when one engine was OOM-killed ⇒ a dead ship
# never woke me and I told Zeke it was still running for 1.5 h. Now the job sees its child die, exits, and job_done fires.
systemd-run --user --unit="iris-$NAME" --collect -p OOMPolicy=continue --working-directory="$PWD" "${ENVARGS[@]}" \
  bash "$IRIS/scripts/server/job_notify.sh" "$NAME" "$OUT" -- "${CMD[@]}" >/dev/null 2>&1
sleep 2
if systemctl --user is-active -q "iris-$NAME"; then echo "started iris-$NAME · out $OUT"
else echo "✗ iris-$NAME is NOT running 2 s after start:"; journalctl --user -u "iris-$NAME" -n 5 --no-pager | tail -5; exit 1; fi
