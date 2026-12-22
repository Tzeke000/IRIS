"""One scenario = one bug that really happened to the app (see run.sh). argv: WORKDIR PORT SCENARIO. rc 1 = the bug is back."""
import glob, json, os, shutil, signal, subprocess, sys, time, urllib.request
from playwright.sync_api import sync_playwright

WORK, PORT, NAME = sys.argv[1:4]
BASE = f"http://127.0.0.1:{PORT}"
CHROME = os.environ.get("SANDBOX_CHROME") or sorted(glob.glob(os.path.expanduser("~/.cloakbrowser/chromium-*/chrome")))[-1]
PY = os.environ.get("SANDBOX_PY", "/home/iris/venvs/iris-v100/bin/python")
BOX = ".iris-composer input"
# just enough Tauri for the app to think it is in its window; __emit() fires a window event the way Tauri does
TAURI = """window.__EV={}; window.__CB={}; let n=1;
window.__TAURI_INTERNALS__={metadata:{currentWindow:{label:'main'},currentWebview:{label:'main',windowLabel:'main'}},
 transformCallback:f=>{const i=n++; window.__CB[i]=f; return i}, unregisterCallback:()=>{},
 invoke:async(c,a)=>{ if(c==='plugin:event|listen'){(window.__EV[a.event]??=[]).push(a.handler); return a.handler}
  if(c.endsWith('is_visible')) return !window.__hidden; if(c==='server_reach') return '{}'; return false}};
window.__TAURI_EVENT_PLUGIN_INTERNALS__={unregisterListener:()=>{}};
window.__emit=(e,p)=>(window.__EV[e]||[]).forEach(i=>window.__CB[i]({event:e,id:i,payload:p}))"""


def get(path):
    return json.load(urllib.request.urlopen(BASE + path, timeout=5))


def status(pg):
    return pg.evaluate("document.querySelector('.op-status-text')?.textContent || ''")


def wait(cond, secs):
    t0 = time.time()
    while not cond() and time.time() - t0 < secs:
        time.sleep(0.5)


def s_drop(pg):
    """Tauri 2 says 'drag-drop', not 'drop': the overlay stayed up forever and the file never reached me."""
    pos = "{position:{x:1,y:1},paths:['D:/x.txt']}"
    pg.evaluate(f"__emit('tauri://drag-over',{pos})")
    time.sleep(0.5)
    shown = pg.get_by_text("Drop file for Iris").count()
    pg.evaluate(f"__emit('tauri://drag-drop',{pos})")
    time.sleep(2)
    sent = [m["content"] for m in get("/_log")["chat"]]
    return shown == 1 and not pg.get_by_text("Drop file for Iris").count() and sent == ["[Dropped file: D:/x.txt]"], sent


def s_sendfail(pg):
    """A message that failed to send vanished from the box, the chat and the page, with no error."""
    get("/_ctl?chat=fail")
    pg.fill(BOX, "feed the cat at nine")
    pg.press(BOX, "Enter")
    time.sleep(6.5)      # longer than the 5 s history poll that wiped it
    err = pg.locator(".presence-stage .op-error").all_inner_texts()
    return pg.input_value(BOX) == "feed the cat at nine" and any("Not sent" in e for e in err), [pg.input_value(BOX), err]


def s_slowreply(pg):
    """A turn over 60 s said nothing on the main page and 'No reply ... try again' in the chat tab (so he sends it twice)."""
    get("/_ctl?chat=timeout")
    pg.fill(BOX, "a long question")
    pg.press(BOX, "Enter")
    time.sleep(2)
    err = pg.locator(".presence-stage .op-error").all_inner_texts()
    return pg.input_value(BOX) == "" and any("I have your message" in e for e in err), err


def s_camcut(pg):
    """A restart too short to count as offline left the last camera frame on screen as if it were live."""
    before = get("/_log")["mjpeg_opens"]
    get("/_ctl?cam=cut&down=1")
    wait(lambda: get("/_log")["refused"], 25)       # one failed poll, however slow this machine draws
    get("/_ctl?cam=on&down=0")
    wait(lambda: get("/_log")["mjpeg_opens"] > before, 25)
    log = get("/_log")
    return log["mjpeg_opens"] > before, {"stream_reopened": log["mjpeg_opens"] - before, "failed_polls": log["refused"]}


