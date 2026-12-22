"""sweep() must not call live jobs dead because systemctl failed. A locked-down helper has no user bus, so
`worker.py status`/`sweep` run there marked every running job `launcher_lost` (reproduced 12-22 on a copy of the DB)."""
import importlib.util
import subprocess
import time
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "scripts" / "server" / "worker.py"


@pytest.fixture
def worker(tmp_path, monkeypatch):
    monkeypatch.setenv("IRIS_WORKER_DB", str(tmp_path / "jobs.sqlite"))
    spec = importlib.util.spec_from_file_location("worker_nobus", SRC)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, "events_store", lambda: None)
    monkeypatch.setattr(m, "journal_exit", lambda unit: None)
    with m.db() as c:
        c.execute("INSERT INTO jobs(unit,name,kind,start_ts,outcome) VALUES('iris-worker-x.service','x','test',?,'running')",
                  (time.time() - 600,))
    return m


def _outcome(m):
    with m.db() as c:
        return c.execute("SELECT outcome FROM jobs").fetchone()[0]


@pytest.mark.parametrize("rc,want", [(1, "running"), (0, "launcher_lost")])
def test_sweep_needs_a_real_unit_list(worker, monkeypatch, rc, want):
    monkeypatch.setattr(worker.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, rc, "", ""))
    worker.sweep()
    assert _outcome(worker) == want


def test_sweep_timeout_is_not_evidence(worker, monkeypatch):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired("systemctl", 10)
    monkeypatch.setattr(worker.subprocess, "run", boom)
    worker.sweep()
    assert _outcome(worker) == "running"
