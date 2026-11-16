"""scripts/duplex/echo_text_replay.py - does the 11-15 self-echo TEXT gate (duplex borrow #3) stop my own echo
from pausing me, WITHOUT AEC? Offline, CPU only.

On the 10-31 aec_bench rooms (scripts/duplex/aec_bench.py --out; default /data/sandbox/duplex/out/aec1), the
raw mic of each room ("<room>_none.wav", no echo canceller) over its far-only region = ONLY my own voice
coming back. The 10-31 eval (tier_echo_eval.py) found the duration ladder self-pausing on it.

  * VAD: the real Silero (CPU, 512-sample chunks, threshold 0.5), the real
    voice/iris_duplex_watch.tiered_accumulate, the live knobs (tier_pause_ms 1100, tier_min_rms_dbfs -50,
    min_rms 0.008), episodes run back to back over the region like tier_echo_eval.py
  * what the barge path HEARS: faster-whisper small (CPU int8, word timestamps) on that room's far-only
    audio; a word becomes visible in the partial at its end + LAG_S (live Nemotron emits ~0.5-1 s after)
  * what my mouth SAID: the far-end text is not stored with the rooms, so the reference is the same
    whisper pass on the room with the LOUDEST echo (its words + times). The real mouth knows its exact text,
    so this reference is noisier than live - if anything, harder for the gate.

DOUBLE-TALK (he starts talking over my echo at the region boundary): the window [A-3 s, A+4 s] of each
raw room; "what I said" there = whisper on the loudest room's (mic - near) = its echo alone; his onset = the
first Silero-voiced chunk of the near reference after A. Reported: when my mouth first stopped, relative to his
onset (negative = my own echo stopped me BEFORE he spoke), OLD vs NEW.

OLD = tier_self_echo 0 (today), NEW = the gate on. Reported per room: episodes, self-PAUSEs (mouth stopped by
my own voice) and the stop durations, and how many episodes closed as self-echo.

usage: iris-v100 python scripts/duplex/echo_text_replay.py [DIR]
"""
from __future__ import annotations

import glob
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
LAG_S = 0.5
LIVE_CTL = {"tier_pause_ms": 1100, "tier_min_rms_dbfs": -50.0}
if os.environ.get("ECHO_MAX_MS"):          # sweep the tier_self_echo_max_ms cap
    LIVE_CTL["tier_self_echo_max_ms"] = int(os.environ["ECHO_MAX_MS"])


def vad_frames(model, x):
    import torch
    model.reset_states()
    return [(x[i:i + CHUNK].astype(np.float32), float(model(torch.from_numpy(x[i:i + CHUNK].astype(np.float32)), SR).item()))
            for i in range(0, x.size - CHUNK + 1, CHUNK)]


def transcribe(wm, x):
    segs, _ = wm.transcribe(x, language="en", word_timestamps=True, vad_filter=False, beam_size=1,
                            condition_on_previous_text=False)
    out = []
    for s in segs:
        for w in (s.words or []):
            t = T.norm(w.word)
            if t:
                out.append((t, float(w.start), float(w.end)))
    return out


def run_room(frames, heard, own_words, ctl):
    """Back-to-back episodes over the far-only region (my echo only). Returns counts."""
    cfg = T.TierConfig.from_control(ctl)
    k = {"i": -1}
    stops, ep_n, echo_closed = [], 0, 0
    own_chunks = [(w, t0, t1) for w, t0, t1 in own_words]

    def it():
        for j, fp in enumerate(frames):
            k["i"] = j
            yield fp

    gen = it()
    while True:
        st = {}
        ep = {"start": None, "stop": None}

        def text_fn():
            now = (k["i"] + 1) * CHUNK_S
            if ep["start"] is None:
                ep["start"] = now
            a0 = ep["audio_t0"]
            vis = [w for w, t0, t1 in heard if t0 >= a0 - 0.05 and t1 + LAG_S <= now]
            return " ".join(vis) or None

        def own_fn(c):
            now = (k["i"] + 1) * CHUNK_S
            return T.own_words_window(own_chunks, ep["audio_t0"], now, ahead_s=0.0)

        def on_episode(c):
            # called at the onset, before the first update: the captured audio starts one pre-roll back
            ep["audio_t0"] = max(0.0, (k["i"] + 1) * CHUNK_S - 31 * CHUNK_S)

        def pause():
            if ep["stop"] is None:
                ep["stop"] = k["i"]

        acts = W.MouthActions(pause=pause)
        audio, clf = W.tiered_accumulate(gen, lambda: True, acts, cfg=cfg, min_rms=0.008, stats=st,
                                         text_fn=text_fn, own_fn=own_fn, on_episode=on_episode,
                                         preroll_chunks=31, end_silence_chunks=19)
        if audio is None:
            break
        ep_n += 1
        # the final: what whisper heard over the episode's audio
        now = (k["i"] + 1) * CHUNK_S
        final = " ".join(w for w, t0, t1 in heard if t0 >= ep["audio_t0"] - 0.05 and t1 <= now + 0.05)
        d = clf.update(T.Observation(text=final, final=True, speaker=None,
                                     own_words=T.own_words_window(own_chunks, ep["audio_t0"], now, ahead_s=0.0)))
        acts.settle(d)
        if d.reason.startswith("self-echo"):
            echo_closed += 1
        if ep["stop"] is not None:
            stops.append({"t": round(ep["stop"] * CHUNK_S, 2), "final": d.tier.name, "reason": d.reason[:50]})
    return {"episodes": ep_n, "self_pauses": len(stops), "echo_closed": echo_closed, "stops": stops}


