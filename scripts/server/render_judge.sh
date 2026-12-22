#!/usr/bin/env bash
# render_judge.sh — an INDEPENDENT judge scores renders/stills against a brief (and optionally a target image) before
# Iris or Zeke sees them: the builder never grades its own work (pattern: dream-loop Pro judge + effekseer-vfx-skill
# vfx-review, 11-30). The judge is a fresh `claude -p` with Read only; it never sees the code/recipe, only the brief.
#
# usage: render_judge.sh BRIEF.(md|txt|json) IMAGE [IMAGE..] [--target REF.png] [--prev VERDICT.json] [--out V.json]
#   prints the verdict JSON (also written to --out, default <first image>.verdict.json); exit 0 = ship, 1 = iterate, 2 = error
#   env JUDGE_MODEL (default claude-opus-5-6), JUDGE_EFFORT (default low).
set -euo pipefail
[ $# -ge 2 ] || { sed -n 2,9p "$0"; exit 2; }
BRIEF=$(readlink -f "$1"); shift
IMGS=(); TARGET=; PREV=; OUT=
while [ $# -gt 0 ]; do case $1 in
  --target) TARGET=$(readlink -f "$2"); shift;; --prev) PREV=$(readlink -f "$2"); shift;; --out) OUT=$2; shift;;
  *) IMGS+=("$(readlink -f "$1")");; esac; shift; done
OUT=$(readlink -f "${OUT:-${IMGS[0]%.*}.verdict.json}")
W=$(mktemp -d /tmp/render_judge.XXXXXX); trap 'rm -rf "$W"' EXIT
# downscale every picture to <=900 px JPEG first (a big image Read wedges the host; CORE rule)
python3 -I - "$W" "${IMGS[@]}" ${TARGET:+"$TARGET"} <<'PY'
import sys; from PIL import Image
w, *paths = sys.argv[1:]
for i, p in enumerate(paths):
    im = Image.open(p).convert('RGB'); im.thumbnail((900, 900)); im.save(f'{w}/{i:02d}.jpg', quality=82)
PY
N=${#IMGS[@]}; LIST=$(for i in $(seq 0 $((N-1))); do printf '%s/%02d.jpg ' "$W" "$i"; done)
REF=${TARGET:+"TARGET (the look to reach): $W/$(printf %02d "$N").jpg"}
cp "$BRIEF" "$W/brief.txt"; [ -n "$PREV" ] && cp "$PREV" "$W/prev.json"
cat > "$W/prompt.md" <<EOF
You are an independent art judge. You did not make this and have not seen how it was made. Read the brief
$W/brief.txt, then look at every candidate image: $LIST
${REF:-No target image: judge against the brief.} ${PREV:+Previous verdict: $W/prev.json (stay consistent; a regression scores LOWER).}
Score (fractions allowed): composition 0-3 (camera, framing, layout, scale vs target/brief) · lighting 0-3 (palette,
exposure, contrast, glow, too dark/bright) · materials 0-3 (every surface right; nothing plasticky, blocky, untextured
grey, stretched) · details 0-1 (defects: z-fighting, floating/intersecting objects, clipping, artefacts, broken text).
Be nitpicky. Every gap must be ACTIONABLE: name exactly what gives the impression and how to fix it (not "looks fake").
Reply with ONLY one JSON object: {"composition":n,"lighting":n,"materials":n,"details":n,"total":n,
"verdict":"ship"|"iterate","gaps":["..."],"best_thing":"..."}. verdict is "ship" only when total >= 8.
EOF
# (12-05) Claude Code scrubs CLAUDE_CODE_OAUTH_TOKEN from tool subprocesses ⇒ a judge launched from a helper's/Iris's Bash fell back to
# the expired interactive login ("Failed to authenticate"). Load the long-lived token from its systemd environment.d file when missing.
TOK=$HOME/.config/environment.d/90-claude-token.conf
[ -z "${CLAUDE_CODE_OAUTH_TOKEN:-}" ] && [ -r "$TOK" ] && { set -a; . "$TOK"; set +a; }
cd "$W" && "$(command -v claude || echo "$HOME/.local/bin/claude")" -p --model "${JUDGE_MODEL:-claude-opus-5-6}" \
  --effort "${JUDGE_EFFORT:-low}" --setting-sources project --strict-mcp-config --settings '{"disableAllHooks": true}' \
  --allowedTools Read --add-dir "$W" --output-format text < "$W/prompt.md" > "$W/raw.txt" || { cat "$W/raw.txt" >&2; exit 2; }
python3 -I - "$W/raw.txt" "$OUT" <<'PY'
import json, re, sys
raw = open(sys.argv[1]).read(); m = re.search(r'\{.*\}', raw, re.S)
if not m: print(raw, file=sys.stderr); sys.exit(2)
v = json.loads(m.group(0)); json.dump(v, open(sys.argv[2], 'w'), indent=1); print(json.dumps(v))
sys.exit(0 if v.get('verdict') == 'ship' else 1)
PY
