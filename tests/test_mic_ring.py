"""duplex-1222: his words between two ears sessions must not be lost.

A fake tower mic (the real scripts/mic_source.py protocol on a localhost socket, wall-clock paced, with a
device-open delay) plays one continuous timeline. The REAL daemon commands run back to back the way
iris_body_host.voice_reader calls them, with the measured hand-off gap between them. Every "word" is a tone of
its own pitch, so the fake transcriber can say exactly which words reached a session."""
import json
import socket
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "voice"))
sys.path.insert(0, str(ROOT / "tests"))

core = pytest.importorskip("wren_voice_core")
import wren_voice_status  # noqa: E402
import test_bargein_tiered_daemon as tb  # noqa: E402

SR = 16000
WORD_S = 0.3
OPEN_S = 0.15          # the tower opens its audio device per connection (assumed; the real figure is unmeasured)
HANDOFF_S = 1.0        # mic shut after a listen, p50 of the live journal 11-04..11-20 (p90 2.06)


def timeline(starts, total_s):
    """Word k (tone 300 + 100k Hz) at starts[k], exact silence between."""
    x = np.zeros(int(total_s * SR), np.float32)
    t = np.arange(int(WORD_S * SR)) / SR
    for k, s in enumerate(starts):
        i = int(s * SR)
        x[i:i + t.size] = 0.2 * np.sin(2 * np.pi * (300 + 100 * k) * t)
    return x


def words_in(audio, n):
    """Indices of the words at least 2/3 present in audio."""
    out = []
    for k in range(n):
        hits = 0
        for i in range(0, audio.size - 799, 800):              # 50 ms windows: 20 Hz bins
            spec = np.abs(np.fft.rfft(audio[i:i + 800]))
            if spec.max() > 20 and int(spec.argmax()) == (300 + 100 * k) // 20:
                hits += 1
        if hits * 0.05 >= WORD_S * 2 / 3:
            out.append(k)
    return out


class Tower:
    """scripts/mic_source.py's protocol: JSON header line in, live float32 PCM out, one stream per connection."""

    def __init__(self, audio):
        self.audio, self.t0, self.connections = audio, time.time(), 0
        self.srv = socket.create_server(("127.0.0.1", 0))
        self.addr = "127.0.0.1:%d" % self.srv.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            self.connections += 1
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        try:
            json.loads(conn.makefile("rb").readline())
            time.sleep(OPEN_S)
            i = int((time.time() - self.t0) * SR)              # live: what was said before is gone
            while True:
                i += 320
                time.sleep(max(0.0, self.t0 + i / SR - time.time()))
                blk = self.audio[i - 320:i]
                conn.sendall(np.pad(blk, (0, 320 - blk.size)).astype("<f4").tobytes())
        except OSError:
            pass


@pytest.fixture
def rig(monkeypatch, tmp_path):
    urls, ctl = [], {}

    class _Resp:
        def read(self):
            return b"{}"

    monkeypatch.setattr(core, "DUPLEX_EPISODE_LOG", tmp_path / "ep.jsonl", raising=False)
    monkeypatch.setattr(core, "EOT_LOG", tmp_path / "eot.jsonl")
    monkeypatch.setattr(core._req, "urlopen", lambda u, timeout=0: (urls.append(u), _Resp())[1])
    monkeypatch.setattr(wren_voice_status, "read_control", lambda: dict(ctl))
    monkeypatch.setattr(core, "is_muted", lambda: bool(ctl.get("mic_muted")))
    for name, val in {"set_state": lambda *a, **k: None, "_speaker_end_silence": lambda: 0.6,
                      "_smart_extend_cfg": lambda: None, "_endpoint_incomplete": lambda a: False,
                      "_self_voice_score": lambda a, bar: None, "_voice_id_line": lambda a, v=None: "",
                      "_voice_id_verdict": lambda a, *_: {"status": "matched", "speaker": "zeke"},
                      "_save_utt_wav": lambda a, tag: None}.items():
        monkeypatch.setattr(core, name, val)
    monkeypatch.setattr(core.wren_pace, "analyze", lambda a, sr, t: ({}, ""))
    monkeypatch.setattr(core.wl, "append_transcript", lambda t: None)
    towers = []

    def start(starts, total_s, ring):
        ctl["ear_ring"] = ring
        tw = Tower(timeline(starts, total_s))
        towers.append(tw)
        monkeypatch.setattr(core._net_audio, "MIC_SOURCE", tw.addr)
        monkeypatch.setattr(core.wl, "_transcribe_array",
                            lambda a: " ".join(f"word{k}" for k in words_in(np.asarray(a), len(starts))))
        ctx = tb.Ctx()
        ctx.speaking = False
        return ctx, tw
    yield start, ctl
    for tw in towers:
        tw.srv.close()


