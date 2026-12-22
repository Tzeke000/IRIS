"""The "Hear sounds" switch: orb_http's routes, on a control file of their own."""
import json

import pytest
from fastapi.testclient import TestClient

from brain import orb_http


@pytest.fixture
def orb(tmp_path, monkeypatch):
    monkeypatch.setattr(orb_http, "_voice_control_path", lambda: tmp_path / "voice_control.json")
    monkeypatch.setattr(orb_http, "_SOUNDS_FILE", tmp_path / "sounds.json", raising=False)
    (tmp_path / "voice_control.json").write_text('{"mic_muted": true, "stream_asr": "on", "grace_resume_s": 1.2}')
    c = TestClient(orb_http.app, base_url="http://127.0.0.1")
    c.dir = tmp_path
    return c


def test_the_switch_keeps_every_other_setting(orb):
    assert orb.get("/api/v1/hear_sounds").json() == {"ok": True, "on": False, "sounds": []}
    assert orb.post("/api/v1/hear_sounds", json={"on": True}).json()["on"] is True
    assert orb.get("/api/v1/hear_sounds").json()["on"] is True
    assert orb.post("/api/v1/voice_input/toggle", json={"muted": False}).json() == {"ok": True, "muted": False}
    assert json.loads((orb.dir / "voice_control.json").read_text()) == {
        "mic_muted": False, "stream_asr": "on", "grace_resume_s": 1.2, "hear_sounds": True}
    assert [f.name for f in orb.dir.iterdir()] == ["voice_control.json"]       # no temp file left behind


def test_only_true_or_false(orb):
    before = (orb.dir / "voice_control.json").read_text()
    for bad in ({}, {"on": "yes"}, {"on": 1}, {"on": None}):
        assert orb.post("/api/v1/hear_sounds", json=bad).status_code == 422, bad
    assert (orb.dir / "voice_control.json").read_text() == before


def test_a_broken_settings_file_is_not_overwritten(orb):
    (orb.dir / "voice_control.json").write_text('{"stream_asr": "on", ')
    for url, body in (("/api/v1/hear_sounds", {"on": True}), ("/api/v1/voice_input/toggle", {"muted": True})):
        assert orb.post(url, json=body).json()["ok"] is False
    assert (orb.dir / "voice_control.json").read_text() == '{"stream_asr": "on", '


def test_the_last_ten_sounds(orb):
    (orb.dir / "sounds.json").write_text(json.dumps([[i, f"Dog {i}"] for i in range(50)]))
    got = orb.get("/api/v1/hear_sounds").json()["sounds"]
    assert len(got) == 10 and got[-1] == [49, "Dog 49"]


def test_a_foreign_page_cannot_flip_it(orb):
    r = orb.post("/api/v1/hear_sounds", json={"on": True}, headers={"Origin": "https://example.com"})
    assert r.status_code == 403 and orb.get("/api/v1/hear_sounds").json()["on"] is False
