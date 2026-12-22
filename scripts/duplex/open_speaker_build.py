"""scripts/duplex/open_speaker_build.py - one minute of open speaker + open mic per room, with five interruptions
(duplex-1222). My voice (--far) plays through a synthetic room into the mic the whole time; he (--near) talks over
it from 10/20/30/40/50 s for 4 s. Writes OUT/<room>_<canceller>.wav, <room>__near.wav, <room>__echo.wav.

Rooms = how much louder my echo is than his voice AT THE MIC; "phone" = a small speaker: distorted, no bass, 80 ppm
clock drift. Cancellers = voice/iris_aec.py backends: none, webrtc (AEC3, as phones and browsers ship it), localvqe.

usage: PY-with-livekit+scipy+pystoi python open_speaker_build.py --out DIR [--room R ..] --far W.. --near W..
       (IRIS_LOCALVQE_LIB / IRIS_LOCALVQE_MODEL set, see voice/voice_runbook.md)
"""
import argparse
import time
from pathlib import Path

import aec_bench as B
import numpy as np
import soundfile as sf
from scipy.signal import butter, fftconvolve, sosfilt

SR = B.SR
ONSETS, OVER_S, TOTAL_S = (10, 20, 30, 40, 50), 4, 58
ROOMS = {"echo+12dB": (12, 60, 0.3), "echo+6dB": (6, 120, 0.35), "echo+0dB": (0, 40, 0.3),
         "phone+6dB": (6, 120, 0.35)}   # dB over him, delay ms, RT60
HIS_DBFS = -26.0


def level(x, db):
    return x * 10 ** ((db - B.dbfs(x[np.abs(x) > 0.01 * np.abs(x).max()])) / 20)


def small_speaker(x):
    x = sosfilt(butter(2, 350, "highpass", fs=SR, output="sos"), np.tanh(4 * x / np.abs(x).max()))
    t = np.arange(x.size)
    return np.interp(t * (1 + 80e-6), t, x)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--room", choices=ROOMS, nargs="*", default=list(ROOMS), help="one process per room is fastest")
    for k in ("--far", "--near"):
        ap.add_argument(k, required=True, nargs="+")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    n = TOTAL_S * SR
    far = np.resize(B.compact(np.concatenate([B.load16(p) for p in a.far])), n).astype(np.float32)
    talk = B.compact(np.concatenate([B.load16(p) for p in a.near]))
    near = np.zeros(n, np.float32)
    for k, t in enumerate(ONSETS):
        seg = talk[k * OVER_S * SR:(k + 1) * OVER_S * SR]
        near[t * SR:t * SR + seg.size] = level(seg, HIS_DBFS)
    sf.write(a.out / "far.wav", far, SR)
    for room in a.room:
        over_db, delay, rt60 = ROOMS[room]
        played = small_speaker(far) if room.startswith("phone") else far
        echo = level(fftconvolve(played, B.room_ir(rt60, delay, 1.0, 7))[:n], HIS_DBFS + over_db)
        mic = (near + echo + np.random.default_rng(8).standard_normal(n) * 1e-3).clip(-1, 1).astype(np.float32)
        sf.write(a.out / f"{room}__near.wav", near, SR)
        sf.write(a.out / f"{room}__echo.wav", echo.astype(np.float32), SR)
        alone = slice(5 * SR, 10 * SR)
        for name in ("none", "webrtc", "localvqe"):
            t0 = time.time()
            y = B.run_backend(name, mic, far)[0]
            dt = time.time() - t0
            sf.write(a.out / f"{room}_{name}.wav", y, SR)
            stoi = np.mean([B.stoi(near[t * SR:(t + OVER_S) * SR], y[t * SR:(t + OVER_S) * SR]) for t in ONSETS])
            print(f"{room:10s} {name:8s} echo alone {B.dbfs(mic[alone]):6.1f} -> {B.dbfs(y[alone]):6.1f} dBFS, "
                  f"his words STOI {stoi:.2f}, rtf {dt / TOTAL_S:.3f}", flush=True)


if __name__ == "__main__":
    main()
