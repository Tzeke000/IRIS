"""reminder — reminders that survive my restarts and reboots (Zeke 2026-10-07, "#3").

Each reminder is a row in state/reminders.json. The systemd timer iris-reminders.timer runs
scripts/fire_reminder.py every 30 s; that DMs Zeke whatever is due (late ones too, saying how late),
tells cognition through the chat bridge and marks the row fired. (Until 12-22 this was a one-shot
Windows scheduled task per reminder, which cannot exist on the server: adding one raised an error.)

params:
  action=add  text='take the trash out'  when='in 20m' | 'in 2h' | 'in 1d' | 'at 17:30' | 'tomorrow 9:00'
              | '2026-10-08 07:15'  (local time; 'at HH:MM' already past today => tomorrow)
  action=list                      (pending first; add all=true for fired/cancelled too)
  action=cancel id=<id>
"""
from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from tools.tool_registry import register_tool

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / "state" / "reminders.json"


import contextlib
import os


@contextlib.contextmanager
def _locked():
    """Cross-PROCESS lock (the tool in the runtime and fire_reminder.py under its timer both write the
    store): an exclusive lock file, treated as stale after 30 s."""
    lock = STORE.with_suffix(".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    end = time.time() + 10
    while True:
        try:
            os.close(os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > 30:
                    lock.unlink()
                    continue
            except OSError:
                pass
            if time.time() > end:
                raise TimeoutError("reminder store is locked")
            time.sleep(0.05)
    try:
        yield
    finally:
        try:
            lock.unlink()
        except OSError:
            pass


def _load() -> dict:
    try:
        return json.loads(STORE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(d: dict) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    tmp.replace(STORE)


def update_row(rid: str, **fields) -> dict | None:
    with _locked():
        d = _load()
        if rid not in d:
            return None
        d[rid].update(fields)
        _save(d)
        return d[rid]


def parse_when(s: str, now: datetime | None = None) -> datetime:
    now = now or datetime.now()
    s = s.strip().lower()
    m = re.fullmatch(r"in\s+(\d+(?:\.\d+)?)\s*(s|sec|secs|seconds?|m|min|mins|minutes?|h|hr|hrs|hours?|d|days?)", s)
    if m:
        n, u = float(m.group(1)), m.group(2)[0]
        return now + timedelta(**{{"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}[u]: n})
    m = re.fullmatch(r"(?:at\s+)?(tomorrow\s+)?(?:at\s+)?(\d{1,2}):(\d{2})\s*(am|pm)?", s)
    if m:
        h, mi = int(m.group(2)), int(m.group(3))
        if m.group(4) == "pm" and h < 12:
            h += 12
        if m.group(4) == "am" and h == 12:
            h = 0
        t = now.replace(hour=h, minute=mi, second=0, microsecond=0)
        if m.group(1):
            t += timedelta(days=1)
        elif t <= now:
            t += timedelta(days=1)
        return t
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%m/%d %H:%M"):
        try:
            t = datetime.strptime(s, fmt)
            if fmt == "%m/%d %H:%M":
                t = t.replace(year=now.year)
            return t
        except ValueError:
            pass
    raise ValueError(f"can't read when='{s}' (try 'in 20m', 'at 17:30', 'tomorrow 9:00', '2026-10-08 07:15')")


def _tool_reminder(params: dict[str, Any], g: dict[str, Any]) -> dict[str, Any]:
    a = str(params.get("action") or "list").lower()
    store = _load()
    if a == "add":
        text = str(params.get("text") or "").strip()
        if not text:
            return {"ok": False, "error": "text required"}
        try:
            due = parse_when(str(params.get("when") or ""))
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        if due <= datetime.now() + timedelta(seconds=20):
            return {"ok": False, "error": "that time is in the past (or under 20 s away)"}
        rid = uuid.uuid4().hex[:8]
        at = due.strftime("%Y-%m-%dT%H:%M:%S")
        with _locked():
            store = _load()
            store[rid] = {"id": rid, "text": text, "due_iso": at, "due_ts": due.timestamp(),
                          "created_ts": time.time(), "status": "pending"}
            _save(store)
        return {"ok": True, "id": rid, "due": at, "text": text}
    if a == "list":
        rows = sorted(store.values(), key=lambda r: (r.get("status") != "pending", r.get("due_ts", 0)))
        if not params.get("all"):
            rows = [r for r in rows if r.get("status") == "pending"]
        return {"ok": True, "reminders": [{k: r.get(k) for k in ("id", "text", "due_iso", "status")} for r in rows]}
    if a == "cancel":
        rid = str(params.get("id") or "")
        r = store.get(rid)
        if not r:
            return {"ok": False, "error": f"no reminder {rid}"}
        update_row(rid, status="cancelled")
        return {"ok": True, "cancelled": rid, "text": r["text"]}
    return {"ok": False, "error": "action must be add|list|cancel"}


register_tool(
    "reminder",
    "Reminders that survive restarts and reboots: action=add text='...' when='in 20m'|'at 17:30'|"
    "'tomorrow 9:00'|'2026-10-08 07:15' · action=list [all=true] · action=cancel id=.... A systemd timer "
    "DMs Zeke on Discord at the time (late-but-delivered if the server was off) and tells me through the chat bridge.",
    2,
    _tool_reminder,
)
