#!/bin/sh
# The ONLY way to launch a Blender render on the server (10-11 OOM crash fix).
# Runs the command as a transient user unit inside iris-workers-render.slice - a child of
# iris-workers.slice, the ONE shared worker cap (MemoryMax 35G + swap 2G for ALL workers together,
# 2026-10-29 code review: the per-unit cap alone let three renders ask for 60 GB on a 47 GB VM) -
# with its own MemoryMax (MEM, default 20G), swap (SWAP, default 2G) and OOMScoreAdjust=500, so a
# runaway render dies alone instead of taking the stack.
# usage: scripts/server/render.sh <unit-name> <command> [args...]
set -e
[ $# -ge 2 ] || { echo "usage: $0 <unit-name> <command> [args...]" >&2; exit 2; }
name=$1; shift
# (hfleet-1122) inside a locked-down helper there is no user bus: run the render IN PLACE - the helper's own worker unit
# already sits in iris-workers.slice with its --mem cap, so a runaway render still dies alone (raise the helper's --mem).
if [ -n "${IRIS_LOCKDOWN:-}" ]; then
  echo "render.sh: in a helper ⇒ rendering in place ($name) inside the helper's own capped unit (MEM/SWAP ignored; nice 10)" >&2
  [ -w /proc/self/oom_score_adj ] && echo 500 > /proc/self/oom_score_adj 2>/dev/null
  exec nice -n 10 "$@"
fi
exec systemd-run --user --unit="$name" --slice=iris-workers-render.slice \
  -p OOMScoreAdjust=500 -p MemoryMax=${MEM:-20G} -p MemorySwapMax=${SWAP:-2G} -p Nice=10 "$@"
