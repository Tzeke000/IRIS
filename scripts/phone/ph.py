#!/home/iris/venvs/android/bin/python
"""ph.py — drive the A71 through uiautomator2 (12-21, Zeke OK'd). Text first, pictures only when needed.
CLI (one command per process) AND a module: phone_mcp.py imports it and keeps ONE connection alive (faster: no python
start + no u2 connect per call). Every command returns a string; a failed check raises Fail("✗ …").
  ui                       visible labels (* = clickable) with centres
  tap LABEL                exact text/desc first, then contains (waits up to 8 s for it to appear)
  type TEXT                into the focused field — VERIFIED; falls back to adb input (12-21: send_keys typed nothing)
  key home|back|enter      ·  open PKG  ·  shot OUT.jpg (≤ 450 px, safe to Read)  ·  wake (screen on + unlock)
  browse URL|WORDS         Chrome on a URL, or a Google search for WORDS (no typing)
  push FILE                copy a video/picture to Movies/, index it, make it the NEWEST in Gallery
  clip                     the phone's clipboard (e.g. a TikTok "Copy link")
  times                    how long each command usually takes (state/phone_times.jsonl; limits + "slow!" warnings use it)
  install PKG              Play Store install (straight to Play, no chooser) and WAIT until it is installed
  note "TITLE" "BODY"      a new Google Keep text note
  tiktok_draft VIDEO "SOUND TITLE" "CAPTION"
                           push → Gallery share → TikTok, official sound at 0:00, Original volume 0, caption, SAVE AS
                           DRAFT (never posts). Sync the cut first: scripts/server/tiktok_sync.py
  cam front|back [OUT.jpg] LOOK through a camera: viewfinder → JPEG ≤ 900 px; no photo saved; camera closed after
  tidy                     close all background apps (Recents → Close all) — run after every flow/demo
  tiktok_like [N] [WATCH_S] like N For You videos (only when Zeke asks)
  tiktok_stats [N]         newest N posts: views/likes/comments/shares, saved + change since last run
  tiktok_comments [N]      comments on the newest N posts (NEW = not seen last run); replies only after Zeke OKs them
  tiktok_reply "POST WORDS" "COMMENT WORDS" "REPLY"   reply to one comment (only replies Zeke OK'd)
  tiktok_story VIDEO       post a vertical clip as a story, with its own sound (only with Zeke's OK)
  tiktok_post "CAPTION WORDS"  post the first draft IF its caption contains those words (only with Zeke's OK)
"""
import os, sys, re, json, html, time, subprocess, urllib.parse, uiautomator2 as u2

def private(key):   # ~/.iris_private.env: the phone's address + PIN never go in this (public) repo
    return next(l.split("=", 1)[1].strip() for l in open(os.path.expanduser("~/.iris_private.env")) if l.startswith(key + "="))

DEV = os.environ.get("A71") or private("A71_ADDR")
_d = None

class Fail(Exception): pass

def dev():
    global _d
    if DEV not in subprocess.run(["adb", "devices"], capture_output=True, text=True).stdout:   # adb drops when the phone
        subprocess.run(["adb", "connect", DEV], capture_output=True, timeout=30); _d = None   # changes network (12-21)
    if _d is None: _d = u2.connect(DEV)
    return _d

def adb(*a): return subprocess.run(["adb", "-s", DEV, *a], capture_output=True, text=True, timeout=900).stdout

