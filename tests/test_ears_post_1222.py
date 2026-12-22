"""After his last word the ears did the same work twice and pitched words nobody sees (12-22, fastvoice_1222)."""
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "voice"))
import wren_prosody as P  # noqa: E402
import wren_voiceid as V  # noqa: E402


def test_one_utterance_is_scored_once(monkeypatch):
    calls = []
    monkeypatch.setattr(V, "_last", (None, None))
    monkeypatch.setattr(V, "_load_profiles", lambda: {"zeke": np.array([[1.0, 0.0]])})
    monkeypatch.setattr(V, "embed", lambda a: calls.append(1) or np.array([1.0, 0.0]))
    a, b = np.zeros(16000, "f4"), np.zeros(16000, "f4")
    assert V.identify(a) == V.identify(a) and len(calls) == 1
    V.identify(b)
    assert len(calls) == 2                     # a new capture is always scored


def test_only_the_last_word_is_pitched_and_the_question_arrow_stays(monkeypatch):
    seen = []
    real = P._pitch_direction
    monkeypatch.setattr(P, "_pitch_direction", lambda *a: seen.append(a[1:]) or real(*a))
    t = np.arange(32000) / 16000
    f = np.where(t < 1.5, 120, 120 + 240 * (t - 1.5))          # flat, then the last word rises 120 -> 240 Hz
    x = sum(np.sin(k * 2 * np.pi * np.cumsum(f) / 16000) / k for k in range(1, 6)).astype("f4") * 0.1
    words = [SimpleNamespace(word=w, start=s, end=s + 0.45) for w, s in (("are", 0.1), ("you", 0.8), ("sure", 1.5))]
    assert P.enrich(x, words).splitlines()[0].endswith("↗")
    assert len(seen) == 1
