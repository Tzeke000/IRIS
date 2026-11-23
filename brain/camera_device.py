"""camera_device — find, open and (on Linux) USB-restart the EMEET PIXY by a STABLE identity.

INCIDENT 2026-11-22 20:16 → 11-23 06:54 (~10.6 h eyes dead): the PIXY had a 3 s USB blip
(kernel: usb 2-2 disconnect/reconnect). The runtime still held the old /dev/video0 fd, so the
camera re-enumerated as /dev/video1 + /dev/video2. Every opener in the harness used INDEX 0
(cv2.VideoCapture(0, CAP_V4L2); visual_attention IRIS_PTZ_DEVICE=/dev/video0) => no frames all
night, and eyes_reload's device-restart rung was the Windows pnputil path (FileNotFoundError).

The class fix (eyesdev-1123):
  E1  resolve_camera_device() — never assume /dev/video0. Order:
        1. IRIS_CAMERA_DEVICE env (explicit override, path or index)
        2. /dev/v4l/by-id/usb-EMEET_EMEET_PIXY_*-video-index0 (glob, resolved on EVERY call)
        3. scan /sys/class/video4linux/video*/name for "PIXY" (lowest-numbered capture node)
        4. index 0 (legacy; also the Windows/DSHOW path, where none of the above exist)
      open_capture() wraps it so every (re)open re-resolves.
  E2  ReadFailureTracker — the capture loop counts consecutive read failures and releases +
      reopens via E1 after N, so a USB blip self-heals in seconds.
  E3  usb_port_for_video() + usb_rebind() — the Linux device-restart rung: sysfs USB
      unbind/bind of the PIXY's port through `sudo -n tee` (refuses cleanly without NOPASSWD).
  E4  decide_eyes_stale() — pure decision for the resilience supervisor: frame age > 5 min while
      NOT parked => heal (+ Discord), never during a park/quiet hours.

Everything takes injectable roots (dev_root / sys_root / runner) so tests can build a fake V4L2
layout in a tmp dir. No real serial numbers here — the repo is public.
"""
from __future__ import annotations

import glob
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Optional, Union

PIXY_BY_ID_GLOB = "v4l/by-id/usb-EMEET_EMEET_PIXY_*-video-index0"
PIXY_NAME_RE = re.compile(r"PIXY", re.IGNORECASE)
ENV_OVERRIDE = "IRIS_CAMERA_DEVICE"

Device = Union[str, int]


def _is_windows() -> bool:
    return sys.platform == "win32"


def _video_num(name: str) -> int:
    m = re.search(r"(\d+)$", name)
    return int(m.group(1)) if m else 10**6


def _is_capture_node(sys_dir: Path) -> bool:
    """A UVC camera exposes two nodes per interface: index 0 = video capture, index 1 =
    metadata. sysfs `index` tells them apart (absent => assume capture)."""
    try:
        return (sys_dir / "index").read_text().strip() in ("", "0")
    except Exception:
        return True


def scan_v4l2_by_name(pattern: re.Pattern = PIXY_NAME_RE, dev_root: str = "/dev",
                      sys_root: str = "/sys") -> Optional[str]:
    """Lowest-numbered CAPTURE node whose sysfs `name` matches. Returns /dev/videoN or None."""
    base = Path(sys_root) / "class" / "video4linux"
    try:
        entries = sorted(base.iterdir(), key=lambda p: _video_num(p.name))
    except Exception:
        return None
    for d in entries:
        if not d.name.startswith("video"):
            continue
        try:
            name = (d / "name").read_text(errors="replace").strip()
        except Exception:
            continue
        if pattern.search(name) and _is_capture_node(d):
            node = Path(dev_root) / d.name
            if node.exists():
                return str(node)
    return None