def main() -> int:
    d = sys.argv[1] if len(sys.argv) > 1 else "/data/sandbox/duplex/out/aec1"
    import soundfile as sf
    from faster_whisper import WhisperModel
    from silero_vad import load_silero_vad
    vad = load_silero_vad()
    wm = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=4)
    rooms = {}
    for reg in sorted(glob.glob(os.path.join(d, "*__regions.json"))):
        scen = os.path.basename(reg).split("__")[0]
        p = os.path.join(d, scen + "_none.wav")
        if not os.path.exists(p):
            continue
        R = json.load(open(reg))
        y, sr = sf.read(p, dtype="float32")
        assert sr == SR
        fo = y[slice(*R["far_only"])]
        rooms[scen] = {"audio": fo, "rms": float(np.sqrt(np.mean(fo * fo)))}
    for scen, r in rooms.items():
        r["heard"] = transcribe(wm, r["audio"])
    ref = max(rooms, key=lambda s: rooms[s]["rms"])
    own = rooms[ref]["heard"]
    print(f"reference for 'what my mouth said' = {ref} ({len(own)} words): {' '.join(w for w, _, _ in own)[:160]}")
    print(f"{'room':24} {'echo dBFS':>9} {'words':>5} | {'OLD ep':>6} {'self-pauses':>11} | {'NEW ep':>6} "
          f"{'self-pauses':>11} {'closed as echo':>14}")
    tot = {"old": 0, "new": 0}
    out = {}
    for scen, r in rooms.items():
        frames = vad_frames(vad, r["audio"])
        o = run_room(frames, r["heard"], own, dict(LIVE_CTL, tier_self_echo=0))
        n = run_room(frames, r["heard"], own, dict(LIVE_CTL))
        tot["old"] += o["self_pauses"]
        tot["new"] += n["self_pauses"]
        out[scen] = {"old": o, "new": n, "heard": " ".join(w for w, _, _ in r["heard"])}
        db = 20 * np.log10(max(r["rms"], 1e-9))
        print(f"{scen:24} {db:9.1f} {len(r['heard']):5d} | {o['episodes']:6d} {o['self_pauses']:11d} | "
              f"{n['episodes']:6d} {n['self_pauses']:11d} {n['echo_closed']:14d}")
    print(f"\nself-pauses (my own echo stopped my mouth) over all rooms: OLD {tot['old']}  NEW {tot['new']}")
    for scen, v in out.items():
        for tag in ("old", "new"):
            for s in v[tag]["stops"]:
                print(f"   {tag.upper()} stopped in {scen} at {s['t']}s of my echo -> final {s['final']} ({s['reason']})")
    # ---- double-talk: does his speech over my echo still stop me, and when?
    print("\ndouble-talk (he starts over my echo): my mouth's first stop relative to HIS onset "
          "(negative = my own echo stopped me first)")
    ref_mic, _ = sf.read(os.path.join(d, ref + "__mic.wav"), dtype="float32")
    ref_near, _ = sf.read(os.path.join(d, ref + "__near.wav"), dtype="float32")
    own_full = transcribe(wm, ref_mic - ref_near)          # my echo alone, whole timeline
    print(f"{'room':24} {'OLD stop':>9} {'NEW stop':>9}  NEW final")
    for scen in rooms:
        R = json.load(open(os.path.join(d, scen + "__regions.json")))
        A = R["double"][0]
        lo, hi = max(0, A - 3 * SR), min(R["double"][1], A + 4 * SR)
        y, _ = sf.read(os.path.join(d, scen + "_none.wav"), dtype="float32")
        near, _ = sf.read(os.path.join(d, scen + "__near.wav"), dtype="float32")
        win = y[lo:hi]
        nf = vad_frames(vad, near[lo:hi])
        his_on = next((i * CHUNK_S for i, (_, p) in enumerate(nf) if p >= 0.5 and i * CHUNK_S >= (A - lo) / SR - 0.05), None)
        heard = transcribe(wm, win)
        own_w = [(w, t0 - lo / SR, t1 - lo / SR) for w, t0, t1 in own_full if lo / SR - 1 <= t0 <= hi / SR]
        frames = vad_frames(vad, win)
        res = {}
        for tag, ctl in (("old", dict(LIVE_CTL, tier_self_echo=0)), ("new", dict(LIVE_CTL))):
            r = run_room(frames, heard, own_w, ctl)
            first = min((x["t"] for x in r["stops"]), default=None)
            res[tag] = (None if first is None or his_on is None else round(first - his_on, 2), r)
        nfin = ",".join(x["final"] for x in res["new"][1]["stops"]) or "-"
        print(f"{scen:24} {str(res['old'][0]):>9} {str(res['new'][0]):>9}  {nfin}")
        out.setdefault(scen, {})["double"] = {"his_onset_s": his_on, "old_stop_rel_s": res["old"][0],
                                              "new_stop_rel_s": res["new"][0], "heard": " ".join(w for w, _, _ in heard)}
    if len(sys.argv) > 2:
        json.dump(out, open(sys.argv[2], "w"), indent=1, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
