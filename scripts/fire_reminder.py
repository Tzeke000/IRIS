"""scripts/fire_reminder.py [id] — fire every reminder that is due (iris-reminders.timer, every 30 s), or just <id>.

For each: DM Zeke on Discord (reaches his phone anywhere), drop a note into my chat bridge so cognition
knows it fired, mark the row fired. Zeke 2026-10-07: reminders, "#3".
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / "state" / "reminders.json"
LOG = ROOT / "state" / "reminders_log.jsonl"
sys.path.append(str(Path(__file__).resolve().parent))
sys.path.append(str(ROOT))


def log(**kw):
    try:
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": round(time.time(), 1), **kw}) + "\n")
    except Exception:
        pass


def main() -> int:
    try:
        store = json.loads(STORE.read_text(encoding="utf-8"))
    except Exception:
        store = {}
    if len(sys.argv) > 1:
        return fire(sys.argv[1], store)
    due = [i for i, r in store.items() if r.get("status") == "pending" and float(r["due_ts"]) <= time.time()]
    return max([fire(i, store) for i in due], default=0)


def fire(rid: str, store: dict) -> int:
    r = store.get(rid)
    if not r or r.get("status") != "pending":
        log(event="skip", id=rid, why="missing or not pending")
        return 0
    late_min = max(0, round((time.time() - float(r["due_ts"])) / 60))
    text = f"⏰ Reminder: {r['text']}" + (f"  (was due {late_min} min ago — I was offline)" if late_min >= 5 else "")
    from tools.system.reminder_task_tool import update_row     # same cross-process lock + atomic write
    update_row(rid, status="firing")                           # claim first: a crash must not DM him every 30 s
    sent = False
    try:
        import discord_dm_user as dm
        from _private import priv
        import requests
        token = dm.load_token()
        uid = priv("zeke_discord_user_id")
        h = {"Authorization": f"Bot {token}", "Content-Type": "application/json"}
        ch = requests.post("https://discord.com/api/v10/users/@me/channels", headers=h,
                           json={"recipient_id": uid}, timeout=15).json()["id"]
        sent = requests.post(f"https://discord.com/api/v10/channels/{ch}/messages", headers=h,
                             json={"content": text}, timeout=15).status_code in (200, 201)
    except Exception as e:  # noqa: BLE001
        log(event="dm_error", id=rid, error=repr(e)[:200])
    if not sent:
        update_row(rid, status="pending")                      # the timer tries again in 30 s
        return 1
    try:
        from brain import iris_chat
        iris_chat.configure(ROOT) if hasattr(iris_chat, "configure") else None
        iris_chat.submit(f"[REMINDER FIRED — timer, not Zeke typing] \"{r['text']}\" — Discord DM "
                         f"sent. If a live frame shows him in the room you may also say it "
                         f"aloud. Reply with chat_reply (one short line ok — it's a log).")
    except Exception as e:  # noqa: BLE001
        log(event="bridge_error", id=rid, error=repr(e)[:200])
    update_row(rid, status="fired", fired_ts=time.time(), dm_sent=True)
    log(event="fired", id=rid, sent=sent, late_min=late_min)
    return 0


if __name__ == "__main__":
    sys.exit(main())