def resolve_camera_device(dev_root: str = "/dev", sys_root: str = "/sys",
                          env: Optional[dict] = None, detail: Optional[dict] = None) -> Device:
    """E1. Returns a device PATH (Linux, resolved through symlinks) or an int index.
    Re-run on every (re)open — the answer changes when the camera re-enumerates.
    `detail` (optional dict) is filled with {"via": ..., "device": ...} for logging."""
    env = os.environ if env is None else env
    d = detail if detail is not None else {}
    ov = (env.get(ENV_OVERRIDE) or "").strip()
    if ov:
        d.update(via="env", device=ov)
        return int(ov) if ov.isdigit() else ov
    if _is_windows() and dev_root == "/dev":
        d.update(via="windows-index0", device=0)
        return 0
    hits = sorted(glob.glob(os.path.join(dev_root, PIXY_BY_ID_GLOB)))
    for h in hits:
        real = os.path.realpath(h)
        if os.path.exists(real):
            d.update(via="by-id", device=real, link=h)
            return real
    found = scan_v4l2_by_name(dev_root=dev_root, sys_root=sys_root)
    if found:
        d.update(via="sysfs-name", device=found)
        return found
    d.update(via="fallback-index0", device=0)
    return 0


def open_capture(cv2: Any, backend: Optional[int] = None, detail: Optional[dict] = None,
                 **kw) -> Any:
    """cv2.VideoCapture on the RESOLVED device. cv2 accepts a /dev path with CAP_V4L2."""
    dev = resolve_camera_device(detail=detail, **kw)
    if backend is None:
        backend = cv2.CAP_DSHOW if _is_windows() else cv2.CAP_V4L2
    return cv2.VideoCapture(dev, backend)


def ptz_device() -> str:
    """PTZ control node for v4l2-ctl: IRIS_PTZ_DEVICE wins, else the resolved PIXY node."""
    ov = (os.environ.get("IRIS_PTZ_DEVICE") or "").strip()
    if ov:
        return ov
    dev = resolve_camera_device()
    return dev if isinstance(dev, str) else f"/dev/video{dev}"


# ── E2 ──────────────────────────────────────────────────────────────────────

class ReadFailureTracker:
    """Counts consecutive cap.read() failures. ok(now); fail(now) -> True when it is time to
    release + reopen: `threshold` failures in a row OR no good read for `max_bad_s` seconds
    (a read on a vanished V4L2 node can block ~10 s per call, so a pure count could take
    minutes). Reopens are counted for observability."""

    def __init__(self, threshold: int = 30, max_bad_s: float = 5.0):
        self.threshold = max(1, int(threshold))
        self.max_bad_s = float(max_bad_s)
        self.consecutive = 0
        self.reopens = 0
        self._first_fail_ts: Optional[float] = None

    def ok(self, now: Optional[float] = None) -> None:
        self.consecutive = 0
        self._first_fail_ts = None

    def fail(self, now: Optional[float] = None) -> bool:
        import time as _t
        now = _t.time() if now is None else now
        self.consecutive += 1
        if self._first_fail_ts is None:
            self._first_fail_ts = now
        if self.consecutive >= self.threshold or (now - self._first_fail_ts) >= self.max_bad_s:
            self.consecutive = 0
            self._first_fail_ts = None
            self.reopens += 1
            return True
        return False


# ── E3 ──────────────────────────────────────────────────────────────────────

_USB_PORT_RE = re.compile(r"^\d+-[\d.]+$")   # "2-2", "1-1.4"  (not "2-2:1.0", not "usb2")


def usb_port_for_video(video_node: str, sys_root: str = "/sys") -> Optional[str]:
    """/dev/videoN -> USB port id ("2-2") from /sys/class/video4linux/videoN/device.
    The device link points at the INTERFACE (…/usb2/2-2/2-2:1.0); walk up to the port."""
    name = os.path.basename(str(video_node))
    dev_link = Path(sys_root) / "class" / "video4linux" / name / "device"
    try:
        p = Path(os.path.realpath(dev_link))
    except Exception:
        return None
    for part in [p] + list(p.parents):
        if _USB_PORT_RE.match(part.name):
            return part.name
    return None


def find_pixy_usb_port(dev_root: str = "/dev", sys_root: str = "/sys") -> Optional[str]:
    """The PIXY's USB port, from ANY of its video nodes (even a stale numbering)."""
    dev = resolve_camera_device(dev_root=dev_root, sys_root=sys_root, env={})
    if isinstance(dev, str):
        port = usb_port_for_video(dev, sys_root=sys_root)
        if port:
            return port
    base = Path(sys_root) / "class" / "video4linux"
    try:
        for d in sorted(base.iterdir(), key=lambda p: _video_num(p.name)):
            try:
                if PIXY_NAME_RE.search((d / "name").read_text(errors="replace")):
                    port = usb_port_for_video(d.name, sys_root=sys_root)
                    if port:
                        return port
            except Exception:
                continue
    except Exception:
        pass
    return None


