#!/usr/bin/env python3
"""sound_to_math.py — the inverse of math_sound.py: a hum/melody → its pitch curve → the best SHORT equation (Zeke 12-19).

  ~/venvs/musicai/bin/python sound_to_math.py in.wav outdir/ [--terms 4]

Pitch is tracked with pYIN (librosa) and written as y(x) = semitones above the lowest note, x = seconds.
Candidates (least-squares fits): line, parabola, cubic, line+sine, steps(round), and a Fourier sum with --terms sines.
Picked by BIC (fit error + a penalty per parameter), so a short formula wins unless a longer one is clearly better.
Writes graph.png (curve + chosen fit) and equation.txt; play it back with math_sound.py using the printed command.
"""
import argparse
import pathlib

import librosa
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy.optimize import curve_fit

ap = argparse.ArgumentParser()
ap.add_argument("audio")
ap.add_argument("outdir")
ap.add_argument("--terms", type=int, default=4)
a = ap.parse_args()
out = pathlib.Path(a.outdir); out.mkdir(parents=True, exist_ok=True)

sig, sr = librosa.load(a.audio, sr=22050, mono=True)
f0, voiced, _ = librosa.pyin(sig, fmin=60, fmax=1200, sr=sr)
t = librosa.times_like(f0, sr=sr)
ok = voiced & np.isfinite(f0)
if ok.sum() < 10:
    raise SystemExit("[sound_to_math] no clear pitch found (too noisy / unpitched?)")
x, midi = t[ok], librosa.hz_to_midi(f0[ok])
base = np.floor(midi.min()); y = midi - base           # semitones above the lowest note

w = 2 * np.pi / (x[-1] - x[0] + 1e-9)
r = y - np.polyval(np.polyfit(x, y, 1), x)                # what a line leaves = wobble; its strongest rate seeds line+sine
fr = np.fft.rfftfreq(len(r), d=float(np.median(np.diff(x)))); sp = np.abs(np.fft.rfft(r)); sp[0] = 0
f_guess, a_guess = float(fr[np.argmax(sp)]), float(np.std(r) * 1.4)
fourier = lambda x, *c: c[0] + sum(c[2*k+1] * np.sin((k+1)*w*x) + c[2*k+2] * np.cos((k+1)*w*x) for k in range(a.terms))
cands = {   # name: (fn, p0, formula template)
    "line": (lambda x, m, b: m*x + b, [0, 0], "{1:.3g} + {0:.3g}*x"),
    "parabola": (lambda x, a2, a1, a0: a2*x*x + a1*x + a0, [0, 0, 0], "{2:.3g} + {1:.3g}*x + {0:.3g}*x**2"),
    "cubic": (lambda x, a3, a2, a1, a0: ((a3*x + a2)*x + a1)*x + a0, [0, 0, 0, 0], "{3:.3g} + {2:.3g}*x + {1:.3g}*x**2 + {0:.3g}*x**3"),
    "line+sine": (lambda x, m, b, A, f, p: m*x + b + A*np.sin(2*np.pi*f*x + p), [0, y.mean(), a_guess, f_guess, 0],
                  "{1:.3g} + {0:.3g}*x + {2:.3g}*sin({3:.3g}*2*pi*x + {4:.3g})"),
    "fourier": (fourier, [y.mean()] + [0] * (2 * a.terms), None),
}
steps = np.round(y)
note_like = np.mean(np.abs(y - steps) < 0.3) > 0.8
results = []
if note_like:   # held notes: y = first note + Σ jump·heaviside(x − t) — exact and short for a few notes
    sm = np.round(np.convolve(y, np.ones(5) / 5, mode="same")); sm[:2], sm[-2:] = steps[:2], steps[-2:]
    ch = [i for i in range(1, len(sm)) if sm[i] != sm[i - 1]]
    f_steps = lambda x, *_: sm0 + sum(d * np.heaviside(x - tc, 1) for tc, d in jumps)
    sm0, jumps = sm[0], []
    for i in ch:                       # pitch trackers glide across a note change: jumps < 0.15 s apart are ONE jump
        d = float(sm[i] - sm[i - 1])
        if jumps and x[i] - jumps[-1][2] < 0.15:
            jumps[-1] = (jumps[-1][0], jumps[-1][1] + d, float(x[i]))
        else:
            jumps.append((float(x[i]), d, float(x[i])))
    jumps = [((tc + te) / 2, d) for tc, d, te in jumps if d != 0]   # mid-glide = where the note really changes
    expr_s = f"{sm0:.0f}" + "".join(f" + {d:.0f}*heaviside(x - {tc:.2f}, 1)" for tc, d in jumps)
    rss = float(np.sum((f_steps(x) - y) ** 2)) + 1e-9
    results.append(("notes", 1 + 2 * len(jumps), f_steps, [], expr_s, np.sqrt(rss / len(x))))
for name, (fn, p0, tmpl) in cands.items():
    try:
        p, _ = curve_fit(fn, x, y, p0=p0, maxfev=20000)
    except Exception:
        continue
    rss = float(np.sum((fn(x, *p) - y) ** 2)) + 1e-9
    if tmpl is None:
        tmpl = "{0:.3g}" + "".join(f" + {{{2*k+1}:.3g}}*sin({k+1}*{w:.4g}*x) + {{{2*k+2}:.3g}}*cos({k+1}*{w:.4g}*x)" for k in range(a.terms))
    results.append((name, len(p), fn, p, tmpl.format(*p), np.sqrt(rss / len(x))))
# SHORT wins: the fewest-parameter fit within 0.2 semitone (barely audible) of the best one
top = min(r[5] for r in results)
name, _, fn, p, expr, rmse = min((r for r in results if r[5] <= top + 0.2), key=lambda r: r[1])
plt.figure(figsize=(9, 4)); plt.plot(x, y, ".", ms=3, label="your sound (semitones)")
xx = np.linspace(x[0], x[-1], 800); plt.plot(xx, fn(xx, *p), lw=2, label=f"{name}: {expr[:70]}")
plt.xlabel("seconds"); plt.ylabel(f"semitones above {librosa.midi_to_note(base)}"); plt.legend(fontsize=7); plt.tight_layout()
plt.savefig(out / "graph.png", dpi=100)
lo_hz = librosa.midi_to_hz(base + np.min(y)); hi_hz = librosa.midi_to_hz(base + np.max(y))
play = (f'math_sound.py "{expr}" back.wav --x0 {x[0]:.2f} --x1 {x[-1]:.2f} --secs {x[-1]-x[0]:.2f} '
        f'--lo {lo_hz:.0f} --hi {hi_hz:.0f} --wave sine')
(out / "equation.txt").write_text(f"{name} (rmse {rmse:.2f} semitones){' — held notes' if name == 'notes' else ''}\n"
                                  f"y = {expr}\nplay back: {play}\n")
print(f"[sound_to_math] {name}, rmse {rmse:.2f} st, notes from {librosa.midi_to_note(base)}: y = {expr}\n  play back: {play}")
