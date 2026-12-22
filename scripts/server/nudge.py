#!/usr/bin/env python3
"""nudge.py NAME — wake me with the prompt in scripts/server/nudges/NAME.txt (iris-nudge@NAME.timer).
Replaces my session crons (12-21): those died with every restart and I re-made them by hand ~70 times."""
import sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(1, str(ROOT))
from brain import iris_llm  # noqa: E402


def main(name):
    prompt = (ROOT / "scripts/server/nudges" / f"{name}.txt").read_text()
    rid = iris_llm.submit(prompt + "\nWhen it's done, reply here with one line via llm_reply.",
                          kind="nudge", requester="nudge:" + name, deadline_s=3 * 3600, priority=2)
    print(time.strftime("%F %T"), name, rid)


if __name__ == "__main__":
    main(sys.argv[1])