def _default_runner(argv: list[str], input_text: str, timeout: float) -> tuple[int, str]:
    r = subprocess.run(argv, input=input_text, capture_output=True, text=True, timeout=timeout)
    return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()


def usb_rebind(port: str, runner: Optional[Callable[..., tuple[int, str]]] = None,
               sys_root: str = "/sys", sleep: Callable[[float], None] = None,
               settle_s: float = 2.0) -> tuple[bool, str, list[list[str]]]:
    """E3. Unbind + bind the USB device at `port` via `sudo -n tee <sysfs>` (the same
    non-interactive sudo the rest of the harness uses — iris has NOPASSWD; anything else
    is refused cleanly rather than hanging on a password prompt).
    Returns (ok, detail, argvs_run)."""
    import time as _t
    sleep = sleep or _t.sleep
    runner = runner or _default_runner
    if not port or not _USB_PORT_RE.match(port):
        return False, f"refused: {port!r} is not a USB port id", []
    drv = Path(sys_root) / "bus" / "usb" / "drivers" / "usb"
    ran: list[list[str]] = []
    for verb in ("unbind", "bind"):
        argv = ["sudo", "-n", "tee", str(drv / verb)]
        ran.append(argv)
        try:
            rc, out = runner(argv, port, 15.0)
        except Exception as e:  # noqa: BLE001
            return False, f"{verb} failed: {e!r}", ran
        if rc != 0:
            low = (out or "").lower()
            why = ("sudo -n refused (no NOPASSWD for tee?)" if "password" in low or "sudo" in low
                   else f"rc={rc}")
            return False, f"{verb} {port}: {why}: {out[:200]}", ran
        if verb == "unbind":
            sleep(settle_s)
    return True, f"USB {port} unbound + rebound", ran


# ── E4 ──────────────────────────────────────────────────────────────────────

EYES_STALE_S = 5 * 60
EYES_BUDGET = (3, 6 * 3600)          # heals per window; then stand down + DM once


def decide_eyes_stale(obs: dict, st: dict, now: float, stale_s: float = EYES_STALE_S,
                      budget: tuple[int, int] = EYES_BUDGET) -> dict:
    """obs: parked (bool — body-pause flag / quiet-hours park), frame_age_s (float, or None /
    negative = no frame ever), capture_thread (bool, optional — False => vision never started).
    Returns {"action": none|heal|stand_down, "why", "alert": bool}. `alert` is True on the
    FIRST stale observation of an episode (Discord-worthy), not on every tick."""
    if obs.get("parked"):
        st.pop("eyes_stale_since", None)
        st.pop("eyes_alerted", None)
        return {"action": "none", "why": "eyes parked by design (pause flag / quiet hours)",
                "alert": False}
    if obs.get("capture_thread") is False:
        return {"action": "none", "why": "capture thread not running (vision never started) — "
                                         "not a camera fault", "alert": False}
    age = obs.get("frame_age_s")
    if age is not None and 0 <= float(age) <= stale_s:
        st.pop("eyes_stale_since", None)
        st.pop("eyes_alerted", None)
        st.pop("eyes_stood_down", None)
        return {"action": "none", "why": f"frame {float(age):.0f}s old", "alert": False}
    desc = "no frame ever pushed" if age is None or float(age) < 0 else f"frame {float(age):.0f}s old"
    st.setdefault("eyes_stale_since", now)
    alert = not st.get("eyes_alerted")
    st["eyes_alerted"] = st.get("eyes_alerted") or now
    hist = st.setdefault("eyes_heals", [])
    n, window = budget
    if sum(1 for t in hist if now - t < window) >= n:
        return {"action": "stand_down", "why": f"{desc} and the eyes heal budget is spent",
                "alert": alert}
    return {"action": "heal", "why": f"{desc} while NOT parked (> {stale_s:.0f}s)", "alert": alert}
