"""wren_voice_core._cmd_bargein_watch_tiered end to end with a fake mic / VAD / whisper / mouth.

Proves the daemon wiring of the tiers: a backchannel never stops my mouth, real speech pauses
then barges with the usual cut marker, my own echo is resumed, an unverified speaker is deferred
(no /stop, '[barge-defer]'), and the binary watch is untouched unless the host asks for tiers."""
import queue
import sys
import threading
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "voice"))

core = pytest.importorskip("wren_voice_core")
import wren_voice_status  # noqa: E402

LOUD = np.full(512, 0.1, np.float32)
QUIET = np.zeros(512, np.float32)


class _Prob:
    def __init__(self, v):
        self._v = v

    def item(self):
        return self._v


class FakeVAD:
    def __call__(self, t, sr):
        return _Prob(0.95 if float(t.abs().mean()) > 0.05 else 0.02)

    def reset_states(self):
        pass


class FakeMic:
    def __init__(self, script):
        self._it = iter(script)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n):
        try:
            c = next(self._it)
        except StopIteration:
            c = QUIET
        return c.reshape(-1, 1), False


class Ctx:
    def __init__(self):
        self.vad_lock = threading.Lock()
        self.vad_model = FakeVAD()
        self.mic_lock = threading.RLock()
        self.bargein_hold = True
        self.bargein_fired = False
        self.server_url = "http://mouth.test"
        self.play_queue = queue.Queue()
        self.play_queue.put("Sentence two.")
        self.now_playing = "Sentence one, half said."
        self.played_chunks = []
        self.speaking = True


@pytest.fixture
def rig(monkeypatch, tmp_path):
    urls = []
    # never append test episodes to the LIVE duplex scoreboard (state/health/duplex_episodes.jsonl)
    monkeypatch.setattr(core, "DUPLEX_EPISODE_LOG", tmp_path / "duplex_episodes.jsonl", raising=False)
    monkeypatch.setattr(core, "EOT_LOG", tmp_path / "eot_decisions.jsonl")
    monkeypatch.setattr(core, "_smartturn_prob", lambda a: None)      # the real model judges real speech, not a constant
    state = {"script": [], "heard": "", "self": None, "verdict": {"status": "skipped"}}

    class _Resp:
        def read(self):
            return b"ok"

    monkeypatch.setattr(core._req, "urlopen", lambda u, timeout=0: (urls.append(u.split("mouth.test")[1]), _Resp())[1])
    monkeypatch.setattr(core, "is_muted", lambda: False)
    monkeypatch.setattr(wren_voice_status, "read_control", lambda: {})
    monkeypatch.setattr(core, "_trusted_mic_or_none", lambda ctx: "net")
    monkeypatch.setattr(core._net_audio, "open_mic", lambda sd, sr, idx, bs: FakeMic(state["script"]))
    monkeypatch.setattr(core.wl, "_transcribe_array", lambda a: state["heard"])
    monkeypatch.setattr(core.wl, "append_transcript", lambda t: None)
    monkeypatch.setattr(core, "_self_voice_score", lambda a, bar: state["self"])
    monkeypatch.setattr(core, "_voice_id_verdict", lambda a, *_: state["verdict"])
    monkeypatch.setattr(core, "_voice_id_line", lambda a, v=None: "")
    monkeypatch.setattr(core, "_save_utt_wav", lambda a, tag: None)
    monkeypatch.setattr(core, "set_state", lambda *a, **k: None)
    return urls, state


def speech(ms):
    return [LOUD] * int(ms / 32) + [QUIET] * 25


def test_backchannel_is_an_ack_and_never_stops_the_mouth(rig):
    urls, st = rig
    st["script"], st["heard"] = speech(450), "Mm-hmm."
    ctx = Ctx()
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True}, None)
    assert out == "[bargein_watch] ack: Mm-hmm."
    assert "/stop" not in urls and urls[0].startswith("/duck?db=-12") and urls[-1].startswith("/duck?db=0")
    assert ctx.play_queue.qsize() == 1 and not ctx.bargein_fired


