#!/bin/bash
# Run the REAL app (vite build) in a headless browser against a fake backend: no tower, no live runtime, no GPU.
#   sandbox/run.sh                 build + every scenario in parallel, rc 1 if any fails
#   sandbox/run.sh drop sendfail   just these
# Needs node and a chromium + playwright venv (defaults: the server's cloak venv; override with env).
export PATH=/home/iris/opt/node22/bin:$PATH
PLAY=${SANDBOX_PLAYWRIGHT_PY:-/home/iris/venvs/cloak/bin/python}
cd "$(dirname "$0")/.." || exit 2
OUT=$(mktemp -d /tmp/iris_app_sandbox.XXXX); trap 'rm -rf "$OUT"' EXIT
VITE_OPERATOR_API=http://127.0.0.1:18976 VITE_DEFAULT_BACKEND=server VITE_IRIS_ORB_TOKEN= VITE_IRIS_SERVER_URL= \
  npx vite build --outDir "$OUT/dist" >"$OUT/build.log" 2>&1 || { tail -20 "$OUT/build.log"; exit 2; }
[ $# -gt 0 ] || set -- $(sed -n 's/^def s_\([a-z]*\).*/\1/p' sandbox/drive.py)
port=$((20000 + $$ % 1200 * 10)); pids=()     # below the ephemeral range (32768+), or a random outgoing connection holds one
for s in "$@"; do port=$((port + 1)); timeout -k 5 80 "$PLAY" sandbox/drive.py "$OUT" $port "$s" & pids+=($!); done
rc=0; for p in "${pids[@]}"; do wait "$p" || rc=1; done; exit $rc
