"""scripts/duplex/voiceprint_early_eval.py - can the voiceprint say "that is NOT him" after 0.5-3 s of speech?
(whoseturn-1222) ANSWER 12-22: no. Alone he is separable after 3 s; talking over a TV he scores like a stranger.
Every clip is scored as recorded ("clean") and through a simulated open-speaker room while my
own voice plays (raw mic and LocalVQE output, plus my echo alone). "far" = across the room with my mouth quiet, i.e. the
audio AFTER the hold began; "far_deep" = further away in a livelier room; "tv-N" = "far" with a TV N dB below the voice.

A score = best cosine against his enrolled voiceprint on the first N s of VAD-voiced audio (what the daemon has
when it must decide), plus every later window, 0.5 s apart (what a rolling re-check sees).

usage: iris-v100 python voiceprint_early_eval.py score OUT.npz ROOM GROUP=DIR_OR_WAV ..   (one process per ROOM;
         GROUP "him" = owner, anything else = other people; IRIS_LOCALVQE_LIB / _MODEL set)  --me WAV --tv WAV
       iris-v100 python voiceprint_early_eval.py table OUT.npz ..
"""
import sys
from pathlib import Path

import aec_bench as B
import numpy as np
import wren_voiceid as V
from echo_text_replay import CHUNK, vad_frames
from open_speaker_build import HIS_DBFS, ROOMS, level, small_speaker
from scipy.signal import fftconvolve

SR, GAP, MAX_S = B.SR, B.SR, 8
SECS = (0.5, 1.0, 1.5, 2.0, 3.0)
# RT60, direct-to-reverb dB, TV level relative to the voice (None = TV off)
QUIET = {"far": (0.4, 0.0, None), "far_deep": (0.6, -6.0, None), "tv-10": (0.4, 0.0, -10), "tv-5": (0.4, 0.0, -5),
         "tv-0": (0.4, 0.0, 0)}


def near_ir(rt60, drr_db):
    """Him (or the TV) across the room: direct sound + reverb tail."""
    h = B.room_ir(rt60, 0, 1.0, 11)
    h[8:] *= 10 ** (-drr_db / 20) * np.sqrt(np.sum(h[:8] ** 2) / np.sum(h[8:] ** 2))
    return h


def voiced(vad, x):
    f = [c for c, p in vad_frames(vad, x) if p >= 0.5]
    return np.concatenate(f) if f else np.zeros(0, np.float32)


def scores(v, rows):
    """[(seconds, start s, cosine to him)] for the first window and the rolling ones."""
    out = []
    for n in SECS:
        w = int(n * SR / CHUNK) * CHUNK
        for s in range(0, v.size - w + 1, SR // 2):
            out.append((n, s / SR, float(np.max(rows @ V.embed(v[s:s + w])))))
    return out


def main_score(out, room, groups, me, tv):
    from silero_vad import load_silero_vad
    V.warm_sync()
    vad, rows = load_silero_vad(), V._load_profiles()["zeke"]
    rows = rows / np.linalg.norm(rows, axis=1, keepdims=True)
    clips = []
    for g in groups:
        name, src = g.split("=", 1)
        src = Path(src)
        clips += [(name, p) for p in (sorted(src.glob("*")) if src.is_dir() else [src])]
    res = []

    def add(cond, name, clip, x):
        res.extend((cond, name, clip, *r) for r in scores(voiced(vad, x), rows))
    segs, at = [], GAP
    for name, p in clips:
        x = level(B.load16(p)[:MAX_S * SR], HIS_DBFS)
        if room == "clean":
            add("clean", name, p.stem, x)
        elif room in QUIET:
            y = level(fftconvolve(x, near_ir(*QUIET[room][:2])), HIS_DBFS)
            y += np.random.default_rng(8).standard_normal(y.size) * 1e-3
            if QUIET[room][2] is not None:
                bed = fftconvolve(np.resize(B.load16(tv), y.size), near_ir(*QUIET[room][:2]))[:y.size]
                y += level(bed, HIS_DBFS + QUIET[room][2])
            add(room, name, p.stem, y.astype(np.float32))
        else:
            segs.append((name, p.stem, at, fftconvolve(x, near_ir(*QUIET["far"][:2])).astype(np.float32)))
            at += segs[-1][3].size + GAP
    if segs:
        over_db, delay, rt60 = ROOMS[room]
        far = np.resize(B.compact(B.load16(me)), at).astype(np.float32)
        played = small_speaker(far) if room.startswith("phone") else far
        echo = level(fftconvolve(played, B.room_ir(rt60, delay, 1.0, 7))[:at], HIS_DBFS + over_db)
        near = np.zeros(at, np.float32)
        for _n, _c, s, x in segs:
            near[s:s + x.size] = level(x, HIS_DBFS)
        noise = np.random.default_rng(8).standard_normal(at) * 1e-3
        mic = (near + echo + noise).clip(-1, 1).astype(np.float32)
        outs = {"raw": mic, "localvqe": B.run_backend("localvqe", mic, far)[0]}
        alone = echo.astype(np.float32)[:60 * SR]
        add(room + " raw", "my echo", "echo", alone)
        add(room + " localvqe", "my echo", "echo", B.run_backend("localvqe", alone, far[:60 * SR])[0])
        for k, y in outs.items():
            for name, clip, s, x in segs:
                add(f"{room} {k}", name, clip, y[s:s + x.size])
    np.savez(out, r=np.array([tuple(map(str, r)) for r in res]))


def main_table(files):
    r = np.concatenate([np.load(f)["r"] for f in files])
    sec, start, cos = r[:, 3].astype(float), r[:, 4].astype(float), r[:, 5].astype(float)
    print(f"{'condition':20s} {'voice':8s} {'s':>3s} | first window: n   min   p5  p50  p95  max | rolling: n   min   p1  p50  max")
    for cond in dict.fromkeys(r[:, 0]):
        for name in dict.fromkeys(r[:, 1]):
            for n in SECS:
                m = (r[:, 0] == cond) & (r[:, 1] == name) & (sec == n)
                a, b = cos[m & (start == 0)], cos[m]
                if b.size:
                    q = np.percentile(a, [0, 5, 50, 95, 100])
                    w = np.percentile(b, [0, 1, 50, 100])
                    print(f"{cond:20s} {name:8s} {n:3.1f} |          {a.size:4d} " + " ".join(f"{v:5.2f}" for v in q)
                          + f" |     {b.size:5d} " + " ".join(f"{v:5.2f}" for v in w))


if __name__ == "__main__":
    if sys.argv[1] == "table":
        main_table(sys.argv[2:])
    else:
        a = sys.argv[2:]
        i = a.index("--me")
        main_score(a[0], a[1], a[2:i], a[i + 1], a[i + 3])