def s_hang(pg):
    """A backend that accepts but never answers kept 'here' and the old numbers on screen."""
    pg.evaluate("(()=>{const d=Date.now; Date.now=()=>d()+130000})()")      # past the app's 120 s 'connecting' window
    get("/_ctl?hang=1")
    t0 = time.time()
    while time.time() - t0 < 30 and status(pg).startswith("here"):
        time.sleep(1)
    return not status(pg).startswith("here"), {"after_s": round(time.time() - t0), "status": status(pg)}


def s_badreply(pg):
    """One reply with a field missing blanked the whole window until a restart."""
    get("/_ctl?badboard=1")
    time.sleep(4)
    during = pg.inner_text("body")[:80]
    get("/_ctl?badboard=0")
    time.sleep(8)
    return "retrying" in during and status(pg) != "", {"during": during, "after": status(pg)}


def s_sounds(pg):
    """Hear sounds, beside the mute button: absent without the route, never 'on' while muted, follows the phone's switch."""
    b = pg.get_by_role("switch", name="Hear sounds")

    def shot(name):
        if os.environ.get("SHOTS"):
            pg.mouse.move(0, 400)
            pg.screenshot(path=f"{os.environ['SHOTS']}/desktop_{name}.png", clip={"x": 640, "y": 0, "width": 640, "height": 90}, timeout=60000)
    got = [b.count()]
    shot("noroute")
    get("/_ctl?sounds=off")
    wait(b.count, 20)
    got.append(b.inner_text())
    shot("off")
    b.click()
    wait(lambda: b.inner_text() != "Hear sounds: off", 10)
    got += [b.inner_text(), get("/_ctl")["sounds"]]
    shot("on")
    pg.get_by_role("button", name="Mute the mic").click()
    wait(lambda: b.inner_text() != "Hear sounds: on", 10)
    got.append(b.inner_text())
    shot("muted")
    get("/_ctl?sounds=off")                 # flipped on the phone
    wait(lambda: b.inner_text() == "Hear sounds: off", 20)
    got.append(b.inner_text())
    return got == [0, "Hear sounds: off", "Hear sounds: on", "on", "Hear sounds: on, muted", "Hear sounds: off"], got


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))      # so a timeout still stops the mock below
    dist = f"{WORK}/{PORT}"
    shutil.copytree(f"{WORK}/dist", dist)
    for f in glob.glob(dist + "/assets/*.js"):      # the backend address is baked in at build time
        t = open(f).read()
        open(f, "w").write(t.replace("127.0.0.1:18976", f"127.0.0.1:{PORT}"))
    mock = subprocess.Popen([PY, os.path.join(os.path.dirname(os.path.abspath(__file__)), "mock.py"), dist, PORT])
    try:
        with sync_playwright() as p:
            br = p.chromium.launch(executable_path=CHROME, headless=True, args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
            pg = br.new_page(viewport={"width": 1280, "height": 800})
            pg.add_init_script(TAURI)
            if NAME in ("hang", "badreply"):    # software WebGL needs ~30 s per eye rebuild: pause the drawing here
                pg.add_init_script("window.__hidden=true")
            for _ in range(60):
                try:
                    if pg.url == "about:blank" or not status(pg):
                        pg.goto(BASE + "/")
                    if status(pg).startswith("here"):
                        break
                except Exception:
                    pass
                time.sleep(0.5)
            else:
                raise SystemExit(f"{NAME}: the app never came up")
            time.sleep(1.5)
            ok, detail = globals()["s_" + NAME](pg)
            print(("PASS" if ok else "FAIL"), NAME, detail, flush=True)
            return 0 if ok else 1
    finally:
        mock.kill()


if __name__ == "__main__":
    sys.exit(main())
