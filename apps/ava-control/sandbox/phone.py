"""The phone page (src/phone) in a phone-sized Chromium behind a fake window.IrisPhone: is there a state he can't get out of?
  npx vite build -c vite.phone.config.ts --outDir DIST && python sandbox/phone.py DIST [--shots DIR] [name ..]
Needs playwright; SANDBOX_CHROME = the browser when playwright has none of its own. Everything in the feeds is made up."""
import argparse, functools, http.server, json, os, pathlib, subprocess, sys, threading, time
from concurrent.futures import ThreadPoolExecutor

from playwright.sync_api import sync_playwright

NOW = time.time()
SIZE = {"width": 412, "height": 869}         # 1080x2400 at 2.625, minus the system bars


def link(label, ok, detail="", every=60):
    return {"label": label, "ok": ok, "detail": detail, "checked_ts": NOW, "age_s": 4, "every_s": every}


def graph(n=420):
    words = {"memory": "restart handoff rule server voice camera painting letter orbit tide", "topic": "weather music garden bridge",
             "person": "neighbour teacher", "curiosity": "why tides turn", "opinion": "short answers win", "self": "who I am"}
    kinds = [k for k in words for _ in range(9 if k == "memory" else 2)]
    nodes = []
    for i in range(n):
        k = kinds[i % len(kinds)]
        w = words[k].split()
        nodes.append({"id": f"n{i}", "label": f"{w[i % len(w)]} {i}", "type": k, "weight": .2 + (i * 7 % 10) / 12,
                      "last_activated": NOW - (i * 37 % 400) * 3600, "activation_count": i % 9, "color": "#4299e1", "notes": ""})
    return {"nodes": nodes, "edges": [{"source": f"n{i}", "target": f"n{i * 7 % n}", "relationship": "about", "strength": .5,
                                       "last_fired": 0} for i in range(n)]}


GRAPH = graph()
CONSOLE = "\n".join(["[host] <- voice turn received; thinking...", "", "  . tool: time_check", "  + 14:02, Tuesday",
                     "It's two minutes past two, so you have time for a coffee first.", "", "[host] (background segment)", "",
                     "  . shell: scripts/server/selfcheck.sh | tail -4", "  + ok one of me: tmux 1, host 1, runtime 1", "  + ok disk: 61% used",
                     "  + ok backup: last night, 04:10", "All checks pass. Nothing needs you.", "", "[host] <- chat turn received; thinking...",
                     "  . read: docs/PLAN.md", "  + 212 lines", "  . shell: curl -H 'Authorization: Bearer [hidden]' localhost:8080/jobs",
                     "  + 3 jobs, 1 running", "The render is on frame 180 of 240. About four minutes left."] * 4)
