"""scripts/duplex/duplex_replay.py - OFFLINE replay of logged barge-ins: time-to-quiet before vs after the
11-15 duplex borrows (#1 yield on word evidence, #3 self-echo text gate). No services, no GPU.

Inputs (all already on disk):
  * the barge clips the ears daemon saved (state/voiceid/last_utts -> copied to /data/asr_bench/clips): each
    clip IS the episode's capture = ~1 s pre-roll + his speech, 16 kHz
  * the LIVE streaming engine (Nemotron rc1) replayed over those clips (asr_bench results/stream_replay_live_a0
    .json): every word with the clip time its first token was emitted
  * the ears journal's "[bargein_tiers] TIER: reason | history | text" lines (journalctl --user -u iris-ears):
    what actually happened live (history = one tier per 32 ms frame from the onset)

Per clip it runs the REAL voice/iris_duplex_watch.tiered_accumulate (real Silero VAD on CPU, threshold 0.5,
512-sample chunks, the daemon's pre-roll/end-silence) twice - OLD config (tier_pause_words=0,
tier_self_echo=0) and NEW (defaults) - both with the live voice_control knobs (tier_pause_ms 1100,
tier_min_rms_dbfs -50). The live partial is MODELLED: at wall time t after the onset the sidecar has
processed min(onset + t, t * 160/step_ms) seconds of the clip (it gets the whole pre-roll at the onset and
works through it at the measured step_p50 47 ms per 160 ms chunk), and a word is visible once its first
token time is inside the processed audio. The final is the live engine's full text. Speaker = owner.

Reported per clip: logged time-to-quiet (journal, frames x 32 ms), simulated OLD, simulated NEW (onset ->
first mouth stop), the final tier, and whether the stop was a FALSE yield (stopped, then the final was
ACK / NONE / DEFER). Then the false-yield check over every journal episode that was NOT his turn (ACK /
NONE / DEFER finals): would its final text alone have tripped the word rule?

usage: iris-v100 python scripts/duplex/duplex_replay.py --journal EARS.log [--bench /data/asr_bench]
       [--json OUT.json]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "voice"))
import iris_duplex_watch as W  # noqa: E402
import iris_interrupt_tiers as T  # noqa: E402

SR = 16000
CHUNK = 512
CHUNK_S = CHUNK / SR
LIVE_CTL = {"tier_pause_ms": 1100, "tier_min_rms_dbfs": -50.0}     # scratch/voice_control.json 11-02..11-15
STEP_MS = 47.0                  # Nemotron rc1 fp32 step_p50 per 160 ms chunk (asr_bench results/summary.json)
CHUNK_MS = 160.0
PREROLL_CHUNKS = 31             # BARGEIN_PREROLL_MS 1000 / 32
END_SILENCE_CHUNKS = 19         # BARGEIN_END_SILENCE_MS ~600 / 32
_RE_LINE = re.compile(r"^(\S+) .*?\[bargein_tiers\] ([A-Z]+): (.*?) \| ((?:[A-Z]+)(?: > [A-Z]+)*) \| (.*)$")


def load_journal(path: str) -> list[dict]:
    out = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = _RE_LINE.match(line.rstrip("\n"))
            if not m:
                continue
            try:
                ts = datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S%z").timestamp()
            except ValueError:
                continue
            hist = m.group(4).split(" > ")
            idx = next((i for i, h in enumerate(hist) if h in ("PAUSE", "BARGE")), None)
            out.append({"ts": ts, "tier": m.group(2), "reason": m.group(3), "hist": hist,
                        "quiet_ms": idx * 32.0 if idx is not None else None,
                        "text": m.group(5).strip().strip("'\"")})
    return out


def clip_ts(name: str) -> float:
    m = re.search(r"utt_(\d{8})_(\d{6})_(\d{3})", name)
    t = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
    return t.timestamp() + int(m.group(3)) / 1000.0     # local time, same clock as the journal


def match_journal(name: str, jr: list[dict]) -> "dict | None":
    t = clip_ts(name)
    best = min(jr, key=lambda e: abs(e["ts"] - t), default=None)
    return best if best is not None and abs(best["ts"] - t) <= 3.0 else None


def vad_frames(model, x: np.ndarray):
    import torch
    model.reset_states()
    out = []
    for i in range(0, x.size - CHUNK + 1, CHUNK):
        f = x[i:i + CHUNK].astype(np.float32)
        out.append((f, float(model(torch.from_numpy(f), SR).item())))
    return out


def simulate(frames, words, final_text, ctl: dict, *, step_ms: float = STEP_MS, own=None,
             speaker: str = "owner") -> dict:
    """One episode through the real watch. words: [(text, t_first_s)] in clip time."""
    cfg = T.TierConfig.from_control(ctl)
    k = {"i": -1, "onset": None, "stop": None, "hold": None}

    def it():
        for j, fp in enumerate(frames):
            k["i"] = j
            yield fp

    def text_fn():
        if k["onset"] is None:
            k["onset"] = k["i"]                 # first in-episode frame
        t_on = (k["onset"] + 1) * CHUNK_S       # clip time of the onset
        dt = (k["i"] - k["onset"]) * CHUNK_S    # wall time since the onset
        processed = min(t_on + dt, dt * CHUNK_MS / step_ms)
        vis = [w for w, t in words if t <= processed]
        return " ".join(vis) or None

    def pause():
        if k["stop"] is None:
            k["stop"] = k["i"]

    def hold():
        if k["hold"] is None:
            k["hold"] = k["i"]
        return True

    # 11-15 voicefix: the hold only exists when the config enables it (an OLD/duplex run has no hold)
    acts = W.MouthActions(pause=pause, hold=hold if W.hold_enabled(cfg) else None, unhold=lambda: None)
    audio, clf = W.tiered_accumulate(it(), lambda: True, acts, cfg=cfg, threshold=0.5,
                                     preroll_chunks=PREROLL_CHUNKS, end_silence_chunks=END_SILENCE_CHUNKS,
                                     max_chunks=10_000, text_fn=text_fn,
                                     own_fn=(lambda c: own) if own is not None else None)
    if clf is None:
        return {"episode": False}
    d = clf.update(T.Observation(text=final_text, final=True, speaker=speaker, own_words=own))
    acts.settle(d)
    onset = k["onset"] if k["onset"] is not None else k["i"]
    quiet = None if k["stop"] is None else max(0.0, (k["stop"] - onset + 1) * CHUNK_S * 1000.0)
    held = None if k["hold"] is None else max(0.0, (k["hold"] - onset + 1) * CHUNK_S * 1000.0)
    t_on = (onset + 1) * CHUNK_S
    yw = [t for w, t in words if T.yield_words(w)]
    w2 = (yw[1] - t_on) * 1000.0 if len(yw) >= 2 else None    # 2nd real word emitted, from the onset
    first = min([x for x in (quiet, held) if x is not None], default=None)
    return {"episode": True, "tier": d.tier.name, "reason": d.reason, "quiet_ms": first, "cut_ms": quiet,
            "hold_ms": held, "hold_rule": clf.hold_rule, "word2_ms": w2,
            "rule": clf.yield_rule, "false_yield": first is not None and d.tier.name in ("ACK", "NONE", "DEFER")}


def pct(xs, q):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    return xs[max(0, min(len(xs) - 1, int(round(q * (len(xs) - 1)))))]


def fmt(v):
    return "-" if v is None else f"{v / 1000:.2f}s"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--journal", required=True)
    ap.add_argument("--bench", default="/data/asr_bench")
    ap.add_argument("--replay", default="results/stream_replay_live_a0.json")
    ap.add_argument("--json", default=None)
    ap.add_argument("--step-ms", type=float, default=STEP_MS,
                    help="sidecar ms per 160 ms chunk (47 measured); ~1 = a stream already running when he starts")
    a = ap.parse_args()
    import soundfile as sf
    from silero_vad import load_silero_vad
    model = load_silero_vad()                       # CPU, tiny (the daemon's VAD)
    jr = load_journal(a.journal)
    rep = json.load(open(os.path.join(a.bench, a.replay)))
    old_ctl = dict(LIVE_CTL, tier_pause_words=0, tier_self_echo=0, tier_hold_ms=0, tier_hold_cues=0)
    new_ctl = dict(LIVE_CTL, tier_hold_ms=0, tier_hold_cues=0)          # duplex-1115 (words + echo gate)
    hold_ctl = dict(LIVE_CTL)                                           # voicefix-1115 defaults (+ hold)
    rows = []
    for name in sorted(k for k in rep if "barge" in k):
        x, sr = sf.read(os.path.join(a.bench, "clips", name), dtype="float32")
        if x.ndim > 1:
            x = x.mean(axis=1)
        assert sr == SR, (name, sr)
        frames = vad_frames(model, x)
        words = [(w[0], float(w[1])) for w in rep[name].get("words") or []]
        final = rep[name].get("text") or ""
        j = match_journal(name, jr)
        r_old = simulate(frames, words, final, old_ctl, step_ms=a.step_ms)
        r_new = simulate(frames, words, final, new_ctl, step_ms=a.step_ms)
        r_hold = simulate(frames, words, final, hold_ctl, step_ms=a.step_ms)
        rows.append({"clip": name, "final_words": len(final.split()),
                     "logged_tier": j["tier"] if j else None, "logged_quiet_ms": j["quiet_ms"] if j else None,
                     "old": r_old, "new": r_new, "hold": r_hold})
    # ---- table
    print(f"{'clip':34} {'wds':>3} {'logged':>14} {'sim OLD':>16} {'sim NEW':>22}")
    for r in rows:
        o, n = r["old"], r["new"]
        lg = f"{r['logged_tier'] or '?':5} {fmt(r['logged_quiet_ms']):>7}"
        so = f"{o.get('tier', '-'):5} {fmt(o.get('quiet_ms')):>7}" + ("*" if o.get("false_yield") else " ")
        rule = (n.get("rule") or "").split(" (")[0][:10]
        sn = f"{n.get('tier', '-'):5} {fmt(n.get('quiet_ms')):>7}" + ("*" if n.get("false_yield") else " ") + f" {rule}"
        print(f"{r['clip'][4:30]:34} {r['final_words']:>3} {lg:>14} {so:>16} {sn:>22}")
    turns = [r for r in rows if r["new"].get("tier") in ("BARGE", "PAUSE") and r["old"].get("tier") in ("BARGE", "PAUSE")]
    lo = [r["logged_quiet_ms"] for r in turns if r["logged_tier"] in ("BARGE", "PAUSE")]
    so = [r["old"]["quiet_ms"] for r in turns]
    sn = [r["new"]["quiet_ms"] for r in turns]
    fy_old = sum(1 for r in rows if r["old"].get("false_yield"))
    fy_new = sum(1 for r in rows if r["new"].get("false_yield"))
    changed = [(o, n) for o, n in zip(so, sn) if o is not None and n is not None and n < o]
    print(f"\nstep_ms={a.step_ms:g}: NEW stopped sooner on {len(changed)}/{len(turns)} turns, by "
          f"{fmt(pct([o - n for o, n in changed], .5))} median (max {fmt(max([o - n for o, n in changed], default=None))})")
    print(f"his real turns (n={len(turns)}): time-to-quiet p50/p90  logged {fmt(pct(lo, .5))}/{fmt(pct(lo, .9))}"
          f"  sim OLD {fmt(pct(so, .5))}/{fmt(pct(so, .9))}  sim NEW {fmt(pct(sn, .5))}/{fmt(pct(sn, .9))}")
    sh = [r["hold"]["quiet_ms"] for r in turns]
    fy_hold = sum(1 for r in rows if r["hold"].get("false_yield"))
    print(f"voicefix HOLD (n={len(turns)}): first quiet (hold or cut) p50/p90 {fmt(pct(sh, .5))}/{fmt(pct(sh, .9))}; "
          f"rules: " + ", ".join(sorted({(r['hold'].get('hold_rule') or 'no hold').split(' ')[0] for r in turns}))
          + f"; false yields {fy_hold}")
    for r in rows:
        h = r["hold"]
        print(f"   {r['clip'][4:30]:28} hold {fmt(h.get('hold_ms')):>7} ({(h.get('hold_rule') or '-')[:22]:22}) "
              f"cut {fmt(h.get('cut_ms')):>7} final {h.get('tier', '-')}")
    w2 = [r["new"].get("word2_ms") for r in turns]
    print(f"his 2nd real word is EMITTED by the live ASR {fmt(pct(w2, .5))} after the onset (p50; p90 "
          f"{fmt(pct(w2, .9))}) - the floor for any word-based yield on this ASR")
    print(f"false yields on these clips (* = stopped, final said not-for-me): OLD {fy_old}  NEW {fy_new}")
    # ---- false-yield check over every non-turn journal episode (text-only upper bound)
    nonturn = [e for e in jr if e["tier"] in ("ACK", "NONE", "DEFER")]
    would = []
    for e in nonturn:
        t = e["text"]
        if T.is_backchannel(t) or T.stop_phrase(t):
            continue
        if len(T.yield_words(t)) >= 2:
            would.append(e)
    print(f"\njournal episodes that were NOT his turn: {len(nonturn)} (ACK/NONE/DEFER); the word rule could fire on "
          f"{len(would)} of them (final text has >=2 real non-ack words - an upper bound, the partial may never "
          f"have held 2 before the final):")
    for e in would:
        print(f"   {datetime.fromtimestamp(e['ts']).strftime('%m-%d %H:%M:%S')} {e['tier']:5} {e['reason'][:44]:44} "
              f"words={len(e['text'].split())}")
    acks = [e for e in nonturn if e["tier"] == "ACK"]
    print(f"backchannel (ACK) episodes: {len(acks)}; word rule fires on {sum(1 for e in would if e['tier'] == 'ACK')}")
    if a.json:
        with open(a.json, "w") as f:
            json.dump({"rows": rows, "nonturn_would_fire": [{k: e[k] for k in ("ts", "tier", "reason")} for e in would]},
                      f, indent=1, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
