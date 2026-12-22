"""My ears and mouth follow Zeke between the desk and his phone (state/phone_route.json, written by apps/iris-phone)."""
import ast
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "voice"))
import net_audio  # noqa: E402
import wren_voice_status as status  # noqa: E402


class Peer:
    """A tower or a phone gateway: takes the header, then streams a constant (mic) or collects (speaker)."""

    def __init__(self, level=None):
        self.srv, self.level, self.got, self.on = socket.create_server(("127.0.0.1", 0)), level, bytearray(), True
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            c, _ = self.srv.accept()
            while not c.recv(1) == b"\n":
                pass
            try:
                while self.on:
                    if self.level is None:
                        if not (d := c.recv(4096)):
                            break
                        self.got += d
                    else:
                        c.sendall(np.full(320, self.level, "<f4").tobytes())
                        time.sleep(0.005)
            except OSError:
                pass
            c.close()


@pytest.fixture
def route(tmp_path, monkeypatch):
    monkeypatch.setattr(status, "PHONE_ROUTE", tmp_path / "route.json")
    monkeypatch.setattr(status, "CONTROL_FILE", tmp_path / "control.json")
    monkeypatch.setattr(status, "VOICE_OFF", tmp_path / "off.json")

    def write(phone_port, on, age=0.0):
        status.PHONE_ROUTE.write_text(json.dumps({"mic": on, "sound": on, "mic_port": phone_port, "sink_port": phone_port}))
        os.utime(status.PHONE_ROUTE, (time.time() - age,) * 2)
    return write


def test_no_file_an_old_file_and_a_broken_file_mean_the_desk(route):
    assert status.phone_port("mic") is None
    route(5, True, age=4)
    assert status.phone_port("mic") is None and status.phone_port("sound") is None
    route(5, True)
    assert status.phone_port("mic") == status.phone_port("sound") == 5
    status.PHONE_ROUTE.write_text("{")
    assert status.phone_port("mic") is None


def test_the_orbs_mute_does_not_silence_the_phone(route):
    status.set_muted(True)
    assert status.is_muted()
    route(5, True)
    assert not status.is_muted()
    route(5, False)
    assert status.is_muted()


def test_an_open_listen_follows_him_to_the_phone_and_back(route):
    tower, phone = Peer(0.1), Peer(0.9)
    with net_audio.NetInputStream(f"127.0.0.1:{tower.port}", 16000, 512) as mic:
        def level():
            return round(float(np.median(mic.read(512)[0])), 1)
        assert level() == 0.1
        route(phone.port, True)
        assert level() == 0.9
        route(phone.port, False)                  # muted on the phone: the gateway writes this, then hangs up
        phone.on = False
        assert level() == 0.1


def test_muting_the_phone_never_opens_a_muted_desk_mic(route):
    """His roommate is in the room with the desk mic: that mute must hold when the phone hangs up mid-listen."""
    tower, phone = Peer(0.1), Peer(0.9)
    status.set_muted(True)
    route(phone.port, True)
    with net_audio.NetInputStream(f"127.0.0.1:{tower.port}", 16000, 512) as mic:
        mic.read(512)
        route(phone.port, False)
        phone.on = False
        with pytest.raises(ConnectionError):
            mic.read(512)


def test_my_voice_follows_him_mid_sentence(route):
    tree = ast.parse((REPO / "voice/wren_fish_server.py").read_text(encoding="utf-8"))      # the server itself needs a GPU
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "_NetSinkStream")
    ns = {"json": json, "np": np, "SAMPLE_RATE": 44100, "phone_port": status.phone_port}
    exec(compile(ast.Module([cls], []), "fish", "exec"), ns)
    tower, phone = Peer(), Peer()
    out = ns["_NetSinkStream"](f"127.0.0.1:{tower.port}")
    out.start()
    block = np.zeros(441, "f4")
    out.write(block)
    route(phone.port, True)
    out.write(block)
    assert out.active
    route(phone.port, False)
    out.write(block)
    out.close()
    time.sleep(0.2)
    assert (len(tower.got), len(phone.got)) == (2 * 441 * 4, 441 * 4)


def test_the_voice_off_flag_is_for_the_desk_not_his_phone(route, tmp_path, monkeypatch):
    """12-22: the flag from 12-19 (roommate in) would have left Unmute on the phone doing nothing."""
    import asyncio
    import iris_body_host as host
    from brain import host_hold
    from voice import wren_voice_status as packaged   # the host's copy of the module
    monkeypatch.setattr(packaged, "PHONE_ROUTE", status.PHONE_ROUTE)
    monkeypatch.setattr(host, "_voice_flag_says_off", lambda path: True)
    status.VOICE_OFF.write_text('{"off": true}')

    def listens():
        asked = []

        def daemon(cmd, *a, **k):
            asked.append(cmd)
            if cmd == "listen":
                raise SystemExit
            return "{}"
        monkeypatch.setattr(host, "daemon_cmd", daemon)

        async def main():
            gate = asyncio.Event()
            gate.set()
            await asyncio.wait_for(host.voice_reader(asyncio.Queue(), asyncio.get_running_loop(), gate), 3)
        try:
            asyncio.run(main())
        except (SystemExit, asyncio.TimeoutError):
            pass
        return "listen" in asked

    def mouth_off():
        return host_hold.VoiceFlagCache(path=str(status.VOICE_OFF)).off()

    route(5, False)
    assert status.is_muted() and mouth_off() and not listens()
    route(5, True)
    assert not status.is_muted() and not mouth_off() and listens()