FEEDS = {
    "snapshot": {"ts": NOW, "mood": {"primary_emotion": "calmness", "raw_mood": {"energy": .5}}, "connectivity": {"online": True},
                 "brain_graph": {"nodes_by_type": {"memory": 210, "topic": 70}, "most_activated": "restart 0"}},
    "history": [{"role": r, "modality": m, "source": s, "ts": NOW - 300 + i, "content": c} for i, (r, m, s, c) in enumerate([
        ("user", "voice", "zeke", "Is the *render* done?\n[pace: 1.4s | 180 wpm]"),
        ("assistant", "voice", "iris", "[warm] Almost. It's on frame 180 of 240, about four minutes left."),
        ("user", "voice", "zeke", "[barge-in] [cut mid-sentence at: \"about four [calm] minutes\" | 0 sentence(s) fully heard, 1 never played] Okay, tell me when I can look at it"),
        ("assistant", "voice", "iris", "I will. Do you want the first still now, or wait for the whole clip?"),
        ("user", "chat", "zeke", "[ZEKE PRESENCE @ 14:01:00 - network watcher] phone back on the wifi"),
        ("user", "chat", "zeke", "The whole clip, I'm out walking"),
        ("assistant", "chat", "iris", "Then enjoy the walk. I'll have it ready when you're back.")])],
    "board": {"ok": True, "ts": NOW, "host": {"role": "server", "hostname": "home"}, "model": "claude-opus", "sample_age_s": 1,
              "cpu": {"percent": 23.4, "cores": 24, "temp_c": None},
              "host_cpus": [{"socket": 0, "threads": 40, "percent": 31.0, "temp_c": 54}, {"socket": 1, "threads": 40, "percent": 12.0, "temp_c": 49}],
              "ram": {"used_gb": 41.2, "total_gb": 126, "percent": 33}, "gpu": [{"name": "GPU", "util_pct": 64, "mem_used_mb": 21900,
              "mem_total_mb": 32768, "temp_c": 61}], "disk": {"path": "/", "used_gb": 301, "total_gb": 492, "percent": 61, "read_mb_s": 1.2,
              "write_mb_s": 14.8, "all": [{"path": "/", "used_gb": 301, "total_gb": 492, "percent": 61}, {"path": "/data", "used_gb": 1480, "total_gb": 1740, "percent": 85}]},
              "net": {"iface": "eth0", "rx_mbps": 3.4, "tx_mbps": 1.1}, "camera_fps": 15,
              "links": {"tower_ssh": link("Server reaches the tower", True, "SSH answered"), "desktop_bridge": link("Desktop bridge", False, "no answer (rc 124): timed out after 40s"),
                        "wake_on_lan": link("Wake-on-LAN (tower)", True, "enabled"), "post_office": link("Post-office (letters)", True),
                        "mouth": link("Mouth service", True), "ears": link("Ears service", None, "iris-ears running but GATED OFF: nighttime quiet hours, back at 05:10"),
                        "mic_link": link("Mic link (tower headset)", True)}},
    "diag": {"ts": NOW, "has_ip": True, "gateway": True, "dns": True, "internet": True, "discord": True, "tailscale": "Running",
             "units": {"iris-stack": "active"}, "brain_proc": True, "uptime_s": 266000, "verdict": "OK"},
    "services": {"ts": NOW, "units": {"diag": "active", "ears": "active", "mouth": "active", "phone-gateway": "active", "postoffice": "active",
                 "presence": "active", "stack": "active", "stream-asr": "active", "vector-brain": "failed", "wirepod": "active"}},
    "link": {"ts": NOW, "ms": 47}, "failing": [],
    "console": {"text": CONSOLE},
    "brain": GRAPH, "active": {"active_nodes": GRAPH["nodes"][:5]},
    "tools": {"tools": [{"name": f"tool_{i}", "description": ""} for i in range(90)]},
    "sounds": {"ok": True, "on": False, "sounds": [[NOW - 93000, "Rain"], [NOW - 5400, "Microwave oven"], [NOW - 1500, "Dog"], [NOW - 1450, "Dog"], [NOW - 240, "Knock"]]},
    "debug": "=== Iris debug export @ 14:02:11 ===\n\n[engines]\n  stt: ready\n  insightface: ready\n\n[perception]\n  face_count: 0\n\n[mood]\n  current_mood: calm\n",
}
LIVE = {"state": "listening", "amp": 0, "mic": True, "camera": False, "looking": False, "paired": True, "micAllowed": True, "problem": None, "note": None, "seq": 1}
FAKE = """([live, feeds]) => {
  if (HIDE) Object.defineProperty(document, 'hidden', { get: () => true });      // software WebGL would eat the whole CPU
  else {                     // the pictures show the eye as a phone's GPU draws it, not the flat one software GL falls back to
    localStorage.setItem('iris.perf', '{"activeFps": 0.4, "idleFps": 0.4}');       // slow is expected here: keep the sharp eye
    const set = Storage.prototype.setItem, par = WebGL2RenderingContext.prototype.getParameter;
    Storage.prototype.setItem = function (k, v) { if (k !== 'iris.cy.tooSlow') set.call(this, k, v); };
    WebGL2RenderingContext.prototype.getParameter = function (p) { return p === 0x9246 || p === 0x1F01 ? 'phone' : par.call(this, p); };
  }
  window.L = live; window.F = feeds; window.CALLS = [];
  const fresh = () => { const t = Date.now() / 1000; for (const k of ['board', 'diag', 'services', 'link', 'snapshot']) if (F[k] && !window.FROZEN) F[k].ts = t; };
  setInterval(() => { fresh(); if (!window.FROZEN) L.seq++; }, 1000);
  const SENT = {};           // like TalkService: only what changed since the last look
  const feeds_ = (after) => { const out = {}; for (const k in F) { const j = JSON.stringify(F[k]) ?? 'null'; if (after < 0 || SENT[k] !== j) { SENT[k] = j; out[k] = F[k]; } } return JSON.stringify(out); };
  const call = (n) => (...a) => { CALLS.push([n, ...a]); };
  window.IrisPhone = { poll: () => JSON.stringify(L), feeds: feeds_, watch: call('watch'), toggleMic: call('mic'), camera: call('camera'), hearSounds: call('sounds'),
    chat: (t) => { CALLS.push(['chat', t]); return L.state !== 'offline'; }, pair: (c) => { CALLS.push(['pair', c]); return c.includes(':'); } };
}"""
TABS = ["Talk", "Status", "Console", "Brain", "Debug"]


