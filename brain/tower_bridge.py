"""tower_bridge — run one action in Zeke's desktop session on the tower (scripts/desktop_bridge.py over SSH).
The JSON args go over stdin, so nothing from them ever reaches a Windows command line."""
from __future__ import annotations

import json
import subprocess
from typing import Any

_REPO = r"D:\Wren-Companion"
_CMD = rf"{_REPO}\.venv\Scripts\python.exe {_REPO}\scripts\desktop_bridge.py submit "


def tower_bridge(action: str, args: dict[str, Any], timeout: float = 45.0) -> dict[str, Any]:
    try:
        cp = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", "tower", f"{_CMD}{action} -"],
                            input=json.dumps(args), capture_output=True, text=True, timeout=timeout)
        return json.loads(cp.stdout.strip().splitlines()[-1])
    except (subprocess.TimeoutExpired, IndexError, ValueError) as e:
        return {"ok": False, "error": f"the tower did not answer ({type(e).__name__})"}
