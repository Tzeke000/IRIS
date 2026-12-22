"""apps/iris-phone gateway against a fake phone and a fake ears/mouth/chat that speak the real wire protocols."""
import asyncio
import hashlib
import importlib.util
import io
import json
import socket
import os
import secrets
import string
import struct
import subprocess
import time
import wave
from pathlib import Path

import aiohttp
import numpy as np
import pytest
import soxr
from aiohttp import web

REPO = Path(__file__).resolve().parents[1]


def _load(path):
    spec = importlib.util.spec_from_file_location(Path(path).stem, REPO / path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gw = _load("apps/iris-phone/gateway/phone_gateway.py")
opus = gw.opus
net_audio = _load("voice/net_audio.py")
TOKEN = "unit-test-token"


def free_ports(n):
    socks = [socket.create_server(("127.0.0.1", 0)) for _ in range(n)]
    ports = [s.getsockname()[1] for s in socks]
    for s in socks:
        s.close()
    return ports


def scenario(tmp_path, body, **extra):
    """Run `body(gateway, http session)` against a live gateway on free loopback ports."""
    async def main():
        ws, mic, sink, local = free_ports(4)
        g = gw.Gateway({**gw.DEFAULTS, "bind": "127.0.0.1", "port": ws, "mic_port": mic, "sink_port": sink,
                        "local_port": local, "status_file": str(tmp_path / "status.json"),
                        "route_file": str(tmp_path / "route.json"),
                        "devices": {"test": hashlib.sha256(TOKEN.encode()).hexdigest()}, **extra})
        run = asyncio.create_task(g.run())
        await asyncio.sleep(0.2)
        try:
            async with aiohttp.ClientSession() as s:
                await asyncio.wait_for(body(g, s), 12)
        finally:
            run.cancel()
    asyncio.run(main())


def phone(g, s, token=TOKEN):
    return s.ws_connect(f"http://127.0.0.1:{g.cfg['port']}/phone", headers={"Authorization": f"Bearer {token}"})


async def next_text(ws, t):
    while True:
        m = await ws.receive(timeout=5)
        assert m.type in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY), m
        if m.type == aiohttp.WSMsgType.TEXT and (d := json.loads(m.data))["t"] == t:
            return d


async def mic_on(g, ws, on=True):
    await ws.send_json({"t": "mic", "on": on})
    while g.mic_on != on:
        await asyncio.sleep(0.01)


def mouth_connect(g, sr=24000):
    """The mouth's own socket settings (voice/wren_fish_server.py _NetSinkStream)."""
    c = socket.socket()
    c.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 16384)
    c.connect(("127.0.0.1", g.cfg["sink_port"]))
    c.sendall(json.dumps({"sr": sr, "ch": 1, "fmt": "f32le"}).encode() + b"\n")
    return c


def test_refused_without_a_valid_token(tmp_path):
    async def body(g, s):
        url = f"http://127.0.0.1:{g.cfg['port']}/phone"
        async with s.get(f"http://127.0.0.1:{g.cfg['local_port']}/status") as r:
            assert (await r.json())["phone"] is False
        for kw in ({}, {"headers": {"Authorization": "Bearer wrong"}}, {"headers": {"Authorization": "Bearer "}},
                   {"params": {"token": TOKEN}}):
            with pytest.raises(aiohttp.WSServerHandshakeError) as e:
                await s.ws_connect(url, **kw)
            assert e.value.status == 401
        assert g.phone is None
        async with phone(g, s) as ws:
            assert (await next_text(ws, "state"))["v"] == "idle"
    scenario(tmp_path, body)


def test_config_refuses_open_binds_and_readable_files(tmp_path):
    p = tmp_path / "c.json"
    for bind in ("0.0.0.0", "::", "192.0.2.1"):
        p.write_text(json.dumps({"bind": bind}))
        p.chmod(0o600)
        with pytest.raises(SystemExit, match="bind"):
            gw.load_config(p)
    p.write_text(json.dumps({"bind": "127.0.0.1"}))
    p.chmod(0o644)
    with pytest.raises(SystemExit, match="chmod"):
        gw.load_config(p)
    p.chmod(0o600)
    code = gw.add_device(p, "a71")
    token = code.split("/", 1)[1]
    assert token not in p.read_text() and hashlib.sha256(token.encode()).hexdigest() in p.read_text()
    gw.load_config(p)


