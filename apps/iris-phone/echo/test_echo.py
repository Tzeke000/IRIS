"""The phone's software echo canceller (libecho.so, host build) on a simulated phone on a table: my voice leaves the
speaker, comes back through a room 120 ms later at full level, and he talks over me. Skipped until build.sh has run."""
import ctypes as C
from pathlib import Path

import numpy as np
import pytest
from scipy.signal import fftconvolve

LIB = Path(__file__).resolve().parents[1] / "app/build/echo-host/libecho.so"
pytestmark = pytest.mark.skipif(not LIB.exists(), reason="run echo/build.sh first")
SR, S = 16000, 16000


def talker(seconds, f0, seed):
    """Speech-shaped: a wandering pitch's harmonics through moving formants, in syllables with pauses."""
    r = np.random.default_rng(seed)
    n = seconds * 48000
    t = np.arange(n) / 48000

    def wander(lo, hi, hz):
        return np.interp(t, np.arange(0, seconds + 1, 1 / hz), r.uniform(lo, hi, int((seconds + 1) * hz)))
    phase = 2 * np.pi * np.cumsum(f0 * wander(0.85, 1.2, 3)) / 48000
    f1, f2 = wander(300, 800, 5), wander(900, 2500, 5)
    x = np.zeros(n)
    for k in range(1, 40):
        f = k * f0
        x += np.sin(k * phase) * (np.exp(-((f - f1) / 200) ** 2) + 0.5 * np.exp(-((f - f2) / 300) ** 2) + 0.01)
    x += r.normal(0, 0.05, n) * (wander(0, 1, 6) > 0.6)
    x *= np.clip(wander(-0.5, 1.2, 5), 0, 1)
    return x / np.abs(x).max() * 0.5


def db(x):
    return 20 * np.log10(np.sqrt(np.mean(x ** 2)) + 1e-9)


def test_echo_goes_and_his_voice_stays():
    lib = C.CDLL(str(LIB))
    lib.echo_new.restype = C.c_void_p
    for f in (lib.echo_far, lib.echo_near):
        f.argtypes = [C.c_void_p, C.c_void_p, C.c_int]
    e = lib.echo_new()
    far = talker(20, 210, 1)
    him = talker(20, 115, 2)[::3] * 0.6
    him[: 12 * S] = 0                                          # he joins at 12 s, talking over me
    r = np.random.default_rng(3)
    room = r.normal(0, 1, S // 5) * np.exp(-np.arange(S // 5) / (0.04 * S)) * 0.02     # reverb below the direct sound; at 0.1 (above it): 20 dB, 0.63
    room[0] = 1
    echo = fftconvolve(np.tanh(1.5 * far[::3]) / 1.5, room)[: 20 * S]   # a small speaker driven hard distorts
    echo = np.roll(echo, int(0.12 * S))
    mic = echo + him + r.normal(0, 0.001, 20 * S)
    far16, out = (far * 32767).astype("<i2"), (np.clip(mic, -1, 1) * 32767).astype("<i2")
    for i in range(20 * 50):                                   # 20 ms at a time, like the app
        a, b = far16[i * 960:(i + 1) * 960].copy(), out[i * 320:(i + 1) * 320]
        lib.echo_far(e, a.ctypes.data, 960)
        lib.echo_near(e, b.ctypes.data, 320)
    out = out / 32767
    alone, over = slice(5 * S, 12 * S), slice(12 * S, 20 * S)
    lag = np.argmax([out[12 * S + d: 18 * S + d] @ him[12 * S: 18 * S] for d in range(400)])
    hit = out[over][lag: lag + 6 * S]
    like_him = np.corrcoef(hit, him[over][: 6 * S])[0, 1]
    first = db(echo[S // 2: 2 * S]) - db(out[S // 2: 2 * S])
    print(f"echo removed: {first:.0f} dB in the first 2 s, {db(echo[alone]) - db(out[alone]):.0f} dB after; "
          f"talking over me: his level {db(hit) - db(him[over][: 6 * S]):+.1f} dB, similarity {like_him:.2f} "
          f"(without the canceller {np.corrcoef(mic[over][: 6 * S], him[over][: 6 * S])[0, 1]:.2f})")
    assert db(echo[alone]) - db(out[alone]) > 20
    assert like_him > 0.75 and db(hit) - db(him[over][: 6 * S]) > -6
