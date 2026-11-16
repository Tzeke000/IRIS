"""11-15 voicefix, mouth side: the resumable HOLD keeps the playback cursor (no sample lost, none repeated),
expires on its own, and the write pacer bounds how far the mouth runs ahead of the speaker.
The Fish wiring test runs only where the fish venv exists (it imports the real server, CPU, dry-run)."""
import os
import subprocess
import sys
import threading
import time

import numpy as np
import pytest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "voice"))
import iris_duplex_watch as W  # noqa: E402

SR = 44100


def _play(h, sig, block=2205, hold_at=None, release_after_blocks=3, now=None):
    """Drive MouthHold like the writer. Returns (played samples concatenated, waits)."""
    out, waits, i, nb = [], 0, 0, 0
    while i < len(sig):
        blk = sig[i:i + block]
        i += block
        nb += 1
        if hold_at is not None and nb == hold_at:
            h.set(4.0)
        while blk is not None and blk.size:
            o, rest = h.shape(blk)
            out.append(o)
            if rest is None:
                break
            waits += 1
            assert h.waiting()
            for _ in range(release_after_blocks):
                pass
            h.release()
            blk = rest
    return np.concatenate(out), waits


def test_hold_keeps_the_cursor_exactly():
    sig = np.ones(SR, np.float32)
    h = W.MouthHold(SR, fade_ms=60, up_ms=40)
    played, waits = _play(h, sig, hold_at=5)
    assert waits == 1
    assert played.size == sig.size, "a hold must neither drop nor repeat samples"
    # the line ramps down to silence, then back up and continues at full level
    k = 4 * 2205
    assert played[k] < 1.0 and played[k + int(0.059 * SR)] < 0.05
    assert np.allclose(played[-1000:], 1.0)


def test_hold_mid_ramp_up_and_repeat_holds():
    h = W.MouthHold(SR, fade_ms=60, up_ms=40)
    sig = np.ones(3 * SR, np.float32)
    out, i, holds = [], 0, 0
    while i < sig.size:
        blk = sig[i:i + 2205]
        i += 2205
        if i in (5 * 2205, 7 * 2205, 30 * 2205):
            h.set(2.0)
        while blk.size:
            o, rest = h.shape(blk)
            out.append(o)
            if rest is None:
                break
            holds += 1
            h.release()
            blk = rest
    assert sum(x.size for x in out) == sig.size and holds == 3


def test_hold_expires_on_its_own():
    h = W.MouthHold(SR)
    h.set(1.0, now=100.0)
    assert h.active(now=100.5)
    assert not h.active(now=101.1) and h.expired == 1
    h.set(99, now=0.0)
    assert not h.active(now=10.1), "ttl is capped at max_ttl_s (10 s)"


def test_pacer_bounds_the_lead():
    t = [0.0]
    pacer = W.WritePacer(SR, 0.25, clock=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + s))
    for _ in range(200):                  # 200 x 50 ms = 10 s of audio written as fast as possible
        pacer.before(2205)
        pacer.after(2205)
        assert pacer.lead() <= 0.25 + 2205 / SR + 1e-9
    assert abs(t[0] - (10.0 - 0.25 - 2205 / SR)) < 0.06, "writes now track real time"


def test_pacer_off_and_underrun():
    t = [0.0]
    off = W.WritePacer(SR, 0.0, clock=lambda: t[0], sleep=lambda s: (_ for _ in ()).throw(AssertionError))
    for _ in range(50):
        off.before(2205)
        off.after(2205)
    on = W.WritePacer(SR, 0.25, clock=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + s))
    on.before(2205)
    on.after(2205)
    t[0] += 5.0                            # synth stalled 5 s: the clock restarts, no burst of sleeps owed
    assert on.before(2205) == 0.0 and on.lead() == 0.0


FISH_PY = os.path.expanduser("~/voice_lab/fish/venv/bin/python")


@pytest.mark.skipif(not os.path.exists(FISH_PY), reason="fish venv not on this box")
def test_fish_writer_holds_at_the_cursor_and_unholds():
    code = r'''
import os, sys, threading, time, json
import numpy as np
sys.path.insert(0, os.path.join(sys.argv[1], "voice"))
import wren_fish_server as F
class S:
    def __init__(s): s.got = []
    def write(s, b): s.got.append(np.array(b))
st = S()
sig = np.ones(F.SAMPLE_RATE // 2, np.float32)   # 0.5 s
F._PACER.ahead = 0.0                              # no real-time pacing in the test
F._STOP.clear()
def hold_then_release():
    time.sleep(0.0)
F._HOLD.set(2.0, playing=False)                   # held BEFORE the line starts: nothing may play
res = {}
def writer():
    res["ok"] = F._write_stream(st, sig)
th = threading.Thread(target=writer); th.start()
time.sleep(0.3)
before = sum(b.size for b in st.got)
F._HOLD.release()
th.join(5)
after = sum(b.size for b in st.got)
# a hold, then /stop: the line ends hard, the hold is cleared for the next line
F._HOLD.set(2.0)
res2 = {}
th2 = threading.Thread(target=lambda: res2.__setitem__("ok", F._write_stream(st, sig))); th2.start()
time.sleep(0.2)
r = F._request_stop(None)
th2.join(5)
print(json.dumps({"ok": res["ok"], "before": before, "after": after, "n": int(sig.size),
                  "stop_reply": r, "ok2": res2["ok"], "held_after_stop": F._HOLD.held}))
'''
    env = dict(os.environ, IRIS_MOUTH_DRYRUN="1", CUDA_VISIBLE_DEVICES="", FISH_HUSH_FADE_MS="400")
    p = subprocess.run([FISH_PY, "-c", code, ROOT], capture_output=True, text=True, timeout=240, env=env,
                       cwd=os.path.join(ROOT, "voice"))
    line = [ln for ln in p.stdout.splitlines() if ln.startswith("{")]
    assert line, p.stdout[-2000:] + p.stderr[-2000:]
    import json
    r = json.loads(line[-1])
    assert r["before"] == 0, "held before the line: no sample may play"
    assert r["ok"] and r["after"] == r["n"], "unhold plays the whole line from the cursor"
    assert r["stop_reply"] == "stopping", "a stop while held is a plain cut (already silent), not a fade"
    assert r["ok2"] is False and r["held_after_stop"] is False


def test_line_cursor_maps_played_samples_to_words():
    c = W.LineCursor(SR)
    c.reset("[warm, friendly] One two three four. Five six.")
    c.add(0, "[warm, friendly] One two three four.", SR)       # 1 s
    c.add(1, "Five six.", SR // 2)                              # 0.5 s
    c.wrote(SR // 2)                                            # half of chunk 0 written
    h = c.heard()
    assert h["heard"] == "One two" and h["unheard"] == "three four. Five six."
    c.wrote(SR)                                                 # 1.5 s written
    h = c.heard(lead_s=0.3)                                     # 0.3 s still in the sink: 1.2 s played
    assert h["heard"] == "One two three four." and h["unheard"] == "Five six."
    h = c.heard(lead_s=0.05)                                    # 1.45 s played: 0.45 of the 0.5 s chunk
    assert h["heard"] == "One two three four. Five" and h["unheard"] == "six."
    c.reset("next")
    assert c.heard()["heard"] == "" and c.written == 0
