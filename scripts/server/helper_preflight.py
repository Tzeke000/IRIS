#!/usr/bin/env python3
"""helper_preflight.py BRIEF — before a helper starts, check that every script/tool its brief names can at least PARSE.

Why (12-08): four NPC rounds reported "video not made, out of time" while tools/npc_wall_video.gd had a parse error
and had never run once; a harness unit read a branch-only property and threw 7013 errors on main. Nobody checked the
tool, everybody blamed the clock. This prints a block helper.sh puts at the top of the brief: either "all N parse" or
"FIX THESE FIRST" with the error lines. list: none
"""
import os, re, subprocess, sys

VARS = {"$VR_HARNESS": "/data/projects/vr_iris/harness", "$VR_PROJECT": "/data/projects/vr_iris/project",
        "$H": "/data/projects/vr_iris/harness", "$P": "/data/projects/vr_iris/project"}
GODOT, PROJ = "/data/godot/4.7.2-n9/godot", "/data/projects/vr_iris/project"


def paths(text):
    for v, real in VARS.items():
        text = text.replace(v, real)
    seen = []
    for p in re.findall(r"(/[\w./-]+\.(?:sh|py|gd))\b", text):
        if os.path.isfile(p) and p not in seen:
            seen.append(p)
    return seen


def check(p):
    if p.endswith(".sh"):
        r = subprocess.run(["bash", "-n", p], capture_output=True, text=True)
        return r.stderr.strip()
    if p.endswith(".py"):
        try:
            compile(open(p, encoding="utf-8").read(), p, "exec")
            return ""
        except SyntaxError as e:
            return f"{e.msg} (line {e.lineno})"
    r = subprocess.run(["timeout", "90", GODOT, "--headless", "--path", PROJ, "--check-only", "-s", p],
                       capture_output=True, text=True)
    return "\n".join(l for l in (r.stdout + r.stderr).splitlines() if "Parse Error" in l or "SCRIPT ERROR" in l)[:600]


def main():
    found = paths(open(sys.argv[1], encoding="utf-8").read())
    gd = [p for p in found if p.endswith(".gd")][:6]   # each Godot check costs ~10 s
    todo = [p for p in found if not p.endswith(".gd")] + gd
    bad = [(p, e) for p in todo for e in [check(p)] if e]
    if not todo:
        return
    if not bad:
        print(f"PRE-FLIGHT (helper_preflight.py): all {len(todo)} scripts/tools this brief names parse.\n\n---\n")
        return
    print("PRE-FLIGHT FAILED — these scripts/tools your brief relies on DO NOT PARSE. Fix them FIRST (and say so in your "
          "report) — never report 'out of time' for a step whose tool cannot run:")
    for p, e in bad:
        print(f"- {p}\n  {e}")
    print("\n---\n")


if __name__ == "__main__":
    main()