def test_wav_echo_through_fake_ears_and_mouth(tmp_path):
    """Phone speaks -> the ears' own NetInputStream hears it -> a mouth says it back -> the phone gets it."""
    said = np.sin(2 * np.pi * 440 * np.arange(16000) / 16000).astype("f4") * 0.4

    def ears_and_mouth(g):
        with net_audio.NetInputStream(f"127.0.0.1:{g.cfg['mic_port']}", 16000, 512) as mic:
            heard = np.concatenate([mic.read(512)[0] for _ in range(31)])
        c = mouth_connect(g, 44100)
        c.sendall(soxr.resample(heard, 16000, 44100).astype("<f4").tobytes())
        return c

    async def body(g, s):
        async with phone(g, s) as ws:
            await mic_on(g, ws)
            loop = asyncio.create_task(asyncio.to_thread(ears_and_mouth, g))
            while not g.ears:
                await asyncio.sleep(0.01)
            enc = opus.Encoder(16000, 32000)
            for i, f in enumerate(np.append(said, np.zeros(960, "f4")).reshape(-1, 320)):
                await ws.send_bytes(b"a" + struct.pack("<q", i * 20_000) + enc(f))
            dec, back = opus.Decoder(48000), []
            while len(back) * 0.02 < 31 * 512 / 16000:          # every sample comes back, the last bit included
                m = await ws.receive(timeout=5)
                if m.type == aiohttp.WSMsgType.BINARY:
                    back.append(dec(m.data[4:]))
            (await loop).close()
            tone = np.abs(np.fft.rfft(np.concatenate(back)[4800:38400] * np.hanning(33600)))
            assert abs(np.argmax(tone) * 48000 / 33600 - 440) < 3
            assert 0.3 < np.abs(np.concatenate(back)[4800:38400]).max() < 0.5
            async with s.get(f"http://127.0.0.1:{g.cfg['local_port']}/status") as r:
                assert -20 < (await r.json())["mic_dbfs_while_i"]["quiet"] < -5
    scenario(tmp_path, body)


def test_the_cancellers_reference_lines_up_with_the_mic(tmp_path, monkeypatch):
    """The phone reports when each piece of my voice plays and when each mic piece was captured: put together they
    must give the canceller my voice on the mic's own time, to the sample. (Real cancelling: README.)"""
    import iris_aec

    class Subtract:
        name = "subtract"

        def render(self, f):
            self.f = f

        def capture(self, f):
            return np.clip(f.astype("i4") - self.f, -32768, 32767).astype("<i2")
    monkeypatch.setattr(iris_aec, "_make_backend", lambda name, **kw: Subtract())
    monkeypatch.setattr(gw, "REF_EARLY_MS", 0)

    async def body(g, s):
        local = f"http://127.0.0.1:{g.cfg['local_port']}"
        async with phone(g, s) as ws:
            assert (await next_text(ws, "echo"))["mode"] == "raw"
            await mic_on(g, ws)
            c = await asyncio.to_thread(mouth_connect, g, 48000)
            t = np.arange(48000) / 48000
            c.sendall((0.3 * np.sin(2 * np.pi * (300 + 400 * t) * t)).astype("<f4")[:4096].tobytes())
            enc, dec, air = opus.Encoder(16000, 64000), opus.Decoder(16000), 5_000_000
            tape = asyncio.create_task(s.get(local + "/record", params={"s": "1"}))
            await asyncio.sleep(0.1)
            for _ in range(4):
                while (m := await ws.receive(timeout=5)).type != aiohttp.WSMsgType.BINARY:
                    pass
                mine = dec(m.data[4:])
                await ws.send_bytes(b"p" + m.data[:4] + struct.pack("<q", air))        # it plays now ...
                await ws.send_bytes(b"a" + struct.pack("<q", air) + enc(mine))         # ... and the mic hears it
                air += 20_000
            wav = wave.open(io.BytesIO(await (await tape).read()))
            mic, voice, ears = np.frombuffer(wav.readframes(9999), "<i2").reshape(-1, 3).T.astype("f4")
            print("rms mic/voice/ears:", *(round(float(np.sqrt(np.mean(x ** 2)))) for x in (mic, voice, ears)))
            lag = 104                                       # the mic's own Opus trip, 6.5 ms
            assert np.corrcoef(mic[lag:], voice[:-lag])[0, 1] > 0.95
            for do in ("pause", "resume"):
                async with s.get(local + "/play", params={"do": do}) as r:
                    assert r.status == 200 and await next_text(ws, do)
            async with s.get(local + "/echo", params={"mode": "phone"}) as r:
                assert (await r.json())["cancelled_here_by"] is None and (await next_text(ws, "echo"))["mode"] == "phone"
            c.close()
    scenario(tmp_path, body, aec="any")


