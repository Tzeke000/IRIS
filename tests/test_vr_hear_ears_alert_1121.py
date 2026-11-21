"""ears8c-1121 (11-21 08:16 → 08:42+): Zeke talked in the VR temple for 25+ minutes after a link drop and nothing reached
my ears - and nothing told me. The bot writes <spool>/ears_status.state; vr_hear.py turns "a player is present but no audio
frames arrive for > 3 min" into ears_alert.json next to its --out, so I notice."""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
try:
    import tools.tool_registry  # noqa: F401
except Exception:  # noqa: BLE001
    reg = types.ModuleType("tools.tool_registry")
    reg.register_tool = lambda *a, **k: (lambda f: f)
    pkg = sys.modules.get("tools") or types.ModuleType("tools")
    pkg.__path__ = [str(ROOT / "tools")]
    sys.modules["tools"] = pkg
    sys.modules["tools.tool_registry"] = reg


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, str(ROOT / rel))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


os.environ.setdefault("IRIS_VR_HEAR_LDPATH", "1")
vh = _load("vr_hear_ears_alert", "scripts/vr/vr_hear.py")

NOW = 1_795_270_000.0


def status(players, online=True, enabled=True, t=NOW - 3):
    return {"v": 1, "t": t, "online": online, "enabled": enabled, "players": players}


def zeke(since, last_pkt):
    return {"name": "Zeke", "peer": 77, "since": since, "last_pkt": last_pkt, "pkts": 10, "muted": False, "blocked": False}


def test_verdict_exists():
    assert hasattr(vh, "ears_verdict"), "vr_hear.ears_verdict is missing (the ears alert is not built)"


def test_the_incident_shape_alerts():
    # Zeke rejoined at 08:42 (since) and NOT ONE packet arrived after: 4 min later ⇒ alert, and it says so
    v = vh.ears_verdict(status([zeke(NOW - 240, None)]), NOW)
    assert v["alert"] is True and v["state"] == "deaf"
    assert "Zeke" in v["why"] and "never" in v["why"]


def test_old_audio_then_silence_alerts():
    v = vh.ears_verdict(status([zeke(NOW - 3600, NOW - 200)]), NOW)
    assert v["alert"] is True and v["players"][0]["silent_s"] >= 199


def test_recent_audio_is_ok():
    v = vh.ears_verdict(status([zeke(NOW - 3600, NOW - 20)]), NOW)
    assert v["alert"] is False and v["state"] == "ok"


def test_just_arrived_is_not_yet_an_alert():
    v = vh.ears_verdict(status([zeke(NOW - 60, None)]), NOW)
    assert v["alert"] is False


def test_one_talker_means_the_ears_work():
    bee = {"name": "Bee", "peer": 78, "since": NOW - 900, "last_pkt": None}
    v = vh.ears_verdict(status([zeke(NOW - 900, NOW - 5), bee]), NOW)
    assert v["alert"] is False


def test_alone_offline_stale_and_missing_never_alert():
    assert vh.ears_verdict(status([]), NOW)["state"] == "alone"
    assert vh.ears_verdict(status([zeke(NOW - 900, None)], online=False), NOW)["state"] == "offline"
    assert vh.ears_verdict(status([zeke(NOW - 900, None)], t=NOW - 120), NOW)["state"] == "no_status"
    assert vh.ears_verdict(None, NOW)["state"] == "no_status"
    for v in (vh.ears_verdict(status([]), NOW), vh.ears_verdict(None, NOW)):
        assert v["alert"] is False


def test_ears_switched_off_with_people_here_alerts_at_once():
    v = vh.ears_verdict(status([zeke(NOW - 10, None)], enabled=False), NOW)
    assert v["alert"] is True and v["state"] == "ears_off"


def test_a_recent_spooled_line_counts_as_audio():
    v = vh.ears_verdict(status([zeke(NOW - 900, None)]), NOW, last_line_t=NOW - 30)
    assert v["alert"] is False


def test_junk_status_is_survived():
    v = vh.ears_verdict({"t": "x", "players": "nope"}, NOW)
    assert v["alert"] is False
    v = vh.ears_verdict(status([{"name": "Zeke", "since": "?", "last_pkt": []}, 5]), NOW)
    assert v["alert"] is False


def test_ears_watch_writes_and_clears_the_alert_file(tmp_path):
    spool = tmp_path / "spool"; spool.mkdir()
    e = vh.Ears.__new__(vh.Ears)
    e.spool = spool; e.out = tmp_path / "heard.jsonl"; e.alert_path = tmp_path / "ears_alert.json"
    (spool / vh.EARS_STATUS_FILE).write_text(json.dumps(status([zeke(NOW - 600, None)])))
    v = e.ears_watch(NOW)
    got = json.loads(e.alert_path.read_text())
    assert v["alert"] is True and got["alert"] is True and got["state"] == "deaf" and abs(got["since"] - (NOW - 600)) < 2
    (spool / vh.EARS_STATUS_FILE).write_text(json.dumps(status([zeke(NOW - 600, NOW - 1)], t=NOW + 4)))
    e.ears_watch(NOW + 5)
    got = json.loads(e.alert_path.read_text())
    assert got["alert"] is False and got["state"] == "ok"


def test_default_alert_path_follows_out_never_the_live_state(tmp_path):
    # mp/hear.py runs vr_hear with a TEST --out: its alert must land beside that, never in the live state/vr_temple
    e = vh.Ears.__new__(vh.Ears)
    e.spool = tmp_path; e.out = tmp_path / "t_heard.jsonl"
    e.ears_watch(NOW)
    assert (tmp_path / "ears_alert.json").exists()
