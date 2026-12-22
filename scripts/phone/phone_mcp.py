#!/home/iris/venvs/android/bin/python
"""phone MCP — my Galaxy A71 as built-in tools (12-21, Zeke: "whatever new commands and tools you need, go for it";
"make scripts for that and what you need to have it go faster"). Runs ph.py IN-PROCESS: one uiautomator2 connection
for the whole session (no python start + reconnect per call). Device address = env A71 (LOCAL mcp config, never
tracked). Text first: phone_ui; phone_shot only when I must SEE something."""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ph
from mcp.server.mcpserver import MCPServer

s = MCPServer("phone")

@s.tool()
def phone_ui() -> str:
    """Read the phone screen as TEXT: every visible label (* = clickable) with its centre (x, y)."""
    return ph.run("ui")

@s.tool()
def phone_tap(label: str) -> str:
    """Tap the element whose text/description matches LABEL (exact first, then contains)."""
    return ph.run("tap", label)

@s.tool()
def phone_tap_xy(x: int, y: int) -> str:
    """Tap screen coordinates (1080x2400 space)."""
    ph.dev().click(x, y); return "ok"

@s.tool()
def phone_type(text: str) -> str:
    """Type TEXT into the focused field (verified; adb fallback drops emoji)."""
    return ph.run("type", text)

@s.tool()
def phone_key(key: str) -> str:
    """Press a key: home, back, enter, recent, power, volume_up, volume_down."""
    return ph.run("key", key)

@s.tool()
def phone_open(package: str) -> str:
    """Open an app by package (TikTok com.zhiliaoapp.musically, Spotify com.spotify.music, CapCut com.lemon.lvoverseas, Keep com.google.android.keep)."""
    return ph.run("open", package)

@s.tool()
def phone_wake() -> str:
    """Wake + unlock the phone (screen on, swipe, PIN)."""
    return ph.run("wake")

@s.tool()
def phone_shot() -> str:
    """Screenshot as a ≤450 px JPEG; returns its path (safe to Read)."""
    return ph.run("shot", f"/tmp/a71_shot_{int(time.time())}.jpg")

@s.tool()
def phone_browse(url_or_words: str) -> str:
    """Open Chrome on a URL, or a Google search for the words (no typing)."""
    return ph.run("browse", url_or_words)

@s.tool()
def phone_push(path: str) -> str:
    """Copy a server file (video/picture) to the phone's Movies/ and make it the newest Gallery item."""
    return ph.run("push", path)

@s.tool()
def phone_clip() -> str:
    """The phone's clipboard (e.g. after TikTok 'Copy link')."""
    return ph.run("clip")

@s.tool()
def phone_install(package: str) -> str:
    """Install an app from the Play Store by package id and wait until it's installed. Tell Zeke what I added."""
    return ph.run("install", package)

@s.tool()
def phone_note(title: str, body: str) -> str:
    """Write a new Google Keep text note (installs Keep if missing)."""
    return ph.run("note", title, body)

@s.tool()
def tiktok_draft(video: str, sound_title: str, caption: str) -> str:
    """Save a TikTok DRAFT (never posts): VIDEO with the official sound SOUND_TITLE at 0:00, original audio muted,
    CAPTION. Cut VIDEO with scripts/server/tiktok_sync.py first so it is in time with the sound."""
    return ph.run("tiktok_draft", video, sound_title, caption)

@s.tool()
def tiktok_post(caption_words: str) -> str:
    """POST the first TikTok draft — only if its caption contains CAPTION_WORDS. Only with Zeke's OK."""
    return ph.run("tiktok_post", caption_words)

@s.tool()
def tiktok_stats(posts: int = 12) -> str:
    """Views/likes/comments/shares of the newest N posts (+ change since the last run); saved in state/tiktok/."""
    return ph.run("tiktok_stats", str(posts))

@s.tool()
def tiktok_comments(posts: int = 12) -> str:
    """Comments on the newest N posts; NEW = not seen last run. Draft replies for Zeke to OK — never reply unasked."""
    return ph.run("tiktok_comments", str(posts))

@s.tool()
def tiktok_reply(post_words: str, comment_words: str, reply: str) -> str:
    """Reply to one comment (found by its words) on the post whose caption has POST_WORDS. ONLY replies Zeke OK'd."""
    return ph.run("tiktok_reply", post_words, comment_words, reply)

@s.tool()
def phone_cam(side: str = "back") -> str:
    """LOOK through the phone's front or back camera: returns a ≤900 px JPEG path of the viewfinder (Read it).
    Saves no photo on the phone; the camera closes right after. Location tags stay off."""
    return ph.run("cam", side)

@s.tool()
def phone_tidy() -> str:
    """Close all background apps (Recents → Close all). Run after every flow/demo."""
    return ph.run("tidy")

@s.tool()
def tiktok_like(count: int = 3, watch_s: float = 1.5) -> str:
    """Scroll For You and like COUNT videos (~WATCH_S s each). Only when Zeke asks."""
    return ph.run("tiktok_like", str(count), str(watch_s))

if __name__ == "__main__":
    s.run()
