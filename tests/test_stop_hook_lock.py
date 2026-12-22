"""Stop hook singleton lock (code review 12-22): the lock was msvcrt-only, so on the Linux server every
call answered "lock_unavailable" and two Stop hooks firing together both delivered the same request."""
import subprocess
import sys
from pathlib import Path

HOOK_DIR = Path(__file__).resolve().parents[1] / "scripts"
CHILD = """
import sys, pathlib
sys.path.insert(0, {d!r})
import voice_stop_hook as h
h._LOCK_PATH = pathlib.Path({lock!r})
r = h._acquire_singleton_lock()
print("unavailable" if r == "lock_unavailable" else "busy" if r is None else "held", flush=True)
sys.stdin.readline()
"""


def _start(lock):
    p = subprocess.Popen([sys.executable, "-c", CHILD.format(d=str(HOOK_DIR), lock=str(lock))],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    return p, p.stdout.readline().strip()


def test_second_hook_is_refused_and_lock_dies_with_its_holder(tmp_path):
    lock = tmp_path / ".tmp" / "stop_hook.lock"
    a, ra = _start(lock)
    b, rb = _start(lock)
    b.communicate("\n")
    a.communicate("\n")
    c, rc = _start(lock)
    c.communicate("\n")
    assert (ra, rb, rc) == ("held", "busy", "held")
