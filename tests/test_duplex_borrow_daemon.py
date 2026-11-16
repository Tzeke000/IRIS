"""Daemon wiring of duplex borrows #1/#3 + the #6 episode log (11-15): wren_voice_core with a fake
mic / VAD / whisper / mouth (rig from test_bargein_tiered_daemon). No audio device, no model."""
import collections
import json
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "voice"))
sys.path.insert(0, str(ROOT / "tests"))

core = pytest.importorskip("wren_voice_core")
pytest.importorskip("torch")   # the watch imports torch on its first call (~2 s): do it now, or the
# "playing NOW" timestamps below age out of the echo window before the episode even starts
from test_bargein_tiered_daemon import QUIET, Ctx, rig, speech  # noqa: E402,F401

MINE = "the lighthouse on the north cliff was built in eighteen twelve and it still works"


class FakeLive:
    """The barge path's live-words object: its last_text is the classifier's partial.
    on_first_feed runs at the episode onset (the pre-roll is tapped then) - tests time my played
    words from THAT moment, so a slow first call (torch import) can't age them out of the window."""
    def __init__(self, text, on_first_feed=None):
        self.last_text = text
        self._first = on_first_feed

    def feed(self, c):
        if self._first is not None:
            f, self._first = self._first, None
            f()

    def publish(self, t):
        pass

    def stop(self):
        pass


def _episodes(path):
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def test_echo_partials_never_stop_the_mouth(rig, monkeypatch):
    urls, st = rig
    # 1 s of quiet first = the live pre-roll (the captured audio starts ~1 s before the onset)
    st["script"], st["heard"] = [QUIET] * 31 + speech(1600), "the lighthouse on the north cliff"
    ctx = Ctx()
    ctx.own_play = collections.deque()
    playing_now = lambda: ctx.own_play.append([MINE, time.time() - 1.5, None])   # noqa: E731
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True},
                                         FakeLive("the lighthouse on the north cliff", playing_now))
    assert out.startswith("[bargein_watch] self_echo_dropped")
    assert "/stop" not in urls and not ctx.bargein_fired
    assert not out.startswith("[barge-in]") and not out.startswith("[barge-defer]")
    ep = _episodes(core.DUPLEX_EPISODE_LOG)[-1]
    assert ep["tier"] == "NONE" and ep["yield_ms"] is None and ep["echo_dropped"] >= 6
    assert ep["false_yield"] is False and "words" in ep and "heard" not in ep   # counts only


def test_same_echo_without_the_gate_barges(rig, monkeypatch):
    """Control: tier_self_echo=0 -> the old behaviour (my echo is 'taking the floor')."""
    urls, st = rig
    import wren_voice_status
    monkeypatch.setattr(wren_voice_status, "read_control", lambda: {"tier_self_echo": 0})
    st["script"], st["heard"] = [QUIET] * 31 + speech(1600), "the lighthouse on the north cliff"
    ctx = Ctx()
    ctx.own_play = collections.deque()
    playing_now = lambda: ctx.own_play.append([MINE, time.time() - 1.5, None])   # noqa: E731
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True},
                                         FakeLive("the lighthouse on the north cliff", playing_now))
    assert "/stop" in urls and out.startswith("[barge-in]")


def test_two_words_stop_the_mouth_at_once_and_log_the_rule(rig):
    urls, st = rig
    st["script"], st["heard"] = speech(1600), "not that one please"
    ctx = Ctx()
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True}, FakeLive("not that"))
    assert out.startswith("[barge-in]") and "/stop" in urls
    ep = _episodes(core.DUPLEX_EPISODE_LOG)[-1]
    assert ep["yield_rule"] == "words" and ep["yield_words"] == 2
    assert ep["yield_ms"] is not None and ep["yield_ms"] < 500 and ep["false_yield"] is False


def test_duration_rule_still_logged_without_words(rig):
    urls, st = rig
    st["script"], st["heard"] = speech(1600), "no use the other render"
    ctx = Ctx()
    core._cmd_bargein_watch_tiered(ctx, {"tiers": True}, None)
    ep = _episodes(core.DUPLEX_EPISODE_LOG)[-1]
    assert ep["tier"] == "BARGE" and ep["yield_rule"] in ("speech", "taking the floor")


def test_false_yield_is_counted(rig):
    """Partial misheard as two words -> paused; the final is 'Mm-hmm.' -> resumed = a false yield."""
    urls, st = rig
    st["script"], st["heard"] = speech(450), "Mm-hmm."
    ctx = Ctx()
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True}, FakeLive("I'm in"))
    assert out.startswith("[bargein_watch] ack")
    ep = _episodes(core.DUPLEX_EPISODE_LOG)[-1]
    assert ep["tier"] == "ACK" and ep["false_yield"] is True and ep["yield_rule"] == "words"


def test_play_one_records_my_words_with_mouth_timing(monkeypatch):
    class C:
        bargein_fired = False
        played_chunks = []
    ctx = C()
    t0 = time.time()
    monkeypatch.setattr(core, "_post_speak", lambda ctx, t, e, i: "reply in 0.01s first-audio 0.002s chunks=1")
    core.play_one(ctx, "Hello there, Zeke.")
    rec = list(ctx.own_play)[-1]
    assert rec[0] == "Hello there, Zeke." and rec[1] >= t0 and rec[2] is not None and rec[2] >= rec[1]
    words = core._own_words_for(ctx, t0)
    assert words == ["hello", "there", "zeke"]


def test_play_one_cut_chunk_has_open_end(monkeypatch):
    class C:
        bargein_fired = False
        played_chunks = []
    ctx = C()

    def _speak(c, t, e, i):
        c.bargein_fired = True           # a barge cut it mid-play
        return "stopped"
    monkeypatch.setattr(core, "_post_speak", _speak)
    core.play_one(ctx, "one two three four five six seven eight")
    rec = list(ctx.own_play)[-1]
    assert rec[2] is None
    # words timed at the (fast) speaking rate from the start, + look-ahead: early ones in, the tail out
    got = core._own_words_for(ctx, rec[1], rec[1] + 0.3)
    assert got[:2] == ["one", "two"] and "eight" not in got


def test_words_played_long_before_the_episode_are_not_subtracted(rig):
    """He quotes something I said 10 s ago: outside the echo window, so it is HIS turn."""
    urls, st = rig
    st["script"], st["heard"] = [QUIET] * 31 + speech(1600), "the lighthouse on the north cliff"
    ctx = Ctx()
    ctx.own_play = collections.deque([[MINE, time.time() - 10.0, time.time() - 6.0]])
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True}, FakeLive("the lighthouse on the north cliff"))
    assert "/stop" in urls and out.startswith("[barge-in]")
