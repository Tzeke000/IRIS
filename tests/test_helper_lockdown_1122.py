"""hfleet-1122 guards: helpers can't switch/reset/land the MAIN checkouts, can't touch the shared stash, can't read the
orb token / Blender keys / backup identity, and the live repo (Iris's running body) is read-only for them except its data
dirs. 11-22: a helper ran `git checkout -b` in ~/IRIS; a read-only HEAD alone was tested NOT to be enough (git rewrites
the working tree first), so the tree is read-only + HEAD/index pinned + the git shim refuses before any file moves."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(1, str(ROOT / "scripts" / "server"))
import worker  # noqa: E402

SHIMS = ROOT / "scripts" / "server" / "helper_shims"
GIT = shutil.which("git", path="/usr/bin:/bin") or "git"
ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")


def _prop(props, key):
    return " ".join(v.split("=", 1)[1] for v in props if isinstance(v, str) and v.startswith(key + "="))


def test_lockdown_hides_iris_secrets_and_pins_live_repo(monkeypatch):
    monkeypatch.delenv("IRIS_HELPER_LIVE_RW", raising=False)
    home = os.path.expanduser("~")
    for mode in ("helper", "helper-ssh"):
        p = worker.lockdown_props(mode)
        inacc = _prop(p, "InaccessiblePaths")
        for f in ("orb_token", "blender_keys.env", "backup_age_identity.age"):
            assert f"{home}/.config/iris/{f}" in inacc, (mode, f)
        ro, rw = _prop(p, "ReadOnlyPaths").split(), _prop(p, "ReadWritePaths").split()
        assert f"-{home}/IRIS" in ro and f"-{home}/IRIS/.git/HEAD" in ro and f"-{home}/IRIS/.git/index" in ro
        for d in ("state", "scratch", "profiles", ".git", ".worktrees", ".claude/skills"):
            assert f"-{home}/IRIS/{d}" in rw, d
        assert f"-{home}/IRIS/brain" not in rw and f"-{home}/IRIS/scripts" not in rw
    monkeypatch.setenv("IRIS_HELPER_LIVE_RW", "1")
    assert "ReadWritePaths" not in " ".join(worker.lockdown_props("helper"))
    assert worker.lockdown_props("off") == []


def _git(*a, cwd=None, shim=True, protect=None, check=False):
    env = dict(ENV)
    if shim:
        env["PATH"] = f"{SHIMS}:{env['PATH']}"
    if protect:
        env["GIT_SHIM_PROTECT"] = protect
    env.pop("IRIS_GIT_SHIM_OFF", None)
    r = subprocess.run(["git", *a], cwd=cwd, env=env, capture_output=True, text=True)
    if check:
        assert r.returncode == 0, r.stderr
    return r


@pytest.fixture
def repo(tmp_path):
    m = tmp_path / "main"
    m.mkdir()
    _git("init", "-q", "-b", "master", cwd=m, shim=False, check=True)
    (m / "f").write_text("A\n")
    _git("add", "f", cwd=m, shim=False, check=True)
    _git("commit", "-qm", "a", cwd=m, shim=False, check=True)
    _git("branch", "other", cwd=m, shim=False, check=True)
    return m


def test_git_shim_refuses_switching_a_main_checkout(repo, tmp_path):
    P = str(repo)
    for args in (["checkout", "other"], ["switch", "other"], ["checkout", "-b", "x"], ["reset", "--hard"],
                 ["clean", "-fd"], ["merge", "other"], ["rebase", "other"], ["stash"], ["stash", "pop"]):
        r = _git("-C", P, *args, protect=P)
        assert r.returncode == 3 and "REFUSED" in r.stderr, (args, r.returncode, r.stderr)
    assert _git("-C", P, "branch", "--show-current", shim=False).stdout.strip() == "master"
    for args in (["status"], ["checkout", "master"], ["checkout", "--", "f"], ["reset", "--soft", "HEAD"],
                 ["stash", "list"], ["log", "--oneline", "-1"]):
        assert _git("-C", P, *args, protect=P).returncode == 0, args
    wt = tmp_path / "wt"
    assert _git("-C", P, "worktree", "add", "-q", str(wt), "-b", "mine", protect=P).returncode == 0
    assert _git("-C", str(wt), "checkout", "other", protect=P).returncode == 0      # your own worktree: free
    assert _git("-C", str(wt), "stash", "pop", protect=P).returncode == 3           # the stash list is shared
    env_off = dict(ENV, PATH=f"{SHIMS}:{ENV['PATH']}", GIT_SHIM_PROTECT=P, IRIS_GIT_SHIM_OFF="1")
    r = subprocess.run(["git", "-C", P, "checkout", "-q", "-b", "approved"], env=env_off, capture_output=True, text=True)
    assert r.returncode == 0                                                        # Iris-approved override


@pytest.mark.skipif(not shutil.which("unshare"), reason="needs unshare")
def test_readonly_live_tree_blocks_checkout_but_not_worktrees(repo, tmp_path):
    """Replays worker.live_repo_props' mount layout in a user namespace on a temp repo."""
    (repo / "state").mkdir()
    _git("-C", str(repo), "checkout", "-q", "other", shim=False, check=True)
    (repo / "f").write_text("B\n")
    _git("-C", str(repo), "commit", "-qam", "b", shim=False, check=True)
    _git("-C", str(repo), "checkout", "-q", "master", shim=False, check=True)
    rw = " ".join(d for d in worker._LIVE_RW if (repo / d).exists())
    pin = " ".join(worker._LIVE_PINNED)
    wt = tmp_path / "wt"
    script = f"""set -u; R={repo}
mount --bind $R $R && mount -o remount,ro,bind $R $R || exit 90
for d in {rw}; do mount --bind $R/$d $R/$d; mount -o remount,rw,bind $R/$d $R/$d; done
for f in {pin}; do mount --bind $R/$f $R/$f; mount -o remount,ro,bind $R/$f $R/$f; done
echo s > $R/state/x || exit 91
git -C $R checkout -q other 2>/dev/null && exit 92
[ "$(cat $R/f)" = A ] || exit 93
[ -z "$(git -C $R status --porcelain --untracked-files=no)" ] || exit 94
git -C $R worktree add -q {wt} -b mine || exit 95
echo n > {wt}/n && git -C {wt} add n && git -C {wt} commit -qm c || exit 96
"""
    r = subprocess.run(["unshare", "-rm", "--mount", "bash", "-c", script], env=ENV, capture_output=True, text=True)
    if r.returncode == 90:
        pytest.skip("bind mounts not permitted here: " + r.stderr[-200:])
    assert r.returncode == 0, (r.returncode, r.stderr)