def heard(*texts):
    return sorted({int(w[4:].strip(".,")) for t in texts for w in str(t).split() if w.startswith("word")})


def talk(ctx):
    """voice_reader's order: a listen, the hand-off, then the barge watch over my reply."""
    a = core.cmd_listen(ctx, {"timeout_seconds": 5})
    time.sleep(HANDOFF_S)
    b = core.cmd_bargein_watch(ctx, {"tiers": True, "cap_s": 6})
    return a, b


# he speaks, pauses 0.8 s (longer than the 0.6 s end-silence), and goes on while I am processing
PAUSE_THEN_ON = [0.8, 1.1, 1.4, 2.5, 2.8, 3.1, 3.4, 3.7, 4.0]


@pytest.mark.parametrize("ring", [False, True])
def test_words_said_during_the_hand_off(rig, ring):
    ctx, tw = rig[0](PAUSE_THEN_ON, 7.0, ring)
    a, b = talk(ctx)
    got = heard(a, b)
    if ring:
        assert got == list(range(9)), (a, b)
        assert b.startswith("[barge-in]") and tw.connections == 1
    else:
        assert not {3, 4, 5} & set(got), "the old path is deaf here - this is the bug the ring fixes"


def test_he_starts_as_the_watch_closes(rig):
    """My turn ends (hold drops) 60 ms into his first word: the next listen must still have it all."""
    ctx, _tw = rig[0]([1.5, 1.8, 2.1], 5.0, True)
    threading.Timer(1.56, lambda: setattr(ctx, "bargein_hold", False)).start()
    assert core.cmd_bargein_watch(ctx, {"tiers": True, "cap_s": 6}) == "[bargein_watch] no_barge"
    time.sleep(0.3)
    assert heard(core.cmd_listen(ctx, {"timeout_seconds": 5})) == [0, 1, 2]


def test_listen_skips_my_own_tail(rig):
    """Audio captured while my mouth played (no watch open) never starts a listen."""
    ctx, tw = rig[0]([0.8, 2.6], 5.0, True)
    with core._open_mic(ctx, "net", 512) as s:
        s.read(512)
    ctx.own_play = [["my line", tw.t0 + 0.7, tw.t0 + 1.2]]
    time.sleep(1.6)
    assert heard(core.cmd_listen(ctx, {"timeout_seconds": 5})) == [1]


def test_muted_audio_is_never_kept(rig):
    start, ctl = rig
    ctx, _tw = start([0.4, 0.8, 1.2], 5.0, True)
    with core._open_mic(ctx, "net", 512) as s:
        s.read(512)
    ctl["mic_muted"] = True
    time.sleep(1.6)
    ctl["mic_muted"] = False
    with core._open_mic(ctx, "net", 512) as s:
        assert not np.any(s.read(SR)[0])


def test_ring_closes_after_linger_reopens_and_reports_a_dead_source(rig):
    ctx, tw = rig[0]([], 9.0, True)
    with core._open_mic(ctx, "net", 512) as s:
        s.read(512)
    ctx.mic_ring._linger = 0.1
    time.sleep(0.4)
    assert not ctx.mic_ring._running
    with core._open_mic(ctx, "net", 512) as s:
        s.read(512)
    assert tw.connections == 2
    time.sleep(0.4)
    tw.srv.shutdown(socket.SHUT_RDWR)
    with pytest.raises(ConnectionError):
        with core._open_mic(ctx, "net", 512) as s:
            s.read(512)