def tab(pg, name):
    pg.get_by_role("button", name=name, exact=True).click()
    pg.wait_for_timeout(400)


def back(pg):
    """What MainActivity asks on the Back button: true = the page used it, anything else = leave the app."""
    used = pg.evaluate("window.irisBack ? window.irisBack() : false")
    pg.wait_for_timeout(200)
    return used


def on_talk(pg):
    return pg.get_by_label("Write to Iris").is_visible()


def reachable(pg):
    """From this very state: every tab opens, Talk comes back, and every control he needs is inside the screen and thumb-sized."""
    bad = []
    size = pg.viewport_size
    for t in TABS:
        tab(pg, t)
        for b in pg.locator("nav button, .ph-dock button").all():
            r = b.bounding_box()
            if not r or r["y"] + r["height"] > size["height"] + 1 or r["x"] + r["width"] > size["width"] + 1 or min(r["width"], r["height"]) < 47.5:
                bad.append((t, b.inner_text(), r))
        over = pg.evaluate("[document.documentElement.scrollWidth - innerWidth, document.documentElement.scrollHeight - innerHeight]")
        if max(over) > 0:
            bad.append((t, "page overflows", over))
    tab(pg, "Talk")
    return on_talk(pg) and not bad, bad


def s_pair(pg):
    """Tapping Pair while paired had no way back; a reopened app was still on it."""
    if pg.get_by_role("button", name="Pair", exact=True).count():
        return False, "Pair sits in the main navigation"
    tab(pg, "Status")
    pg.get_by_role("button", name="Pair again").click()
    pg.get_by_role("button", name="Cancel").click()
    first = on_talk(pg) or pg.get_by_role("button", name="Pair again").count() == 1
    tab(pg, "Status")
    pg.get_by_role("button", name="Pair again").click()
    return first and back(pg) is True and on_talk(pg), "cancel, then Back"


def s_repair(pg):
    """A new code while already paired: the screen must close by itself, a bad one must say so."""
    tab(pg, "Status")
    pg.get_by_role("button", name="Pair again").click()
    pg.get_by_label("Pairing code").fill("nonsense")
    pg.get_by_role("button", name="Pair", exact=True).click()
    said = pg.get_by_text("doesn't look like a pairing code").count()
    pg.get_by_label("Pairing code").fill("host:1/x")
    pg.get_by_role("button", name="Pair", exact=True).click()
    pg.wait_for_timeout(300)
    return said == 1 and on_talk(pg), said


def s_back(pg):
    """Back from any inner screen goes to Talk; only Talk leaves the app."""
    got = {}
    for t in TABS[1:]:
        tab(pg, t)
        got[t] = back(pg) is True and on_talk(pg)
    got["Talk leaves"] = not back(pg)
    return all(got.values()), got


def s_offline(pg):
    pg.evaluate("Object.assign(L, {state: 'offline', mic: false}); FROZEN = true")
    pg.wait_for_timeout(300)
    pg.get_by_label("Write to Iris").fill("hello")
    pg.get_by_role("button", name="Send").click()
    kept = pg.get_by_label("Write to Iris").input_value() == "hello" and pg.get_by_text("Not sent").count() == 1
    ok, bad = reachable(pg)
    tab(pg, "Status")
    pg.wait_for_timeout(300)
    green = pg.locator(".ph-main [data-ok=true]").count()
    return kept and ok and green == 0, {"text kept": kept, "green lights while offline": green, "bad": bad}


def s_stale(pg):
    """Connected, but the readings stop coming: nothing may stay green."""
    tab(pg, "Status")
    pg.wait_for_timeout(1500)
    before = pg.locator(".ph-main [data-ok=true]").count()
    pg.evaluate("FROZEN = true; { const real = Date.now; Date.now = () => real() + 151e3 }")
    pg.wait_for_timeout(1500)
    after = pg.locator(".ph-main [data-ok=true]").count()
    return before > 5 and after == 0, (before, after)


