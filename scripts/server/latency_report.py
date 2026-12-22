#!/usr/bin/env python3
"""scripts/server/latency_report.py - stage latencies from the V3 event store (Phase 1 step 1.4).

Reads state/v3/events.sqlite (brain/iris_events.py; override with --db or IRIS_EVENTS_DB) READ-ONLY and
prints p50/p90 per stage, per local day, per source:

    received->admitted    channel timestamp (events.received_ts) -> admitted into the store
    admitted->assigned    queue wait: admitted -> a turn took it (the first move INTO assigned)
    assigned->committed   the turn's work: assigned -> reply committed
    reply                 received -> committed (what the sender actually waited)
    tool_blocked          time an event waited in `admitted` while a tool call blocked the turn - only
                          where the host recorded it (events meta `tool_blocked_s`); otherwise "not recorded"
    speech_end->stt_done  voice only: his last voiced frame -> final transcription done (mic -> recognition)
    first_speak->first_audio  voice: my first sentence handed to the mouth -> its first sample out (decision
                          -> playback)
    speech_end->first_audio   voice end to end: he stopped talking -> he hears me
                          (the three voice stages come from events meta speech_end_ts / stt_done_ts /
                          first_speak_ts / first_audio_ts, written by the body host since 2026-11-01; shown
                          only where recorded)

plus, for worker tasks (worker.py), per kind: queue (admitted->running) and run (running->done/failed).
--json also carries `overall`: each stage over the whole window per source and "*" (all sources pooled).

    latency_report.py [--days 7] [--json] [--db PATH]
    latency_report.py --transcript [PATH] [--split-ts EPOCH] [--days 7] [--json]
    latency_report.py --duplex [EPISODES_JSONL] [--journal EARS_LOG] [--days 7] [--json] [--db PATH]

--duplex (2026-11-15, duplex borrow #6) is the Full-Duplex-Bench-style scoreboard for talk-over-me
episodes, read from state/health/duplex_episodes.jsonl (one counts-only line per episode, written by the
ears daemon since the 11-15 duplex build):
    yield latency      his speech onset -> my mouth's first /stop, over episodes that really were his turn
                       (final BARGE/PAUSE). PersonaPlex: 0.24-0.40 s.
    yield rule mix     what stopped me: words (>=2 real words), speech (the duration ladder), taking the
                       floor (>=3 words / >=1.4 s), explicit stop, addressed to me
    false yields       I stopped, then the final said it was nothing for me (ack / my echo / noise) and the
                       reply was put back - per resolution; "on backchannels" = ACK episodes where I stopped
                       / all ACK episodes (Full-Duplex-Bench "takeover on backchannel"; PersonaPlex 0.27-0.33)
    self-echo drops    episodes the self-echo text gate closed as my own words
    answer latency     speech_end->first_audio from the event store (p50/p90), when the DB is there
--journal parses the ears journal's "[bargein_tiers] TIER: reason | history | text" lines instead (the
history before the episode log existed: one tier per 32 ms frame from the onset, so yield_ms is estimated
as frames x 32 ms). Takeover-during-pause and backchannel rate need EOT/backchannel logs not kept yet:
reported as "not recorded".

--transcript is the v2 side of the comparison: v2 never recorded stage timestamps, but every turn on
every stack lands in state/transcript.jsonl, so the one stage BOTH can measure is `reply` = a user line
-> my next line on the same modality (discord / chat=orb / voice), capped at REPLY_CAP_S (anything
longer is "never answered on that channel", not latency). --split-ts (e.g. the event store's first
received_ts = when dual-write started) prints the `days` before vs the `days` after side by side.

Store incidents (source `store`) are excluded. An event that never reached a stage simply contributes no
sample to it (counted under `open`). A missing / empty / unreadable DB prints "no data" and exits 0.
This doubles as the v2-vs-v3 benchmark the cutover gate needs (Phase 1 exit gate 4). Stdlib only.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VOICE_STAGES = {   # stage -> (start meta key, end meta key)
    "speech_end->stt_done": ("speech_end_ts", "stt_done_ts"),
    "stt_done->first_token": ("stt_done_ts", "first_token_ts"),       # ears hand-off + queue + the model's first word
    "first_token->first_speak": ("first_token_ts", "first_speak_ts"),
    "first_speak->first_audio": ("first_speak_ts", "first_audio_ts"),
    "speech_end->first_audio": ("speech_end_ts", "first_audio_ts"),
}
STAGES = ("received->admitted", "admitted->assigned", "assigned->committed", "reply", "tool_blocked",
          *VOICE_STAGES)
_OPTIONAL_STAGES = ("tool_blocked", *VOICE_STAGES)
TASK_STAGES = ("queue", "run")
_TASK_DONE = ("output_pending", "verified", "committed", "failed")
INCIDENT_SOURCE = "store"


def default_db() -> Path:
    env = os.environ.get("IRIS_EVENTS_DB")
    if env:
        return Path(env)
    try:  # the store's own resolver (honours brain.iris_paths); stdlib-only module
        if str(ROOT) not in sys.path:
            sys.path.append(str(ROOT))
        from brain.iris_events import default_db_path
        return Path(default_db_path())
    except Exception:  # noqa: BLE001
        return ROOT / "state" / "v3" / "events.sqlite"


def pct(xs: list[float], q: float) -> float | None:
    """Nearest-rank percentile (q in 0..1); None for no samples."""
    if not xs:
        return None
    s = sorted(xs)
    k = max(0, min(len(s) - 1, int(round(q * (len(s) - 1)))))
    return s[k]


def summarize(xs: list[float]) -> dict:
    return {"n": len(xs), "p50": _r(pct(xs, 0.5)), "p90": _r(pct(xs, 0.9)), "max": _r(max(xs) if xs else None)}


def _r(v: float | None) -> float | None:
    return None if v is None else round(v, 3)


def _day(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def open_ro(path: Path) -> sqlite3.Connection | None:
    if not path.is_file() or path.stat().st_size == 0:
        return None
    try:
        c = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
        c.row_factory = sqlite3.Row
        c.execute("SELECT 1 FROM transitions LIMIT 1")
        return c
    except sqlite3.Error:
        return None


_EV_SET = "SELECT event_id FROM events WHERE received_ts>=? AND source<>?"
_TASK_SET = "SELECT task_id FROM tasks WHERE created_ts>=?"


def _first_entries(c: sqlite3.Connection, entity: str, id_set_sql: str, args: tuple) -> dict:
    """{entity_id: {status: first ts it ENTERED that status}} for the ids `id_set_sql` selects."""
    out: dict[str, dict[str, float]] = defaultdict(dict)
    for r in c.execute(f"SELECT entity_id, to_status, MIN(ts) AS ts FROM transitions WHERE entity=? AND "
                       f"entity_id IN ({id_set_sql}) GROUP BY entity_id, to_status", (entity, *args)):
        out[r["entity_id"]][r["to_status"]] = r["ts"]
    return out


def build(c: sqlite3.Connection, days: int, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    since = now - days * 86400
    firsts = _first_entries(c, "event", _EV_SET, (since, INCIDENT_SOURCE))
    samples: dict = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))  # day -> source -> stage
    pooled: dict = defaultdict(lambda: defaultdict(list))  # source (and "*" = every source) -> stage, whole window
    counts: dict = defaultdict(lambda: defaultdict(lambda: {"events": 0, "open": 0}))
    tool_recorded = False
    rows = c.execute("SELECT event_id, source, received_ts, status, meta_json FROM events "
                     "WHERE received_ts>=? AND source<>?", (since, INCIDENT_SOURCE)).fetchall()
    for r in rows:
        f = firsts.get(r["event_id"], {})
        rec = r["received_ts"]
        day, src = _day(rec), r["source"]
        counts[day][src]["events"] += 1
        if r["status"] not in ("committed", "cancelled"):
            counts[day][src]["open"] += 1
        st = samples[day][src]
        adm, asg, com = f.get("admitted"), f.get("assigned"), f.get("committed")
        if adm is not None:
            st["received->admitted"].append(max(0.0, adm - rec))
        if adm is not None and asg is not None and asg >= adm:
            st["admitted->assigned"].append(asg - adm)
        if asg is not None and com is not None and com >= asg:
            st["assigned->committed"].append(com - asg)
        if com is not None:
            st["reply"].append(max(0.0, com - rec))
        try:
            meta = json.loads(r["meta_json"]) if r["meta_json"] else {}
        except ValueError:
            meta = {}
        tb = meta.get("tool_blocked_s") if isinstance(meta, dict) else None
        if isinstance(tb, (int, float)):
            tool_recorded = True
            st["tool_blocked"].append(float(tb))
        if isinstance(meta, dict):
            for stage, (a, b) in VOICE_STAGES.items():
                ta, tb2 = meta.get(a), meta.get(b)
                if isinstance(ta, (int, float)) and isinstance(tb2, (int, float)) and tb2 >= ta:
                    st[stage].append(float(tb2) - float(ta))

    for day in samples:
        for src, stages in samples[day].items():
            for stage, xs in stages.items():
                pooled[src][stage].extend(xs)
                pooled["*"][stage].extend(xs)

    tfirst = _first_entries(c, "task", _TASK_SET, (since,))
    tsamples: dict = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))  # day -> kind -> stage
    for r in c.execute("SELECT task_id, kind, created_ts FROM tasks WHERE created_ts>=?", (since,)):
        f = tfirst.get(r["task_id"], {})
        t0 = f.get("admitted", r["created_ts"])
        run_ts = f.get("running")
        if run_ts is None:
            continue
        day, kind = _day(t0), r["kind"] or "?"
        tsamples[day][kind]["queue"].append(max(0.0, run_ts - t0))
        ends = [f[s] for s in _TASK_DONE if s in f and f[s] >= run_ts]
        if ends:
            tsamples[day][kind]["run"].append(min(ends) - run_ts)

    report = {"db": None, "days": days, "generated_ts": now, "tool_blocked_recorded": tool_recorded,
              "events": {}, "tasks": {}}
    for day in sorted(set(samples) | set(counts)):
        report["events"][day] = {}
        for src in sorted(set(samples[day]) | set(counts[day])):
            ent = dict(counts[day][src])
            ent["stages"] = {s: summarize(samples[day][src].get(s, [])) for s in STAGES
                             if s not in _OPTIONAL_STAGES or samples[day][src].get(s)}
            report["events"][day][src] = ent
    for day in sorted(tsamples):
        report["tasks"][day] = {k: {s: summarize(v.get(s, [])) for s in TASK_STAGES}
                                for k, v in sorted(tsamples[day].items())}
    # the whole window per source, plus "*" = all sources pooled (regress_gate.py compares these: a per-day
    # p90 over a handful of samples is noise; the pooled window is the number a baseline can hold)
    report["overall"] = {src: {s: summarize(v) for s, v in stages.items() if v} for src, stages in sorted(pooled.items())}
    report["no_data"] = not report["events"] and not report["tasks"]
    return report


REPLY_CAP_S = 3600.0


def transcript_replies(path: Path) -> list[tuple[str, float, float]]:
    """[(modality, user_ts, latency_s)] — each user line paired with my next line on the same modality.
    Unparseable lines are skipped; a user line with no reply within REPLY_CAP_S contributes nothing."""
    pending: dict[str, list[float]] = defaultdict(list)
    out: list[tuple[str, float, float]] = []
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return out
    with f:
        for line in f:
            try:
                d = json.loads(line)
                ts, mod, role = float(d["ts"]), str(d.get("modality") or "?"), d.get("role")
            except (ValueError, KeyError, TypeError):
                continue
            if role == "user":
                pending[mod].append(ts)
            elif role == "assistant" and pending.get(mod):
                for u in pending.pop(mod):
                    if 0 <= ts - u <= REPLY_CAP_S:
                        out.append((mod, u, ts - u))
    return out


def transcript_report(path: Path, days: int, split_ts: float | None = None, now: float | None = None) -> dict:
    """reply latency per modality: one window (last `days`), or before/after `split_ts` (`days` each)."""
    now = time.time() if now is None else now
    pairs = transcript_replies(path)
    if split_ts is None:
        windows = {"last": (now - days * 86400, now)}
    else:
        windows = {"before": (split_ts - days * 86400, split_ts), "after": (split_ts, split_ts + days * 86400)}
    rep: dict = {"transcript": str(path), "days": days, "split_ts": split_ts, "windows": {}}
    for name, (a, b) in windows.items():
        by: dict[str, list[float]] = defaultdict(list)
        for mod, u, lat in pairs:
            if a <= u < b:
                by[mod].append(lat)
        rep["windows"][name] = {"from": _day(a), "to": _day(b), "reply": {m: summarize(v) for m, v in sorted(by.items())}}
    return rep


def render_transcript(rep: dict) -> str:
    out = [f"reply latency from {rep['transcript']} (user line -> my next line, same modality, cap "
           f"{int(REPLY_CAP_S)} s)"]
    for name, w in rep["windows"].items():
        out.append(f"\n{name}  {w['from']} .. {w['to']}")
        if not w["reply"]:
            out.append("  no data")
        for mod, s in w["reply"].items():
            out.append(f"  {mod:8} n={s['n']:<5} p50={_fmt(s['p50']):>8}  p90={_fmt(s['p90']):>8}  max={_fmt(s['max']):>8}")
    return "\n".join(out)


def _fmt(v: float | None) -> str:
    if v is None:
        return "-"
    return f"{v * 1000:.0f}ms" if v < 1 else f"{v:.1f}s"


def render_text(rep: dict) -> str:
    if not rep["events"] and not rep["tasks"]:
        return "no data"
    out = [f"latency report - last {rep['days']} day(s) - {rep['db']}"]
    for day, srcs in rep["events"].items():
        out.append(f"\n{day}")
        for src, ent in srcs.items():
            out.append(f"  {src}  ({ent['events']} events, {ent['open']} open)")
            for stage, s in ent["stages"].items():
                out.append(f"    {stage:24} n={s['n']:<5} p50={_fmt(s['p50']):>8}  p90={_fmt(s['p90']):>8}"
                           f"  max={_fmt(s['max']):>8}")
    if not rep["tool_blocked_recorded"]:
        out.append("\n  tool_blocked: not recorded (the host does not write meta.tool_blocked_s yet)")
    if rep["tasks"]:
        out.append("\nworker tasks")
        for day, kinds in rep["tasks"].items():
            for kind, st in kinds.items():
                out.append(f"  {day} {kind:20} queue p50={_fmt(st['queue']['p50'])} p90={_fmt(st['queue']['p90'])}"
                           f"  run p50={_fmt(st['run']['p50'])} p90={_fmt(st['run']['p90'])}  n={st['run']['n']}")
    return "\n".join(out)


# ---------------------------------------------------------------- duplex scoreboard (11-15)
DUPLEX_LOG = ROOT / "state" / "health" / "duplex_episodes.jsonl"
FRAME_MS = 32.0
DUPLEX_REFERENCE = {   # Full-Duplex-Bench, PersonaPlex paper Table 2 [released checkpoint, Table 6]
    "yield_s": "PersonaPlex 0.40 [0.24], Moshi 0.26, Gemini 1.18",
    "takeover_on_backchannel": "PersonaPlex 0.33 [0.27], Moshi 1.00, Gemini 0.09",
    "turn_latency_s": "PersonaPlex 0.07 [0.17], Moshi 0.27, Gemini 1.30",
}
_TURN_TIERS = ("BARGE", "PAUSE")
_NOT_FOR_ME = ("ACK", "NONE", "DEFER")
_RE_TIER_LINE = None


def _rule_of(reason: str) -> str:
    import re
    r = re.split(r"[:(0-9]", str(reason or ""))[0].strip()
    return r or "?"


def read_duplex_episodes(path: Path, since: float = 0.0) -> list[dict]:
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and float(r.get("ts", 0) or 0) >= since:
                    out.append(r)
    except OSError:
        pass
    return out


def parse_tier_journal(lines, since: float = 0.0) -> list[dict]:
    """Ears journal lines -> duplex episode dicts (the shape the daemon now logs). Each
    '[bargein_tiers] TIER: reason | NONE > DUCK > PAUSE > ... | 'text'' line is one episode; the history
    has one entry per 32 ms frame from the onset, so the first PAUSE/BARGE index x 32 ms ~ yield_ms."""
    import re
    from datetime import datetime
    global _RE_TIER_LINE
    if _RE_TIER_LINE is None:
        _RE_TIER_LINE = re.compile(r"^(\S+) .*?\[bargein_tiers\] ([A-Z]+): (.*?) \| ((?:[A-Z]+)(?: > [A-Z]+)*) \| (.*)$")
    out = []
    for line in lines:
        m = _RE_TIER_LINE.match(line.rstrip("\n"))
        if not m:
            continue
        try:
            ts = datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S%z").timestamp()
        except ValueError:
            ts = 0.0
        if ts < since:
            continue
        tier, reason, hist, text = m.group(2), m.group(3), m.group(4).split(" > "), m.group(5)
        idx = next((i for i, h in enumerate(hist) if h in _TURN_TIERS), None)
        text = text.strip().strip("'\"")
        out.append({"ts": ts, "path": "room", "tier": tier, "reason": reason[:80],
                    "yield_ms": (idx * FRAME_MS) if idx is not None else None,
                    "yield_rule": "n/a (journal)" if idx is not None else None,
                    "words": len(text.split()), "echo_dropped": 0,
                    "false_yield": idx is not None and tier in _NOT_FOR_ME, "source": "journal"})
    return out


def duplex_report(episodes: list[dict], voice_overall: dict | None = None) -> dict:
    n = len(episodes)
    by_tier: dict = defaultdict(int)
    for e in episodes:
        by_tier[str(e.get("tier"))] += 1
    turns = [e for e in episodes if e.get("tier") in _TURN_TIERS]
    ylat = [float(e["yield_ms"]) / 1000.0 for e in turns if e.get("yield_ms") is not None]
    rules: dict = defaultdict(lambda: {"n": 0, "yield": []})
    for e in turns:
        if e.get("yield_ms") is None:
            continue
        r = e.get("yield_rule") or "?"
        rules[r]["n"] += 1
        rules[r]["yield"].append(float(e["yield_ms"]) / 1000.0)
    fy: dict = {}
    for t in _NOT_FOR_ME:
        eps = [e for e in episodes if e.get("tier") == t]
        k = sum(1 for e in eps if e.get("false_yield"))
        fy[t] = {"n": len(eps), "stopped": k, "rate": _r(k / len(eps)) if eps else None}
    echo = [e for e in episodes if (e.get("echo_dropped") or 0) > 0]
    rep = {
        "episodes": n, "by_tier": dict(sorted(by_tier.items())),
        "yield_latency": summarize(ylat),
        "turns_never_stopped": sum(1 for e in turns if e.get("yield_ms") is None),
        "yield_rules": {r: {"n": v["n"], **{k: x for k, x in summarize(v["yield"]).items() if k != "n"}}
                        for r, v in sorted(rules.items())},
        "false_yields": fy,
        "false_yields_total": sum(v["stopped"] for v in fy.values()),
        "takeover_on_backchannel": fy["ACK"]["rate"],
        "self_echo": {"episodes_with_echo_words": len(echo),
                      "closed_as_echo": sum(1 for e in episodes if str(e.get("reason", "")).startswith("self-echo"))},
        "answer_latency": (voice_overall or {}).get("speech_end->first_audio"),
        "not_recorded": ["takeover during his pauses (needs EOT decision log)",
                         "backchannel rate per minute of his speech (needs my backchannel log)"],
        "reference": DUPLEX_REFERENCE,
    }
    return rep


def render_duplex(rep: dict) -> str:
    if not rep["episodes"]:
        return "duplex: no episodes" + (f" ({rep.get('source')})" if rep.get("source") else "")
    y = rep["yield_latency"]
    out = [f"duplex scoreboard - {rep['episodes']} talk-over-me episodes ({rep.get('source', '')})",
           "  by final tier: " + "  ".join(f"{k}={v}" for k, v in rep["by_tier"].items()),
           f"  yield latency (onset -> my mouth stops, his real turns): n={y['n']} p50={_fmt(y['p50'])} "
           f"p90={_fmt(y['p90'])}   [ref {rep['reference']['yield_s']}]",
           f"  his turns where I never stopped (my line had ended): {rep['turns_never_stopped']}"]
    if rep["yield_rules"]:
        out.append("  what stopped me: " + "  ".join(
            f"{r} n={v['n']} p50={_fmt(v['p50'])}" for r, v in rep["yield_rules"].items()))
    fy = rep["false_yields"]
    out.append("  false yields (stopped, then put back): " + "  ".join(
        f"{t} {v['stopped']}/{v['n']}" for t, v in fy.items()) + f"   total {rep['false_yields_total']}")
    tb = rep["takeover_on_backchannel"]
    out.append(f"  takeover on backchannel: {'-' if tb is None else f'{tb:.2f}'}   "
               f"[ref {rep['reference']['takeover_on_backchannel']}]")
    se = rep["self_echo"]
    out.append(f"  self-echo: {se['episodes_with_echo_words']} episodes had my words subtracted, "
               f"{se['closed_as_echo']} closed as my own echo")
    a = rep.get("answer_latency")
    out.append("  answer latency (his speech end -> my first audio): " +
               (f"n={a['n']} p50={_fmt(a['p50'])} p90={_fmt(a['p90'])}" if a else "no event-store data") +
               f"   [ref {rep['reference']['turn_latency_s']}]")
    out.append("  not recorded: " + "; ".join(rep["not_recorded"]))
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="p50/p90 stage latencies from the V3 event store")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--db", default="")
    ap.add_argument("--transcript", nargs="?", const=str(ROOT / "state" / "transcript.jsonl"), default=None,
                    help="v2-comparable reply latency from the shared transcript (default state/transcript.jsonl)")
    ap.add_argument("--split-ts", type=float, default=None,
                    help="with --transcript: compare the `days` before this epoch vs the `days` after")
    ap.add_argument("--duplex", nargs="?", const=str(DUPLEX_LOG), default=None,
                    help="duplex scoreboard from the ears' episode log (default state/health/duplex_episodes.jsonl)")
    ap.add_argument("--journal", default=None,
                    help="with --duplex: parse an ears journal dump ([bargein_tiers] lines) instead of the log")
    a = ap.parse_args(argv)
    if a.duplex is not None:
        since = time.time() - max(1, a.days) * 86400
        if a.journal:
            with open(a.journal, encoding="utf-8", errors="replace") as f:
                eps = parse_tier_journal(f, since)
            src = f"journal {a.journal}, yield estimated from 32 ms frames"
        else:
            eps = read_duplex_episodes(Path(a.duplex), since)
            src = a.duplex
        voice = None
        c = open_ro(Path(a.db) if a.db else default_db())
        if c is not None:
            try:
                voice = build(c, max(1, a.days)).get("overall", {}).get("*")
            except sqlite3.Error:
                voice = None
            finally:
                c.close()
        rep = duplex_report(eps, voice)
        rep["source"], rep["days"] = src, max(1, a.days)
        print(json.dumps(rep, indent=1) if a.json else render_duplex(rep))
        return 0
    if a.transcript is not None:
        rep = transcript_report(Path(a.transcript), max(1, a.days), a.split_ts)
        print(json.dumps(rep, indent=1) if a.json else render_transcript(rep))
        return 0
    path = Path(a.db) if a.db else default_db()
    c = open_ro(path)
    if c is None:
        print(json.dumps({"db": str(path), "no_data": True}) if a.json else f"no data ({path})")
        return 0
    try:
        rep = build(c, max(1, a.days))
    except sqlite3.Error as e:
        print(json.dumps({"db": str(path), "no_data": True, "error": str(e)}) if a.json
              else f"no data ({path}: {e})")
        return 0
    finally:
        c.close()
    rep["db"] = str(path)
    print(json.dumps(rep, indent=1) if a.json else render_text(rep))
    return 0


if __name__ == "__main__":
    sys.exit(main())
