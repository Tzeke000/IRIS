#!/usr/bin/env bash
# scripts/server/start_iris_cli_linux.sh - the Linux twin of start_iris.bat + iris_cold_wake.py
# (2026-10-07): the CLI way - an interactive Claude Code session in tmux "iris", opened with the
# cold-wake message. The tower needed winpty to answer the two development-channel prompts;
# here tmux send-keys does it. Started only through ~/iris_start.sh (IRIS_START_GATE), like the
# SDK launcher. IRIS_ROLE=staging falls through to the runtime-only dry run (no cognition).
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT" || exit 2
if [ "${IRIS_ROLE:-live}" = "staging" ]; then exec "$ROOT/scripts/server/start_iris_linux.sh" opus; fi
if [ -z "${IRIS_START_GATE:-}" ]; then
  echo "REFUSED: not started through ~/iris_start.sh (IRIS_START_GATE unset)."; exit 3
fi
mkdir -p "$ROOT/.tmp"
# V3 step 1.6: ONE lock for every tree (~/IRIS/.tmp/launcher.lock; stack_launch.sh exports IRIS_LAUNCHER_LOCK)
LOCK="${IRIS_LAUNCHER_LOCK:-$HOME/IRIS/.tmp/launcher.lock}"
mkdir -p "$(dirname "$LOCK")"
exec 9>"$LOCK"
flock -n 9 || { echo "another launcher holds $LOCK - standing down"; exit 10; }
pkill -u "$(id -u)" -f "$ROOT/iris_runtime.py" 2>/dev/null
for p in 5876; do fuser -k -n tcp "$p" >/dev/null 2>&1; done
export PATH="$HOME/.local/bin:$HOME/.bun/bin:$PATH"
# 11-30: 1-year token from `claude setup-token` (the browser login expired 12-02..05); tmux does not carry the user manager env
[ -r "$HOME/.iris_auth/token" ] && export CLAUDE_CODE_OAUTH_TOKEN="$(cat "$HOME/.iris_auth/token")"
MSG_FILE="$ROOT/scripts/iris_cold_wake_msg.local.txt"
if [ -s "$MSG_FILE" ]; then MSG="$(cat "$MSG_FILE")"; else MSG="Read the memories you need to (MEMORY.md CORE and the READ FIRST handoff)."; fi
# answer the two development-channel confirmation prompts, as winpty did on the tower
if [ -n "${TMUX:-}" ]; then ( sleep 8; tmux send-keys -t iris Enter; sleep 4; tmux send-keys -t iris Enter ) & fi
exec claude --model claude-opus-5-5 --dangerously-skip-permissions \
  --dangerously-load-development-channels server:iris \
  --channels plugin:discord@claude-plugins-official server:iris -- "$MSG"
