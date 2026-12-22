"""scripts/duplex/open_speaker_eval.py - open speaker + open mic, no earbuds (Zeke 12-22): do I keep talking
through my own echo, and do I stop when he talks over me?

Input = open_speaker_build.py's OUT dir. Real Silero VAD + the real tiered_accumulate + classifier with the live
knobs; words = faster-whisper small (CPU), visible at word end + 0.5 s; "what I said" = the same pass on the echo.
  quiet on my own echo : share of the time he is silent that my mouth was held anyway (stutters / dead air)
  noticed              : overlaps where I went quiet after he began, and ms from his first voiced chunk
The audio is fixed: in life my echo ends when I go quiet, so words after that point come through cleaner.

usage: iris-v100 python open_speaker_eval.py prep  DIR [ROOM_CANCELLER ..] (cached as .npz; default: every new one)
       iris-v100 python open_speaker_eval.py sweep DIR [knob=value,.. ..]  (each arg = one rule set over the live knobs)
"""
import sys
from pathlib import Path

import echo_text_replay as R
import iris_duplex_watch as W
import iris_interrupt_tiers as T
import numpy as np

ONSETS, OVER_S = (10, 20, 30, 40, 50), 4
CTL = {"tier_pause_ms": 1100, "tier_min_rms_dbfs": -50.0, "tier_duck_db": 0.0}      # voice_control.json, live


def prep(d, names):
    import soundfile as sf
    from faster_whisper import WhisperModel
    from silero_vad import load_silero_vad
    wm = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=2)
    for name in names or [p.stem for p in sorted(d.glob("*_*.wav")) if not p.with_suffix(".npz").exists()]:
        x = sf.read(d / f"{name}.wav", dtype="float32")[0]
        probs = [p for _f, p in R.vad_frames(load_silero_vad(), x)]
        # 20 s windows: whisper on a minute of chopped audio drops whole stretches
        heard = [(w, s + t, e + t) for t in range(0, x.size // R.SR, 20)
                 for w, s, e in R.transcribe(wm, x[t * R.SR:(t + 20) * R.SR])]
        np.savez(d / f"{name}.npz", x=x, probs=probs, words=np.array([w for w, _s, _e in heard], dtype=str),
                 t=np.array([(s, e) for _w, s, e in heard]).reshape(-1, 2))


def load(d, name):
    z = np.load(d / f"{name}.npz")
    x = z["x"]          # once: every z["x"] reads a new copy, and a slice keeps it alive (OOM-killed at 8 G)
    frames = [(x[i * 512:(i + 1) * 512], float(p)) for i, p in enumerate(z["probs"])]
    return frames, [(str(w), float(s), float(e)) for w, (s, e) in zip(z["words"], z["t"])]


def watch(frames, heard, own, ctl):
    """Back-to-back watch windows over frames -> [(quiet from s, quiet to s)]."""
    now, spans, cfg = [0.0], [], T.TierConfig.from_control(dict(CTL, **ctl))

    def it():
        for j, fp in enumerate(frames):
            now[0] = (j + 1) * R.CHUNK_S
            yield fp
    gen = it()
    while True:
        q, t0 = {}, [0.0]

        def quiet(*_a):
            q.setdefault("on", now[0])
            return True

        def loud(*_a):
            if "on" in q:
                spans.append((q.pop("on"), now[0]))

        def words(b, lag=0.0):
            return " ".join(w for w, s, e in heard if s >= t0[0] - 0.05 and e + lag <= b)

        acts = W.MouthActions(pause=quiet, resume=loud, hold=quiet, unhold=loud)
        audio, clf = W.tiered_accumulate(
            gen, lambda: True, acts, cfg=cfg, min_rms=0.008,
            on_episode=lambda c: t0.__setitem__(0, max(0.0, now[0] - 32 * R.CHUNK_S)),
            text_fn=lambda: words(now[0], R.LAG_S) or None, own_fn=lambda c: T.own_words_window(own, t0[0], now[0]))
        if audio is None:
            return spans
        acts.settle(clf.update(T.Observation(text=words(now[0] + 0.05), final=True,
                                             own_words=T.own_words_window(own, t0[0], now[0]))))
        loud()


def sweep(d, rules):
    names = sorted(p.stem for p in d.glob("*.npz") if "__" not in p.stem)
    for spec in rules or [""]:
        ctl = dict(kv.split("=") for kv in spec.split(",") if kv)
        print(f"-- live knobs {spec and '+ ' + spec}")
        for n in names:
            room = n.rsplit("_", 1)[0]
            near = [p for _f, p in load(d, room + "__near")[0]]
            his = [next(i for i in range(int(t / R.CHUNK_S), len(near)) if near[i] >= 0.5) * R.CHUNK_S for t in ONSETS]
            frames, heard = load(d, n)
            spans = watch(frames, heard, load(d, room + "__echo")[1], ctl)
            # noticed = I went quiet AFTER he began; already quiet on my own echo is not noticing
            hits = [next((s - h for s, e in spans if h <= s < t + OVER_S), None) for t, h in zip(ONSETS, his)]
            mine = np.ones(len(frames), bool)                # frames where he is not talking (+1 s to resume)
            for t, h in zip(ONSETS, his):
                mine[int(h / R.CHUNK_S):int((t + OVER_S + 1.0) / R.CHUNK_S)] = False
            quiet = np.zeros(len(frames), bool)
            for s, e in spans:
                quiet[int(s / R.CHUNK_S):int(e / R.CHUNK_S)] = True
            ms = [int(1000 * h) for h in hits if h is not None]
            print(f"   {n:18s} quiet on my own echo {100 * quiet[mine].mean():3.0f} % of the time | noticed {len(ms)}/5, "
                  f"median {int(np.median(ms)) if ms else '-'} ms {ms}")


if __name__ == "__main__":
    if sys.argv[1] == "prep":
        prep(Path(sys.argv[2]), sys.argv[3:])
    else:
        sweep(Path(sys.argv[2]), sys.argv[3:])
