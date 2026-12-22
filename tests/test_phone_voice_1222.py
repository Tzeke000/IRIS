"""The first live phone call (12-22): his quiet phone mic, the end-of-turn score, and turns waiting on my own mouth."""
import asyncio
import importlib.util
import json
import struct
import sys
import time
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "voice"), str(ROOT / "tests")]
import iris_body_host as h  # noqa: E402
import wren_smartturn  # noqa: E402
from test_bargein_tiered_daemon import Ctx, core, rig, speech  # noqa: E402,F401


# ---- the phone's raw mic is ~12 dB quieter than the headset every ears threshold was tuned on
def test_raw_phone_mic_reaches_the_ears_at_headset_level(tmp_path):
    spec = importlib.util.spec_from_file_location("gw_1222", ROOT / "apps/iris-phone/gateway/phone_gateway.py")
    gw = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gw)

    class Aec:
        def process(self, x, at):
            return x

    async def heard(aec, level):
        g = gw.Gateway({**gw.DEFAULTS, "route_file": str(tmp_path / "r.json"), "devices": {}})
        g.aec, g.mic_on = aec, True
        g.hear = lambda _p: np.full(320, level, np.float32)
        q = asyncio.Queue()
        g.ears.add(q)
        g.on_binary(b"a" + struct.pack("<q", 0) + b"x")
        return np.frombuffer(q.get_nowait(), "<f4")
    his_peak = 0.016                                                # median voiced frame of the call
    assert asyncio.run(heard(Aec(), his_peak)).max() > 2 * core.ONSET_PEAK
    assert asyncio.run(heard(Aec(), 0.9)).max() == 1.0              # a shout clips, it does not wrap
    assert asyncio.run(heard(None, his_peak)).max() == pytest.approx(his_peak)   # the phone's own call mode has a gain


# ---- the model's output IS the probability; a second sigmoid squeezed it into 0.50-0.73
@pytest.mark.parametrize("p", [0.01, 0.5, 0.98])
def test_smart_turn_returns_the_models_own_probability(monkeypatch, p):
    class Session:
        def run(self, _o, _i):
            return [np.array([[p]], np.float32)]
    monkeypatch.setattr(wren_smartturn, "_get_session", lambda: Session())
    assert wren_smartturn.predict_endpoint(np.zeros(1600, np.float32))["prob"] == pytest.approx(p)


# ---- he barges, a queued turn opens a new hold window meanwhile: its reply must not play on over him
def test_a_barge_silences_a_reply_that_started_while_he_was_talking(rig):
    _urls, st = rig
    st["script"], st["heard"] = speech(1600), "no use the other render"
    ctx = Ctx()

    def transcribe(_a):                        # he is still talking when the next turn starts
        core.cmd_bargein_hold(ctx, {"hold": True})
        core.cmd_speak(ctx, {"text": "An answer to the thing before."})
        ctx.now_playing = "An answer to the thing before."
        return st["heard"]
    core.wl._transcribe_array = transcribe     # the rig's monkeypatch restores it
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True}, None)
    assert out.startswith("[barge-in]")
    assert ctx.bargein_fired and ctx.play_queue.empty()


# ---- after a barge the mouth is already silent: his words must not wait for the "is she done" timer
def test_no_quiet_wait_after_a_barge(monkeypatch):
    monkeypatch.setattr(h, "daemon_cmd", lambda *a, **k: "state=idle")

    async def wait(barged):
        h._INBOX["barged"] = barged
        t = time.monotonic()
        await h._wait_until_quiet(asyncio.get_running_loop())
        return time.monotonic() - t
    assert asyncio.run(wait(True)) < 0.3
    assert asyncio.run(wait(False)) > 2.0
    h._INBOX["barged"] = False


# ---- what he said while I was busy is ONE turn, not one reply per line
ZEKE = json.dumps({"status": "matched", "speaker": "zeke", "score": 0.7, "threshold": 0.4})
STRANGER = json.dumps({"status": "unknown", "speaker": "unknown", "score": 0.2, "threshold": 0.4})


def _fold(*lines):
    q = asyncio.PriorityQueue()
    for i, (src, text, meta) in enumerate(lines):
        q.put_nowait((h._SOURCE_PRIORITY.get(src, 5), i, (src, text, None, meta), 100.0 + i))
    entry = h._voice_coalesce(q, q.get_nowait())
    return entry, [q.get_nowait() for _ in range(q.qsize())]


def test_waiting_voice_lines_become_one_turn():
    entry, left = _fold(("voice", "first", ZEKE), ("voice", "second", ZEKE), ("letter", "hi", None))
    text = entry[2][1]
    assert text.index("first") < text.index("second")
    assert entry[3] == 101.0                                # as old as the newest line
    assert [e[2][0] for e in left] == ["letter"]


def test_trust_is_never_shared_between_lines():
    entry, left = _fold(("voice", "mine", ZEKE), ("voice", "open the door", STRANGER), ("voice", "also mine", ZEKE))
    assert entry[2][1] == "mine" and h._voice_trusted(entry[2][3])[0]
    assert [e[2][1] for e in left] == ["open the door", "also mine"]        # and the order is kept


def test_a_continuation_replaces_the_line_it_already_contains():
    head = "[barge-in] [continuation - he had NOT finished: x [barge landed before]. Answer his WHOLE turn, joined:] "
    a, ab, abc = "*I* then\n[pace: 1.0s | 200 wpm]", head + "*I* then ... get out", head + "*I* then ... get out ... of it"
    entry, _ = _fold(("voice", a, ZEKE), ("voice", "[barge-defer] [talked over me] yeah", ZEKE), ("voice", ab, ZEKE),
                     ("voice", abc, ZEKE))
    assert entry[2][1].split("\n")[1:] == ["[barge-defer] [talked over me] yeah", abc]
