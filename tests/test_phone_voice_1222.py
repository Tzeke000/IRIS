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


# ---- a cut-in that stops mid-sentence is waited for, like any other sentence (the mouth is silent by then)
def test_a_barge_that_pauses_mid_sentence_is_one_turn(rig, monkeypatch):
    _urls, st = rig
    words = iter(["wait I then", "get out of the app"])
    monkeypatch.setattr(core.wl, "_transcribe_array", lambda a: next(words))
    probs = iter([0.01, 0.98])                       # the model's answers for "I then" and the finished sentence
    monkeypatch.setattr(core, "_smartturn_prob", lambda a: next(probs))
    monkeypatch.setattr(core, "_eot_log", lambda **k: None)
    monkeypatch.setattr(core, "_capture_utterance", lambda *a, **k: np.full(16000, 0.1, np.float32))
    st["script"] = speech(1600)
    out = core._cmd_bargein_watch_tiered(Ctx(), {"tiers": True}, None)
    assert out.startswith("[barge-in]") and out.endswith("wait I then get out of the app")


# ---- early end of turn: only after real speech and a real pause (his "Mm" or "I" is not a finished turn)
def _turn_end(monkeypatch, speech_s):
    n = {"i": 0}

    class Mic:
        t = 1.0

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, k):
            n["i"] += 1
            self.t = 1.0 + n["i"] * 0.1
            return np.full((k, 1), 0.1 if n["i"] <= speech_s * 10 else 0.0, np.float32), False
    monkeypatch.setattr(core, "_open_mic", lambda *a, **k: Mic())
    monkeypatch.setattr(core, "_trusted_mic_or_none", lambda c: "net")
    monkeypatch.setattr(core, "is_muted", lambda: False)
    monkeypatch.setattr(core, "set_state", lambda *a, **k: None)
    core._capture_utterance(Ctx(), 1e9, 20, early_finalize_fn=lambda a: True)
    return n["i"] * 0.1 - speech_s


def test_early_end_of_turn_needs_speech_and_a_pause(monkeypatch):
    assert _turn_end(monkeypatch, 3.0) == pytest.approx(core.EARLY_FINALIZE_MIN_SILENCE_S, abs=0.11)
    assert core.EARLY_FINALIZE_MIN_SILENCE_S == 0.7
    assert _turn_end(monkeypatch, 0.5) >= core.END_SILENCE_S


# ---- the phone voiceprint counts only for sound that really came through the paired phone
def test_phone_profile_only_for_phone_audio(monkeypatch, tmp_path):
    import wren_voiceid as v
    e = np.eye(256, dtype=np.float32)
    np.save(tmp_path / "zeke.npy", e[:1])
    np.save(tmp_path / "zeke@phone.npy", e[1:2])
    monkeypatch.setattr(v, "PROFILE_DIR", tmp_path)
    monkeypatch.setattr(v, "_PROFILES", None)
    monkeypatch.setattr(v, "_PROFILES_MTIME", -1.0)
    monkeypatch.setattr(v, "embed", lambda a: e[1])
    a = np.zeros(16000, np.float32)
    assert v.identify(a)["scores"] == {"zeke": 0.0}
    assert v.identify(a, phone=True) == {"best": "zeke", "score": 1.0, "scores": {"zeke": 1.0}, "n_profiles": 1}


def test_a_session_that_switched_mics_is_not_phone_audio(monkeypatch):
    import net_audio
    port = {"mic": 1}
    monkeypatch.setattr(net_audio, "phone_port", lambda kind: port[kind])
    monkeypatch.setattr(net_audio.socket, "socket", lambda *a: type("S", (), {
        k: (lambda self, *a, **kw: None) for k in ("setsockopt", "settimeout", "connect", "sendall", "close")})())
    monkeypatch.setattr(net_audio, "is_muted", lambda: False)
    s = net_audio.NetInputStream("h:1", 16000, 512).__enter__()
    assert s.phone_only
    port["mic"] = None
    s._switch()
    port["mic"] = 1
    s._switch()
    assert not s.phone_only


# ---- between his barge and the turn that answers it the gate opens for a moment: no plain listen may start there
def test_no_listen_opens_between_a_barge_and_its_turn(monkeypatch):
    calls = []

    def daemon(cmd, args=None, timeout=0):
        calls.append(cmd)
        if cmd == "bargein_watch" and calls.count(cmd) == 1:
            return json.dumps({"ok": True, "result": "[barge-in] [cut mid-sentence] wait"})
        time.sleep(0.05)
        return json.dumps({"ok": True, "result": "[bargein_watch] no_barge"})
    monkeypatch.setattr(h, "daemon_cmd", daemon)
    monkeypatch.setattr(h, "BARGEIN_ON", True)
    monkeypatch.setattr(h, "_voice_flag_says_off", lambda p: False)
    monkeypatch.setitem(h._INBOX, "barged", False)

    async def main():
        q, gate = asyncio.Queue(), asyncio.Event()          # closed: I am speaking
        reader = asyncio.create_task(h.voice_reader(q, asyncio.get_running_loop(), gate))
        await asyncio.wait_for(q.get(), 5)
        gate.set()                                          # that turn is over ...
        await asyncio.sleep(0.6)
        gate.clear()                                        # ... and his barge's turn begins
        await asyncio.sleep(0.5)
        reader.cancel()
    asyncio.run(main())
    assert "listen" not in calls and calls.count("bargein_watch") >= 2


