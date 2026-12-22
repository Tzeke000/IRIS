# SELF_ASSESSMENT: I trigger a self-restart only after verifying that something
# will act on it AND a recent memory save exists. Refuses if either check fails.
"""
safe_restart tool (deployment failsafe layer 1).

Before writing .tmp/restart_cc.flag:
  1. a memory file was saved in the last 10 min (pre-restart contract);
  2. scripts/server/iris_supervise.sh is running: it is what sees the flag (within seconds) and restarts me.
     Without it the flag does nothing. (Until 12-22 this looked for the tower watchdog's heartbeat file, which
     the server never has, so it always refused.)
"""
from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any

from tools.tool_registry import register_tool

_BASE_DIR = Path(__file__).parent.parent.parent
_PRE_RESTART_MEMORY_WINDOW_S = 600
from brain.iris_paths import paths as _iris_paths  # 2026-10-07 server port: no drive-letter memory dir
_AUTO_MEMORY_DIR = Path(
    str(_iris_paths.memory_dir)
)


def _check_recent_memory_save() -> dict[str, Any]:
    if not _AUTO_MEMORY_DIR.is_dir():
        return {"ok": False, "age_seconds": None, "file": None,
                "message": f"memory dir not found at {_AUTO_MEMORY_DIR}"}
    now = time.time()
    most_recent_ts = 0.0
    most_recent_name = ""
    for f in _AUTO_MEMORY_DIR.glob("*.md"):
        try:
            mt = f.stat().st_mtime
        except Exception:
            continue
        if mt > most_recent_ts:
            most_recent_ts = mt
            most_recent_name = f.name
    if most_recent_ts == 0.0:
        return {"ok": False, "age_seconds": None, "file": None,
                "message": f"no .md files under {_AUTO_MEMORY_DIR}"}
    age = now - most_recent_ts
    if age > _PRE_RESTART_MEMORY_WINDOW_S:
        return {"ok": False, "age_seconds": age, "file": most_recent_name,
                "message": (
                    f"pre-restart contract violation: most recent memory "
                    f"file ({most_recent_name}) is {age/60:.1f}min old; "
                    f"required within "
                    f"{_PRE_RESTART_MEMORY_WINDOW_S//60}min. Save handoff "
                    f"first, or pass force=true to override (emergency only)."
                )}
    return {"ok": True, "age_seconds": age, "file": most_recent_name,
            "message": f"pre-restart save verified ({most_recent_name}, {age:.0f}s old)"}


def supervisor_pid() -> int | None:
    out = subprocess.run(["pgrep", "-f", r"^bash \S*iris_supervise\.sh"], capture_output=True, text=True).stdout.split()
    return int(out[0]) if out else None


def _safe_restart(params: dict[str, Any], g: dict[str, Any]) -> dict[str, Any]:
    reason = str(params.get("reason") or "iris_requested").strip()[:500]
    force = bool(params.get("force") or False)
    base = Path(g.get("BASE_DIR") or _BASE_DIR)

    # Check 1: memory save
    mem_check = _check_recent_memory_save()
    if not mem_check["ok"] and not force:
        return {
            "ok": False,
            "error": "pre_restart_save_required",
            "memory_check": mem_check,
            "message": mem_check["message"],
            "hint": (
                f"Save a handoff memory file to {_AUTO_MEMORY_DIR} "
                "(e.g. handoff_YYYY-MM-DD_<context>.md), update MEMORY.md, "
                "then retry. Or pass force=true to override (emergencies only)."
            ),
        }

    pid = supervisor_pid()
    if pid is None and not force:
        return {"ok": False, "error": "supervisor_not_running", "memory_check": mem_check,
                "message": "iris_supervise.sh is not running, so nothing would act on the restart flag."}

    # Both checks pass (or force=true) -- write the flag
    flag_path = base / ".tmp" / "restart_cc.flag"
    flag_path.parent.mkdir(parents=True, exist_ok=True)
    flag_path.write_text(reason, encoding="utf-8")

    deadline = time.time() + 10.0
    while flag_path.exists() and time.time() < deadline:
        time.sleep(0.25)
    if not flag_path.exists():
        return {"ok": True, "memory_check": mem_check, "supervisor_pid": pid,
                "message": f"Restart flag taken by the supervisor; restart in progress. Reason: {reason}"}
    return {"ok": False, "error": "flag_not_consumed", "memory_check": mem_check, "supervisor_pid": pid,
            "message": f"The supervisor did not take the flag within 10 s. It is still at {flag_path} and WILL "
                       "restart me whenever the supervisor sees it; delete it to abort."}


register_tool(
    name="safe_restart",
    description=(
        "Restart me through the supervisor, with pre-flight checks: a memory save in the last 10 min AND "
        "iris_supervise.sh running. Refuses if either fails; force=true overrides (emergencies only). "
        "Reason string max 500 chars."
    ),
    tier=1,
    handler=_safe_restart,
)
