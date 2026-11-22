"""hfleet-1122 guard: a test must never wake Iris. 11-22 16:20 test_v3_task_deps' fake launch failure sent a REAL
job_done ('dep' #1) because iris_llm fell back to "./state/iris_llm" and pytest ran from the live tree."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIVE = Path(os.path.expanduser("~/IRIS/state/iris_llm"))


def _live():
    return set(os.listdir(LIVE)) if LIVE.is_dir() else set()


def test_submit_in_process_and_in_subprocess_stays_in_tmp(_isolate_shared_state):
    from brain import iris_llm
    before = _live()
    rid = iris_llm.submit("[test] must not reach Iris", kind="job_done", requester="test:hfleet", deadline_s=5)
    # cwd = a tmp dir and THIS tree first on sys.path: a cwd of the live repo would import the LIVE brain/ (11-22: that
    # is how this very test's first version leaked two requests to Iris before the fix was merged)
    code = ("import sys; sys.path.insert(0, %r); from brain import iris_llm; "
            "print(iris_llm.submit('[test] subprocess', kind='job_done', requester='test:hfleet', deadline_s=5))") % str(ROOT)
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(_isolate_shared_state),
                       timeout=60)
    assert r.returncode == 0, r.stderr
    tmp = _isolate_shared_state / "state" / "iris_llm"
    names = " ".join(os.listdir(tmp))
    assert str(rid) in names and r.stdout.strip().splitlines()[-1] in names
    assert _live() == before, "a test wrote into the LIVE state/iris_llm"


def test_worker_notify_from_a_test_stays_in_tmp(_isolate_shared_state):
    sys.path.insert(1, str(ROOT / "scripts" / "server"))
    import worker
    before = _live()
    assert worker.notify_done("hfleet_guard", 1, "launch_failed", None, 0.0, [])
    assert _live() == before
    assert os.listdir(_isolate_shared_state / "state" / "iris_llm")
