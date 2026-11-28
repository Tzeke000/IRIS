#!/bin/bash
# wt_prune.sh [--go] [DAYS=3] — reclaim /data from stale LUMEN worktrees (11-28: 1085 wt_* dirs = 1 TB, /data 92%).
# A worktree is STALE when: untouched > DAYS days, no live process has its cwd inside it, no uncommitted changes,
# and it is detached (gate/base snapshots) or its branch is already merged into main/master.
# Default = dry run (prints what would go + total). --go removes them via `git worktree remove` + prune.
set -u
GO=0; [ "${1:-}" = --go ] && { GO=1; shift; }
DAYS=${1:-3}; R=/data/projects/vr_iris
busy=$(for p in /proc/[0-9]*; do readlink "$p/cwd" 2>/dev/null; done | grep "^$R/wt_" | sort -u)
tot=0; n=0
for repo in project harness; do
  base=$(git -C "$R/$repo" branch --show-current)
  merged=$(git -C "$R/$repo" branch --merged "$base" --format='%(refname)')
  git -C "$R/$repo" worktree list --porcelain | awk '/^worktree/{w=$2;b="DETACHED"} /^branch/{b=$2} /^$/{print w, b}' |
  while read -r w b; do
    case $w in "$R"/wt_*) ;; *) continue;; esac
    [ -d "$w" ] || continue
    [ -n "$(find "$w" -maxdepth 0 -mtime -"$DAYS")" ] && continue
    grep -qx "$w.*" <<<"$busy" && continue
    [ "$b" = DETACHED ] || grep -qx "$b" <<<"$merged" || continue
    [ -z "$(git -C "$w" status --porcelain --untracked-files=no 2>/dev/null | head -1)" ] || continue
    kb=$(du -xs "$w" | cut -f1); echo "$kb $w ${b#refs/heads/}"
    [ $GO = 1 ] && git -C "$R/$repo" worktree remove --force "$w"
  done
  [ $GO = 1 ] && git -C "$R/$repo" worktree prune
done | awk -v go=$GO '{t+=$1; n++; if (n<=5) print "  " $2, $3} END{printf "%s %d stale worktrees, %.0f GB\n", (go?"REMOVED":"would remove"), n, t/1048576}'
