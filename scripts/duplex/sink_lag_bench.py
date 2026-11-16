"""scripts/duplex/sink_lag_bench.py - how far AHEAD of the speaker does my mouth run? (11-15 voicefix)

Every duck / hold / hush-fade is applied by the mouth (voice/wren_fish_server.py) to the block it is about
to SEND; the tower's audio sink (scripts/audio_sink.py) plays what it already received first. So the time
from "the mouth decided to go quiet" to "Zeke hears it" is at least the audio in flight: the mouth's socket
send buffer + the network + the sink's receive buffer + the sink's PortAudio device buffer.

This replays that chain on localhost with the SAME socket settings (mouth SO_SNDBUF 16384 + TCP_NODELAY,
sink listening SO_RCVBUF 16384, sink recv(4096)), a sink that consumes at exactly real time through a
simulated device buffer (--device-ms, PortAudio's own latency: NOT measured here, it's on the tower), and the
mouth writer at Fish's rate (44.1 kHz f32, 50 ms blocks, synth faster than real time). It reports the
steady-state lead = audio written by the mouth but not yet played, with the pacer off (the live mouth) and
on (FISH_PACE_AHEAD_MS). Localhost only - the real LAN to the tower and Windows' buffer autotuning can
only ADD to this (Windows may grow the receive window past SO_RCVBUF), so read it as a lower bound.

usage: python scripts/duplex/sink_lag_bench.py [--seconds 6] [--device-ms 100] [--pace-ms 250]
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
import threading
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "voice"))
from iris_duplex_watch import WritePacer  # noqa: E402

SR = 44100
BLOCK = int(SR * 0.05)          # _AMP_BLOCK in the Fish mouth


def run(seconds: float, device_ms: float, pace_ms: float) -> dict:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 16384)      # audio_sink.py
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    played = {"n": 0}
    t_start = {"t": None}
    dev_cap = int(SR * device_ms / 1000.0)

    def sink():
        conn, _ = srv.accept()
        buf = b""
        while not buf.endswith(b"\n"):
            buf += conn.recv(1)
        dev = 0                              # samples in the simulated device buffer
        last = time.monotonic()
        pending = b""
        while True:
            # the device drains at real time
            now = time.monotonic()
            if t_start["t"] is not None:
                drained = int((now - last) * SR)
                take = min(dev, drained)
                dev -= take
                played["n"] += take
            last = now
            if dev >= dev_cap:               # PortAudio write blocks while its buffer is full
                time.sleep(0.002)
                continue
            data = conn.recv(4096)
            if not data:
                break
            pending += data
            n = (len(pending) // 4) * 4
            if n:
                if t_start["t"] is None:
                    t_start["t"] = time.monotonic()
                    last = t_start["t"]
                dev += n // 4
                pending = pending[n:]
        conn.close()

    th = threading.Thread(target=sink, daemon=True)
    th.start()
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 16384)         # wren_fish_server._NetSinkStream
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    s.connect(("127.0.0.1", port))
    s.sendall(b'{"sr": 44100, "ch": 1, "fmt": "f32le"}\n')
    pacer = WritePacer(SR, pace_ms / 1000.0)
    blk = (np.sin(np.arange(BLOCK) / 10.0) * 0.1).astype(np.float32).tobytes()
    written = 0
    leads = []
    t0 = time.monotonic()
    while time.monotonic() - t0 < seconds:
        pacer.before(BLOCK)
        s.sendall(blk)                       # blocks when the socket buffers are full (the live mouth)
        pacer.after(BLOCK)
        written += BLOCK
        if time.monotonic() - t0 > 1.0:      # steady state
            leads.append((written - played["n"]) / SR * 1000.0)
    s.close()
    th.join(timeout=5)
    srv.close()
    a = np.array(leads) if leads else np.array([0.0])
    return {"pace_ms": pace_ms, "device_ms": device_ms, "lead_ms_p50": round(float(np.percentile(a, 50)), 1),
            "lead_ms_p90": round(float(np.percentile(a, 90)), 1), "lead_ms_max": round(float(a.max()), 1)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=6.0)
    ap.add_argument("--device-ms", type=float, default=100.0)
    ap.add_argument("--pace-ms", type=float, default=150.0)
    a = ap.parse_args()
    out = [run(a.seconds, a.device_ms, 0.0), run(a.seconds, a.device_ms, a.pace_ms)]
    for r in out:
        print(json.dumps(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
