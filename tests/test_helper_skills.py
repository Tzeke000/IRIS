"""Guard for mechanical helper skills (hfleet-1122, Zeke 11-22: "make sure that all skills a helper would need is
mechanical, that they get the skills that they need").

- every skill in .claude/skills is reachable from the map (scripts/server/helper_skills.tsv)
- sample briefs pick the expected skills; a brief with no match still gets a sane default
- verify() reads a transcript and counts only SUCCESSFUL Skill loads
- helper.sh (dry run) prepends the mandatory block, passes --session-id, --add-dir for a foreign --cwd, and checks the
  transcript at the end (skills_loaded/skills_missing into the worker log + wake line). Fails on pre-11-22 helper.sh.
"""
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(1, str(ROOT / "scripts" / "server"))
import helper_skills as hs  # noqa: E402

HELPER = ROOT / "scripts" / "server" / "helper.sh"


def core(text, cwd=""):
    return [s for s, _w, k in hs.select(text, cwd) if k == "core"]


def test_every_skill_is_mapped():
    unmapped, unknown = hs.coverage()
    assert len(hs.skill_names()) >= 60
    assert unmapped == [], f"skills no brief can ever select: {unmapped}"
    assert unknown == [], f"map names skills that do not exist: {unknown}"


SAMPLES = [
    ("LUMEN: fix the rifle recoil so two-handed holds don't jitter; run vr.sh suites for guns.",
     {"lumen-change-impact", "helper-fleet-ops", "vrgame-testing", "godot-engine-pitfalls",
      "vrgame-interaction-physics", "game-reverse-engineering"}),
    ("How does BONELAB do its hand poses? Decompile with ILSpy and write a design doc.",
     {"game-reverse-engineering"}),
    ("Merge these 4 branches into the integration branch, full regress, triage, then vr.sh ship.",
     {"vr-multiplayer-merge-test-deploy"}),
    ("Blender: render the city flyover faster through render.sh, EEVEE samples are too high.",
     {"blender-rules", "blender-headless-batch-scripting", "blender-render-optimization"}),
    ("A friend wants to join LUMEN: make the invite and the WireGuard bundle.",
     {"lumen-friend-onboarding"}),
    ("LUMEN perf: the city district costs too many draw calls on the 3060, add LODs.",
     {"vrgame-performance", "modular-city-building"}),
    ("New music scene for the song 'Yeah!': analyze_song, beat-synced cuts, render.",
     {"blender-music-scene-pipeline", "blender-audio-reactive"}),
    ("Cut Zeke's gameplay footage into a TikTok with kinetic captions via ffmpeg.",
     {"zeke-video-edit-styles", "viral-video-platform-specs", "ffmpeg-kinetic-captions",
      "ffmpeg-filter-complex-patterns"}),
    ("Redesign the orb app settings page UI (Tauri, CSS) so it looks premium.",
     {"taste-skill", "redesign-skill"}),
    ("Update the NVIDIA driver on the tower silently via remote_ps.",
     {"tower-pc-maintenance", "helper-fleet-ops"}),
]


def test_sample_briefs_pick_expected_skills():
    bad = []
    for brief, want in SAMPLES:
        got = set(core(brief))
        if not want <= got:
            bad.append((brief[:50], sorted(want - got), sorted(got)))
    assert not bad, bad


def test_cwd_counts_and_named_skill_wins():
    assert "lumen-change-impact" in core("fix the failing test", cwd="/data/projects/vr_iris")
    assert core("please load skill blender-vse-python and fix the edit")[0] == "blender-vse-python"


def test_no_match_gets_default_and_noise_words_do_not_pull_lumen():
    assert core("Fix a typo in README.md") == ["helper-fleet-ops"]
    # the commit trailer names the model "Claude Opus" - must not pull VR audio (11-22 false positive)
    assert "vrgame-audio-voice" not in core("LUMEN fix. Co-Authored-By: Claude Opus 5.5")


