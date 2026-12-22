#!/usr/bin/env python3
"""jobs.py [HOURS=24] — what my background jobs are REALLY doing, read live from systemd + its journal.
Why (12-21): I told Zeke a deploy was running 1.5 h after it was OOM-killed, because I quoted my handoff note.
Run this before saying (or writing in a handoff) that any job is running."""
import json, re, subprocess, sys, time

ENDS = {"d9b373ed55a64feb8242e02dbe79a49c": "DEAD", "9d1aaa27d60140bd96365438aad20286": "STOPPED"}  # systemd MESSAGE_IDs
STARTED = "39f53479d3a045ac8e11786248231fbf"
NOISE = re.compile(r"iris-(incident|nudge)")


def classify(events, active, installed):
    """journal events (oldest first) → {unit: (state, started_ts, ended_ts, why)}; a unit with no failure/stop record = done"""
    out = {}
    for e in events:
        u, mid, ts = e.get("USER_UNIT", ""), e.get("MESSAGE_ID"), int(e["__REALTIME_TIMESTAMP"]) / 1e6
        if not u.startswith("iris-") or not u.endswith(".service") or u in installed or "@" in u or NOISE.match(u):
            continue
        if mid == STARTED:
            out[u] = ("done", ts, None, "")
        elif mid in ENDS:
            m = re.search(r"result '([^']+)'", str(e["MESSAGE"]))
            out[u] = (ENDS[mid], out.get(u, (0, None))[1], ts, m.group(1) if m else "")
    for u in active:
        if u not in installed and not NOISE.match(u):
            out[u] = ("RUNNING", out.get(u, (0, None))[1], None, "")
    return out


def sc(*a):
    return subprocess.run(["systemctl", "--user", *a, "--no-legend", "--plain", "--no-pager"],
                          capture_output=True, text=True, check=True).stdout.splitlines()


def main():
    hours = float(sys.argv[1]) if len(sys.argv) > 1 else 24
    j = subprocess.run(["journalctl", "--user", f"--since=-{int(hours * 60)}min", "-o", "json", "--no-pager",
                        "--output-fields=MESSAGE,MESSAGE_ID,USER_UNIT", "MESSAGE_ID=" + STARTED,
                        *("MESSAGE_ID=" + m for m in ENDS)], capture_output=True, text=True, check=True).stdout
    files = {ln.split()[0]: ln.split()[1] for ln in sc("list-unit-files")}
    installed = {u for u, state in files.items() if state != "transient"}
    active = {ln.split()[0] for ln in sc("list-units", "--type=service", "--state=active,activating", "iris-*")}
    jobs = classify([json.loads(x) for x in j.splitlines()], active, installed)
    hm = lambda t: time.strftime("%m-%d %H:%M", time.localtime(t)) if t else "?"   # noqa: E731
    order = {"RUNNING": 0, "DEAD": 1, "STOPPED": 2, "done": 3}
    for u, (state, t0, t1, why) in sorted(jobs.items(), key=lambda kv: (order[kv[1][0]], -(kv[1][1] or 0))):
        print(f"{state:8} {u[5:-8]:44} started {hm(t0)}" + (f" · ended {hm(t1)}" if t1 else "") + (f" · {why}" if why else ""))
    for u, state in files.items():
        if u.endswith(".timer") and state == "transient":
            nxt = subprocess.run(["systemctl", "--user", "show", u, "-p", "NextElapseUSecRealtime", "--value"],
                                 capture_output=True, text=True).stdout.strip()
            if nxt: print(f"SCHEDULED {u[5:-6]:43} {nxt}")
    if not jobs: print(f"no jobs in the last {hours:g} h")


if __name__ == "__main__":
    main()
