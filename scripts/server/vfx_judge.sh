#!/usr/bin/env bash
# vfx_judge.sh — the effekseer-vfx "independent review" step, unattended: vfx review-handoff → a FRESH claude -p reviewer
# (never saw the recipe) → vfx review-submit (bound to that capture) → vfx effect-verify. Images are downscaled to
# <=900 px copies first (CORE image rule). Skill: lumen-effekseer-vfx (11-30).
# usage: vfx_judge.sh PROJECT_DIR EFFECT_ID   (run `vfx review` first)   exit 0 = verified ship, 1 = iterate/not verified
set -euo pipefail
[ $# -eq 2 ] || { sed -n 2,5p "$0"; exit 2; }
P=$(readlink -f "$1"); ID=$2
export EFFEKSEER_VFX_HOME=${EFFEKSEER_VFX_HOME:-/data/tools/effekseer-vfx-home}
V() { sh /data/tools/effekseer-vfx-skill/skills/effekseer-vfx/scripts/vfx --project "$P" "$@" 2>/dev/null; }
H=$(V review-handoff "$ID")
read -r EV PF RF < <(python3 -I -c 'import json,sys;d=json.loads(sys.argv[1]);print(d["evidence_id"],d["prompt_file"],d["report_file"])' "$H")
# small copies of every image the prompt names (sheets + all frames), and point the prompt at them
python3 -I - "$PF" <<'PY'
import re, sys, glob, os; from PIL import Image
pf = sys.argv[1]; text = open(pf).read()
def small(p):
    q = p.rsplit('.', 1)[0] + '_small.jpg'; im = Image.open(p).convert('RGB'); im.thumbnail((900, 900)); im.save(q, quality=82); return q
for p in set(re.findall(r'(/\S+?\.png)', text)):
    if os.path.isfile(p): text = text.replace(p, small(p))
for p in glob.glob(re.search(r'(/\S+)/VFX_\w+_fNNN\.png', text).group(1) + '/*.png'): small(p)
open(pf, 'w').write(text.replace('_fNNN.png', '_fNNN_small.jpg'))
PY
SID=$(python3 -I -c 'import uuid;print(uuid.uuid4())')
cd "$(dirname "$RF")" && "$(command -v claude || echo "$HOME/.local/bin/claude")" -p --model "${JUDGE_MODEL:-claude-opus-5-5}" \
  --effort "${JUDGE_EFFORT:-low}" --session-id "$SID" --setting-sources project --strict-mcp-config \
  --settings '{"disableAllHooks": true}' --allowedTools Read Write --add-dir "$P/vfx" /data/tools/effekseer-vfx-skill \
  --output-format text < "$PF" >&2
V review-submit "$EV" "$RF" --reviewer "claude-p:$SID"
V overview >/dev/null
V effect-verify "$ID" | tee /dev/stderr | python3 -I -c 'import json,sys;sys.exit(0 if json.load(sys.stdin).get("verified") else 1)'