def nodes():   # compressed dump: same labels, ~0.5 s instead of up to 2.5 s (measured 12-21)
    for n in re.finditer(r"<node [^>]*>", dev().dump_hierarchy(compressed=True)):
        s = n.group(0); g = lambda k: (re.search(k + r'="([^"]*)"', s) or [0, ""])[1]
        b = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", g("bounds"))
        t = html.unescape(g("text") or g("content-desc")).strip()
        if t and b:
            a, c, x, y = map(int, b.groups())
            if x > a: yield t, g("clickable") == "true", ((a + x) // 2, (c + y) // 2)

def find(label, wait=8):
    w = label.lower(); end = time.time() + wait
    while True:
        hits = sorted((t.lower() != w, not clk, xy) for t, clk, xy in nodes() if w in t.lower())
        if hits: return hits[0][2]
        if time.time() > end: raise Fail(f"✗ {label!r} not on screen")
        time.sleep(0.5)

def tap(label, wait=8):
    xy = find(label, wait); dev().click(*xy); time.sleep(0.8); return xy

def on_screen(text): return any(text.lower() in t.lower() for t, _, _ in nodes())

def wait_any(*labels, t=10):   # Zeke 12-21: press the moment a button shows, not after a fixed sleep
    end = time.time() + t
    while time.time() < end:
        seen = " ".join(x.lower() for x, _, _ in nodes())
        for l in labels:
            if l.lower() in seen: return l
        time.sleep(0.3)
    return None

def ui(): return "\n".join(("* " if clk else "  ") + t[:70] + f" {xy}" for t, clk, xy in nodes())

def type_(text):
    dev().send_keys(text); time.sleep(0.5)
    if not on_screen(text[:20]):          # IME ignored it — adb input can't do emoji, so those are dropped
        adb("shell", "input", "text", re.sub(r"[^\x20-\x7e]", "", text).replace(" ", "%s").replace("'", "\\'"))
        time.sleep(1)
    if not on_screen(text.encode("ascii", "ignore").decode()[:20]): raise Fail("✗ text did not land (no focused field?)")
    return "typed"

def wake():   # screen on + swipe + PIN (A71_PIN from ~/.iris_private.env) — verified 12-21 from a sleeping phone
    pin = private("A71_PIN")
    d = dev(); d.screen_on(); time.sleep(1); d.swipe_ext("up", scale=0.8); time.sleep(1.5); d.shell("input text " + pin)
    d.press("enter"); return "awake"

def ready():   # wake + unlock only if needed (locked/dozing), so UI commands never type into the lock screen
    st = adb("shell", "dumpsys window | grep -c 'isKeyguardShowing=true'; dumpsys power | grep -c 'mWakefulness=Awake'").split()
    if st[:2] != ["0", "1"]: wake(); time.sleep(1)

def shot(out):
    im = dev().screenshot(); im.thumbnail((450, 1000)); im.convert("RGB").save(out, quality=75); return out

def browse(what):
    url = what if re.match(r"https?://", what) else "https://www.google.com/search?q=" + urllib.parse.quote(what)
    adb("shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", url, "-p", "com.android.chrome"); return "opened " + url

def push(path):
    dst = "/sdcard/Movies/" + os.path.basename(path)
    adb("push", path, dst); adb("shell", "touch", dst)
    adb("shell", "am", "broadcast", "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE", "-d", "file://" + dst)
    time.sleep(3); return "✓ " + dst

def installed(pkg): return ("package:" + pkg) in adb("shell", "pm", "list", "packages", pkg).split()

def install(pkg, wait=None):
    wait = wait or max(120, 3 * usual("install"))                          # (Zeke 12-21) limits come from history
    if installed(pkg): return f"✓ {pkg} already installed"
    adb("shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", "market://details?id=" + pkg, "-p", "com.android.vending")
    for _ in range(3):                                                     # 12-21: one tap landed before the sheet was ready
        tap("Install", 20); time.sleep(4)                                  # and I waited 10 min on a page that never started
        if on_screen("Cancel") or on_screen("% of") or installed(pkg): break  # the download started
    else: raise Fail(f"✗ the Install button never took for {pkg}")
    end = time.time() + wait
    while not installed(pkg):
        if time.time() > end: raise Fail(f"✗ {pkg} still downloading after {wait} s (slow hotspot?) — check again later")
        time.sleep(3)
    return f"✓ {pkg} installed (tell Zeke what I added)"

def note(title, body):
    """Fast path (Zeke 12-21 "opening notes to typing takes a while"): warm start + u2 selectors that wait for exactly
    the element they need — no full-screen dumps, no fixed sleeps."""
    d = dev(); pkg = "com.google.android.keep"
    d.app_start(pkg, stop=True)                                            # cold: a warm start can land INSIDE the last note
    if not d(description="Create a note").wait(timeout=6):
        if not installed(pkg): install(pkg)
        d.app_start(pkg, stop=True)
        if d(text="Get started").exists(timeout=4): d(text="Get started").click()
    d(description="Create a note").click(timeout=6); d(text="Text").click(timeout=4)
    d(resourceId=pkg + ":id/edit_note_text").wait(timeout=5)
    d(className="android.widget.EditText", instance=0).set_text(title)
    d(resourceId=pkg + ":id/edit_note_text").set_text(body)
    if not d(textContains=title[:15]).exists(timeout=2): raise Fail("✗ note text didn't land")
    return "✓ note: " + title + " (open on screen)"

def tidy():
    """Close all background apps the human way (Zeke 12-21: "the 3 bars bottom left, then swipe up"): Recents → Close all.
    Tailscale's VPN and the uiautomator agent are services, not Recents cards — they keep running (verified)."""
    d = dev(); d.press("recent")
    if d(text="Close all").exists(timeout=3): d(text="Close all").click(); time.sleep(1)
    d.press("home"); return "✓ background apps closed"

def spotify_play(minutes="30"):
    """Zeke 12-21: ~30 min/day of his music, real full plays, no looping. Starts at Yeah! (the track to push past 1,000),
    Spotify carries on through his popular list; a server timer pauses it after `minutes` (survives this process)."""
    ready(); adb("shell", "cmd", "media_session", "volume", "--stream", "3", "--set", "0")   # Zeke 12-21: no volume needed
    adb("shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", "spotify:artist:3OGoSdHCFrG0wLdROotkfY", "com.spotify.music")
    tap("Yeah!")
    subprocess.run(["systemd-run", "--user", f"--on-active={int(minutes) * 60}", "--unit=a71-spotify-stop", "--collect",
                    "adb", "-s", DEV, "shell", "input", "keyevent", "127"], capture_output=True)
    time.sleep(3); playing = on_screen("Pause")
    return f"{'✓ playing' if playing else '? tapped Yeah! but no Pause button seen'} — pauses in {minutes} min"

def tiktok_like(n="3", watch="1.5"):
    """Scroll the For You feed and like N videos, ~WATCH s on each (Zeke asks; never as background activity)."""
    d = dev(); d.app_start("com.zhiliaoapp.musically")
    liked = []
    for _ in range(int(n)):
        el = d(descriptionStartsWith="Like video")
        if not el.wait(timeout=8): raise Fail("✗ no video with a Like button on screen")
        time.sleep(float(watch)); who = d(descriptionMatches=r".* profile$")
        liked.append(who.info["contentDescription"][:-8] if who.exists else "?"); el.click()
        time.sleep(0.4); d.swipe(540, 1700, 540, 500, 0.12)
    return "✓ liked: " + ", ".join(liked)

def tiktok_draft(video, sound, caption):
    d = dev()
    secs = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video],
                                capture_output=True, text=True).stdout)
    push(video); d.set_orientation("n")         # coordinates are portrait; Zeke 12-21: keep the phone locked upright
    d.app_start("com.sec.android.gallery3d", stop=True); time.sleep(3)
    if on_screen("Not now"): tap("Not now")
    tap("Pictures"); d.click(150, 533); time.sleep(2)                     # newest item = top-left of the grid
    if not on_screen(f"00:{round(secs):02d}") and not on_screen(f"00:{int(secs):02d}"):
        raise Fail(f"✗ Gallery opened something else (expected a {secs:.0f} s video)")
    if on_screen("Pause"): tap("Pause")
    tap("Share"); x, y = find("TikTok"); d.click(x, y - 140)              # the icon sits above its label
    tap("Add sound", 20); tap("Recent"); time.sleep(1.5)
    if not on_screen(sound):
        tap("Search", 3); type_(sound); d.press("enter"); time.sleep(4)
        y = min(xy[1] for t, _, xy in nodes() if t == sound and xy[1] > 350)   # first result, not the search box
        d.click(960, y + 48); time.sleep(2)                                 # the ✓ "use" button on that row
    else:
        tap(sound)
    tap("Cut"); cut = [t for t, _, _ in nodes() if re.fullmatch(r"\d\d:\d\d", t)]; tap("Cancel")
    if cut[:1] != ["00:00"]: raise Fail(f"✗ sound start is {cut[:1]}, wanted 00:00 — fix by hand")
    tap("Volume"); d.swipe(547, 1764, 20, 1764, 0.6); time.sleep(1)       # Original slider → 0
    if not on_screen("0.0"): raise Fail("✗ Original volume not at 0")
    tap("Done"); d.press("back"); time.sleep(1)
    if not on_screen(sound): raise Fail(f"✗ editor isn't showing sound {sound!r}")
    tap("Next"); tap("Add description"); type_(caption); d.press("back"); time.sleep(1)
    if not on_screen("Drafts"): d.click(137, 864); time.sleep(1)           # close the hashtag suggestions
    tap("Drafts"); d.press("home"); return "✓ draft saved: " + caption

