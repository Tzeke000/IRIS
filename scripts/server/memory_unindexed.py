#!/usr/bin/env python3
"""memory_unindexed.py - add an index line for every memory note that no index mentions (12-22: 258 of 680 were lost).

An index = MEMORY.md, index_archive.md, core_relocated*.md, hub_*.md. Missing notes are appended to index_archive.md
with their own `description:` or first heading. handoff_auto_watchdog_* and empty notes are left out (machine logs).

  memory_unindexed.py [--dry] [--dir MEMORY_DIR]
"""
import argparse
import re
from pathlib import Path

DEF_DIR = Path.home() / ".claude/projects/-home-iris-IRIS/memory"
INDEXES = ("MEMORY.md", "index_archive.md", "core_relocated*.md", "hub_*.md")


def summary(text: str) -> str:
    m = re.search(r"^description:\s*(.+)$", text[:3000], re.M) or re.search(r"^#+\s+(.+)$", text, re.M) \
        or re.search(r"^(?!---)(\S.+)$", text, re.M)
    s = m.group(1).strip(" \"'") if m else ""
    s = re.sub(r"\(?READ FIRST\)?( [—-] )?", "", s)       # true the day it was written, wrong in an archive
    return s if len(s) <= 200 else s[:199].rstrip() + "…"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--dir", type=Path, default=DEF_DIR)
    a = ap.parse_args(argv)
    idx = {p for g in INDEXES for p in a.dir.glob(g)}
    known = "\n".join(p.read_text(errors="replace") for p in idx)
    lines = []
    for p in sorted(a.dir.glob("*.md")):
        if p in idx or p.stem in known or p.stem.startswith("handoff_auto_watchdog") or not p.stat().st_size:
            continue
        lines.append(f"- [{p.stem}]({p.name}) — {summary(p.read_text(errors='replace'))}\n")
    print(f"{len(lines)} note(s) missing from every index" + ("" if a.dry or not lines else ", added to index_archive.md"))
    if a.dry:
        print("".join(lines), end="")
    elif lines:
        with open(a.dir / "index_archive.md", "a") as f:
            f.write("\n" + "".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