# ---- the reading that vanished (12-22 lunch): x4 gain put the room over CONTINUE_PEAK, so no pause ever ended his turn,
# ---- and muting threw the whole 109 s away
def _phone_capture(monkeypatch, frames, phone=True):
    n = {"i": 0}

    class Mic:
        t, phone_only = 1.0, phone

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, k):
            if n["i"] == len(frames):
                raise ConnectionError("phone muted, and the desk mic is muted too")
            n["i"] += 1
            self.t += 0.1
            return np.full((k, 1), frames[n["i"] - 1], np.float32), False
    monkeypatch.setattr(core, "_open_mic", lambda *a, **k: Mic())
    monkeypatch.setattr(core, "_trusted_mic_or_none", lambda c: "net")
    monkeypatch.setattr(core, "is_muted", lambda: False)
    monkeypatch.setattr(core, "set_state", lambda *a, **k: None)
    return core._capture_utterance(Ctx(), 1e9, 300), n["i"]


@pytest.mark.parametrize("room", [0.004, 0.016, 0.03])
def test_a_pause_ends_his_turn_in_a_loud_room(monkeypatch, room):
    audio, read = _phone_capture(monkeypatch, [room] * 10 + [0.15] * 30 + [room] * 60)
    assert audio is not None and read <= 10 + 30 + 13


def test_muting_mid_sentence_keeps_what_he_said(monkeypatch):
    audio, _ = _phone_capture(monkeypatch, [0.004] * 10 + [0.15] * 30)
    assert audio.size >= 30 * 1600
    with pytest.raises(ConnectionError):                       # nothing said yet: still an error, as before
        _phone_capture(monkeypatch, [0.004] * 10)


def test_the_desk_mic_keeps_its_fixed_levels(monkeypatch):
    _, read = _phone_capture(monkeypatch, [0.016] * 10 + [0.15] * 30 + [0.016] * 60, phone=False)
    assert read == 100


# ---- 12-22 lunch, the next minute: with the mic open and nobody talking, room noise became "you" turns and I hummed at it
@pytest.mark.parametrize("prob,phone,dropped", [
    (0.2, True, True),        # his room, nobody talking
    (0.9, True, False),       # him
    (0.2, False, False)])     # the desk mic is as it was
def test_room_noise_on_the_phone_is_not_a_turn(monkeypatch, prob, phone, dropped):
    ctx, went_on = Ctx(), []
    ctx.speaking, ctx.call_warm = False, False

    class Vad:
        def reset_states(self):
            pass

        def __call__(self, x, sr):
            return prob

    def capture(c, *a, **k):
        c.utt_phone = phone
        return np.full(16000, 0.03, np.float32)
    ctx.vad_model = Vad()
    monkeypatch.setattr(core, "_capture_utterance", capture)
    monkeypatch.setattr(core, "set_state", lambda *a, **k: went_on.append(a))
    monkeypatch.setattr(core.wl, "_transcribe_array", lambda a: (_ for _ in ()).throw(RuntimeError("got to whisper")))
    out = core._cmd_listen_impl(ctx, {"timeout_seconds": 5, "end_silence_seconds": 1.1})
    assert out.startswith("[voice_listen] no voice" if dropped else "[voice_listen] transcription error")
    assert (("thinking", "heard you") in went_on) is not dropped


# ---- the switch he asked for: hear the background when he wants, by name
def test_sounds_are_named_only_with_the_switch_on_and_told_once(monkeypatch, tmp_path):
    import sound_names
    import wren_voice_status
    on = {}
    monkeypatch.setattr(wren_voice_status, "read_control", lambda: on)
    monkeypatch.setattr(core, "SOUNDS_FILE", tmp_path / "sounds.json")
    monkeypatch.setattr(sound_names, "name", lambda a: "Dog")
    core._heard_sound(None)
    assert core._sounds() == []
    on["hear_sounds"] = True
    core._heard_sound(None)
    core._heard_sound(None)
    ctx = Ctx()
    assert core._sounds_line(ctx) == "[sounds around him before this: Dog x2]"
    assert core._sounds_line(ctx) == ""


@pytest.mark.skipif(not Path("/data/models/ced_small/model.int8.onnx").exists(), reason="the model is on the server only")
def test_hiss_and_silence_get_no_name():
    import sound_names
    assert sound_names.name(np.zeros(16000, np.float32)) is None
    assert sound_names.name(np.random.default_rng(0).normal(0, 0.01, 32000)) is None