def tiktok_story(video):
    """Post a vertical clip as a STORY with its own sound (first done by hand 12-22). Gallery's Share, because TikTok drops a
    file shared from adb. Stops unless the Gallery shows a clip of the right length and TikTok says it is up."""
    d = dev(); secs = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video],
                                           capture_output=True, text=True).stdout)
    push(video); d.set_orientation("n"); d.app_start("com.sec.android.gallery3d", stop=True); time.sleep(3)
    if on_screen("Not now"): tap("Not now")
    tap("Pictures"); d.click(150, 533); time.sleep(2)                     # newest item = top-left of the grid
    if not any(on_screen(f"00:{s:02d}") for s in (int(secs), round(secs))):
        raise Fail(f"✗ Gallery opened something else (expected a {secs:.0f} s video)")
    if on_screen("Pause"): tap("Pause")
    tap("Share"); x, y = find("TikTok"); d.click(x, y - 140); tap("Your Story", 20)
    if not wait_any("s ago", t=60): raise Fail("✗ tapped Your Story but never saw it go up — check the profile, do NOT just retry")
    tap("Profile"); time.sleep(3)
    if not on_screen("storyring"): raise Fail("✗ no story ring on the profile — check by hand, do NOT just retry")
    return "✓ story is up: " + os.path.basename(video)

