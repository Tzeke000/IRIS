#!/usr/bin/env python3
"""helper_skills.py — mechanical skills for out-of-process helpers (Zeke 11-22).

Before: a helper got only its brief; skills loaded only if the brief happened to say so, and a helper launched with
--cwd /data/projects/vr_iris could not load ANY of the IRIS project skills (they live in /home/iris/IRIS/.claude/skills
and Claude Code only loads skills from the cwd's project — helper.sh now passes --add-dir).

  select PROMPT_FILE [--cwd DIR] [--extra a,b]      -> one skill per line: "name<TAB>why<TAB>core|optional"
  block  PROMPT_FILE [--cwd DIR] [--extra a,b] --out SKILLS_TSV
                                                     -> prints the MANDATORY FIRST STEP block to prepend to the prompt,
                                                        writes the selection (for verify) to SKILLS_TSV
  verify --session UUID --skills SKILLS_TSV [--json OUT] [--projects DIR]
                                                     -> scans the helper's transcript (~/.claude/projects/*/UUID.jsonl)
                                                        for SUCCESSFUL Skill tool calls; prints one line
                                                        "skills_loaded=a,b skills_missing=c" (or skills_check=UNKNOWN …)
  coverage                                           -> every .claude/skills dir appears in the map (exit 1 if not)
Map: scripts/server/helper_skills.tsv.  Guard: scripts/server/tests/test_helper_skills.sh.
"""
import argparse, glob, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
MAP = os.path.join(HERE, "helper_skills.tsv")
# .claude/ is git-ignored: the skills live only in the LIVE checkout, so a worktree copy of this script reads those.
SKILLS_DIR = os.environ.get("HELPER_SKILLS_DIR") or next(
    (d for d in (os.path.join(ROOT, ".claude", "skills"), os.path.expanduser("~/IRIS/.claude/skills"))
     if os.path.isdir(d)), os.path.join(ROOT, ".claude", "skills"))
MAX_CORE = 8           # mandatory loads; further matches are listed as optional (each load costs context)
DEFAULT = [("helper-fleet-ops", "default for every helper: you share this box (lanes, tower, memory) with other helpers")]
CTX = {
    "@LUMEN": r"\bLUMEN\b|vr_iris|vr\.sh|\bvr\b|temple|godot|headset|openxr|\bxr\b",
    "@BLENDER": r"blender|\bbpy\b|\.blend\b|\beevee\b|\bcycles\b|render\.sh|lyric_scenes|music scene|song scene",
    "@VIDEO": r"video|ffmpeg|clips?\b|footage|\bmp4\b|tiktok|shorts|reels|youtube|subtitles?|captions?",
    "@UI": r"website|landing page|frontend|front-end|\bcss\b|\bhtml\b|\breact\b|web ?app|orb app|\btauri\b|\bui\b|dashboard",
    "@ANIM": r"animat|motion|gestures?|keyframe|\bpose|character|orb|statue|avatar|blender",
}


def load_map(path=MAP):
    rows = []
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.rstrip("\n")
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) != 4:
                raise SystemExit(f"{path}:{n}: want 4 TAB-separated columns, got {len(parts)}")
            skills, pat, ctx, why = parts
            ctx = ctx.strip()
            ctx_re = None if ctx in ("", "-") else re.compile(CTX.get(ctx, ctx), re.I)
            rows.append(([s.strip() for s in skills.split(",") if s.strip()], re.compile(pat, re.I), ctx_re, why, n))
    return rows


def skill_names():
    """dir name -> frontmatter name (the Skill tool takes the dir name; the frontmatter name may differ)."""
    out = {}
    for d in sorted(glob.glob(os.path.join(SKILLS_DIR, "*", "SKILL.md"))):
        dn = os.path.basename(os.path.dirname(d))
        fm = dn
        with open(d, encoding="utf-8", errors="replace") as f:
            for line in f.read(4000).splitlines()[1:]:
                if line.strip() == "---":
                    break
                m = re.match(r"name:\s*['\"]?([^'\"]+?)['\"]?\s*$", line)
                if m:
                    fm = m.group(1)
                    break
        out[dn] = fm
    return out


def select(text, cwd="", extra=(), rows=None):
    """-> list of (skill, why, 'core'|'optional') in priority order."""
    rows = load_map() if rows is None else rows
    hay = text + "\n" + (cwd or "")
    names = skill_names()
    picked, why = [], {}

    def add(s, w):
        if s not in why:
            picked.append(s)
            why[s] = w

    for s in extra:                                      # explicitly asked for on the command line
        add(s, "requested by Iris at launch (--skills)")
    for dn, fm in names.items():                         # the brief names a skill outright
        if re.search(r"(?<![\w-])(" + re.escape(dn) + (("|" + re.escape(fm)) if fm != dn else "") + r")(?![\w-])", text):
            add(dn, "named in your brief")
    for skills, pat, ctx_re, w, _n in rows:
        if pat.search(hay) and (ctx_re is None or ctx_re.search(hay)):
            for s in skills:
                add(s, w)
    if not picked:
        for s, w in DEFAULT:
            add(s, w)
    return [(s, why[s], "core" if i < MAX_CORE else "optional") for i, s in enumerate(picked)]


