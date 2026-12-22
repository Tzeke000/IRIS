"""The app may only read tts fields the snapshot really serves (12-22: it read `tts_amplitude`, the server says `amplitude`,
so the desktop widget's eye never moved with the voice)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_app_reads_only_served_tts_keys():
    src = (ROOT / "brain/orb_http.py").read_text(encoding="utf-8")
    block = src[src.index('        "tts": {\n'):src.index('        "voice": {\n')]
    served = set(re.findall(r'^\s+"(\w+)":', block, re.M)) - {"tts"}
    assert "tts_speaking" in served
    read = {k for f in (ROOT / "apps/ava-control/src").rglob("*.ts*") if f.name != "api.ts"
            for k in re.findall(r"\btts\??\.(\w+)", f.read_text(encoding="utf-8"))}
    assert read and read <= served, f"the app reads {read - served}, never served"
