"""The tower's sink (the orb app) goes away while I'm mid-reply. Real speak_progressive + real TCP sink stream, fake engine."""
import importlib
import socket
import sys
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest

pytest.importorskip("torch")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "voice"))


@pytest.fixture
def mouth(monkeypatch, tmp_path):
    ls = socket.socket()
    ls.bind(("127.0.0.1", 0))
    ls.listen(4)
    monkeypatch.setenv("IRIS_AUDIO_SINK", f"127.0.0.1:{ls.getsockname()[1]}")
    for n in ("", ".content_sequence", ".conversation", ".tokenizer", ".models", ".models.text2semantic",
              ".models.text2semantic.llama", ".models.text2semantic.inference", ".models.dac", ".models.dac.inference"):
        monkeypatch.setitem(sys.modules, "fish_speech" + n, MagicMock())   # the model itself is not under test
    sys.modules.pop("wren_fish_server", None)
    m = importlib.import_module("wren_fish_server")
    monkeypatch.setattr(m, "_PACER", None)
    for n in ("set_state", "set_amplitude", "_emit_amp"):
        monkeypatch.setattr(m, n, lambda *a, **k: None)
    m.synthed = 0

    def synth(chunk, history, emit, flush_at, first_in_utt, should_stop=None):
        m.synthed += 1
        emit(np.zeros(4410, np.float32))
        info = dict.fromkeys(("synth_s", "prefill_s", "steps_s", "codec_s", "frames", "prompt_tokens", "prefilled",
                              "hit_end", "rtf", "flushes"), 0)
        return None, {**info, "stopped": False, "audio_s": 0.1}
    monkeypatch.setattr(m.ENGINE, "synth_chunk_streaming", synth)
    yield m, ls
    sys.modules.pop("wren_fish_server", None)


def _hang_up_after(ls, nbytes):
    """Accept the mouth, take a little audio, then vanish (listener too: the app is closed)."""
    c, _ = ls.accept()
    got = 0
    while got < nbytes:
        got += len(c.recv(4096))
    ls.close()
    c.close()


def test_sink_lost_mid_reply_stops_the_line_and_says_so(mouth):
    m, ls = mouth
    threading.Thread(target=_hang_up_after, args=(ls, 20000), daemon=True).start()
    text = " ".join(f"This is sentence number {i} of a long reply." for i in range(300))
    out = {}

    def say():
        try:
            out["r"] = m.speak_progressive(text)
        except Exception as e:  # noqa: BLE001
            out["e"] = e
    t = threading.Thread(target=say, daemon=True)
    t.start()
    t.join(20)
    assert not t.is_alive()
    time.sleep(1.0)
    free = threading.Event()
    m._GPU.submit(free.set)
    assert free.wait(3), f"the only GPU thread is stuck behind the dead line (chunks made: {m.synthed})"
    assert "e" in out or out["r"].get("sink_lost"), "a cut-off line was reported as spoken"
