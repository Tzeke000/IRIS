"""scripts/phone_voiceprint.py - his voiceprint as the PHONE's mic hears it (counts only for audio from the paired phone).

He unmutes the phone and reads for about a minute: half with the phone in his hand, half with it lying across the room.
Copy the clips he just made out of state/voiceid/last_utts into a folder of their own, then
  iris-v100 python scripts/phone_voiceprint.py DIR                        error rates only, writes nothing
  iris-v100 python scripts/phone_voiceprint.py DIR --strangers DIR ..     ... against other people's wav/flac too
  iris-v100 python scripts/phone_voiceprint.py DIR --write                state/voiceid/profiles/zeke@phone.npy
A clip is used only if today's desk print already accepts it (>= 0.50) and it holds 2.5 s of speech: a TV or a guest
can't enrol himself. Every number is held out: a clip is never scored against rows made from itself.
Undo = delete zeke@phone.npy (the ears notice by themselves).
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from silero_vad import load_silero_vad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "voice"))
import wren_voiceid as V  # noqa: E402

BAR, SR, SECS = 0.50, 16000, (1, 2, 3, 5)      # BAR = the host's owner bar (VOICE_MATCH_THRESHOLD + _MARGIN)
VAD = load_silero_vad()


def voiced(path, seconds=60):
    x, sr = sf.read(path, dtype="float32")
    assert sr == SR and x.ndim == 1, f"{path}: 16 kHz mono only"
    x = np.clip(x[:seconds * SR] * 0.2 / max(np.percentile(np.abs(x), 99), 1e-4), -1, 1)
    VAD.reset_states()
    keep = [c for c in x[:x.size // 512 * 512].reshape(-1, 512) if float(VAD(torch.from_numpy(c), SR)) >= 0.5]
    return np.concatenate(keep) if keep else np.zeros(0, np.float32)


def windows(x, s):
    return [V.embed(x[i:i + s * SR]) for i in range(0, x.size - s * SR + 1, s * SR)]


def rate(name, rows_of, clips):
    """rows_of(clip index) -> the profile rows that clip may be scored against."""
    for s in SECS:
        v = np.array([np.max(rows_of(i) @ e) for i, c in enumerate(clips) for e in windows(c, s)])
        if v.size:
            print(f"  {name:28s} {s} s  n={v.size:4d}  median {np.median(v):.2f}  max {v.max():.2f}  accepted {np.mean(v >= BAR):6.1%}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("clips", type=Path)
    ap.add_argument("--strangers", type=Path, nargs="*", default=[])
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--profiles", type=Path, default=V.PROFILE_DIR)
    a = ap.parse_args()
    assert V.warm_sync(), V.warm_error()
    desk, me = (np.load(a.profiles / f"{n}.npy") for n in ("zeke", "iris"))
    clips = []
    for p in sorted(a.clips.glob("*.wav")):
        x = voiced(p)
        score = float(np.max(desk @ V.embed(x))) if x.size >= 2.5 * SR else 0.0
        ok = score >= BAR and score > float(np.max(me @ V.embed(x)))
        print(f"{'use ' if ok else 'skip'} {p.name}  speech {x.size / SR:.1f} s  desk print {score:.2f}")
        clips += [x] if ok else []
    if len(clips) < 4:
        sys.exit("not enough: he needs to read more (at least 4 clips with 2.5 s of speech)")
    rows = [np.array([V.embed(x), *windows(x, 5)]) for x in clips]
    print(f"{sum(x.size for x in clips) / SR:.0f} s of his speech; accepted at the {BAR} bar:")
    rate("him, today's print", lambda i: desk, clips)
    rate("him, + phone print", lambda i: np.vstack([desk, *rows[:i], *rows[i + 1:]]), clips)
    phone = np.vstack(rows)
    for d in a.strangers:
        other = [voiced(p, 10) for p in sorted(d.rglob("*")) if p.suffix in (".wav", ".flac")]
        rate(f"{d.name}, today's print", lambda i: desk, other)
        rate(f"{d.name}, + phone print", lambda i, both=np.vstack([desk, phone]): both, other)
    if a.write:
        np.save(a.profiles / "zeke@phone.npy", phone.astype(np.float32))
        print(f"wrote zeke@phone.npy ({len(phone)} rows)")


if __name__ == "__main__":
    main()