def test_real_speech_barges_with_cut_marker(rig):
    urls, st = rig
    st["script"], st["heard"] = speech(1600), "no use the other render"
    ctx = Ctx()
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True}, None)
    assert out.startswith("[barge-in] [cut mid-sentence at: \"Sentence one, half said.\"")
    assert out.endswith("no use the other render")
    assert "/stop" in urls and ctx.bargein_fired


def test_own_echo_holds_then_resumes_from_the_cursor(rig):
    # 11-15 voicefix: a mouth with /hold - the echo HOLDs my line at the cursor and the final UNHOLDs it
    # (continue mid-word); nothing is /stopped or re-queued
    urls, st = rig
    st["script"], st["heard"], st["self"] = speech(900), "so let me show you", 0.83
    ctx = Ctx()
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True}, None)
    assert out.startswith("[bargein_watch] self_voice_dropped")
    assert "/stop" not in urls and any(u.startswith("/hold") for u in urls) and urls[-1] == "/unhold"
    q = [ctx.play_queue.get_nowait() for _ in range(ctx.play_queue.qsize())]
    assert q == ["Sentence two."] and not ctx.bargein_fired


def _old_mouth(monkeypatch, urls):
    """A mouth without /hold (StyleTTS2 / pre-11-15 Fish): /hold and /cursor 404."""
    class _Resp:
        def read(self):
            return b"ok"

    def _open(u, timeout=0):
        path = u.split("mouth.test")[1]
        if path.startswith("/hold") or path.startswith("/cursor"):
            raise OSError("404")
        urls.append(path)
        return _Resp()
    monkeypatch.setattr(core._req, "urlopen", _open)


def test_own_echo_pauses_then_resumes_the_reply_on_an_old_mouth(rig, monkeypatch):
    urls, st = rig
    _old_mouth(monkeypatch, urls)
    st["script"], st["heard"], st["self"] = speech(900), "so let me show you", 0.83
    ctx = Ctx()
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True}, None)
    assert out.startswith("[bargein_watch] self_voice_dropped")
    assert "/stop" in urls
    q = [ctx.play_queue.get_nowait() for _ in range(ctx.play_queue.qsize())]
    assert q == ["Sentence one, half said.", "Sentence two."] and not ctx.bargein_fired


def test_cut_marker_reports_what_he_heard(rig, monkeypatch):
    # 11-15 voicefix: the mouth's /cursor -> the barge marker says which words of the cut line he heard
    urls, st = rig

    class _R:
        def __init__(self, b):
            self._b = b

        def read(self):
            return self._b

    def _open(u, timeout=0):
        path = u.split("mouth.test")[1]
        urls.append(path)
        if path == "/cursor":
            return _R(b'{"heard": "Sentence one,", "unheard": "half said.", "played_s": 0.6}')
        return _R(b"ok")
    monkeypatch.setattr(core._req, "urlopen", _open)
    st["script"], st["heard"] = speech(1600), "no use the other render"
    ctx = Ctx()
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True}, None)
    assert out.startswith('[barge-in] [cut mid-sentence at: "Sentence one, half said." | 0 sentence(s) fully heard, 1 never played]')
    assert '[of that line he heard: "Sentence one," - NOT heard: "half said."]' in out
    assert urls.index("/cursor") < urls.index("/stop")


def test_unverified_speaker_is_deferred_not_barged(rig):
    urls, st = rig
    st["script"], st["heard"] = speech(2000), "is this the AI everyone talks about"
    st["verdict"] = {"status": "unknown", "speaker": "unknown", "score": 0.2}
    ctx = Ctx()
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True}, None)
    # the verdict needs the whole utterance: 2 s of speech paused me, the final verdict resumed me
    assert out.startswith("[barge-defer] [talked over me; I paused, then resumed my reply]")
    assert "/stop" in urls and not ctx.bargein_fired and ctx.play_queue.qsize() == 2


def test_short_unverified_overlap_only_ducks(rig):
    urls, st = rig
    st["script"], st["heard"] = speech(500), "hello there"
    st["verdict"] = {"status": "unknown", "speaker": "unknown", "score": 0.2}
    ctx = Ctx()
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True}, None)
    assert out.startswith("[barge-defer] [talked over me; my reply kept playing]")
    assert "/stop" not in urls and ctx.play_queue.qsize() == 1