@pytest.mark.parametrize("ahead_s, limit", [(0.15, 0.2), (99, 0.5)], ids=["paced like fish", "unpaced"])
def test_cut_reaches_the_phone(tmp_path, ahead_s, limit):
    """200 ms is the promise for the live mouth, which keeps itself 150 ms ahead of real time. A mouth that
    writes as fast as it can hides its hang-up behind the kernel's queue and is only bounded."""
    sr, blk = 44100, np.zeros(1024, "<f4").tobytes()

    async def body(g, s):
        async with phone(g, s) as ws:
            waits = []
            for _ in range(5):
                c = mouth_connect(g, sr)
                c.setblocking(False)
                sent, got, t0 = 0, 0, time.monotonic()
                while time.monotonic() - t0 < 0.7:
                    try:
                        while sent / sr < time.monotonic() - t0 + ahead_s:
                            sent += c.send(blk) / 4
                    except BlockingIOError:
                        pass
                    try:
                        m = await ws.receive(timeout=0.01)
                        got += 0.02 if m.type == aiohttp.WSMsgType.BINARY else 0
                    except asyncio.TimeoutError:
                        pass
                assert 0.5 < got < 0.7 + gw.LEAD_S + 0.15   # paced: never seconds of speech queued on the phone
                t0 = time.monotonic()
                c.close()
                await next_text(ws, "cut")
                waits.append(round((time.monotonic() - t0) * 1000))
                with pytest.raises(asyncio.TimeoutError):   # and nothing trails after the cut
                    await ws.receive(timeout=0.2)
            print("cut ms:", waits)
            assert max(waits) < limit * 1000
    scenario(tmp_path, body)


def test_reconnect_replaces_the_ghost_and_starts_muted(tmp_path):
    def route():
        return json.loads((tmp_path / "route.json").read_text())

    async def body(g, s):
        first = await phone(g, s)
        await next_text(first, "state")
        await mic_on(g, first)
        assert route()["mic"] and route()["sound"]
        async with phone(g, s) as second:                  # wifi changed; the first socket was never closed
            await next_text(second, "state")
            assert not g.mic_on and not route()["mic"] and route()["sound"]
            await mic_on(g, second)
            assert (await first.receive(timeout=5)).type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED)
            await asyncio.sleep(0.1)
            assert g.mic_on and g.phone is not None        # the ghost's cleanup didn't touch the new session
        while g.phone is not None:
            await asyncio.sleep(0.01)
        assert not route()["mic"] and not route()["sound"]
    scenario(tmp_path, body)


def test_mute_ends_the_ears_session(tmp_path):
    async def body(g, s):
        def listen():
            with net_audio.NetInputStream(f"127.0.0.1:{g.cfg['mic_port']}", 16000, 512) as mic:
                mic.read(512)
        async with phone(g, s) as ws:
            await mic_on(g, ws)
            t = asyncio.create_task(asyncio.to_thread(listen))
            while not g.ears:
                await asyncio.sleep(0.01)
            await mic_on(g, ws, False)
            with pytest.raises(ConnectionError):
                await t
            with pytest.raises(ConnectionError):           # and a muted phone gives no session at all
                await asyncio.to_thread(listen)
    scenario(tmp_path, body)


def test_frames_only_while_the_camera_switch_is_on(tmp_path):
    async def body(g, s):
        url = f"http://127.0.0.1:{g.cfg['local_port']}/frame"
        async with phone(g, s) as ws:
            async with s.get(url) as r:
                assert r.status == 409
            await ws.send_json({"t": "camera", "on": True})
            while not g.camera_on:
                await asyncio.sleep(0.01)
            ask = asyncio.create_task(s.get(url, params={"facing": "front"}))
            assert (await next_text(ws, "frame"))["facing"] == "front"
            await ws.send_bytes(b"j" + b"jpeg-bytes")
            async with await ask as r:
                assert r.status == 200 and await r.read() == b"jpeg-bytes"
    scenario(tmp_path, body)


