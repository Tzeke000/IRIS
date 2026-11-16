"""scripts/duplex/voicefix_replay.py - the Zeke + Vale plan's checks, replayed offline (11-15 voicefix).

Scripted utterances spoken by a Piper voice (CPU, en_US-lessac-high = "him"; en_US-kathleen-low = my echo),
levelled to his measured headset level (-40 dBFS, the 11-02 measurement was -37..-46) over a -65 dBFS noise
floor, run through the REAL Silero VAD (CPU, threshold 0.5, 512-sample chunks, the daemon's pre-roll and
end-silence) and the REAL voice/iris_duplex_watch.tiered_accumulate + iris_interrupt_tiers classifier.

The live partial is MODELLED (no GPU here, the Nemotron sidecar is live and not touched): each word gets a
"first token" time = its faster-whisper (small, CPU, word timestamps) END time + --emit-lag (default 0.10 s),
and the sidecar's catch-up is modelled exactly as scripts/duplex/duplex_replay.py does (session opens at the
VAD onset, gets the 1 s pre-roll at once, works through audio at 47 ms per 160 ms chunk). --emit-lag 0.4
is the pessimistic sensitivity run.

Three configurations, all with the live voice_control knobs (tier_pause_ms 1100, tier_min_rms_dbfs -50,
tier_duck_db 0):
  LIVE     what ran 11-02..11-15 (no word rule, no echo gate, no hold)
  DUPLEX   branch duplex-1115 (word rule + self-echo gate)
  VOICEFIX this branch (+ the early resumable hold)
Per scenario: the final tier, and times FROM HIS FIRST VOICED SAMPLE: when my mouth was first told to go
quiet (hold or /stop), and an AUDIBLE estimate = that + the audio already in flight (sink_lag_bench.py:
~310 ms unpaced at a 100 ms device buffer, ~220 ms with FISH_PACE_AHEAD_MS 150) [+ the ramp to silence:
400 ms hush fade on a /stop (FISH_HUSH_FADE_MS live), 60 ms on a hold].

usage: iris-v100 python scripts/duplex/voicefix_replay.py [--emit-lag 0.10] [--json OUT]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "voice"))
import iris_duplex_watch as W  # noqa: E402
import iris_interrupt_tiers as T  # noqa: E402

SR = 16000
CHUNK = 512
CHUNK_S = CHUNK / SR
STEP_MS, CHUNK_MS = 47.0, 160.0
PREROLL_CHUNKS, END_SILENCE_CHUNKS = 31, 19
LIVE = {"tier_pause_ms": 1100, "tier_min_rms_dbfs": -50.0, "tier_duck_db": 0.0}
CONFIGS = {
    "LIVE": dict(LIVE, tier_pause_words=0, tier_self_echo=0, tier_hold_ms=0, tier_hold_cues=0),
    "DUPLEX": dict(LIVE, tier_hold_ms=0, tier_hold_cues=0),
    "VOICEFIX": dict(LIVE),                                  # tier_hold_ms 600 (the default)
    "VF-500": dict(LIVE, tier_hold_ms=500),
    "VF-700": dict(LIVE, tier_hold_ms=700),
    "VF-cues": dict(LIVE, tier_hold_ms=0),                     # cue words only, no acoustic hold
}
LEAD_UNPACED_MS, LEAD_PACED_MS = 310.0, 220.0
FADE_STOP_MS, FADE_HOLD_MS = 400.0, 60.0
PIPER = ROOT / "models" / "piper"
if not (PIPER / "en_US-lessac-high.onnx.json").exists():          # git-ignored: a worktree has none
    PIPER = Path.home() / "IRIS" / "models" / "piper"
MY_LINE = "The lighthouse on the north shore was built in 1812, and it still guides the boats today."

SCENARIOS = [
    # (name, his text, kind) kind: ack = he means "go on"; turn = he is taking the floor
    ("yeah", "Yeah.", "ack"),
    ("mm-hmm", "Mm-hmm.", "ack"),
    ("okay", "Okay.", "ack"),
    ("uh-huh", "Uh-huh.", "ack"),
    ("right", "Right.", "ack"),
    ("yeah yeah", "Yeah, yeah.", "ack"),
    ("oh nice", "Oh, nice.", "ack"),
    ("wait wrong", "Wait, that's wrong.", "turn"),
    ("no tuesday", "No, that was Tuesday.", "turn"),
    ("actually", "Actually, it's the other one.", "turn"),
    ("not meant", "That's not what I meant.", "turn"),
    ("yeah but", "Yeah, but that was yesterday.", "turn"),
    ("hold on", "Hold on a second.", "turn"),
    ("question", "How long did that take?", "turn"),
]


def dbfs(x):
    return 20 * np.log10(max(float(np.sqrt(np.mean(np.square(x, dtype=np.float64)))), 1e-9))


def level(x, target_db):
    return (x * (10 ** ((target_db - dbfs(x[np.abs(x) > 1e-4] if np.any(np.abs(x) > 1e-4) else x)) / 20))).astype(np.float32)


def piper_say(voice, text):
    out = [c.audio_float_array for c in voice.synthesize(text)]
    a = np.concatenate(out).astype(np.float32)
    sr = voice.config.sample_rate
    n = int(round(a.size * SR / sr))
    return np.interp(np.linspace(0, a.size - 1, n), np.arange(a.size), a).astype(np.float32)


def vad_frames(model, x):
    import torch
    model.reset_states()
    return [(x[i:i + CHUNK].astype(np.float32), float(model(torch.from_numpy(x[i:i + CHUNK].astype(np.float32)), SR).item()))
            for i in range(0, x.size - CHUNK + 1, CHUNK)]


def word_times(wm, x, emit_lag):
    segs, _ = wm.transcribe(x, language="en", word_timestamps=True, beam_size=1, vad_filter=False)
    out, text = [], []
    for s in segs:
        text.append(s.text)
        for w in s.words or []:
            out.append((w.word.strip(), float(w.end) + emit_lag))
    return out, " ".join(t.strip() for t in text).strip()


def simulate(frames, words, final_text, ctl, *, own=None, speaker="owner", speech_start_s=0.0):
    cfg = T.TierConfig.from_control(ctl)
    k = {"i": -1, "onset": None, "stop": None, "hold": None, "unhold": None}

    def it():
        for j, fp in enumerate(frames):
            k["i"] = j
            yield fp

    def text_fn():
        if k["onset"] is None:
            k["onset"] = k["i"]
        t_on = (k["onset"] + 1) * CHUNK_S
        dt = (k["i"] - k["onset"]) * CHUNK_S
        processed = min(t_on + dt, dt * CHUNK_MS / STEP_MS)
        vis = [w for w, t in words if t <= processed]
        return " ".join(vis) or None

    def pause():
        if k["stop"] is None:
            k["stop"] = k["i"]

    def hold():
        if k["hold"] is None:
            k["hold"] = k["i"]
        return True

    def unhold():
        if k["unhold"] is None:
            k["unhold"] = k["i"]

    acts = W.MouthActions(pause=pause, hold=hold if W.hold_enabled(cfg) else None, unhold=unhold)
    audio, clf = W.tiered_accumulate(it(), lambda: True, acts, cfg=cfg, threshold=0.5,
                                     preroll_chunks=PREROLL_CHUNKS, end_silence_chunks=END_SILENCE_CHUNKS,
                                     max_chunks=10_000, text_fn=text_fn,
                                     own_fn=(lambda c: own) if own is not None else None)
    if clf is None:
        return {"episode": False, "tier": "-", "first_ms": None}
    n_frames = k["i"]
    d = clf.update(T.Observation(text=final_text, final=True, speaker=speaker, own_words=own))
    acts.settle(d)
    if k["hold"] is not None and k["unhold"] is None and acts.calls and acts.calls[-1] == "unhold":
        k["unhold"] = n_frames + 3            # released at the final: end-silence + ~0.1 s stream flush

    def rel(j):   # ms from his first voiced sample to the END of the frame that triggered it
        return None if j is None else round(((j + 1) * CHUNK_S - speech_start_s) * 1000.0)
    hold_ms, cut_ms = rel(k["hold"]), rel(k["stop"])
    first = min([x for x in (hold_ms, cut_ms) if x is not None], default=None)
    if hold_ms is not None and (cut_ms is None or hold_ms <= cut_ms):
        audible, silent = hold_ms + LEAD_PACED_MS, hold_ms + LEAD_PACED_MS + FADE_HOLD_MS
    elif cut_ms is not None:
        lead = LEAD_PACED_MS if W.hold_enabled(cfg) else LEAD_UNPACED_MS
        audible, silent = cut_ms + lead, cut_ms + lead + FADE_STOP_MS
    else:
        audible = silent = None
    return {"episode": True, "tier": d.tier.name, "reason": d.reason, "first_ms": first, "hold_ms": hold_ms,
            "cut_ms": cut_ms, "audible_ms": audible, "silent_ms": silent, "hold_rule": clf.hold_rule,
            "resumed": acts.resumed, "end_ms": rel(k["i"]),
            "held_gap_ms": (None if k["hold"] is None or k["unhold"] is None
                            else round((k["unhold"] - k["hold"]) * CHUNK_S * 1000.0))}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--emit-lag", type=float, default=0.10)
    ap.add_argument("--his-db", type=float, default=-40.0)
    ap.add_argument("--json", default=None)
    ap.add_argument("--hold-ms", type=int, default=None, help="override VOICEFIX tier_hold_ms (sensitivity)")
    a = ap.parse_args()
    if a.hold_ms is not None:
        CONFIGS["VOICEFIX"]["tier_hold_ms"] = a.hold_ms
    from faster_whisper import WhisperModel
    from piper import PiperVoice
    from silero_vad import load_silero_vad
    vad = load_silero_vad()
    wm = WhisperModel("small", device="cpu", compute_type="int8")
    him = PiperVoice.load(str(PIPER / "en_US-lessac-high.onnx"))
    me = PiperVoice.load(str(PIPER / "en_US-kathleen-low.onnx"))
    rng = np.random.default_rng(7)
    lead_s = 1.2

    def noise(n):
        return (rng.standard_normal(n) * 10 ** (-65 / 20)).astype(np.float32)

    def with_his(x_his, echo=None, his_at=lead_s):
        n = int((his_at + x_his.size / SR + 1.5) * SR)
        out = noise(n)
        if echo is not None:
            m = min(n, echo.size)
            out[:m] += echo[:m]
        i = int(his_at * SR)
        out[i:i + x_his.size] += x_his
        return out

    rows = []
    cases = []
    for name, text, kind in SCENARIOS:
        x = level(piper_say(him, text), a.his_db)
        nz = np.nonzero(np.abs(x) > 10 ** (-60 / 20))[0]
        start = lead_s + (nz[0] / SR if nz.size else 0.0)
        cases.append((name, kind, with_his(x), start, None))
    mine = piper_say(me, MY_LINE)
    own = T.norm(MY_LINE).split()
    for echo_db, tag in ((-50.0, "headset bleed"), (-35.0, "speakers")):
        e = np.concatenate([np.zeros(int(0.15 * SR), np.float32), level(mine, echo_db)])
        n = e.size + int(1.0 * SR)
        alone = noise(n)
        alone[:e.size] += e
        cases.append((f"my echo only ({tag})", "echo", alone, 0.15, own))
        x = level(piper_say(him, "Wait, that's wrong."), a.his_db)
        mix = with_his(x, echo=e, his_at=2.0)
        nz = np.nonzero(np.abs(x) > 10 ** (-60 / 20))[0]
        cases.append((f"wait wrong over echo ({tag})", "turn", mix, 2.0 + nz[0] / SR, own))

    for name, kind, x, start, own_w in cases:
        frames = vad_frames(vad, x)
        words, final = word_times(wm, x, a.emit_lag)
        if kind == "echo":
            final_speaker = None
        else:
            final_speaker = "owner" if own_w is None else None
        r = {"case": name, "kind": kind, "final_text": final}
        for cname, ctl in CONFIGS.items():
            r[cname] = simulate(frames, words, final, ctl, own=own_w, speaker=final_speaker, speech_start_s=start)
        rows.append(r)

    def f(v):
        return "   -  " if v is None else f"{v / 1000:5.2f}s"

    print(f"emit_lag={a.emit_lag:.2f}s his level {a.his_db:.0f} dBFS. Times from his first voiced sample. "
          f"q = first quiet action, A = audible yield starts (est.), S = silent (est.)")
    print(f"{'case':34} {'kind':5} | {'LIVE tier  q      A      S':28} | {'DUPLEX tier q      A':22} | "
          f"{'VOICEFIX tier q      A      S   rule':38}")
    for r in rows:
        L, D, V = r["LIVE"], r["DUPLEX"], r["VOICEFIX"]
        print(f"{r['case'][:34]:34} {r['kind']:5} | {L['tier']:5} {f(L['first_ms'])} {f(L.get('audible_ms'))} "
              f"{f(L.get('silent_ms'))} | {D['tier']:5} {f(D['first_ms'])} {f(D.get('audible_ms'))} | "
              f"{V['tier']:5} {f(V['first_ms'])} {f(V.get('audible_ms'))} {f(V.get('silent_ms'))} "
              f"{(V.get('hold_rule') or '-')[:16]}   [{r['final_text'][:40]}]")

    def summary(cname):
        turns = [r[cname] for r in rows if r["kind"] == "turn" and "over echo" not in r["case"]]
        acks = [r[cname] for r in rows if r["kind"] == "ack"]
        echo = [r[cname] for r in rows if r["kind"] == "echo"]
        q = sorted(x["audible_ms"] for x in turns if x.get("audible_ms") is not None)
        p50 = q[len(q) // 2] if q else None
        return {
            "turns_barged": sum(1 for x in turns if x["tier"] in ("BARGE", "PAUSE")), "turns": len(turns),
            "turns_stopped_before_he_finished": sum(1 for x in turns if x["first_ms"] is not None and x["end_ms"]
                                                    and x["first_ms"] < x["end_ms"] - END_SILENCE_CHUNKS * 32),
            "audible_p50_ms": p50, "audible_max_ms": q[-1] if q else None,
            "false_stops_on_acks": sum(1 for x in acks if x["first_ms"] is not None),
            "ack_hold_gaps_ms": [x.get("held_gap_ms") for x in acks if x.get("held_gap_ms") is not None],
            "acks_resolved_ack": sum(1 for x in acks if x["tier"] == "ACK"), "acks": len(acks),
            "acks_that_became_turns": sum(1 for x in acks if x["tier"] in ("BARGE", "DEFER")),
            "echo_stops": sum(1 for x in echo if x["first_ms"] is not None),
            "echo_stops_that_stuck": sum(1 for x in echo if x["tier"] in ("BARGE", "PAUSE")),
            "his_turn_over_my_echo_barged": sum(1 for r in rows if "over echo" in r["case"]
                                                and r[cname]["tier"] in ("BARGE", "PAUSE")),
        }
    summ = {c: summary(c) for c in CONFIGS}
    print()
    for c, s in summ.items():
        print(f"{c:9} {json.dumps(s)}")
    print("\nper-case first quiet / audible (s) for every config:")
    for r in rows:
        cells = []
        for c in CONFIGS:
            x = r[c]
            cells.append(f"{c}:{x['tier'][:5]}/{f(x.get('first_ms')).strip()}/{f(x.get('audible_ms')).strip()}"
                         + (f"/gap{x['held_gap_ms']}" if x.get("held_gap_ms") is not None and r["kind"] == "ack" else ""))
        print(f"  {r['case'][:30]:30} {r['kind']:5} " + "  ".join(cells))
    if a.json:
        json.dump({"emit_lag": a.emit_lag, "rows": rows, "summary": summ}, open(a.json, "w"), indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