def test_core_is_capped():
    sel = hs.select(" ".join(b for b, _ in SAMPLES))
    assert sum(1 for x in sel if x[2] == "core") == hs.MAX_CORE
    assert any(x[2] == "optional" for x in sel)


def _transcript(tmp, sid, calls):
    d = tmp / "proj-x"
    d.mkdir(parents=True, exist_ok=True)
    with open(d / f"{sid}.jsonl", "w") as f:
        for i, (skill, ok) in enumerate(calls):
            tid = f"toolu_{i}"
            f.write(json.dumps({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": tid, "name": "Skill", "input": {"skill": skill}}]}}) + "\n")
            f.write(json.dumps({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": tid, "content": "x", "is_error": not ok}]}}) + "\n")


def test_verify_counts_only_successful_loads(tmp_path):
    sel = tmp_path / "s.tsv"
    sel.write_text("helper-fleet-ops\tw\tcore\nvrgame-testing\tw\tcore\nlumen-change-impact\tw\tcore\n"
                   "vrgame-performance\tw\toptional\n")
    sid = str(uuid.uuid4())
    # frontmatter alias (bake-high-to-low) maps to the dir name; a FAILED load (is_error) is not a load
    _transcript(tmp_path, sid, [("helper-fleet-ops", True), ("vrgame-testing", False), ("bake-high-to-low", True)])
    r = hs.verify(sid, str(sel), str(tmp_path))
    assert r["loaded"] == ["helper-fleet-ops"]
    assert r["missing"] == ["vrgame-testing", "lumen-change-impact"]
    assert r["also_loaded"] == ["blender-bake-high-to-low"], r
    line = hs.summary_line(r)
    assert "skills_missing=vrgame-testing,lumen-change-impact" in line
    r2 = hs.verify(str(uuid.uuid4()), str(sel), str(tmp_path))
    assert r2["check"] == "UNKNOWN" and "skills_check=UNKNOWN" in hs.summary_line(r2)


def _dryrun(tmp_path, brief, *args):
    src = HELPER.read_text()
    assert "HELPER_DRYRUN" in src, "helper.sh has no dry-run mode (pre-11-22) - refusing to launch a real helper"
    name = f"t_hsk_{os.getpid()}_{uuid.uuid4().hex[:6]}"
    pf = tmp_path / "brief.md"
    pf.write_text(brief)
    env = dict(os.environ, HELPER_DRYRUN="1")
    p = subprocess.run(["bash", str(HELPER), name, str(pf), *args], capture_output=True, text=True, env=env,
                       timeout=60)
    out = ROOT / "state" / "helpers"
    files = {k: out / f"{name}.{k}" for k in ("prompt.md", "run.sh", "skills.tsv", "inbox", "skills.err")}
    try:
        assert p.returncode == 0, p.stderr
        return p, {k: (v.read_text() if v.exists() else "") for k, v in files.items()}
    finally:
        for v in files.values():
            v.unlink(missing_ok=True)


def test_helper_sh_prepends_and_verifies(tmp_path):
    p, f = _dryrun(tmp_path, "LUMEN: tune the pistol grab in vr_iris.\n")
    assert f["prompt.md"].startswith("MANDATORY FIRST STEP"), f["prompt.md"][:200]
    assert "lumen-change-impact" in f["prompt.md"].split("---")[0]
    assert "STANDING RULES" in f["prompt.md"] and "tune the pistol grab" in f["prompt.md"]
    run = f["run.sh"]
    assert "--session-id" in run and "helper_skills.py verify" in run and "SKILLS_LINE" in run
    assert ("--add-dir" in run) != (ROOT / ".claude" / "skills").is_dir()   # only when cwd has no skills
    assert "skills lumen-change-impact" in p.stderr


def test_helper_sh_foreign_cwd_gets_add_dir_and_extra_skills(tmp_path):
    _p, f = _dryrun(tmp_path, "fix it\n", "--cwd", str(tmp_path), "--skills", "blender-vse-python")
    assert "--add-dir " in f["run.sh"]
    assert f["skills.tsv"].splitlines()[0].startswith("blender-vse-python\t")