def test_chat_feeds_and_state(tmp_path):
    async def body(g, s):
        said, asked = [], []

        async def orb(request):
            asked.append(request.path)
            if request.method == "POST":
                said.append({"role": "user", "content": (await request.json())["message"], "ts": 1, "source": "chat"})
                return web.json_response({"ok": False, "error": "timeout"})
            return web.json_response({"messages": said} if request.path.endswith("history") else {"ts": time.time(), "mood": 1})
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", orb)
        runner = web.AppRunner(app)
        await runner.setup()
        port, = free_ports(1)
        await web.TCPSite(runner, "127.0.0.1", port).start()
        g.cfg["orb"] = f"http://127.0.0.1:{port}"
        async with phone(g, s) as ws:
            await asyncio.sleep(0.5)
            assert not asked                                   # screen off = not one request, not one byte
            await ws.send_json({"t": "watch", "what": ["snapshot", "history", "../shutdown"]})
            assert (await next_text(ws, "feed"))["name"] == "snapshot"
            assert (await next_text(ws, "feed"))["d"] == []
            assert (await next_text(ws, "feed")) == {"t": "feed", "name": "failing", "d": []}
            await ws.send_json({"t": "chat", "text": "hi"})
            assert "timeout" in (await next_text(ws, "note"))["text"]
            f = await next_text(ws, "feed")                    # only what changed: the snapshot's clock doesn't count
            assert f["name"] == "history" and f["d"] == [{"role": "user", "content": "hi", "ts": 1, "modality": None, "source": "chat"}]
            (tmp_path / "status.json").write_text('{"state": "thinking"}')
            assert (await next_text(ws, "state"))["v"] == "thinking"
        async with phone(g, s) as ws:                          # after a drop the new screen gets everything again
            await ws.send_json({"t": "watch", "what": ["history"]})
            assert (await next_text(ws, "feed"))["d"][0]["content"] == "hi"
        assert {a.rsplit("/", 1)[1] for a in asked} == {"snapshot", "history", "chat"}
        await runner.cleanup()
    scenario(tmp_path, body)


def test_hear_sounds_is_the_only_setting_the_phone_can_change(tmp_path):
    async def body(g, s):
        now, posted = {"ok": True, "on": False, "sounds": [[1, "Dog"]]}, []

        async def orb(request):
            if request.path != "/api/v1/hear_sounds" or not now:
                raise web.HTTPNotFound()                        # my runtime from before the switch
            if request.method == "POST":
                posted.append(await request.json())
                now.update(posted[-1])
            return web.json_response(now)
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", orb)
        runner = web.AppRunner(app)
        await runner.setup()
        port, = free_ports(1)
        await web.TCPSite(runner, "127.0.0.1", port).start()
        g.cfg["orb"] = f"http://127.0.0.1:{port}"
        async with phone(g, s) as ws:
            await ws.send_json({"t": "watch", "what": ["sounds"]})
            assert (await next_text(ws, "feed"))["d"] == now
            assert (await next_text(ws, "feed"))["name"] == "failing"
            t0 = time.monotonic()
            await ws.send_json({"t": "hear_sounds", "on": True, "mic_muted": False})
            f = await next_text(ws, "feed")
            assert f["name"] == "sounds" and f["d"]["on"] is True and time.monotonic() - t0 < 1.5
            assert posted == [{"on": True}]                     # nothing else of the message gets through
            now.clear()
            await ws.send_json({"t": "hear_sounds", "on": False})
            assert "Hear sounds" in (await next_text(ws, "note"))["text"]
            assert (await next_text(ws, "feed")) == {"t": "feed", "name": "failing", "d": ["sounds"]}
        await runner.cleanup()
    scenario(tmp_path, body)


def fake_secrets():
    """Built here, never written down: a literal in this shape would be refused by GitHub's own scanner."""
    r = lambda n, abc=string.ascii_letters + string.digits: "aZ9" + "".join(secrets.choice(abc) for _ in range(n - 3))  # noqa: E731
    return {
        "anthropic": "sk-" + "ant-oat01-" + r(80), "github": "gh" + "p_" + r(36), "tailscale": "tskey" + "-auth-" + r(20),
        "discord": ".".join([r(26), r(6), r(38)]), "jwt": "ey" + "J" + r(20) + "." + r(40) + "." + r(43), "hex": secrets.token_hex(32),
        "password": "hunter" + r(5), "short token": r(9),
    }


