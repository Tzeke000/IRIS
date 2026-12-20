"""Pick highlight moments of a LUMEN session from the server log, not by watching — then cut them with beat_cut.py.

usage: journalctl -u vr-temple -o short-iso-precise --since ... > session.log     (on the temple box)
       python3 scripts/video_edit/highlights.py session.log --video rec.mp4 --video-start 2026-12-19T20:01:00-05:00
              [--top 6] [--pre 4] [--post 3] [--gap 6] [--who p2] [--out shots.json]
Reads the game's own tagged lines ([damage] DOWN/FALL, [earth] HIT/CRACK, [spleef] out/hit/phase, [range], [water]/[ice]
hits), scores each, merges events closer than --gap s into one moment (multi-hit bonus), prints the top N with
video-relative times and writes shots.json = [{"video","in","dur","t","score","events"}] (beat_cut.py --shots reads it).
Gun/melee hits are NOT printed by the game (damage._log is an in-memory ring), so they can't score yet.
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime

TS = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:[.,]\d+)?(?:[+-]\d\d:?\d\d|Z)?)")
# (pattern, label, score); named groups who/by = the peers involved (--who keeps only moments that name that peer)
RULES = [
    (r"\[damage\] p(?P<who>\d+) is DOWN", "down", lambda m: 10),
    (r"\[damage\] I am DOWN \(\S+ by (?P<by>\d+)\)", "down", lambda m: 10),
    (r"\[spleef\] out (?P<who>\d+) ", "spleef out", lambda m: 6),
    (r"\[spleef\] \S+ → winner", "spleef winner", lambda m: 4),
    (r"\[earth\] HIT rock .*→ player (?P<who>\d+) by (?P<by>\d+).*tier/damage (?P<t>\d+)", "rock hit",
     lambda m: 3 + int(m["t"])),
    (r"\[damage\] FALL (?P<who>\d+): (?P<d>[\d.]+) m", "big fall", lambda m: min(8.0, float(m["d"]) / 2)),
    (r"\[earth\] CRACK", "rock crack", lambda m: 2),
    (r"\[(?:water|ice)\] hit: (?P<who>\d+) by (?P<by>\d+)", "power hit", lambda m: 3),
    (r"\[spleef\] hit \{\"peer\":(?P<by>\d+).*\"ok\":true", "spleef dig", lambda m: 0.5),
    (r"\[range\] target \d+ down \(p(?P<by>\d+)", "target down", lambda m: 2),
]
RULES = [(re.compile(p), lab, f) for p, lab, f in RULES]


def iso(s: str) -> float:   # journalctl writes -0500; python 3.10 fromisoformat needs -05:00
    s = re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", s.replace(",", ".").replace("Z", "+00:00"))
    return datetime.fromisoformat(s).timestamp()


def parse(path: str, who: str) -> list[dict]:
    ev = []
    for line in open(path, encoding="utf-8", errors="replace"):
        ts = TS.match(line)
        if not ts:
            continue
        for rx, lab, score in RULES:
            m = rx.search(line)
            if m:
                if who and who.lstrip("p") not in (m.groupdict().get("who"), m.groupdict().get("by")):
                    break
                ev.append({"t": iso(ts.group(1)), "what": lab, "score": float(score(m)), "line": line[ts.end():].strip()[-140:]})
                break
    return sorted(ev, key=lambda e: e["t"])


def moments(ev: list[dict], gap: float) -> list[dict]:
    out = []
    for e in ev:
        if out and e["t"] - out[-1]["end"] <= gap:
            out[-1]["events"].append(e)
            out[-1]["end"] = e["t"]
        else:
            out.append({"start": e["t"], "end": e["t"], "events": [e]})
    for m in out:   # multi-event bonus: 3 things in one burst beats 3 apart
        m["score"] = round(sum(e["score"] for e in m["events"]) * (1 + 0.25 * (len(m["events"]) - 1)), 1)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("--video", default="")
    ap.add_argument("--video-start", default="", help="wall time of the recording's first frame (ISO, with offset)")
    ap.add_argument("--top", type=int, default=6)
    ap.add_argument("--pre", type=float, default=4.0)
    ap.add_argument("--post", type=float, default=3.0)
    ap.add_argument("--gap", type=float, default=6.0)
    ap.add_argument("--who", default="", help="only events naming this peer (id or p<id>) as target or attacker")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    ev = parse(a.log, a.who)
    v0 = iso(a.video_start) if a.video_start else (ev[0]["t"] - a.pre if ev else 0)
    best = sorted(moments(ev, a.gap), key=lambda m: -m["score"])[: a.top]
    shots = [{"video": a.video, "in": round(max(0.0, m["start"] - a.pre - v0), 2),
              "dur": round(m["end"] - m["start"] + a.pre + a.post, 2), "t": datetime.fromtimestamp(m["start"]).isoformat(),
              "score": m["score"], "events": [e["what"] for e in m["events"]]} for m in sorted(best, key=lambda m: m["start"])]
    print(f"[highlights] {len(ev)} events -> {len(shots)} moments")
    for s in shots:
        print(f"  {s['in']:8.2f}s +{s['dur']:5.1f}s  score {s['score']:5.1f}  {', '.join(s['events'])}")
    if a.out:
        open(a.out, "w").write(json.dumps(shots, indent=1))


if __name__ == "__main__":
    main()