def tiktok_post(words):   # words from the caption, so the wrong draft can never go out
    d = dev(); tiktok_profile(); tap("Drafts:")
    d.click(175, find("Music")[1] - 170); tap("Next", 10); time.sleep(2)   # first tile (its ♪ sound tag)
    cap = [e.text for e in d.xpath("//android.widget.EditText").all()]
    if not words or not any(words in c for c in cap): raise Fail(f"✗ first draft's caption is {cap}, not {words!r} — not posting")
    tap("Post"); time.sleep(10); return "✓ posted: " + cap[0]

def _num(x):
    x = x.replace(",", "").strip(); m = {"K": 1e3, "M": 1e6}.get(x[-1:], 1)
    try: return int(float(x[:-1] if m > 1 else x) * m)
    except ValueError: return 0                                            # "Add 1st", "Share" = none yet

def _post():  # one open TikTok video → its numbers (labels measured 12-21)
    L = list(nodes()); g = lambda pat: next((m.group(1) for t, _, _ in L for m in [re.match(pat, t)] if m), "")
    views = g(r"([\d.,]+[KM]?) views$") or next((t for t, _, (x, y) in L if y > 2150 and 80 < x < 350 and re.fullmatch(r"[\d.,]+[KM]?", t)), "")
    cap = next((t for t, clk, (x, y) in L if clk and 1850 < y < 2150 and x < 800 and not t.startswith(("·", "tzeke", "Original", "Trending"))), "")
    return {"date": g(r"· (.+)$"), "caption": cap.replace("\n", " ")[:80], "views": _num(views), "likes": _num(g(r"Like video\. (.+?) likes?$")),
            "comments": _num(g(r"Read or add comments\. (.+?) comments?$")), "shares": _num(g(r"Share video\. (.+?) shares?$"))}

def tiktok_profile():
    """Cold-start TikTok on the Profile tab, refusing permission asks (camera/contacts…) and closing promo popups."""
    d = dev(); d.app_start("com.zhiliaoapp.musically", stop=True); wait_any("Profile", "Don’t allow", "Not now", t=12)
    for _ in range(4):
        if on_screen("Profile"): break
        if on_screen("Don’t allow"): tap("Don’t allow")
        elif on_screen("Not now"): tap("Not now")
        else: d.press("back"); time.sleep(1.5)
    tap("Profile", 15)
    if not wait_any("Drafts:", "Pinned", t=4): d.press("back"); wait_any("Drafts:", "Pinned", t=4)   # profile promo popup

