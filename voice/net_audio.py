"""voice/net_audio.py - my ears' microphone over the network (2026-10-07, the server port).

Zeke 2026-10-07: mouth AND ears run on the server's V100; he talks to me through his headset,
which is plugged into the TOWER. scripts/mic_source.py on the tower captures that named mic
and streams it here. With IRIS_MIC_SOURCE="host:port" set, wren_voice_core opens a
NetInputStream wherever it used to open sounddevice.InputStream. Unset = local mic as before.

Protocol (one TCP connection = one capture session, mirror of scripts/audio_sink.py):
    client -> server : JSON header line {"sr": 16000, "ch": 1, "fmt": "f32le", "blocksize": N}
    server -> client : raw little-endian float32 mono PCM, continuously, until either side closes

While Zeke is unmuted on his phone, the phone gateway (apps/iris-phone) is the mic instead; a session follows
him from one to the other.
"""
from __future__ import annotations

import collections
import json
import os
import socket
import threading
import time

import numpy as np

from wren_voice_status import is_muted, phone_port

MIC_SOURCE = os.environ.get("IRIS_MIC_SOURCE", "").strip()
NET_MIC = "net"   # sentinel device index: "the mic is the network source"


class NetInputStream:
    """Duck-types the parts of sounddevice.InputStream that wren_voice_core uses:
    context manager + read(frames) -> (ndarray[frames, 1] float32, overflowed)."""

    def __init__(self, target: str, samplerate: int, blocksize: int):
        host, _, port = target.rpartition(":")
        self._addr = (host or "127.0.0.1", int(port))
        self._sr = int(samplerate)
        self._bs = int(blocksize)
        self._sock: "socket.socket | None" = None
        self.phone_only = True            # every sample so far came through the paired phone

    def __enter__(self) -> "NetInputStream":
        self._phone = phone_port("mic")
        self.phone_only &= self._phone is not None
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        s.settimeout(5.0)
        s.connect(("127.0.0.1", self._phone) if self._phone else self._addr)
        s.settimeout(10.0)   # a live mic sends ~64 KB/s; 10 s of nothing = the source is gone
        hdr = {"sr": self._sr, "ch": 1, "fmt": "f32le", "blocksize": self._bs, "from": "iris-ears"}
        s.sendall((json.dumps(hdr) + "\n").encode("utf-8"))
        self._sock = s
        return self

    def read(self, frames: int):
        if phone_port("mic") != self._phone:
            self._switch()
        need = int(frames) * 4
        buf = bytearray()
        while len(buf) < need:
            chunk = self._sock.recv(need - len(buf))
            if not chunk and phone_port("mic") != self._phone:
                self._switch()
                buf.clear()
                continue
            if not chunk:
                raise ConnectionError("mic source closed the stream")
            buf += chunk
        return np.frombuffer(bytes(buf), dtype="<f4").reshape(-1, 1), False

    def _switch(self) -> None:
        """He unmuted or muted the phone: go on with the other mic, unless that is a desk mic he muted."""
        self.close()
        if phone_port("mic") is None and is_muted():
            raise ConnectionError("phone muted, and the desk mic is muted too")
        self.__enter__()

    def close(self) -> None:
        s, self._sock = self._sock, None
        if s is not None:
            try:
                s.close()
            except Exception:
                pass

    def __exit__(self, *exc) -> bool:
        self.close()
        return False


def open_mic(sd, samplerate: int, dev_idx, blocksize: int):
    """sounddevice.InputStream(...) or, when the mic is the network source, a NetInputStream."""
    if dev_idx == NET_MIC or MIC_SOURCE:
        if not MIC_SOURCE:
            raise RuntimeError("dev_idx is the network mic but IRIS_MIC_SOURCE is not set")
        return NetInputStream(MIC_SOURCE, samplerate, blocksize)
    return sd.InputStream(samplerate=samplerate, channels=1, dtype="float32",
                          device=dev_idx, blocksize=blocksize)


