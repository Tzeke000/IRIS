"""hfleet-1122: tower_job.sh admission is ONE at a time (two launches used to both see a free slot and both start),
a still-running NAME is not overwritten, and a locked-down helper gets a clear refusal instead of a systemd error."""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TJ = ROOT / "scripts" / "server" / "tower_job.sh"


def _env(tmp_path):
    d = tmp_path / "jobs"
    d.mkdir(exist_ok=True)
    fake = tmp_path / "fake_systemd_run"
    # slow start: the unit only turns "active" 1.5 s after launch - the window the old unlocked admission raced through
    fake.write_text('#!/bin/bash\nu=""; for a in "$@"; do case $a in --unit=*) u=${a#--unit=};; esac; done\n'
                    f'sleep 1.5; touch "{d}/active.$u"; echo "Running as unit: $u"\n')
    fake.chmod(0o755)
    act = tmp_path / "fake_is_active"
    act.write_text(f'#!/bin/bash\n[ -e "{d}/active.$1" ]\n')
    act.chmod(0o755)
    env = dict(os.environ, TOWER_JOB_DIR=str(d), TJ_SYSTEMD_RUN=str(fake), TJ_IS_ACTIVE=str(act),
               TJ_PROBE_LINE="22.1 31.9 1556 12288 6 0 -", TOWER_SLOTS="2")
    env.pop("IRIS_LOCKDOWN", None)
    return env, d


def test_concurrent_admission_respects_slots(tmp_path):
    env, d = _env(tmp_path)
    procs = [subprocess.Popen(["bash", str(TJ), "run", f"j{i}", "--", "true"], env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True) for i in range(3)]
    outs = [p.communicate(timeout=60)[0] for p in procs]
    started = [o for o in outs if "started (unit" in o]
    refused = [o for o in outs if "REFUSED" in o]
    assert len(started) == 2 and len(refused) == 1, outs
    assert "2 tower jobs running" in refused[0]


def test_running_name_is_not_overwritten(tmp_path):
    env, d = _env(tmp_path)
    assert "started" in subprocess.run(["bash", str(TJ), "run", "same", "--", "true"], env=env,
                                       capture_output=True, text=True).stdout
    r = subprocess.run(["bash", str(TJ), "run", "same", "--", "true"], env=env, capture_output=True, text=True)
    assert r.returncode == 75 and "still running" in r.stdout


def test_locked_down_helper_gets_a_clear_refusal(tmp_path):
    env, d = _env(tmp_path)
    env["IRIS_LOCKDOWN"] = "helper"
    r = subprocess.run(["bash", str(TJ), "run", "x", "--", "true"], env=env, capture_output=True, text=True)
    assert r.returncode == 77 and "no user bus" in r.stdout
    assert not list(d.glob("x.*"))


def test_selftest_still_green(tmp_path):
    env, _ = _env(tmp_path)
    r = subprocess.run(["bash", str(TJ), "selftest"], env=env, capture_output=True, text=True)
    assert "FAIL" not in r.stdout, r.stdout


def test_unit_launchers_say_why_inside_a_helper(tmp_path):
    """bgjob/bg_job can't work in a helper (no user bus, nothing may outlive it): rc 77 + a clear reason, nothing
    started. render.sh renders IN PLACE there (the helper's own unit is the cap)."""
    env = dict(os.environ, IRIS_LOCKDOWN="helper")
    S = ROOT / "scripts" / "server"
    for script in ("bgjob.sh", "bg_job.sh"):
        r = subprocess.run(["bash", str(S / script), "t_hfleet", "--", "true"], env=env, capture_output=True, text=True)
        assert r.returncode == 77 and "locked-down helper" in r.stderr, (script, r.returncode, r.stderr)
    r = subprocess.run(["sh", str(S / "render.sh"), "u_hfleet", "echo", "rendered-in-place"], env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == "rendered-in-place", r


def test_bgjob_survives_an_oom_killed_child():
    """12-21: systemd's default OOMPolicy=stop killed job_notify.sh with the job, so a dead ship never woke me."""
    assert "-p OOMPolicy=continue" in (ROOT / "scripts" / "server" / "bgjob.sh").read_text()
