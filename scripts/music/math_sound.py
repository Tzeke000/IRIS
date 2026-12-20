#!/usr/bin/env python3
"""math_sound.py — hear an equation: the curve's height sets the pitch over time (Zeke 12-19, from a TikTok).

  math_sound.py "sin(x) + 0.3*sin(5*x)" out.wav [--x0 0 --x1 12.56 --secs 6 --lo 110 --hi 880 --wave saw]

x sweeps x0→x1 over `secs`; y is mapped linearly (min→max) onto a pitch range lo→hi Hz on a log scale,
so a line that rises evenly sounds like it rises evenly. Gaps (nan/inf, e.g. tan, sqrt of negatives) = silence.
Phase is accumulated, so the pitch glides without clicks. numpy names are allowed (sin, abs, floor, mod, …).
"""
import argparse
import wave

import numpy as np

ap = argparse.ArgumentParser()
ap.add_argument("expr")
ap.add_argument("out")
ap.add_argument("--x0", type=float, default=0.0)
ap.add_argument("--x1", type=float, default=4 * np.pi)
ap.add_argument("--secs", type=float, default=6.0)
ap.add_argument("--lo", type=float, default=110.0)
ap.add_argument("--hi", type=float, default=880.0)
ap.add_argument("--wave", choices=["sine", "saw", "square"], default="saw")
a = ap.parse_args()

SR = 44100
x = np.linspace(a.x0, a.x1, int(SR * a.secs))
names = {k: getattr(np, k) for k in dir(np) if not k.startswith("_")}
with np.errstate(all="ignore"):
    y = np.asarray(eval(a.expr, {"__builtins__": {}}, {**names, "x": x}), dtype=float) * np.ones_like(x)
ok = np.isfinite(y)
lo, hi = np.percentile(y[ok], [1, 99])   # percentiles: asymptotes (tan, 1/x) must not flatten the rest
t = np.clip((np.where(ok, y, lo) - lo) / ((hi - lo) or 1.0), 0, 1)
freq = a.lo * (a.hi / a.lo) ** t
phase = np.cumsum(freq / SR) % 1.0
sig = {"sine": np.sin(2 * np.pi * phase), "saw": 2 * phase - 1, "square": np.sign(phase - 0.5)}[a.wave]
sig = np.where(ok, sig, 0.0)
fade = np.minimum(1, np.minimum(np.arange(len(sig)), np.arange(len(sig))[::-1]) / (0.01 * SR))
pcm = (sig * fade * 0.5 * 32767).astype("<i2")
with wave.open(a.out, "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm.tobytes())
print(f"[math_sound] {a.expr!r}: y {lo:.3g}..{hi:.3g} → {a.lo:.0f}..{a.hi:.0f} Hz, {a.secs}s, {int(ok.mean()*100)}% audible → {a.out}")
