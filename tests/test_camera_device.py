"""eyesdev-1123 guard: the camera is found by its STABLE identity, a read-failure streak reopens it,
the Linux device-restart rung builds the right sysfs path, and the stale-eyes alarm fires only when
NOT parked. Fake V4L2 layouts in tmp dirs — no real camera, no sudo, no Discord.

Reproduces the 11-22 incident layout: /dev/video0 GONE, the PIXY re-enumerated as video1 (capture)
+ video2 (metadata) on USB port 2-2, by-id symlink -> video1."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from brain import camera_device as cd

SERIAL = "FAKE0000SERIAL"   # not a real device serial (public repo)


def _fake_layout(root: Path, nodes=(("video1", "0"), ("video2", "1")), port="2-2",
                 name="EMEET PIXY: EMEET PIXY", by_id_to="video1", others=()):
    dev = root / "dev"
    sysr = root / "sys"
    (dev / "v4l" / "by-id").mkdir(parents=True)
    usbdev = sysr / "devices" / "pci0000:00" / "0000:02:1b.0" / "usb2" / port
    iface = usbdev / f"{port}:1.0"
    cls = sysr / "class" / "video4linux"
    cls.mkdir(parents=True)
    for n, idx in nodes:
        (dev / n).write_text("")
        d = iface / "video4linux" / n
        d.mkdir(parents=True)
        (d / "name").write_text(name + "\n")
        (d / "index").write_text(idx + "\n")
        os.symlink(iface, d / "device")
        os.symlink(d, cls / n)
    for n, nm in others:   # a non-PIXY camera at a lower number
        (dev / n).write_text("")
        d = sysr / "devices" / "virtual" / "video4linux" / n
        d.mkdir(parents=True)
        (d / "name").write_text(nm + "\n")
        (d / "index").write_text("0\n")
        os.symlink(d, cls / n)
    if by_id_to:
        os.symlink(f"../../{by_id_to}",
                   dev / "v4l" / "by-id" / f"usb-EMEET_EMEET_PIXY_{SERIAL}-video-index0")
    return str(dev), str(sysr)


@pytest.fixture(autouse=True)
def _linux(monkeypatch):
    monkeypatch.setattr(cd, "_is_windows", lambda: False)
    monkeypatch.delenv(cd.ENV_OVERRIDE, raising=False)
    monkeypatch.delenv("IRIS_PTZ_DEVICE", raising=False)


# ── E1 ──────────────────────────────────────────────────────────────────────

def test_e1_by_id_picks_video1_when_video0_missing(tmp_path):
    dev, sysr = _fake_layout(tmp_path)
    assert not os.path.exists(os.path.join(dev, "video0"))
    detail = {}
    got = cd.resolve_camera_device(dev_root=dev, sys_root=sysr, env={}, detail=detail)
    assert got == os.path.join(os.path.realpath(dev), "video1")
    assert detail["via"] == "by-id"


def test_e1_sysfs_name_scan_when_no_by_id(tmp_path):
    dev, sysr = _fake_layout(tmp_path, by_id_to=None, others=(("video0", "OBS Virtual Camera"),))
    detail = {}
    got = cd.resolve_camera_device(dev_root=dev, sys_root=sysr, env={}, detail=detail)
    assert got == os.path.join(dev, "video1"), "must skip the non-PIXY video0 and the metadata node"
    assert detail["via"] == "sysfs-name"


def test_e1_metadata_node_never_chosen(tmp_path):
    # PIXY capture node gone, only its metadata node (index 1) left -> no PIXY match -> index 0
    dev, sysr = _fake_layout(tmp_path, nodes=(("video2", "1"),), by_id_to=None)
    assert cd.resolve_camera_device(dev_root=dev, sys_root=sysr, env={}) == 0


def test_e1_dangling_by_id_falls_through(tmp_path):
    dev, sysr = _fake_layout(tmp_path, by_id_to="video9")   # link to a node that doesn't exist
    got = cd.resolve_camera_device(dev_root=dev, sys_root=sysr, env={})
    assert got == os.path.join(dev, "video1")


def test_e1_fallback_index0_and_env_override(tmp_path):
    (tmp_path / "dev").mkdir()
    (tmp_path / "sys").mkdir()
    assert cd.resolve_camera_device(dev_root=str(tmp_path / "dev"),
                                    sys_root=str(tmp_path / "sys"), env={}) == 0
    assert cd.resolve_camera_device(env={cd.ENV_OVERRIDE: "/dev/video7"}) == "/dev/video7"
    assert cd.resolve_camera_device(env={cd.ENV_OVERRIDE: "3"}) == 3


def test_e1_reresolves_on_every_call(tmp_path):
    dev, sysr = _fake_layout(tmp_path)
    link = next(Path(dev, "v4l", "by-id").iterdir())
    assert cd.resolve_camera_device(dev_root=dev, sys_root=sysr, env={}).endswith("video1")
    # second blip: re-enumerates as video3
    (Path(dev) / "video3").write_text("")
    link.unlink()
    os.symlink("../../video3", link)
    assert cd.resolve_camera_device(dev_root=dev, sys_root=sysr, env={}).endswith("video3")


def test_e1_open_capture_passes_path_and_v4l2(tmp_path, monkeypatch):
    dev, sysr = _fake_layout(tmp_path)
    calls = []

    class FakeCV2:
        CAP_V4L2, CAP_DSHOW = 200, 700

        @staticmethod
        def VideoCapture(src, backend):
            calls.append((src, backend))
            return "cap"
    assert cd.open_capture(FakeCV2, dev_root=dev, sys_root=sysr, env={}) == "cap"
    assert calls == [(os.path.join(os.path.realpath(dev), "video1"), 200)]


def test_e1_ptz_device_follows_pixy(tmp_path, monkeypatch):
    dev, sysr = _fake_layout(tmp_path)
    real = cd.resolve_camera_device
    monkeypatch.setattr(cd, "resolve_camera_device",
                        lambda **kw: real(dev_root=dev, sys_root=sysr, env={}))
    assert cd.ptz_device().endswith("video1")
    monkeypatch.setenv("IRIS_PTZ_DEVICE", "/dev/videoX")
    assert cd.ptz_device() == "/dev/videoX"
    from brain.visual_attention import V4L2PtzActuator
    monkeypatch.delenv("IRIS_PTZ_DEVICE")
    act = V4L2PtzActuator()
    assert act.device.endswith("video1"), "PTZ must not pin /dev/video0"
    assert V4L2PtzActuator("/dev/videoZ").device == "/dev/videoZ"


# ── E2 ──────────────────────────────────────────────────────────────────────

def test_e2_reopen_after_n_consecutive_failures():
    t = cd.ReadFailureTracker(threshold=3, max_bad_s=999)
    assert [t.fail(now=0), t.fail(now=0.1)] == [False, False]
    t.ok()
    assert [t.fail(now=1), t.fail(now=1.1), t.fail(now=1.2)] == [False, False, True]
    assert t.reopens == 1 and t.consecutive == 0


def test_e2_reopen_after_time_even_if_few_reads():
    # a vanished V4L2 node can block ~10 s per read: 2 reads, 10 s apart => reopen on time
    t = cd.ReadFailureTracker(threshold=30, max_bad_s=5.0)
    assert t.fail(now=100.0) is False
    assert t.fail(now=110.0) is True


def test_e2_capture_loop_reopens_on_read_failure(monkeypatch):
    """Drive the REAL helper the loop uses through a fake cap: reads fail, the tracker says reopen,
    a fresh open_capture() resolves the NEW node and frames flow again."""
    opened = []
    devices = iter(["/dev/video0", "/dev/video1"])

    class Cap:
        def __init__(self, dev):
            self.dev, self.released = dev, False

        def read(self):
            return (self.dev == "/dev/video1", "frame" if self.dev == "/dev/video1" else None)

        def release(self):
            self.released = True

    def open_cap():
        c = Cap(next(devices))
        opened.append(c)
        return c
    tr = cd.ReadFailureTracker(threshold=3, max_bad_s=999)
    cap, frames = open_cap(), 0
    for i in range(10):
        ok, fr = cap.read()
        if not ok:
            if tr.fail(now=i):
                cap.release()
                cap = open_cap()
            continue
        tr.ok()
        frames += 1
    assert opened[0].released and opened[1].dev == "/dev/video1" and frames > 0


def test_e2_wired_in_runtime_loop():
    src = (Path(__file__).resolve().parents[1] / "iris_runtime.py").read_text()
    loop = src[src.index("def _iris_video_capture_loop"):src.index("def _eager_init_engines")]
    assert "= cv2.VideoCapture(0" not in loop, "capture loop must not open a bare index 0"
    assert "open_capture" in loop and "_read_fail.fail()" in loop and "_read_fail.ok()" in loop


def test_e1_no_bare_index0_openers_left():
    """Class guard: no LIVE opener may go back to `x = cv2.VideoCapture(0 …)`. Legacy avaagent-era
    modules the Iris runtime never starts are LISTED here, not silently exempted."""
    import re
    root = Path(__file__).resolve().parents[1]
    legacy = {"brain/background_ticks.py", "brain/frame_store.py"}
    pat = re.compile(r"=\s*cv2\.VideoCapture\(\s*0\s*[,)]")
    bad = []
    for p in list(root.glob("brain/*.py")) + list(root.glob("tools/**/*.py")) + [root / "iris_runtime.py"]:
        rel = str(p.relative_to(root))
        if rel in legacy:
            continue
        for i, line in enumerate(p.read_text(errors="replace").splitlines(), 1):
            if pat.search(line) and not line.lstrip().startswith("#"):
                bad.append(f"{rel}:{i}: {line.strip()}")
    assert not bad, "bare index-0 camera opens: " + "; ".join(bad)


# ── E3 ──────────────────────────────────────────────────────────────────────

def test_e3_usb_port_from_sysfs(tmp_path):
    dev, sysr = _fake_layout(tmp_path)
    assert cd.usb_port_for_video("/dev/video1", sys_root=sysr) == "2-2"
    assert cd.usb_port_for_video("video2", sys_root=sysr) == "2-2"
    assert cd.find_pixy_usb_port(dev_root=dev, sys_root=sysr) == "2-2"


def test_e3_usb_port_hub_path(tmp_path):
    _, sysr = _fake_layout(tmp_path, port="1-1.4")
    assert cd.usb_port_for_video("/dev/video1", sys_root=sysr) == "1-1.4"


def test_e3_rebind_builds_sudo_tee_argv(tmp_path):
    seen = []

    def runner(argv, inp, timeout):
        seen.append((argv, inp))
        return 0, inp
    ok, detail, ran = cd.usb_rebind("2-2", runner=runner, sys_root="/sys", sleep=lambda s: None)
    assert ok, detail
    assert seen == [(["sudo", "-n", "tee", "/sys/bus/usb/drivers/usb/unbind"], "2-2"),
                    (["sudo", "-n", "tee", "/sys/bus/usb/drivers/usb/bind"], "2-2")]


def test_e3_refuses_cleanly_without_sudo():
    def runner(argv, inp, timeout):
        return 1, "sudo: a password is required"
    ok, detail, ran = cd.usb_rebind("2-2", runner=runner, sleep=lambda s: None)
    assert not ok and "sudo -n refused" in detail and len(ran) == 1   # never tries bind after a failed unbind


def test_e3_refuses_garbage_port():
    for bad in ("", "usb2", "2-2:1.0", "../../x", "2-2; rm -rf /"):
        ok, detail, ran = cd.usb_rebind(bad, runner=lambda *a: (0, ""), sleep=lambda s: None)
        assert not ok and ran == []


# ── E4 ──────────────────────────────────────────────────────────────────────

def test_e4_fires_on_stale_frame_not_parked():
    st = {}
    d = cd.decide_eyes_stale({"parked": False, "frame_age_s": 600}, st, now=1000)
    assert d["action"] == "heal" and d["alert"] is True
    d2 = cd.decide_eyes_stale({"parked": False, "frame_age_s": 630}, st, now=1030)
    assert d2["action"] == "heal" and d2["alert"] is False, "alert once per episode, not every tick"


def test_e4_silent_during_park_and_when_fresh():
    st = {}
    assert cd.decide_eyes_stale({"parked": True, "frame_age_s": 36000}, st, 1000)["action"] == "none"
    assert cd.decide_eyes_stale({"parked": False, "frame_age_s": 2}, st, 1000)["action"] == "none"
    assert cd.decide_eyes_stale({"parked": False, "frame_age_s": 299}, st, 1000)["action"] == "none"
    assert cd.decide_eyes_stale({"parked": False, "frame_age_s": 600, "capture_thread": False},
                                st, 1000)["action"] == "none"


def test_e4_no_frame_ever_is_stale():
    assert cd.decide_eyes_stale({"parked": False, "frame_age_s": -1}, {}, 1000)["action"] == "heal"
    assert cd.decide_eyes_stale({"parked": False, "frame_age_s": None}, {}, 1000)["action"] == "heal"


def test_e4_budget_then_stand_down_and_reset_on_recovery():
    st = {"eyes_heals": [900, 950, 990]}
    d = cd.decide_eyes_stale({"parked": False, "frame_age_s": 600}, st, now=1000)
    assert d["action"] == "stand_down"
    cd.decide_eyes_stale({"parked": False, "frame_age_s": 1}, st, now=1010)
    assert "eyes_alerted" not in st and "eyes_stale_since" not in st


def test_e3_eyes_reload_uses_sysfs_rung_on_linux(monkeypatch):
    import sys as _sys
    from tools.system import eyes_reload_tool as er
    monkeypatch.setattr(_sys, "platform", "linux")
    monkeypatch.setattr(er.time, "sleep", lambda s: None)
    monkeypatch.setattr(cd, "find_pixy_usb_port", lambda **kw: "2-2")
    seen = []
    monkeypatch.setattr(cd, "usb_rebind", lambda port: (seen.append(port) or (True, "rebound", [])))

    def resolve(detail=None, **kw):
        detail.update(via="by-id", device="/dev/video0")
        return "/dev/video0"
    monkeypatch.setattr(cd, "resolve_camera_device", resolve)
    monkeypatch.setattr(er, "_restart_camera_device_windows",
                        lambda: pytest.fail("pnputil path must not run on Linux"))
    ok, detail = er._restart_camera_device()
    assert ok and seen == ["2-2"] and "/dev/video0" in detail


def test_e3_eyes_reload_linux_refusal_is_honest(monkeypatch):
    import sys as _sys
    from tools.system import eyes_reload_tool as er
    monkeypatch.setattr(_sys, "platform", "linux")
    monkeypatch.setattr(cd, "find_pixy_usb_port", lambda **kw: None)
    ok, detail = er._restart_camera_device()
    assert not ok and "no PIXY" in detail


# ── E4 wired into the resilience supervisor ─────────────────────────────────

def _sup(monkeypatch, tmp_path, reload_result):
    from brain import resilience_supervisor as rs
    dms, calls = [], []
    monkeypatch.setattr(rs, "dm_zeke", lambda t: dms.append(t) or True)
    monkeypatch.setattr(rs, "_log", lambda *a, **k: None)
    monkeypatch.setattr(rs, "_ledger_open", lambda *a, **k: "act_test")

    class TD:
        @staticmethod
        def handler(params, g):
            calls.append(params)
            return reload_result
    from tools import tool_registry
    monkeypatch.setitem(tool_registry._REGISTRY, "eyes_reload", TD)
    return rs, rs.Supervisor({}), dms, calls


def test_e4_supervisor_heals_and_dms_on_stale(monkeypatch, tmp_path):
    rs, sup, dms, calls = _sup(monkeypatch, tmp_path, {"healed": True, "steps": ["frame age after: 0.4s"]})
    st = {}
    d = sup._eyes(st, 1000.0, obs={"parked": False, "frame_age_s": 900.0, "capture_thread": True})
    assert d["action"] == "heal" and d["healed"] is True
    assert calls == [{"deep": True, "verify_timeout_s": 20}]
    assert len(dms) == 1 and "HEALED" in dms[0]


def test_e4_supervisor_silent_when_parked(monkeypatch, tmp_path):
    rs, sup, dms, calls = _sup(monkeypatch, tmp_path, {"healed": True})
    d = sup._eyes({}, 1000.0, obs={"parked": True, "frame_age_s": 36000.0, "capture_thread": True})
    assert d["action"] == "none" and calls == [] and dms == []


def test_e4_supervisor_one_dm_per_episode_then_stand_down(monkeypatch, tmp_path):
    rs, sup, dms, calls = _sup(monkeypatch, tmp_path, {"healed": False, "steps": ["still stale"]})
    st, obs = {}, {"parked": False, "frame_age_s": 900.0, "capture_thread": True}
    for i in range(6):
        sup._eyes(st, 1000.0 + 60 * i, obs=dict(obs))
    assert len(calls) == 3, "budget 3 heals / 6 h"
    assert sum("went dark" in m for m in dms) == 1, dms
    assert sum("budget is spent" in m for m in dms) == 1, dms


def test_e4_observe_reads_park_flags(monkeypatch, tmp_path):
    from brain import resilience_supervisor as rs
    from brain.iris_paths import paths as ip
    flag = tmp_path / "body_pause.flag"
    monkeypatch.setattr(type(ip), "body_pause_flag", property(lambda self: flag))
    monkeypatch.setattr(rs, "EYES_QUIET_STATE", tmp_path / "eyes_quiet_hours.json")
    assert rs.observe_eyes()["parked"] is False
    flag.write_text("x")
    assert rs.observe_eyes()["parked"] is True
    flag.unlink()
    (tmp_path / "eyes_quiet_hours.json").write_text('{"auto_parked_active": true}')
    assert rs.observe_eyes()["parked"] is True
