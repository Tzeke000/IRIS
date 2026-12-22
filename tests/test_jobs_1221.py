"""12-21: a ship OOM-killed at 20:41 was reported to Zeke as running at 22:16. jobs.py must call it DEAD (real journal rows)."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("jobs", Path(__file__).resolve().parents[1] / "scripts/server/jobs.py")
jobs = importlib.util.module_from_spec(spec); spec.loader.exec_module(jobs)
FAILED, STOPPED = jobs.ENDS


def ev(unit, mid, ts, msg=""):
    return {"USER_UNIT": f"iris-{unit}.service", "MESSAGE_ID": mid, "__REALTIME_TIMESTAMP": f"{ts}000000", "MESSAGE": msg}


def test_states():
    events = [ev("ship-1221_2035", jobs.STARTED, 1797903325),
              ev("ship-1221_2035", FAILED, 1797903704, "iris-ship-1221_2035.service: Failed with result 'oom-kill'."),
              ev("ship-1221_2223", jobs.STARTED, 1797909803), ev("ship-1221_2223", STOPPED, 1797910004),
              ev("ytauth", jobs.STARTED, 1797909000), ev("live", jobs.STARTED, 1797909001),
              ev("mouth", jobs.STARTED, 1797909002)]
    got = jobs.classify(events, {"iris-live.service"}, {"iris-mouth.service"})
    assert {u[5:-8]: (v[0], v[3]) for u, v in got.items()} == {
        "ship-1221_2035": ("DEAD", "oom-kill"), "ship-1221_2223": ("STOPPED", ""), "ytauth": ("done", ""), "live": ("RUNNING", "")}


def test_a_restarted_job_is_running_again():
    e = [ev("x", jobs.STARTED, 1), ev("x", FAILED, 2, "Failed with result 'exit-code'"), ev("x", jobs.STARTED, 3)]
    assert jobs.classify(e, {"iris-x.service"}, set())["iris-x.service"][:2] == ("RUNNING", 3)
