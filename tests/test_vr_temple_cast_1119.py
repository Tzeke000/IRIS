"""vr_temple CAST + SPAR actions (fb8a_iriscast_1119, Zeke 11-19: "so I can practice parrying … when there's nobody else").
The tool routes spar_start/spar_stop/spar_status to the body's one `spar` command, refuses a cast with nothing to aim at
before anything is sent, and names the right key for the obvious wrong ones."""
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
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
import importlib.util  # noqa: E402

spec = importlib.util.spec_from_file_location("vr_temple_tool_c", str(ROOT / "tools" / "system" / "vr_temple_tool.py"))
vt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vt)


@pytest.fixture
def sent(monkeypatch):
    calls = []
    monkeypatch.setattr(vt, "_send", lambda req, timeout=4.0: calls.append(req) or {"ok": True})
    return calls


def test_cast_reaches_the_body_as_cast(sent):
    r = vt._vr_temple({"action": "cast", "target": "Zeke", "size": "mega", "lead": True}, {})
    assert r["ok"] is True
    assert sent == [{"cmd": "cast", "target": "Zeke", "size": "mega", "lead": True}]


def test_cast_with_nothing_to_aim_at_is_refused_and_nothing_sent(sent):
    r = vt._vr_temple({"action": "cast", "size": "normal"}, {})
    assert r["ok"] is False and "target" in r["error"]
    assert sent == []


def test_spar_actions_route_to_one_body_command(sent):
    vt._vr_temple({"action": "spar_start", "target": "Zeke", "every_s": 3}, {})
    vt._vr_temple({"action": "spar_status"}, {})
    vt._vr_temple({"action": "spar_stop"}, {})
    assert sent == [{"cmd": "spar", "op": "start", "target": "Zeke", "every_s": 3},
                    {"cmd": "spar", "op": "status"}, {"cmd": "spar", "op": "stop"}]


def test_spar_start_needs_a_target(sent):
    r = vt._vr_temple({"action": "spar_start", "every_s": 3}, {})
    assert r["ok"] is False and "target" in r["error"] and sent == []


def test_route_op_cannot_be_overridden(sent):
    r = vt._vr_temple({"action": "spar_stop", "op": "start"}, {})
    assert r["ok"] is False and sent == []                   # spar_stop takes no params at all


@pytest.mark.parametrize("action,bad,hint", [("cast", "tier", "size="), ("spar_start", "every", "every_s"),
                                             ("cast", "name", "target=")])
def test_wrong_keys_name_the_right_one(sent, action, bad, hint):
    p = {"action": action, bad: 1, "target": "Zeke"}
    r = vt._vr_temple(p, {})
    assert r["ok"] is False and hint in r.get("hint", "") and sent == []


def test_spar_start_passes_the_smarter_aim_options(sent):
    """(fb8a_spar2_1119, Zeke 11-19) seed / vary / follow / dist / speed reach the body's spar start untouched."""
    r = vt._vr_temple({"action": "spar_start", "target": "Zeke", "seed": 7, "vary": False, "follow": True, "dist": 5.5, "speed": 14}, {})
    assert r.get("ok") is not False
    req = sent[-1]
    assert req["cmd"] == "spar" and req["op"] == "start"
    for k, v in {"seed": 7, "vary": False, "follow": True, "dist": 5.5, "speed": 14}.items():
        assert req[k] == v


def test_cast_vary_and_sight_reach_the_body(sent):
    vt._vr_temple({"action": "cast", "target": "Zeke", "vary": True}, {})
    assert sent[-1]["cmd"] == "cast" and sent[-1]["vary"] is True
    vt._vr_temple({"action": "sight", "points": [[0, 1, 0]]}, {})
    assert sent[-1]["cmd"] == "sight" and sent[-1]["points"] == [[0, 1, 0]]


def test_cast_water_reaches_the_body(sent):
    """(8B fb8b-water-1120, Zeke 11-19: water balls) element=water passes through to the body's cast untouched."""
    r = vt._vr_temple({"action": "cast", "element": "water", "target": "Zeke", "size": "mega"}, {})
    assert r.get("ok") is not False
    assert sent[-1] == {"cmd": "cast", "element": "water", "target": "Zeke", "size": "mega"}
    vt._vr_temple({"action": "spar_start", "target": "Zeke", "element": "water", "every_s": 3}, {})
    assert sent[-1]["cmd"] == "spar" and sent[-1]["element"] == "water"


def test_cast_earth_reaches_the_body(sent):
    """(8B int8b-1120, Zeke 11-19: round earth boulders) element=earth passes through to the body's cast untouched."""
    r = vt._vr_temple({"action": "cast", "element": "earth", "target": "Zeke"}, {})
    assert r.get("ok") is not False
    assert sent[-1] == {"cmd": "cast", "element": "earth", "target": "Zeke"}
    vt._vr_temple({"action": "spar_start", "target": "Zeke", "element": "earth", "every_s": 4}, {})
    assert sent[-1]["cmd"] == "spar" and sent[-1]["element"] == "earth"
