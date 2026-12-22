"""aging_probe false verdicts (code review 12-22), each seen in state/health/aging.jsonl or /proc that night."""
import importlib.util
import sys
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "aging_probe", Path(__file__).resolve().parents[1] / "scripts" / "server" / "aging_probe.py")
ap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ap)
NOW = 1_800_000_000.0


def _rows(values, metric="threads", name="wirepod"):
    """One process lifetime, a sample every 30 min, the last one at NOW."""
    n = len(values)
    return [{"ts": NOW - (n - 1 - i) * 1800, "name": name, "pid": 1, "start": 1, metric: v}
            for i, v in enumerate(values)]


def test_a_step_that_stays_flat_is_not_a_leak():
    # vector_inhabit 12-19..12-22: 39 threads for ~34 h, one step to 58, flat for the 26 h since
    assert ap.analyse(_rows([39] * 68 + [58] * 52), NOW)["wirepod"]["verdict"] == "watch"


def test_a_few_jittering_handles_are_noise():
    # vector_inhabit's fds, 12-19..12-22: 3, then 7-10 depending on who is polling it
    vals = [3] * 68 + [7, 7, 8, 7, 9, 8, 7, 10, 8, 7, 7, 8, 9] * 4
    assert ap.analyse(_rows(vals, "fds"), NOW)["wirepod"]["verdict"] != "aging"


def test_steady_growth_is_still_aging():
    assert ap.analyse(_rows([40 + i / 10 for i in range(150)]), NOW)["wirepod"]["verdict"] == "aging"


def test_a_leak_that_swaps_out_counts(tmp_path, monkeypatch):
    status = "VmPeak:\t 9 kB\nVmRSS:\t  248660 kB\nVmSwap:\t 2970196 kB\n"       # the mouth, 12-22
    import builtins
    import io
    real = builtins.open
    monkeypatch.setattr("builtins.open", lambda p, *a, **k: io.StringIO(status)
                        if str(p).endswith("/status") else real(p, *a, **k))
    import os
    assert ap.proc_sample(os.getpid())["mem_kb"] == 248660 + 2970196


def test_new_metric_needs_its_own_day_of_data():
    rows = _rows([40] * 150)
    for i, r in enumerate(rows[-3:]):
        r["mem_kb"] = 1000 + 100 * i
    assert ap.analyse(rows, NOW)["wirepod"]["metrics"]["mem_kb"]["verdict"] == "watch"


def test_dead_target_has_no_verdict_from_old_samples():
    rows = _rows([40 + i / 10 for i in range(150)])
    assert ap.analyse(rows, NOW + 2 * 3600)["wirepod"]["verdict"] == "gone"


def test_a_helper_is_not_my_session():
    needle = ap.TARGETS["claude_cli"]
    assert needle in "/x/bin/claude --output-format stream-json --verbose --system-prompt=You"
    assert needle not in "/x/bin/claude -p --model claude-opus-5-6 --output-format stream-json"


@pytest.mark.parametrize("arg", ["--help", "-h"])
def test_unknown_argument_does_not_sample(arg, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["aging_probe.py", arg])
    monkeypatch.setattr(ap, "find_targets", lambda: pytest.fail("sampled"))
    assert ap.main() == 2