def test_the_console_hides_secrets():
    for name, x in fake_secrets().items():
        shown = {"plain": f"  + {x} ok", "header": f"curl -H 'Authorization: Bearer {x}' http://h", "json": json.dumps({"api_key": x}),
                 "env": f"IRIS_TOKEN={x}", "yaml": f"password: {x}", "url": f"https://me:{x}@host/x"}
        if name in ("password", "short token"):
            del shown["plain"]                                  # a bare word is not recognisable as a secret
        for how, line in shown.items():
            assert x[4:] not in gw.hide_secrets(line), (name, how)
        if len(x) > 40:                                         # broken over two lines by the program that printed it
            half = gw.hide_secrets(f"IRIS_TOKEN={x[:30]}\n    {x[30:]}\ndone")
            assert x[4:30] not in half and x[30:] not in half and half.endswith("done"), name
    key = "-----BEGIN OPENSSH " + "PRIVATE KEY-----\nabc\ndef"
    assert "abc" not in gw.hide_secrets(key)
    for plain in ("[host] <- voice turn received; thinking...", "TRIAGE triage_1222_070009.log real=0 flaky=2 pre=2", "2a84200 helper.sh: words like 'bump'",
                  "  . shell: cd /home/iris/IRIS; tail -5 state/helpers/phoneapp_1222.full.md", "max_tokens: 4096, tokens used 1200",
                  "The token was refused, so I asked for a new password."):
        assert gw.hide_secrets(plain) == plain


def test_console_services_and_link(tmp_path, monkeypatch):
    """The real tmux on a socket of its own, a stand-in for systemctl, and what the phone sees when either is gone."""
    token = fake_secrets()["github"]
    (tmp_path / "bin").mkdir()
    ctl = tmp_path / "bin/systemctl"
    ctl.write_text("#!/bin/sh\necho active\necho\necho failed\n")
    ctl.chmod(0o755)
    wants = tmp_path / "wants"
    wants.mkdir()
    for u in ("iris-ears.service", "iris-stack.service", "other.service", "iris-x.path"):
        (wants / u).touch()
    monkeypatch.setattr(gw, "UNITS", wants)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path))
    monkeypatch.delenv("TMUX", raising=False)

    async def body(g, s):
        async with phone(g, s) as ws:
            await ws.send_json({"t": "watch", "what": ["console"]})
            assert (await next_text(ws, "feed")) == {"t": "feed", "name": "failing", "d": ["console"]}      # no session: say so
            subprocess.run(["tmux", "new-session", "-d", "-s", "iris", "-x", "60", "-y", "10", f"echo first; echo key {token}; echo last; sleep 60"], check=True)
            f = await next_text(ws, "feed")
            while f["name"] == "console" and "last" not in f["d"]["text"]:
                f = await next_text(ws, "feed")
            assert f["d"]["text"] == "first\nkey [hidden]\nlast"
            assert (await next_text(ws, "feed"))["d"] == []
            await ws.send_json({"t": "watch", "what": ["services", "link"]})
            f = await next_text(ws, "feed")
            assert f["name"] == "services" and f["d"]["units"] == {"ears": "active", "stack": "failed"}
            ping = await next_text(ws, "ping")
            await asyncio.sleep(0.05)
            await ws.send_json({"t": "pong", "at": ping["at"]})
            while (f := await next_text(ws, "feed"))["name"] != "link" or not f["d"]:
                pass
            assert 50 <= f["d"]["ms"] < 1000
            await ws.send_json({"t": "watch", "what": []})                                    # tab closed: silence
            await asyncio.sleep(0.3)
            with pytest.raises(asyncio.TimeoutError):
                while True:
                    m = await ws.receive(timeout=2.5)
                    assert m.type != aiohttp.WSMsgType.TEXT or json.loads(m.data)["t"] not in ("feed", "ping"), m.data
    try:
        scenario(tmp_path, body)
    finally:
        subprocess.run(["tmux", "kill-server"])                 # the private socket's server only (TMUX_TMPDIR)
