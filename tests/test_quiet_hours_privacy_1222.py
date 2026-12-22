"""The 05:10 pass of voice_quiet_hours.sh may only lift the mute IT set. Real scripts, fake clock + systemctl."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "scripts" / "server"


@pytest.fixture
def room(tmp_path):
    (tmp_path / "scripts/server").mkdir(parents=True)
    (tmp_path / "state").mkdir()
    (tmp_path / "bin").mkdir()
    for n in ("voice_quiet_hours.sh", "privacy.sh"):
        shutil.copy(SRC / n, tmp_path / "scripts/server" / n)
    (tmp_path / "bin/systemctl").write_text("#!/bin/sh\nexit 0\n")
    (tmp_path / "bin/date").write_text('#!/bin/sh\n[ "$1" = "+%H:%M" ] && { echo "$FAKE_HM"; exit; }\nexec /bin/date "$@"\n')
    for f in (tmp_path / "bin").iterdir():
        f.chmod(0o755)

    class Room:
        flag = tmp_path / "state/voice_deliberately_off.json"

        def run(self, script, *args, at="12:00"):
            subprocess.run(["bash", str(tmp_path / "scripts/server" / script), *args], check=True, capture_output=True,
                           env={**os.environ, "PATH": f"{tmp_path}/bin:{os.environ['PATH']}", "FAKE_HM": at})

        def muted(self):
            return self.flag.exists() and json.loads(self.flag.read_text())["off"] is True
    return Room()


def test_plain_night_mutes_and_unmutes(room):
    room.run("voice_quiet_hours.sh", at="22:35")
    assert room.muted()
    room.run("voice_quiet_hours.sh", at="05:10")
    assert not room.flag.exists()


def test_privacy_switched_on_at_night_keeps_the_mic_muted_in_the_morning(room):
    room.run("voice_quiet_hours.sh", at="22:35")
    room.run("privacy.sh", "on", at="23:00")
    for t in ("05:10", "05:15"):
        room.run("voice_quiet_hours.sh", at=t)
        assert room.muted(), "privacy is ON but the room mic went live"
    room.run("privacy.sh", "off", at="09:00")
    assert not room.flag.exists(), "privacy off must give the ears back"


def test_a_deliberate_mute_written_at_night_survives_the_morning(room):
    room.run("voice_quiet_hours.sh", at="22:35")
    room.flag.write_text('{"off": true, "why": "Zeke: mic stays muted"}')
    room.run("voice_quiet_hours.sh", at="05:10")
    assert room.muted()


def test_a_leftover_off_false_file_does_not_cancel_quiet_hours(room):
    room.flag.write_text('{"off": false}')
    room.run("voice_quiet_hours.sh", at="22:35")
    assert room.muted()


def test_privacy_mutes_even_over_an_off_false_file(room):
    room.flag.write_text('{"off": false}')
    room.run("privacy.sh", "on")
    assert room.muted()
