"""apps/iris-phone/gateway/phone_gateway.py - the one door between Iris's phone app and her voice stack.

  phone  <-- WebSocket (tailnet, bearer token) -->  gateway  <-- loopback only -->  ears / mouth / chat

To the voice stack the gateway looks exactly like the tower:
  mic port   = scripts/mic_source.py protocol  (ears connect, get float32 mono PCM at 16 kHz)
  sink port  = scripts/audio_sink.py protocol  (mouth connects, sends float32 PCM; closing the socket = CUT)
  local port = HTTP: GET /frame[?facing=front] -> one JPEG from the phone
                     GET /status              -> switches + mic level while I speak / while I don't (the echo check)
                     GET /echo?mode=phone|webrtc -> which echo canceller the phone uses (it remembers)
`route_file` says whether the phone is the live mic/speaker right now ({"mic","sound"}, rewritten every
second; older than 3 s = the gateway is gone, use the tower).

Phone protocol. Text = JSON {"t": ...}; binary = sound, or an uplink JPEG. Sound is one Opus packet per
message: mono, 20 ms, 16 kHz up (what the ears use) and 48 kHz down.
  up   {"t":"mic","on":bool} {"t":"camera","on":bool} {"t":"chat","text"} {"t":"cut_ok"} {"t":"no_frame","why"}
       {"t":"watch","what":["snapshot","board","history"]}    which feeds the screen shows right now ([] = screen off)
       b"a" + sound  |  b"j" + JPEG
  down {"t":"state","v"} {"t":"cut"} {"t":"note","text"} {"t":"frame","facing"} {"t":"feed","name","d"} {"t":"echo","mode"}  |  sound
The feeds are the desktop app's own read-only routes on orb_http, fetched here; nothing else of it is reachable.

Private config (outside the repo, chmod 600): ~/.config/iris/phone_gateway.json
  {"bind": "<this server's tailnet address>", "port": 8790, "devices": {"<name>": "<sha256 of its token>"}}
usage:  phone_gateway.py             run
        phone_gateway.py add NAME    create or replace a device token; prints the pairing code once
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import select
import socket
import sys
import time
from pathlib import Path

import numpy as np
import soxr
from aiohttp import ClientError, ClientSession, ClientTimeout, WSMsgType, web

sys.path.insert(0, str(Path(__file__).resolve().parent))
import opus  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
CONFIG = Path(os.environ.get("IRIS_PHONE_CONFIG") or Path.home() / ".config/iris/phone_gateway.json")
DEFAULTS = {
    "port": 8790, "mic_port": 8791, "sink_port": 8792, "local_port": 8793,
    "orb": "http://127.0.0.1:5876",
    "status_file": str(REPO / "scratch/voice_status.json"),
    "route_file": str(REPO / "state/phone_route.json"),
}
MIC_SR, VOICE_SR = 16000, 48000
FEEDS = {                         # what the desktop app polls for the same views
    "snapshot": "/api/v1/snapshot",
    "board": "/api/v1/app/status_board",
    "history": "/api/v1/chat/history",
}
FEED_S = 2.0
LEAD_S = 0.25          # audio sent ahead of real time: covers wifi jitter, stays small for a cut
SOUND_LINGER_S = 120   # muting mid-answer must not throw the rest of the answer onto the tower


def log(msg: str) -> None:
    print(f"[phone_gateway] {msg}", flush=True)


def load_config(path: Path) -> dict:
    if path.stat().st_mode & 0o077:
        raise SystemExit(f"{path} is readable by others: chmod 600 it")
    cfg = {**DEFAULTS, **json.loads(path.read_text())}
    ip = ipaddress.ip_address(cfg["bind"])
    # neither private nor global = the shared address space, which is where a tailnet lives
    if not (ip.is_loopback or not (ip.is_private or ip.is_global or ip.is_multicast)):
        raise SystemExit("bind must be a loopback or tailnet address")
    return cfg


def add_device(path: Path, name: str) -> str:
    cfg = json.loads(path.read_text())
    token = secrets.token_urlsafe(32)
    cfg.setdefault("devices", {})[name] = hashlib.sha256(token.encode()).hexdigest()
    path.write_text(json.dumps(cfg, indent=2))
    path.chmod(0o600)
    return f"{cfg['bind']}:{cfg.get('port', DEFAULTS['port'])}/{token}"


async def read_header(loop, conn: socket.socket) -> dict:
    buf = b""
    while not buf.endswith(b"\n"):
        ch = await loop.sock_recv(conn, 1)
        if not ch or len(buf) > 4096:
            raise ConnectionError("no header")
        buf += ch
    return json.loads(buf)


class Gateway:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.phone: web.WebSocketResponse | None = None
        self.mic_on = self.camera_on = False
        self.last_mic = float("-inf")
        self.ears: set[asyncio.Queue] = set()
        self.mouth: socket.socket | None = None
        self.frame: asyncio.Future | None = None
        self.state = "idle"
        self.watch: list[str] = []
        self.hear = opus.Decoder(MIC_SR)
        self.cut_at = 0.0
        self.played_until = 0.0
        self.mic_power = {"speaking": None, "quiet": None}
        self.tasks: set[asyncio.Task] = set()

    # ---- the phone ----
    def device(self, request) -> str | None:
        auth = request.headers.get("Authorization", "")
        got = hashlib.sha256(auth.removeprefix("Bearer ").encode()).hexdigest()
        return next((n for n, h in self.cfg.get("devices", {}).items() if hmac.compare_digest(got, h)), None)

    async def phone_ws(self, request):
        name = self.device(request)
        if name is None:
            log("REFUSED a connection without a valid token")
            raise web.HTTPUnauthorized()
        ws = web.WebSocketResponse(heartbeat=5, max_msg_size=8 << 20)
        await ws.prepare(request)
        old, self.phone = self.phone, ws      # newest wins: after a wifi change the old socket is a ghost
        self.set_mic(False)
        self.camera_on = False
        self.watch = []
        self.hear = opus.Decoder(MIC_SR)
        if old is not None:
            self.spawn(old.close())
        log(f"{name} connected")
        try:
            await ws.send_json({"t": "state", "v": self.state})
            async for msg in ws:
                if ws is not self.phone:
                    break
                if msg.type == WSMsgType.BINARY:
                    try:
                        self.on_binary(msg.data)
                    except ValueError as e:      # one bad packet must not cost the connection
                        log(f"dropped a packet: {e}")
                elif msg.type == WSMsgType.TEXT:
                    self.on_text(json.loads(msg.data))
        finally:
            if self.phone is ws:
                self.phone, self.camera_on = None, False
                self.set_mic(False)
            log(f"{name} disconnected")
        return ws

    def on_binary(self, data: bytes) -> None:
        kind, body = data[:1], data[1:]
        if kind == b"a" and self.mic_on:
            pcm = self.hear(body)
            when = "speaking" if time.monotonic() < self.played_until else "quiet"
            now, avg = float(np.mean(pcm ** 2)), self.mic_power[when]
            self.mic_power[when] = now if avg is None else avg + (now - avg) / 100      # over the last ~2 s
            pcm = pcm.astype("<f4").tobytes()
            for q in self.ears:
                if q.full():
                    q.get_nowait()
                q.put_nowait(pcm)
        elif kind == b"j" and self.frame and not self.frame.done():
            self.frame.set_result(body)

    def on_text(self, m: dict) -> None:
        t = m.get("t")
        if t == "mic":
            self.set_mic(bool(m["on"]))
        elif t == "camera":
            self.camera_on = bool(m["on"])
        elif t == "watch":
            self.watch = [w for w in m["what"] if w in FEEDS]
        elif t == "chat":
            self.spawn(self.chat(str(m["text"])))
        elif t == "cut_ok":
            log(f"cut heard by the phone after {(time.monotonic() - self.cut_at) * 1000:.0f} ms")
        elif t == "no_frame" and self.frame and not self.frame.done():
            self.frame.set_exception(web.HTTPConflict(text=str(m.get("why"))))

    async def tell(self, **m) -> None:
        if self.phone is not None:
            with contextlib.suppress(ConnectionError):
                await self.phone.send_json(m)

    def set_mic(self, on: bool) -> None:
        if self.mic_on or on:
            self.last_mic = time.monotonic()
        self.mic_on = on
        self.write_route()                    # before the ears are let go, so they reconnect to the right mic
        if not on:
            for q in self.ears:
                if q.full():
                    q.get_nowait()
                q.put_nowait(None)

    def spawn(self, coro) -> None:
        t = asyncio.ensure_future(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    async def chat(self, text: str) -> None:
        """The answer itself reaches the phone through the history feed, so a dropped hotspot never loses it."""
        try:
            async with self.http.post(self.cfg["orb"] + "/api/v1/chat", json={"message": text}) as r:
                d = await r.json()
            why = None if d.get("ok") else d.get("error")
        except (ClientError, asyncio.TimeoutError, ValueError) as e:
            why = type(e).__name__
        if why:
            await self.tell(t="note", text=f"No answer yet ({why})")

    async def feed(self) -> None:
        """Send each watched feed when it changed. Nobody watching = no traffic at all."""
        sent, to = {}, None
        while True:
            if self.phone is not to:
                sent, to = {}, self.phone
            for name in self.watch:
                try:
                    async with self.http.get(self.cfg["orb"] + FEEDS[name], timeout=ClientTimeout(total=3)) as r:
                        d = await r.json()
                    if name == "history":
                        d = [{k: m.get(k) for k in ("role", "content", "ts")} for m in d["messages"][-30:]]
                    # clocks tick in every snapshot: compare without them
                    key = {k: v for k, v in d.items() if k not in ("ts", "time")} if name == "snapshot" else d
                    if sent.get(name) != key:
                        await self.tell(t="feed", name=name, d=d)
                        sent[name] = key
                except (ClientError, asyncio.TimeoutError, ValueError, KeyError):
                    pass                    # the phone greys a feed that stops coming
            await asyncio.sleep(FEED_S if self.watch else 0.2)

    # ---- the voice stack (loopback) ----
    async def serve_mic(self, conn: socket.socket) -> None:
        loop = asyncio.get_running_loop()
        hdr = await read_header(loop, conn)
        if not self.mic_on or hdr.get("sr") != MIC_SR:
            return
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self.ears.add(q)
        try:
            while (pcm := await q.get()) is not None:
                await loop.sock_sendall(conn, pcm)
        finally:
            self.ears.discard(q)

    async def serve_sink(self, conn: socket.socket) -> None:
        loop = asyncio.get_running_loop()
        hdr = await read_header(loop, conn)
        if self.phone is None:
            return
        if self.mouth is not None:
            with contextlib.suppress(OSError):
                self.mouth.shutdown(socket.SHUT_RDWR)   # same as audio_sink: a new session preempts the old one
        self.mouth = conn
        sr = int(hdr["sr"])
        # POLLRDHUP sees the mouth hang up even while its audio is still queued in the kernel: that queue
        # must be dropped on a cut, not played out first.
        hup = select.poll()
        hup.register(conn, select.POLLRDHUP | select.POLLHUP | select.POLLERR)
        enc = opus.Encoder(VOICE_SR, 96000)
        resample = soxr.ResampleStream(sr, VOICE_SR, 1, dtype="float32")
        pending, voice = b"", np.empty(0, "f4")
        self.played_until = 0.0
        try:
            while self.phone is not None and not hup.poll(0):
                if self.played_until - time.monotonic() > LEAD_S:
                    await asyncio.sleep(0.01)
                    continue
                try:
                    pending += await asyncio.wait_for(loop.sock_recv(conn, 4096), 0.1)
                    n = len(pending) // 4 * 4
                    voice = np.append(voice, resample.resample_chunk(np.frombuffer(pending[:n], "<f4")))
                    pending = pending[n:]
                except asyncio.TimeoutError:            # a pause in my speech: push out the last bit
                    voice = np.append(voice, resample.resample_chunk(np.empty(0, "f4"), last=True))
                    resample.clear()
                    voice = np.append(voice, np.zeros(-voice.size % enc.frame, "f4"))
                while voice.size >= enc.frame:
                    await self.phone.send_bytes(enc(voice[:enc.frame]))
                    voice = voice[enc.frame:]
                    self.played_until = max(self.played_until, time.monotonic()) + 0.02
        finally:
            if self.mouth is conn:
                self.mouth = None
                self.cut_at = self.played_until = time.monotonic()
                await self.tell(t="cut")

    async def tcp(self, port: int, handler) -> None:
        loop = asyncio.get_running_loop()
        srv = socket.create_server(("127.0.0.1", port))
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 16384)   # inherited: keeps the mouth close to real time
        srv.setblocking(False)

        async def session(conn):
            with conn:
                try:
                    await handler(conn)
                except (OSError, ValueError, KeyError) as e:
                    log(f"{handler.__name__} ended: {e!r}")

        while True:
            conn, _ = await loop.sock_accept(srv)
            conn.setblocking(False)
            self.spawn(session(conn))

    async def get_frame(self, request):
        if self.phone is None or not self.camera_on:
            raise web.HTTPConflict(text="the phone's camera switch is off")
        if self.frame is not None:
            raise web.HTTPConflict(text="a frame is already on its way")
        self.frame = asyncio.get_running_loop().create_future()
        try:
            await self.tell(t="frame", facing=request.query.get("facing", "back"))
            return web.Response(body=await asyncio.wait_for(self.frame, 8), content_type="image/jpeg")
        except asyncio.TimeoutError:
            raise web.HTTPGatewayTimeout() from None
        finally:
            self.frame = None

    async def get_status(self, _request):
        level = {k: p and round(10 * np.log10(p + 1e-10), 1) for k, p in self.mic_power.items()}
        return web.json_response({"phone": self.phone is not None, "mic": self.mic_on, "camera": self.camera_on,
                                  "mic_dbfs_while_i": level})

    async def set_echo(self, request):
        mode = request.query.get("mode")
        if mode not in ("phone", "webrtc") or self.phone is None:
            raise web.HTTPConflict(text="mode is phone or webrtc, and the phone must be connected")
        self.mic_power = {"speaking": None, "quiet": None}
        await self.tell(t="echo", mode=mode)
        return web.json_response({"mode": mode})

    # ---- housekeeping ----
    def write_route(self) -> None:
        sound = self.phone is not None and (self.mic_on or time.monotonic() - self.last_mic < SOUND_LINGER_S)
        path = Path(self.cfg["route_file"])
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"mic": self.mic_on, "sound": sound,
                                   "mic_port": self.cfg["mic_port"], "sink_port": self.cfg["sink_port"]}))
        tmp.replace(path)

    async def watch_state(self) -> None:
        tick = 0
        while True:
            try:
                state = json.loads(Path(self.cfg["status_file"]).read_text())["state"]
            except (OSError, ValueError, KeyError):
                state = "idle"
            if state != self.state:
                self.state = state
                await self.tell(t="state", v=state)
            if tick % 5 == 0:
                self.write_route()
            tick += 1
            await asyncio.sleep(0.2)

    async def run(self) -> None:
        async def site(host, port, path, handler, *more):
            app = web.Application()
            app.router.add_get(path, handler)
            for p, h in more:
                app.router.add_get(p, h)
            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            await web.TCPSite(runner, host, port).start()

        c = self.cfg
        self.http = ClientSession(timeout=ClientTimeout(total=75))
        await site(c["bind"], c["port"], "/phone", self.phone_ws)
        await site("127.0.0.1", c["local_port"], "/frame", self.get_frame, ("/status", self.get_status),
                   ("/echo", self.set_echo))
        log("up")
        async with self.http:
            await asyncio.gather(self.tcp(c["mic_port"], self.serve_mic), self.tcp(c["sink_port"], self.serve_sink),
                                 self.watch_state(), self.feed())


if __name__ == "__main__":
    if sys.argv[1:2] == ["add"]:
        print(add_device(CONFIG, sys.argv[2]))
    else:
        asyncio.run(Gateway(load_config(CONFIG)).run())
