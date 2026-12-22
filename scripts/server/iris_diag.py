#!/usr/bin/env python3
"""iris_diag — "why is Iris silent?" without needing Iris (Zeke 12-16, before the room move).

Runs as its own user unit (iris-diag.service), independent of the runtime, so it still answers when I'm down.
  serve       HTTP :5880 (firewalled like :5876) — GET /diag = JSON facts + one plain-English verdict,
              GET /log?name=<key> = last lines of that log. Every 60 s it also writes the verdict to the
              server's front-panel LCD (iDRAC Redfish) with the time, so a stale message LOOKS stale.
  lcd TEXT    write TEXT to the LCD once (ExecStop uses it: "IRIS OFF hh:mm").
  check       print the JSON once.
iDRAC host/creds come from ~/.iris_private.env (IDRAC_HOST/IDRAC_USER/IDRAC_PASS) — never in the repo.
"""
import json, os, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PORT = 5880
UNITS = ["iris-stack", "iris-mouth", "iris-ears", "iris-postoffice"]
LOGS = {  # key -> command (all read-only)
    "network": ["journalctl", "-t", "iris-net-heal", "-n", "60", "--no-pager"],
    "networkd": ["journalctl", "-u", "systemd-networkd", "-n", "60", "--no-pager"],
    "brain": ["journalctl", "--user", "-u", "iris-stack", "-n", "80", "--no-pager"],
    "voice": ["journalctl", "--user", "-u", "iris-mouth", "-n", "60", "--no-pager"],
    "ears": ["journalctl", "--user", "-u", "iris-ears", "-n", "60", "--no-pager"],
    "postoffice": ["journalctl", "--user", "-u", "iris-postoffice", "-n", "60", "--no-pager"],
    "new_room": [os.path.expanduser("~/IRIS/scripts/server/new_room_check.sh")],
}


def sh(cmd, t=10):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=t).stdout.strip()
    except Exception as e:
        return f"({type(e).__name__})"


def env():
    out = {}
    try:
        for line in open(os.path.expanduser("~/.iris_private.env")):
            k, _, v = line.strip().partition("=")
            if k.startswith("IDRAC_"):
                out[k] = v
    except OSError:
        pass
    return out


def brain_alive():
    """A `claude` in iris-stack's own cgroup. `pgrep -x claude` alone also matched the helpers (iris-worker-* units)."""
    for pid in sh(["pgrep", "-x", "claude"]).split():
        try:
            if "/iris-stack.service" in open(f"/proc/{pid}/cgroup").read():
                return True
        except OSError:
            pass
    return False


def check():
    gw = sh(["sh", "-c", "ip route | awk '/^default/{print $3; exit}'"])
    f = {
        "ts": time.time(),
        "has_ip": bool(sh(["sh", "-c", "ip -4 -o addr show scope global | head -1"])),
        "gateway": bool(gw) and sh(["ping", "-c1", "-W2", gw]).find(" 0% packet loss") >= 0,
        "dns": bool(sh(["getent", "hosts", "api.anthropic.com"], 6)),
        "internet": sh(["curl", "-s", "-o", "/dev/null", "-m", "8", "-w", "%{http_code}", "https://api.anthropic.com/"], 10) not in ("", "000"),
        "discord": sh(["curl", "-s", "-o", "/dev/null", "-m", "8", "-w", "%{http_code}", "https://discord.com/api/v10/gateway"], 10) not in ("", "000"),
        "tailscale": sh(["sh", "-c", "tailscale status --json 2>/dev/null | python3 -c 'import json,sys;print(json.load(sys.stdin).get(\"BackendState\",\"\"))'"]),
        "units": {u: sh(["systemctl", "--user", "is-active", u]) for u in UNITS},
        "brain_proc": brain_alive(),
        "uptime_s": float(open("/proc/uptime").read().split()[0]),
    }
    # One verdict, in the order Zeke should fix things (network first — nothing else works without it).
    if not f["has_ip"] or not f["gateway"]:
        v = "NO NETWORK - check the cable from the eero to the server, and that the eero is on"
    elif not f["dns"] or not f["internet"]:
        v = "NO INTERNET - the eero has no internet (check the eero app; Boingo may need a sign-in)"
    elif f["units"]["iris-stack"] != "active" or not f["brain_proc"]:
        v = "STARTING" if f["uptime_s"] < 600 else "BRAIN DOWN - network is fine but I'm not running"
    elif not f["discord"]:
        v = "DISCORD UNREACHABLE - internet ok but Discord blocked"
    else:
        v = "OK"
    f["verdict"] = v
    return f


def lcd(text):
    e = env()
    if not e.get("IDRAC_PASS"):
        return False
    body = json.dumps({"Attributes": {"LCD.1.Configuration": "User Defined", "LCD.1.UserDefinedString": text[:62]}})
    code = sh(["curl", "-sk", "-m", "15", "-o", "/dev/null", "-w", "%{http_code}", "-u", f"{e.get('IDRAC_USER', 'root')}:{e['IDRAC_PASS']}",
               "-X", "PATCH", "-H", "Content-Type: application/json", "-d", body,
               f"https://{e['IDRAC_HOST']}/redfish/v1/Managers/System.Embedded.1/Attributes"], 20)
    return code == "200"


def lcd_loop(state):
    last, last_ts = None, 0
    while True:
        f = check()
        state["diag"] = f
        short = "IRIS " + f["verdict"].split(" - ")[0]
        if short != last or time.time() - last_ts > 600:  # refresh the clock every 10 min so stale is visible
            if lcd(f"{short} {time.strftime('%m-%d %H:%M')}"):
                last, last_ts = short, time.time()
        time.sleep(60)


class H(BaseHTTPRequestHandler):
    state = {}

    def _send(self, code, body, ctype="application/json"):
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/diag":
            f = check() if parse_qs(u.query).get("fresh") else (H.state.get("diag") or check())
            self._send(200, json.dumps(f))
        elif u.path == "/log":
            name = (parse_qs(u.query).get("name") or [""])[0]
            if name not in LOGS:
                return self._send(404, json.dumps({"error": "unknown log", "known": list(LOGS)}))
            self._send(200, sh(LOGS[name], 40), "text/plain; charset=utf-8")
        else:
            self._send(404, json.dumps({"known": ["/diag", "/log?name=" + "|".join(LOGS)]}))

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "check"
    if mode == "lcd":
        sys.exit(0 if lcd(" ".join(sys.argv[2:])) else 1)
    if mode == "check":
        print(json.dumps(check(), indent=1))
        sys.exit(0)
    threading.Thread(target=lcd_loop, args=(H.state,), daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