def test_cough_resumes(rig):
    urls, st = rig
    st["script"], st["heard"] = speech(800), ""
    ctx = Ctx()
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True}, None)
    assert out == "[bargein_watch] interrupted (unclear)"
    assert ctx.play_queue.qsize() == 1 and not ctx.bargein_fired      # held + unheld: nothing re-queued
    assert "/stop" not in urls and urls[-1] == "/unhold"


def test_cough_resumes_on_an_old_mouth(rig, monkeypatch):
    urls, st = rig
    _old_mouth(monkeypatch, urls)
    st["script"], st["heard"] = speech(800), ""
    ctx = Ctx()
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True}, None)
    assert out == "[bargein_watch] interrupted (unclear)"
    assert ctx.play_queue.qsize() == 2 and not ctx.bargein_fired


def test_binary_watch_is_default(monkeypatch):
    monkeypatch.setattr(core, "_cmd_bargein_watch_impl", lambda ctx, args, live: "BINARY")
    monkeypatch.setattr(core, "_cmd_bargein_watch_tiered", lambda ctx, args, live: "TIERED")
    monkeypatch.setattr(core, "_new_live", lambda *a, **k: None)
    monkeypatch.setattr(wren_voice_status, "read_control", lambda: {})
    assert core.cmd_bargein_watch(object(), {}) == "BINARY"
    assert core.cmd_bargein_watch(object(), {"tiers": True}) == "TIERED"
    monkeypatch.setattr(wren_voice_status, "read_control", lambda: {"duplex_tiers": False})
    assert core.cmd_bargein_watch(object(), {"tiers": True}) == "BINARY"


# ------------------------------------------------------------------ keep rules (Zeke 11-02, a cold)

ZEKE_COLD = np.full(512, 0.012, np.float32)     # his measured p50 capture rms 11-02 (< the 0.02 floor)


class SoftVAD(FakeVAD):
    def __call__(self, t, sr):
        return _Prob(0.95 if float(t.abs().mean()) > 0.003 else 0.02)


def test_faint_voiced_speech_during_playback_is_a_deferred_turn(rig):
    urls, st = rig
    st["script"], st["heard"] = [ZEKE_COLD] * 15 + [QUIET] * 25, "No, no hints, no hints."
    st["verdict"] = {"status": "matched", "speaker": "zeke", "score": 0.7}
    ctx = Ctx()
    ctx.vad_model = SoftVAD()
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True}, None)
    assert out.startswith("[barge-defer] [said quietly while I was talking; my reply kept playing]")
    assert out.endswith("No, no hints, no hints.")
    # the floor decided "don't interrupt": no stop, no duck, reply untouched
    assert "/stop" not in urls and not any(u.startswith("/duck?db=-") for u in urls)
    assert ctx.play_queue.qsize() == 1 and not ctx.bargein_fired


def test_hot_lowered_floor_reaches_the_classifier(rig, monkeypatch):
    urls, st = rig
    monkeypatch.setattr(wren_voice_status, "read_control", lambda: {"bargein_min_rms": 0.008})
    st["script"], st["heard"] = [ZEKE_COLD] * 60 + [QUIET] * 25, "hold on I want to change the plan here"
    st["verdict"] = {"status": "matched", "speaker": "zeke", "score": 0.7}
    ctx = Ctx()
    ctx.vad_model = SoftVAD()
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True}, None)
    assert out.startswith("[barge-in]") and "/stop" in urls     # 0.012 > 0.008: he CAN cut me now


def test_fizzled_onset_is_a_deferred_turn(rig):
    urls, st = rig
    st["script"], st["heard"] = [LOUD] * 5 + [QUIET] * 25, "No."
    ctx = Ctx()
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True}, None)
    assert out.startswith("[barge-defer] [said quietly while I was talking") and out.endswith("No.")
    assert "/stop" not in urls and ctx.play_queue.qsize() == 1