def render_block(sel):
    core = [x for x in sel if x[2] == "core"]
    opt = [x for x in sel if x[2] == "optional"]
    lines = ["MANDATORY FIRST STEP (helper.sh skill map — Zeke 11-22: helpers get the skills they need, mechanically):",
             "before ANY other work, load EACH of these skills with the Skill tool (one Skill call per skill, exact names).",
             "When you finish, your transcript is checked for these loads; a skipped or failed load is reported to Iris.",
             "If a load fails, say so in your report (do not silently skip it)."]
    lines += [f"  - {s} — {w}" for s, w, _ in core]
    if opt:
        lines.append("ALSO MATCHED your brief (load when your work reaches that area; not checked):")
        lines += [f"  - {s} — {w}" for s, w, _ in opt]
    lines.append("If your work turns out to need a skill not listed here, load it too (the Skill tool lists them all).")
    return "\n".join(lines) + "\n\n---\n\n"


def find_transcript(session, projects=None):
    projects = projects or os.path.expanduser("~/.claude/projects")
    hits = glob.glob(os.path.join(projects, "*", session + ".jsonl"))
    return max(hits, key=os.path.getmtime) if hits else None


def skills_loaded(transcript):
    """Names of skills whose Skill tool call SUCCEEDED (a call to a skill that doesn't exist is an error result)."""
    calls, ok = {}, set()
    with open(transcript, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            msg = ev.get("message") or {}
            content = msg.get("content") if isinstance(msg, dict) else None
            if not isinstance(content, list):
                continue
            for c in content:
                if not isinstance(c, dict):
                    continue
                if c.get("type") == "tool_use" and c.get("name") == "Skill":
                    calls[c.get("id")] = str((c.get("input") or {}).get("skill", "")).strip().lstrip("/")
                elif c.get("type") == "tool_result" and c.get("tool_use_id") in calls and not c.get("is_error"):
                    ok.add(calls[c["tool_use_id"]])
    return ok


def verify(session, skills_tsv, projects=None):
    want = []
    with open(skills_tsv, encoding="utf-8") as f:
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) >= 3 and p[2] == "core":
                want.append(p[0])
    tr = find_transcript(session, projects) if session else None
    if not tr:
        return {"check": "UNKNOWN", "why": f"no transcript for session {session}", "expected": want,
                "loaded": [], "missing": want}
    got = skills_loaded(tr)
    names = skill_names()
    alias = {}
    for dn, fm in names.items():
        alias[dn] = dn
        alias[fm] = dn
    got_dn = {alias.get(g.split(":")[-1], g.split(":")[-1]) for g in got}
    loaded = [s for s in want if s in got_dn]
    missing = [s for s in want if s not in got_dn]
    extra = sorted(got_dn - set(want))
    return {"check": "ok" if not missing else "MISSING", "transcript": tr, "expected": want,
            "loaded": loaded, "missing": missing, "also_loaded": extra}


def summary_line(r):
    if r["check"] == "UNKNOWN":
        return f"skills_check=UNKNOWN ({r['why']}) skills_expected={','.join(r['expected']) or '-'}"
    s = f"skills_loaded={','.join(r['loaded']) or '-'} skills_missing={','.join(r['missing']) or '-'}"
    if r.get("also_loaded"):
        s += f" skills_extra={','.join(r['also_loaded'])}"
    return s


def coverage(rows=None):
    rows = load_map() if rows is None else rows
    mapped = {s for skills, *_ in rows for s in skills} | {s for s, _ in DEFAULT}
    names = skill_names()
    unmapped = sorted(set(names) - mapped)
    unknown = sorted(mapped - set(names))
    return unmapped, unknown


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("select", "block"):
        p = sub.add_parser(c)
        p.add_argument("prompt_file")
        p.add_argument("--cwd", default="")
        p.add_argument("--extra", default="")
        if c == "block":
            p.add_argument("--out", required=True)
    v = sub.add_parser("verify")
    v.add_argument("--session", required=True)
    v.add_argument("--skills", required=True)
    v.add_argument("--json")
    v.add_argument("--projects")
    sub.add_parser("coverage")
    a = ap.parse_args(argv)
    if a.cmd in ("select", "block"):
        with open(a.prompt_file, encoding="utf-8", errors="replace") as f:
            text = f.read()
        sel = select(text, a.cwd, [s for s in a.extra.split(",") if s.strip()])
        if a.cmd == "select":
            for s, w, k in sel:
                print(f"{s}\t{w}\t{k}")
            return 0
        with open(a.out, "w", encoding="utf-8") as f:
            for s, w, k in sel:
                f.write(f"{s}\t{w}\t{k}\n")
        sys.stdout.write(render_block(sel))
        return 0
    if a.cmd == "verify":
        r = verify(a.session, a.skills, a.projects)
        if a.json:
            with open(a.json, "w", encoding="utf-8") as f:
                json.dump(r, f, indent=1)
        print(summary_line(r))
        return 0
    unmapped, unknown = coverage()
    print(f"skills in .claude/skills: {len(skill_names())}  unmapped: {unmapped or '-'}  unknown-in-map: {unknown or '-'}")
    return 1 if unmapped or unknown else 0


if __name__ == "__main__":
    sys.exit(main())