def s_micrefused(pg):
    pg.evaluate("Object.assign(L, {state: 'offline', mic: false, micAllowed: false})")
    pg.wait_for_timeout(300)
    says = pg.get_by_role("status").inner_text()
    pg.get_by_role("button", name="Unmute").click()
    asked = pg.evaluate("CALLS.some((c) => c[0] === 'mic')")
    ok, bad = reachable(pg)
    return "microphone" in says and asked and ok, (says, asked, bad)


def s_reload(pg):
    tab(pg, "Console")
    pg.reload()
    pg.wait_for_timeout(800)
    ok, bad = reachable(pg)
    return ok, bad


def s_badfeed(pg):
    """A reply with fields missing must not take the navigation down with it."""
    pg.evaluate("F.board = {ok: true}; F.diag = {}; F.services = {}; F.brain = {}; F.console = {}; F.history = [{}]; F.debug = null")
    pg.wait_for_timeout(1300)
    return reachable(pg)


def s_keyboard(pg):
    pg.set_viewport_size({"width": 412, "height": 470})
    pg.get_by_label("Write to Iris").focus()
    ok, bad = reachable(pg)
    r = pg.get_by_label("Write to Iris").bounding_box()
    chat = pg.locator(".ph-chat").bounding_box()
    return ok and r["y"] + r["height"] <= 470 and chat["height"] > 60, (r, chat, bad)


def s_rotation(pg):
    pg.set_viewport_size({"width": 869, "height": 388})
    pg.wait_for_timeout(300)
    r = pg.locator(".ph-chat").bounding_box()
    ok, bad = reachable(pg)
    return ok and r["height"] > 60, (r, bad)


def s_bigfont(pg):
    """Android's font size at its largest reaches a WebView as text zoom."""
    pg.add_style_tag(content="html { -webkit-text-size-adjust: 130% !important; text-size-adjust: 130% !important }")
    pg.set_viewport_size({"width": 360, "height": 700})
    pg.evaluate("L.mic = false; L.state = 'muted'; F.sounds = {...F.sounds, on: true}")       # the longest labels
    pg.wait_for_timeout(1400)
    cut = pg.evaluate("[...document.querySelectorAll('.ph-dock button')].filter((b) => b.scrollWidth > b.clientWidth || b.scrollHeight > b.clientHeight).map((b) => b.innerText)")
    ok, bad = reachable(pg)
    return ok and not cut, (cut, bad)


def s_tags(pg):
    """My internal voice tags and automated notices are not something he said."""
    text = pg.locator(".ph-chat").inner_text()
    left = [w for w in ("[", "]", "*", "PRESENCE", "sentence(s)") if w in text]
    return not left and "Okay, tell me when I can look at it" in text and "Is the render done?" in text, left or text


def s_watch(pg):
    """A closed tab asks for nothing."""
    got = {}
    for t in TABS:
        tab(pg, t)
        got[t] = pg.evaluate("CALLS.filter((c) => c[0] === 'watch').at(-1)[1]")
    own = {"Talk": "history", "Status": "board", "Console": "console", "Brain": "brain", "Debug": "debug"}
    return all((f in got[t].split(",")) == (t == u) for t in TABS for u, f in own.items()), got


def s_sounds(pg):
    """Hear sounds: the button says what is true. Never 'on' while muted, no button at all without the route."""
    b = pg.get_by_role("switch", name="Hear sounds")
    got = [b.inner_text()]
    b.click()
    asked, waiting = pg.evaluate("CALLS.filter((c) => c[0] === 'sounds')"), b.is_disabled()
    for change, says in (("F.sounds = {...F.sounds, on: true}", "sounds\non"), ("L.mic = false; L.state = 'muted'", "on, muted")):
        pg.evaluate(change)
        pg.wait_for_function("(s) => document.querySelector('[aria-label=\"Hear sounds\"]').innerText.endsWith(s)", arg=says)
        got.append(b.inner_text())
    pg.evaluate("L.mic = true; L.state = 'listening'")
    fits, bad = reachable(pg)
    tab(pg, "Status")
    rows = pg.locator(".ph-sounds li").all_inner_texts()
    pg.evaluate("F.failing = ['sounds']")
    b.wait_for(state="detached")
    gone = b.count() + pg.get_by_text("Sounds I heard").count() + pg.locator(".ph-problem").count() == 0
    return (got == ["Hear sounds\noff", "Hear sounds\non", "Hear sounds\non, muted"] and asked == [["sounds", True]] and waiting and fits and gone
            and len(rows) == 5 and rows[0].startswith("Knock")), (got, asked, waiting, bad, rows, gone)