class MicRing:
    """One mic stream that outlives the ears sessions reading it (2026-12-22, duplex-1222).

    Every listen / grace re-open / barge-in watch used to open its OWN stream, so whatever he said between
    two sessions was never captured (live logs 11-04..11-20: the mic was shut 1.0 s p50 / 2.1 s p90 after
    each of his turns, plus the host hand-off and the tower's device open). Here one reader thread keeps the
    last keep_s of audio and each session continues at the sample where the previous one stopped.

    open_stream() -> context manager with read(n) -> (ndarray, overflowed): any 16 kHz mono source (one ring
    per source). The stream closes linger_s after the last session. While muted() the ring holds only zeros."""

    BLOCK = 512

    def __init__(self, open_stream, muted=lambda: False, keep_s: float = 8.0, linger_s: float = 10.0,
                 sr: int = 16000):
        self._open, self._muted, self._linger, self.sr = open_stream, muted, linger_s, sr
        self._buf = collections.deque(maxlen=int(keep_s * sr / self.BLOCK))   # (capture time of block end, samples)
        self._cv = threading.Condition()
        self._end = 0             # samples captured so far
        self._cursor = 0          # where the next session starts
        self._running = False
        self._error = None
        self._sessions = 0
        self._idle_ts = 0.0

    def session(self, since: float = 0.0) -> "_RingSession":
        """since: skip audio captured before this wall time (the listen path: my own mouth's tail)."""
        return _RingSession(self, since)

    def _run(self) -> None:
        try:
            with self._open() as stream:
                while True:
                    x = np.array(stream.read(self.BLOCK)[0], np.float32).reshape(-1)
                    muted = self._muted()
                    with self._cv:
                        if not self._sessions and time.time() - self._idle_ts > self._linger:
                            self._running = False      # decided under the lock: a new session restarts us
                            self._buf.clear()
                            return
                        self._buf.append((time.time(), x))
                        self._end += self.BLOCK
                        if muted:
                            for _t, b in self._buf:
                                b[:] = 0.0
                        self._cv.notify_all()
        except Exception as e:  # noqa: BLE001  (the reading session raises it)
            with self._cv:
                self._running, self._error = False, e
                self._buf.clear()
                self._cv.notify_all()


class _RingSession:
    """Same surface as NetInputStream, plus .t (capture time of the last sample read: a session that starts
    behind live reads faster than real time, so callers must time silence by the audio) and unread()."""

    def __init__(self, ring: MicRing, since: float):
        self._r, self._since, self.t = ring, since, None

    def __enter__(self) -> "_RingSession":
        r = self._r
        with r._cv:
            if not r._running:
                r._running, r._error, r._cursor = True, None, r._end
                threading.Thread(target=r._run, name="mic-ring", daemon=True).start()
            r._sessions += 1
            old = sum(1 for t, _b in r._buf if t <= self._since)
            self._pos = self._start = max(r._cursor, r._end - (len(r._buf) - old) * r.BLOCK)
        return self

    def read(self, frames: int):
        r = self._r
        with r._cv:
            if not r._cv.wait_for(lambda: not r._running or r._end >= self._pos + frames, timeout=10.0):
                raise ConnectionError("mic source: no audio for 10 s")
            if not r._running:
                raise ConnectionError(f"mic source closed the stream: {r._error!r}")
            oldest = r._end - len(r._buf) * r.BLOCK
            self._pos = max(self._pos, oldest)
            i, off = divmod(self._pos - oldest, r.BLOCK)
            last = (self._pos + frames - 1 - oldest) // r.BLOCK
            out = np.concatenate([r._buf[k][1] for k in range(i, last + 1)])[off:off + frames]
            self._pos += frames
            self.t = r._buf[last][0] - (oldest + (last + 1) * r.BLOCK - self._pos) / r.sr
        return out.reshape(-1, 1), False

    def unread(self, frames: int) -> None:
        """Hand the last frames back to the next session (never past this session's start)."""
        self._pos = max(self._start, self._pos - frames)

    def __exit__(self, *exc) -> bool:
        r = self._r
        with r._cv:
            r._sessions -= 1
            r._idle_ts = time.time()
            r._cursor = self._pos
        return False