def _walk(n):
    """Open the profile's first post, yield its numbers, swipe to the next — N posts (pinned first)."""
    d = dev(); tiktok_profile()
    x, y = find("Pinned"); d.click(x + 70, y + 190); wait_any("Read or add comments", t=8)   # the first grid tile
    last = None
    for _ in range(int(n)):
        p = _post()
        if last and (p["date"], p["caption"]) == last: break                # no more posts
        yield p; last = (p["date"], p["caption"]); d.swipe(540, 1700, 540, 500, 0.15); time.sleep(2.5)
    d.press("back")

TT = os.path.expanduser("~/IRIS/state/tiktok")

def _last(kind):
    prev = sorted(f for f in os.listdir(TT) if f.startswith(kind + "_")) if os.path.isdir(TT) else []
    return json.load(open(os.path.join(TT, prev[-1]))) if prev else []

def _save(kind, data):
    os.makedirs(TT, exist_ok=True)
    json.dump(data, open(os.path.join(TT, time.strftime(f"{kind}_%Y%m%d_%H%M.json")), "w"), indent=1, ensure_ascii=False)

def tiktok_stats(n="12"):
    """The newest N posts' views/likes/comments/shares → state/tiktok/stats_<stamp>.json + change since last time."""
    old = {(q["date"], q["caption"]): q for q in _last("stats")}; posts = list(_walk(n)); _save("stats", posts)
    row = lambda p, o: f"{p['date']:>10} {p['views']:>7} views {p['likes']:>6} ♥ {p['comments']:>4} 💬 {p['shares']:>4} ↗" + \
        (f"  (+{p['views'] - o['views']} views since last)" if o else "") + "  " + p["caption"][:40]
    return "\n".join(row(p, old.get((p["date"], p["caption"]))) for p in posts)

def _comments():  # the open comment sheet → [(author, text)], scrolling a few screens
    got = []
    for _ in range(4):
        L = list(nodes())
        for (a, clk, (x, y)), (t, _, (x2, y2)) in zip(L, L[1:]):
            if clk and x < 400 and 1150 < y < 2150 and 560 < x2 < 660 and (a, t) not in got: got.append((a, t))
        dev().swipe(540, 1900, 540, 1250, 0.2); time.sleep(1.5)
    return got

def tiktok_comments(n="12"):
    """Comments on the newest N posts (only posts that have some) → state/tiktok/comments_<stamp>.json; NEW = not seen last run."""
    seen, res = {(c["post"], c["author"], c["text"]) for c in _last("comments")}, []
    for p in _walk(n):
        if p["comments"]:
            tap("Read or add comments"); time.sleep(2)
            res += [{"post": p["date"], "caption": p["caption"][:40], "author": a, "text": t} for a, t in _comments()]
            dev().press("back"); time.sleep(1.5)
    _save("comments", res)
    return "\n".join(("NEW " if (c["post"], c["author"], c["text"]) not in seen else "    ") + f"{c['post']} {c['author']}: {c['text']}"
                     for c in res) or "no comments"

def tiktok_reply(post_words, comment, reply):
    """Reply to the comment containing COMMENT on the post whose caption contains POST_WORDS (only replies Zeke OK'd)."""
    d = dev(); tiktok_profile(); x, y = find("Pinned"); d.click(x + 70, y + 190); time.sleep(4)
    for _ in range(15):
        p = _post()
        if post_words.lower() in p["caption"].lower(): break
        d.swipe(540, 1700, 540, 500, 0.15); time.sleep(2.5)
    else: raise Fail(f"✗ no post with {post_words!r} in its caption")
    tap("Read or add comments"); time.sleep(2)
    for _ in range(8):
        L = list(nodes()); cy = next((xy[1] for t, _, xy in L if comment.lower() in t.lower() and 1150 < xy[1] < 2150), None)
        if cy and any(t == "Reply" and xy[1] > cy for t, _, xy in L): break
        d.swipe(540, 1900, 540, 1400, 0.2); time.sleep(1.5)
    else: raise Fail(f"✗ comment {comment!r} not found")
    d.click(*min((xy for t, _, xy in L if t == "Reply" and xy[1] > cy), key=lambda v: v[1])); time.sleep(2)
    box = d(className="android.widget.EditText")
    if not box.get_text().startswith("Replying to"): raise Fail(f"✗ the box says {box.get_text()!r}, not 'Replying to …'")
    for t, _, (x, y) in list(nodes()):                                     # TikTok pre-fills an "@TikTok Tako" (its AI bot) tag
        if "Tako" in t: d.click(min((xy for u, _, xy in nodes() if u == "Close"), key=lambda v: abs(v[1] - y))); time.sleep(1)
    box.set_text(reply); time.sleep(1)
    if box.get_text() != reply or on_screen("Tako"): raise Fail("✗ reply box isn't exactly my text — not sending")
    d.click(979, find("Mention someone")[1]); time.sleep(3)                # the red send arrow, same row as Mention
    d.press("back"); return f"✓ replied {reply!r} to {comment!r}"

