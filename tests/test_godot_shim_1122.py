"""hfleet-1122: the helper godot shim runs THE engine (harness godot_bin.conf, not a hard-coded stock 4.7.2) and refuses
`--import`/`-e` on the MAIN project outside a lane (its .godot is read by every helper's suites + every lane's base)."""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHIM = ROOT / "scripts" / "server" / "helper_shims" / "godot"


def _setup(tmp_path):
    fake = tmp_path / "eng" / "godot"
    fake.parent.mkdir()
    fake.write_text('#!/bin/bash\necho "FAKE-ENGINE $*"\n')
    fake.chmod(0o755)
    conf = tmp_path / "godot_bin.conf"
    conf.write_text(f"# x\nGODOT_BIN={fake}\n")
    main = tmp_path / "main"
    (main).mkdir()
    (main / "project.godot").write_text("")
    other = tmp_path / "wt"
    other.mkdir()
    env = {k: v for k, v in os.environ.items() if k not in ("GODOT_REAL", "GODOT_BIN", "VR_IN_LANE", "GODOT_SHARED_OK")}
    env.update(GODOT_SHIM_CONF=str(conf), GODOT_SHIM_PROTECT=str(main), VR_PAUSE_FILE=str(tmp_path / "nopause"))
    return env, main, other


def _run(env, *args, cwd=None):
    return subprocess.run(["bash", str(SHIM), *args], env=env, cwd=cwd, capture_output=True, text=True, timeout=30)


def test_engine_comes_from_godot_bin_conf(tmp_path):
    env, _main, other = _setup(tmp_path)
    r = _run(env, "--headless", "--path", str(other), "-s", "x.gd")
    assert r.returncode == 0 and r.stdout.startswith("FAKE-ENGINE --headless"), r


def test_import_on_main_project_refused_outside_a_lane(tmp_path):
    env, main, other = _setup(tmp_path)
    for args, cwd in ((["--headless", "--path", str(main), "--import"], None),
                      (["--headless", f"--path={main}", "-e"], None),
                      (["--headless", "--import"], str(main))):
        r = _run(env, *args, cwd=cwd)
        assert r.returncode == 73 and "REFUSED" in r.stderr, (args, r)
    assert _run(env, "--headless", "--path", str(other), "--import").returncode == 0      # your worktree: fine
    assert _run(dict(env, VR_IN_LANE="2"), "--headless", "--path", str(main), "--import").returncode == 0
    assert _run(dict(env, GODOT_SHARED_OK="1"), "--headless", "--path", str(main), "--import").returncode == 0
    assert _run(env, "--headless", "--path", str(main), "-s", "probe.gd").returncode == 0  # a plain run is not an import


def test_never_execs_itself(tmp_path):
    env, _m, other = _setup(tmp_path)
    r = _run(dict(env, GODOT_BIN=str(SHIM)), "--version")
    assert r.returncode in (0, 127, 126) or "FAKE" not in r.stdout   # falls through to the stock path, never loops