def test_fizzled_phantom_and_empty_are_not_turns(rig):
    urls, st = rig
    st["script"], st["heard"] = [LOUD] * 5 + [QUIET] * 25, ""
    assert core._cmd_bargein_watch_tiered(Ctx(), {"tiers": True}, None) == "[bargein_watch] no_barge"
    quiet = np.full(512, 0.001, np.float32)
    st["script"], st["heard"] = [quiet] * 5 + [QUIET] * 2, "Thank you."
    ctx = Ctx()

    class TinyVAD(FakeVAD):
        def __call__(self, t, sr):
            return _Prob(0.95 if float(t.abs().mean()) > 0.0005 else 0.02)
    ctx.vad_model = TinyVAD()
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True}, None)
    assert out == "[bargein_watch] no_barge"         # whisper's near-silence 'Thank you.' is a phantom


def test_muted_kept_episode_is_dropped(rig, monkeypatch):
    urls, st = rig
    st["script"], st["heard"] = [LOUD] * 5 + [QUIET] * 25, "No."
    mute = iter([False] + [True] * 10)
    monkeypatch.setattr(core, "is_muted", lambda: next(mute))
    assert core._cmd_bargein_watch_tiered(Ctx(), {"tiers": True}, None) == "[bargein_watch] no_barge"


def test_yes_after_my_question_is_his_answer(rig):
    urls, st = rig
    st["script"], st["heard"] = speech(450), "Yes."
    st["verdict"] = {"status": "matched", "speaker": "zeke", "score": 0.7}
    ctx = Ctx()
    ctx.now_playing = "Is it bigger than a breadbox?"
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True}, None)
    assert out.startswith("[barge-defer] [said while I was still talking, right after I asked a question")
    assert out.endswith("Yes.") and "/stop" not in urls and not ctx.bargein_fired


def test_no_after_host_flagged_question_is_a_turn_not_a_cut(rig):
    urls, st = rig
    st["script"], st["heard"] = speech(450), "No."
    ctx = Ctx()
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True, "question": True}, None)
    assert out.startswith("[barge-defer]") and out.endswith("No.") and "/stop" not in urls


def test_mm_hm_mid_sentence_is_still_an_ack_with_speaker(rig):
    urls, st = rig
    st["script"], st["heard"] = speech(450), "Mm-hmm."
    st["verdict"] = {"status": "matched", "speaker": "zeke", "score": 0.7}
    out = core._cmd_bargein_watch_tiered(Ctx(), {"tiers": True, "structured": True}, None)
    assert out["text"] == "[bargein_watch] ack: Mm-hmm." and out["speaker"] == "zeke"


def test_self_voice_kept_episode_still_dropped(rig):
    urls, st = rig
    st["script"], st["heard"], st["self"] = [LOUD] * 5 + [QUIET] * 25, "bigger than a breadbox", 0.9
    ctx = Ctx()
    ctx.now_playing = "Is it bigger than a breadbox?"
    out = core._cmd_bargein_watch_tiered(ctx, {"tiers": True}, None)
    assert out.startswith("[bargein_watch] self_voice_dropped")


def test_episode_log_has_the_voicefix_timeline(rig, monkeypatch, tmp_path):
    import json
    urls, st = rig
    log = tmp_path / "ep.jsonl"
    monkeypatch.setattr(core, "DUPLEX_EPISODE_LOG", log)

    class _R:
        def __init__(self, b):
            self._b = b

        def read(self):
            return self._b
    monkeypatch.setattr(core._req, "urlopen", lambda u, timeout=0: _R(
        b'{"held": true, "ttl_s": 4.0, "lead_ms": 180}' if "/hold" in u else b"ok"))
    st["script"], st["heard"] = speech(1600), "no use the other render"
    core._cmd_bargein_watch_tiered(Ctx(), {"tiers": True}, None)
    rec = json.loads(log.read_text().splitlines()[-1])
    assert rec["tier"] == "BARGE" and rec["hold_ms"] is not None and rec["hold_rule"] == "voice"
    assert rec["mouth_lead_ms"] == 180 and rec["audible_ms"] == round(rec["hold_ms"] + 240.0, 1)
    assert rec["cut_ms"] is not None and rec["cut_ms"] >= rec["hold_ms"] and rec["final_ms"] >= rec["cut_ms"]
    assert rec["yield_ms"] == rec["hold_ms"]