def s_nosounds(pg):
    """An older gateway never sends the feed: everything else works as before."""
    pg.evaluate("delete F.sounds")
    pg.reload()
    pg.wait_for_timeout(300)
    pg.add_init_script("delete F.sounds")
    pg.reload()
    pg.wait_for_timeout(800)
    ok, bad = reachable(pg)
    return ok and pg.get_by_role("switch", name="Hear sounds").count() == 0, bad


ON = {**FEEDS["sounds"], "on": True}
SHOTS = {"talk": {}, "talk_speaking": {"state": "speaking", "amp": .6}, "talk_muted": {"state": "muted", "mic": False},
         "talk_offline": {"state": "offline", "mic": False}, "talk_camera": {"state": "thinking", "camera": True, "looking": True},
         "pair": {"paired": False, "state": "offline", "mic": False}, "status": {}, "status_bottom": {}, "console": {}, "brain": {}, "debug": {},
         "talk_sounds_on": {"F": {"sounds": ON}}, "talk_sounds_muted": {"state": "muted", "mic": False, "F": {"sounds": ON}},
         "talk_noroute": {"F": {"sounds": None, "failing": ["sounds"]}}, "status_sounds_on": {"F": {"sounds": ON}},
         "status_sounds_muted": {"state": "muted", "mic": False, "F": {"sounds": ON}}, "status_sounds_off": {}, "status_noroute": {"F": {"sounds": None, "failing": ["sounds"]}}}


def shoot(pg, name, out):
    t = next((t for t in TABS if name.startswith(t.lower())), None)
    if t:
        tab(pg, t)
    pg.wait_for_timeout(9000 if t in ("Brain", "Talk") else 1500)      # software WebGL is slow to start
    if name == "status_bottom":
        pg.locator(".ph-main").evaluate("(e) => e.scrollTo(0, e.scrollHeight)")
        pg.wait_for_timeout(300)
    if name.startswith("status_sounds"):
        pg.get_by_text("Sounds I heard").evaluate("(e) => e.scrollIntoView()")
        pg.wait_for_timeout(300)
    pg.screenshot(path=str(out / f"{name}.png"))
    return True, ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dist")
    ap.add_argument("--shots", type=pathlib.Path)
    ap.add_argument("names", nargs="*")
    a = ap.parse_intermixed_args()
    names = a.names or (list(SHOTS) if a.shots else [k[2:] for k in globals() if k.startswith("s_")])
    if len(names) > 1:                  # each in its own browser, five at a time
        def one(name):
            r = subprocess.run([sys.executable, __file__, a.dist, *(["--shots", str(a.shots)] if a.shots else []), name],
                               capture_output=True, text=True, timeout=90)
            print(r.stdout + r.stderr[-600:], end="", flush=True)
            return r.returncode
        with ThreadPoolExecutor(5) as ex:
            return max(ex.map(one, names))
    name, = names

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=a.dist))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with sync_playwright() as p:
        br = p.chromium.launch(executable_path=os.environ.get("SANDBOX_CHROME"), args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"])

        pg = br.new_context(viewport=SIZE, device_scale_factor=2.625 if a.shots else 1, is_mobile=True, has_touch=True).new_page()
        pg.set_default_timeout(15000)      # a busy server is slow, not broken
        pg.on("pageerror", lambda e: print("  page error:", e, flush=True))
        live = {**LIVE, **(SHOTS[name] if a.shots else {})}
        pg.add_init_script(f"const HIDE = {str(not a.shots).lower()}; ({FAKE})({json.dumps([live, {**FEEDS, **live.pop('F', {})}])})")
        pg.goto(f"http://127.0.0.1:{srv.server_port}/phone.html")
        pg.wait_for_timeout(800)
        if a.shots:
            a.shots.mkdir(parents=True, exist_ok=True)
        try:
            ok, detail = shoot(pg, name, a.shots) if a.shots else globals()["s_" + name](pg)
        except Exception as e:      # a control that isn't there is a failed scenario, not a crash of the run
            ok, detail = False, str(e).splitlines()[0]
        print("PASS" if ok else "FAIL", name, "" if ok else detail, flush=True)
        return int(not ok)


if __name__ == "__main__":
    sys.exit(main())