def cam(side="back", out=""):
    """LOOK through the front or back camera (Zeke 12-21: "you being able to use it and see through it"): opens the
    camera, picks the side, saves the viewfinder as a ≤ 900 px JPEG (safe to Read), closes the camera again.
    Takes no photo, saves nothing on the phone. The green camera dot shows while it's open."""
    d = dev(); out = out or f"/tmp/a71_cam_{side}_{int(time.time())}.jpg"
    adb("shell", "am", "start", "-a", "android.media.action.STILL_IMAGE_CAMERA"); time.sleep(3)
    if on_screen("Location tags"): tap("Cancel")                            # location stays OFF (Zeke 12-21)
    find("Take picture", 10)
    want = "Switch to rear camera" if side == "back" else "Switch to front camera"   # the button names the OTHER side
    if on_screen(want): tap(want); time.sleep(2)
    time.sleep(1.5); im = d.screenshot(); im.thumbnail((900, 900)); im.convert("RGB").save(out, quality=80)
    d.press("home"); return out

CMDS = {"ui": ui, "tap": lambda l: f"tapped {l!r} {tap(l, 0)}", "type": type_, "key": lambda k: (dev().press(k), "ok")[1],
        "open": lambda p: (dev().app_start(p), "ok")[1], "wake": wake, "shot": shot, "browse": browse, "push": push,
        "clip": lambda: dev().clipboard, "times": lambda: "\n".join(f"{c:14} usually {usual(c)} s" for c in sorted(
        {json.loads(l)["cmd"] for l in open(TIMES)})) if os.path.exists(TIMES) else "no history yet", "install": install, "note": note, "tiktok_draft": tiktok_draft, "tiktok_post": tiktok_post, "tiktok_story": tiktok_story, "tiktok_stats": tiktok_stats, "tiktok_comments": tiktok_comments, "tiktok_reply": tiktok_reply, "cam": cam, "tiktok_like": tiktok_like, "tidy": tidy, "spotify_play": spotify_play}

TIMES = os.path.expanduser("~/IRIS/state/phone_times.jsonl")

def usual(cmd):
    """Median seconds this command took on its last 20 successful runs (0 = no history yet)."""
    try: ts = [r["s"] for r in map(json.loads, open(TIMES)) if r["cmd"] == cmd and r["ok"]][-20:]
    except FileNotFoundError: ts = []
    return sorted(ts)[len(ts) // 2] if ts else 0

def run(cmd, *args):
    if cmd not in CMDS: return __doc__
    dev()                                                                   # (re)connect before any adb/u2 call
    if cmd in ("tap", "type", "ui", "note", "install", "tiktok_draft", "tiktok_post", "tiktok_stats", "tiktok_comments", "tiktok_reply", "tiktok_like", "browse"): ready()
    one = cmd in ("tap", "type", "browse", "key", "open", "shot", "push", "install", "tiktok_post")
    t0, u = time.time(), usual(cmd)
    try: out = str(CMDS[cmd](" ".join(args)) if one else CMDS[cmd](*args))
    except Fail as e: out = str(e)
    except Exception as e: out = f"✗ {type(e).__name__}: {e} (phone dropped off the network? it reconnects on the next call)"
    s = round(time.time() - t0, 1)
    with open(TIMES, "a") as f: f.write(json.dumps({"cmd": cmd, "s": s, "ok": not out.startswith("✗"), "ts": int(t0)}) + "\n")
    return out + (f"\n⚠ took {s} s — usually {u} s" if u and s > 2.5 * u + 5 else "")

if __name__ == "__main__":
    out = run(*(sys.argv[1:] or ["help"])); print(out); sys.exit(1 if out.startswith("✗") else 0)
