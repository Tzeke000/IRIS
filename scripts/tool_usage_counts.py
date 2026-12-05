"""Count tool calls in Claude Code session transcripts. Prints COUNTS ONLY, never transcript text.

usage: python scripts/tool_usage_counts.py [TRANSCRIPT_DIR] [--top N]
TRANSCRIPT_DIR defaults to ~/.claude/projects/<this repo's path, non-alphanumerics -> '-'>/ (one .jsonl per session).
Registry tools reached through iris_tool_call are counted under their own name as "registry:<name>".
"""
import collections
import json
import re
import sys
from pathlib import Path

argv = sys.argv[1:]
top = int(argv.pop(argv.index("--top") + 1)) if "--top" in argv else 40
args = [a for a in argv if not a.startswith("--")]
repo = Path(__file__).resolve().parent.parent
tdir = Path(args[0]) if args else Path.home() / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(repo))

counts, first, last = collections.Counter(), None, None
for f in tdir.glob("*.jsonl"):
    for line in f.open(errors="replace"):
        if '"tool_use"' not in line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        content = (rec.get("message") or {}).get("content") if isinstance(rec.get("message"), dict) else None
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                name = block.get("name", "")
                if name.endswith("iris_tool_call"):
                    name = "registry:" + str((block.get("input") or {}).get("name", ""))
                counts[name] += 1
                ts = rec.get("timestamp")
                first, last = min(first or ts, ts or first), max(last or ts, ts or last)

print(f"{len(list(tdir.glob('*.jsonl')))} sessions, {first} .. {last}, {sum(counts.values())} tool calls")
for name, n in counts.most_common(top):
    print(f"{n:8d}  {name}")
