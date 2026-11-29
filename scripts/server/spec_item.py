#!/usr/bin/env python3
"""spec_item.py — add / amend a numbered item in a LUMEN spec doc (live playtest logging, 11-28).

  spec_item.py add   SPEC PREFIX SECTION "text"   → appends '- **PREFIX-N** text' at the end of the '## SECTION…' block, N = next free
  spec_item.py amend SPEC ID "text"               → appends ' ★ text' to the line holding '**ID '
  spec_item.py list  SPEC                         → every ID + its first 90 chars

SECTION matches the start of a '## ' header after the hashes (e.g. 'A.' or 'D. Perf'). Prints the ID it wrote.
"""
import re, sys

def load(p): return open(p, encoding="utf-8").read().split("\n")

def main(a):
    if len(a) < 2: sys.exit(__doc__)
    cmd, spec = a[0], a[1]
    L = load(spec)
    if cmd == "list":
        for l in L:
            m = re.search(r"\*\*([A-Z0-9]+-\d+)\b", l)
            if m: print(m.group(1), l.split(m.group(1), 1)[1].strip(" *")[:90])
        return
    if cmd == "add":
        prefix, section, text = a[2], a[3], a[4]
        n = max([int(x) for x in re.findall(rf"\b{re.escape(prefix)}-(\d+)\b", "\n".join(L))] or [0]) + 1
        start = next((i for i, l in enumerate(L) if l.startswith("## ") and l[3:].startswith(section)), None)
        if start is None: sys.exit(f"no section '## {section}…' in {spec}")
        end = next((i for i in range(start + 1, len(L)) if L[i].startswith("## ")), len(L))
        while end > start + 1 and L[end - 1].strip() == "": end -= 1
        iid = f"{prefix}-{n}"
        L.insert(end, f"- **{iid}** {text}")
    elif cmd == "amend":
        iid, text = a[2], a[3]
        i = next((i for i, l in enumerate(L) if re.search(rf"\*\*{re.escape(iid)}[ *]", l)), None)
        if i is None: sys.exit(f"{iid} not found in {spec}")
        L[i] += f" ★ {text}"
    else: sys.exit(__doc__)
    open(spec, "w", encoding="utf-8").write("\n".join(L))
    print(iid)

if __name__ == "__main__": main(sys.argv[1:])
