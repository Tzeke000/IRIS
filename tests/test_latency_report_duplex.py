"""latency_report.py --duplex: the Full-Duplex-Bench-style scoreboard (duplex borrow #6, 2026-11-15)."""
from __future__ import annotations

import importlib.util
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("latency_report_dx", ROOT / "scripts" / "server" / "latency_report.py")
lr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lr)

NOW = time.time()


def ep(tier, yield_ms=None, rule=None, false_yield=False, echo=0, reason="x", ts=NOW):
    return {"ts": ts, "tier": tier, "yield_ms": yield_ms, "yield_rule": rule, "false_yield": false_yield,
            "echo_dropped": echo, "reason": reason, "words": 3}


def test_report_metrics():
    eps = [ep("BARGE", 400, "words"), ep("BARGE", 600, "words"), ep("BARGE", 1100, "speech"),
           ep("BARGE", None), ep("ACK"), ep("ACK", 300, "words", True), ep("NONE", echo=5, reason="self-echo (my own words)"),
           ep("DEFER")]
    r = lr.duplex_report(eps, {"speech_end->first_audio": {"n": 2, "p50": 6.0, "p90": 9.0, "max": 9.0}})
    assert r["episodes"] == 8 and r["by_tier"] == {"ACK": 2, "BARGE": 4, "DEFER": 1, "NONE": 1}
    assert r["yield_latency"]["n"] == 3 and r["yield_latency"]["p50"] == 0.6
    assert r["turns_never_stopped"] == 1
    assert r["yield_rules"]["words"]["n"] == 2 and r["yield_rules"]["speech"]["p50"] == 1.1
    assert r["false_yields"]["ACK"] == {"n": 2, "stopped": 1, "rate": 0.5}
    assert r["takeover_on_backchannel"] == 0.5 and r["false_yields_total"] == 1
    assert r["self_echo"] == {"episodes_with_echo_words": 1, "closed_as_echo": 1}
    assert r["answer_latency"]["p50"] == 6.0
    txt = lr.render_duplex(r)
    assert "yield latency" in txt and "p50=600ms" in txt and "ACK 1/2" in txt and "PersonaPlex" in txt


def test_empty():
    r = lr.duplex_report([])
    assert lr.render_duplex(r).startswith("duplex: no episodes")


def test_read_log_skips_junk_and_old(tmp_path):
    p = tmp_path / "d.jsonl"
    p.write_text(json.dumps(ep("BARGE", 500, "words")) + "\nnot json\n" +
                 json.dumps(ep("ACK", ts=NOW - 40 * 86400)) + "\n", encoding="utf-8")
    eps = lr.read_duplex_episodes(p, NOW - 7 * 86400)
    assert [e["tier"] for e in eps] == ["BARGE"]
    assert lr.read_duplex_episodes(tmp_path / "missing.jsonl") == []


def test_parse_tier_journal():
    lines = [
        "2026-11-02T12:32:12-0500 iris-home python[1]: [bargein_tiers] BARGE: taking the floor (3 words, 1152 ms)"
        " | NONE > NONE > DUCK > DUCK > PAUSE > BARGE | 'Oh yeah I mean'\n",
        "2026-11-02T12:18:32-0500 iris-home python[1]: [bargein_tiers] ACK: backchannel | NONE > DUCK > ACK | 'Oh.'\n",
        "2026-11-02T12:05:50-0500 iris-home python[1]: [bargein_tiers] NONE: episode closed"
        " | NONE > DUCK > PAUSE > NONE | 'No, no hints.'\n",
        "2026-11-02T12:05:50-0500 iris-home python[1]: [bargein_tiers] tier reasons: NONE:onset | level=-40\n",
        "garbage\n",
    ]
    eps = lr.parse_tier_journal(lines)
    assert [e["tier"] for e in eps] == ["BARGE", "ACK", "NONE"]
    assert eps[0]["yield_ms"] == 4 * 32.0 and eps[0]["words"] == 4 and not eps[0]["false_yield"]
    assert eps[1]["yield_ms"] is None and not eps[1]["false_yield"]
    assert eps[2]["false_yield"] is True and eps[2]["yield_ms"] == 64.0
    assert eps[0]["ts"] > 1.7e9


def _run(argv):
    # importing iris_runtime (another suite) reroutes print() to stderr process-wide, and some suites swap
    # sys.stdout under capsys: capture BOTH streams directly
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        assert lr.main(argv) == 0
    return buf.getvalue()


def test_cli_duplex(tmp_path):
    p = tmp_path / "d.jsonl"
    p.write_text(json.dumps(ep("BARGE", 500, "words")) + "\n", encoding="utf-8")
    out = _run(["--duplex", str(p), "--db", str(tmp_path / "none.sqlite")])
    assert "1 talk-over-me episodes" in out and "no event-store data" in out
    j = json.loads(_run(["--duplex", str(p), "--json", "--db", str(tmp_path / "none.sqlite")]))
    assert j["yield_latency"]["p50"] == 0.5
