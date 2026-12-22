"""The app showed made-up values: always online, 40 tools, a dead voice engine's name, and no way to list proposals (12-22)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from brain import connectivity, orb_http as o  # noqa: E402


def test_connection_is_what_the_monitor_last_saw(monkeypatch):
    m = connectivity.ConnectivityMonitor()
    monkeypatch.setattr(connectivity, "_SINGLETON", m)
    m._online, m._quality = True, "online_fast"
    up = o.connectivity()
    assert up["online"] and up["cloud_reachable"] and up["cloud_models_available"]     # the two keys App.tsx reads
    m._online = False
    down = o.connectivity()
    assert not down["online"] and not down["cloud_reachable"] and down["quality"] == "offline"


def test_proposals_route_is_not_swallowed_by_identity_name():
    paths = [r.path for r in o.app.routes]
    assert paths.index("/api/v1/identity/proposals") < paths.index("/api/v1/identity/{name}")


def test_gaze_calibration_does_not_claim_a_window_nobody_can_see():
    if sys.platform != "win32":
        assert o.camera_calibrate_gaze()["ok"] is False
