"""Things that said "fine" while they weren't (12-22 code review)."""
import builtins
import importlib.util
import io
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
STACK = "0::/user.slice/user-1000.slice/user@1000.service/app.slice/iris-stack.service\n"
HELPER = "0::/user.slice/user-1000.slice/user@1000.service/iris.slice/iris-workers.slice/iris-worker-helper-x-1.service\n"


@pytest.mark.parametrize("age,present", [(1.0, True), (6 * 3600.0, False)])
def test_snapshot_does_not_show_an_old_face_as_present(monkeypatch, age, present):
    from brain import orb_http
    monkeypatch.setattr(orb_http, "_g", {
        "_face_results": [{"person_id": "zeke", "confidence": 0.9}], "_face_results_ts": time.time() - age,
        "_recognized_person_id": "zeke", "_recognized_confidence": 0.9})
    v = orb_http.snapshot()["vision"]
    assert (v["camera_active"], v["face_count"], v["perception"]["resolved_face_identity"]) == (
        (True, 1, "zeke") if present else (False, 0, ""))


def test_broken_tool_file_runs_once_until_it_changes(monkeypatch, tmp_path):
    from tools import tool_registry as tr
    monkeypatch.setattr(tr, "_TOOLS_ROOT", tmp_path / "tools")
    f = tmp_path / "tools" / "bad_tool.py"
    f.parent.mkdir()
    f.write_text("import builtins\nbuiltins._runs = getattr(builtins, '_runs', 0) + 1\nraise ImportError('no windll')\n")
    monkeypatch.setattr(tr, "_iter_tool_files", lambda: [f])
    monkeypatch.setattr(tr, "_LOADED_MTIMES", {})
    monkeypatch.setattr(builtins, "_runs", 0, raising=False)
    for _ in range(5):
        tr._scan_and_reload()
    assert builtins._runs == 1
    f.write_text(f.read_text() + "# fixed\n")
    import os
    os.utime(f, (time.time() + 10, time.time() + 10))
    tr._scan_and_reload()
    assert builtins._runs == 2, "an edited file is tried again"


def _cgroups(monkeypatch, table):
    real = builtins.open

    def fake(p, *a, **k):
        s = str(p)
        if s.startswith("/proc/") and s.endswith("/cgroup"):
            return io.StringIO(table[int(s.split("/")[2])])
        return real(p, *a, **k)
    monkeypatch.setattr(builtins, "open", fake)


@pytest.mark.parametrize("table,alive", [({11: HELPER}, False), ({11: HELPER, 12: STACK}, True)])
def test_a_helper_is_not_my_brain(monkeypatch, table, alive):
    spec = importlib.util.spec_from_file_location("iris_diag_t", ROOT / "scripts" / "server" / "iris_diag.py")
    diag = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(diag)
    monkeypatch.setattr(diag, "sh", lambda *a, **k: "\n".join(map(str, table)))
    _cgroups(monkeypatch, table)
    assert diag.brain_alive() is alive

    psutil = pytest.importorskip("psutil")
    from brain import app_status_board as b
    monkeypatch.delenv("IRIS_MODEL", raising=False)
    monkeypatch.setattr(b, "_MODEL_CACHE", {"ts": 0.0, "value": None})
    name = {HELPER: "helper-model", STACK: "my-model"}
    monkeypatch.setattr(psutil, "process_iter", lambda attrs: [
        SimpleNamespace(pid=p, info={"name": "claude", "cmdline": ["claude", "--model", name[cg]]})
        for p, cg in table.items()])
    assert b.live_model() == ("my-model" if alive else None)
