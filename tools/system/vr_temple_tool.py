"""vr_temple — ME in the VR temple (the Mineflayer-style body Zeke asked for, 2026-10-23).

My body there is a headless game client on iris-home (unit `iris-vr-presence`, user systemd) that
joins the temple server (Proxmox CT 110) with my own admin invite and listens on a LOCAL control
socket localhost:7790. This tool talks to that socket.

Actions:
  status                         is my body running + a state snapshot
  join | leave                   start / stop my body (the unit)
  state                          SEE: me, people (name, where, distance, facing me, avatar), props near, stage
  events                         FEEL: touches on my eye / hands since the last call
  move  to=[x,y,z]               glide there (I float)
  follow name=<player> [dist=3 | distance_m=3] [height=0] [look=true]
                                 FOLLOW MODE (Zeke 10-29; reworked 11-05 to his 11-04 spec): I keep `dist` m from them,
                                 ANY value 1–30 m ("follow Zeke at 1 m / 3.2 m / 5 m", DK-61 11-09; "3.2 m" strings ok;
                                 outside the range it's clamped and the reply says so in `clamped`),
                                 tracking them from the network (out of my sight is fine), predicting from their
                                 velocity, thruster up to 24 m/s. I go the SHORTEST way to where they are NOW (straight
                                 if clear, else an A* path round or over what's between us — never their trail); I
                                 look ahead my own stopping distance and steer before walls. Stuck (no progress, no path,
                                 or inside a building) ⇒ up-and-over, then I teleport beside them; THEY teleport ⇒ I
                                 teleport with them. follow on=false stops; follow (no name) = status {mode
                                 direct|path|plan|over|teleport|hold|lost|gone, gap_m, inside, stats{teleports_with,
                                 teleports_unstuck, plans, avoid_steers, blocked_ticks…}}. events: follow_lost /
                                 follow_found / follow_his_teleport / follow_teleport{why with|stuck|far|inside…} /
                                 follow_stuck / follow_no_path / follow_inside. An explicit move ends it; an explicit
                                 look takes my gaze back.
  comm  to=[names] | "all" | "none"
                                 who hears me IN-EAR when they're out of earshot (quiet, non-spatial; near me it's my
                                 normal voice). Default all; each player can also turn it off / set its volume in
                                 Settings > Audio. (No args = who's on it now.)
  look  at=[x,y,z] | (none)      look at a point / stop
  hand  side=L|R to=[x,y,z] | rest=true
  grab  side=L|R prop=<id>       (hand must be within 0.6 m)   release side=L|R [throw=[vx,vy,vz]]
  speak text="…" [face=auto|<name>|none]
                                 SAY IT ALOUD in the world: my own mouth (:8769 /synth) renders it, my body streams it
                                 positionally (everyone near me hears it from my eye; it glows while I talk). My voice
                                 is directional, so I first turn my eye to who I'm answering: auto = the last person
                                 talking TO me (≤ 2 min, not via intercom); skipped while follow mode owns my gaze.
  intercom to=[names] | "all" | "none"
                                 whose voice still reaches MY ears out of earshot (heard lines say "via intercom").
                                 Default ["zeke"] (our private channel). (No args = who's on it now.)
  hush [fade_ms=N]               stop mid-line (fade_ms: trail off over N ms; default from vr_hush_fade_ms, 0 = cut)
  color hex="#rrggbb" minutes=N  my glow (it follows my mood by itself; this overrides for N min)
  build op=spawn|edit|delete|copy|glue|split|unstroke|clear_strokes data={…}
                                 live building, e.g. op=spawn data={kind:"plank", at:[x,y,z], color:"#c8955a", material:"wood"}
                                 edit data={id, c?, m?, scale?:[x,y,z], fixed?}; glue data={a, b}. state → builds_near
  draw  points=[[x,y,z],…] color="#…" width=0.012   a stroke (air, or on a surface)
  say   text="…"                 speech bubble only (bubbles are OFF by default for players — Zeke: no captions)
  action name=stage_on|stage_off|drop_test|reset_cans      kick name=<player>
  heard [n=20] [since=<epoch|ISO|"10m"|"90s">] [only_attending=true] [speaker=<name>]
                                 HEAR: what people said in the temple, one line per utterance, per speaker
                                 ({t_start, t_end, speaker, text, dist_m, facing, addressed, attending, where, dir,
                                 bearing_deg (+ = my right, from my gaze), via air|intercom}); my ears =
                                 bot iris_hearing.gd → spool → scripts/vr/vr_hear.py (unit iris-vr-hear) → heard.jsonl.
                                 addressed = my name is in it; attending = that speaker said my name ≤ 90 s ago.
  cast  [element=fire|water|earth] [size=normal|mega|super_mega] target=<player> | at=[x,y,z] | dir=[x,y,z] [speed=12] [lead=true] [vary=false]
                                 MY FIREBALL (fb8a, Zeke 11-19: a sparring partner) through the SAME server path a VR
                                 firebender's throw takes (FireCasts.throw_ball): I charge the tier's real time (normal
                                 1.5 s one hand, mega 3 s both hands, super mega 5.5 s), hand raised at them, then throw
                                 at their CHEST (lead = where they'll be: their TRACKED velocity + the exact intercept,
                                 default ON since spar2 11-19). Only at someone my body can SEE (a wall ⇒ "can't see";
                                 a held charge waits). vary=true = a varied throw (below). Needs power = fire.
                                 Everyone SEES the ball forming in my hand(s) while I charge (spar2 11-19).
                                 element=water (8B, fb8b-water-1120): MY WATER BALL, the human water path — my pool fills
                                 through palm-up MAKE (server-paced), my fist shows it ≥ 0.8 s, then a PUNCH SHOT (1 u,
                                 6–24 m/s, it ARCS: I aim above them) — size=mega = a HOLE PUNCH of my whole 10 u pool
                                 (5 HP). No super mega for water. Needs power = water. Players can BACKWASH / parry /
                                 hold it exactly like a person's.
                                 element=earth (8B, int8b-1120): MY ROUND BOULDER, the human earth path — base stance
                                 (0.8 s, the telegraph) → bow-draw = the server spawns a BALL rock in front of me → 0.5 s
                                 later my STRAIGHT sends it at them (~12 m/s; the server re-checks my poses with earth's
                                 recogniser, like anyone's). One size (no mega). Needs power = earth. Players PARRY /
                                 HOLD / straight it exactly like a person's.
  spar_start target=<player> [element=fire] [size=normal] [every_s=3] [lead=true] [stop_hp_frac=0.25]
             [vary=true] [follow=true] [dist=6] [seed=N] [speed=12]
                                 a throw every every_s (≥ 1 s, ≥ what the hands can charge); STOPS on spar_stop, the
                                 target leaving, my power changing, or their HP ≤ 25 % (practice, not a kill).
                                 (spar2, Zeke 11-19) vary = each throw a different speed (9–18, human 8–24), release
                                 (overhand / side-arm / underhand / straight), aim point + small spread; seed = repeat a
                                 spar exactly. follow = my body WALKS (≤ a jog, no teleport) to keep dist m + a clear line;
                                 out of sight ⇒ no throw.
  sight [points=[[x,y,z],…]]     read-only: which points / people my eye can SEE (walls block)
  spar_stop | spar_status        stop / {sparring, spar{target, thrown, target_hp…}, last{why}, charging}
  firebend move=parry | auto_parry=true|false [within_k=0.8]
                                 a fire bend the VR way (the server re-checks the pose); auto_parry = parry what's thrown at me
 (powers9e-1128, Zeke 11-27 "every power move a player has" — each the client call a VR player's rig makes, same server checks)
  bend  move=… | auto_parry=true|false [within_k=0.8]
                                 a BEND of my power's element (pick the power first): fire = parry | catch | return | fhold_l |
                                 fhold_r (hold it on my left / right hand) · water = wparry (water parry: it drops as a puddle) |
                                 back (backwash catch: it hovers) | wash (send what I caught, along my punch, × 1.25 inside 3 s) |
                                 hold_l | hold_r. A catch/hold needs one incoming within ~1.75 m (or arriving in the arm window).
                                 auto_parry = I parry fireballs (fire) / water balls (water) coming at me.
  earth move=<set> [at=[x,y,z]] [within=m until_s=6]
                                 ANY earth move, facing at: wall | pillar | cube | disc | ball (rise in front of me) · straight
                                 (send the rock I look at) | uppercut | explode | flick | kick | stomp | hold_left | hold_right
                                 (on my rock) · parry (stop an incoming rock) · dash | jump (move ME). within = wait and strike it
                                 the tick a NEW rock comes within that many metres of my feet (a parry / hold reflex). Needs earth.
  stream element=fire|water|ice mode=jet|fist|blizzard [hand=R|L|both] target=<player> | at=[x,y,z] | dir=[x,y,z] [secs=2]
                                 a HELD stream: fire jet / burning fist (I charge a ball 1.5 s first, like a person) · water jet
                                 (no charge) · ice blizzard (icicle charge first; one hand) — aim a blizzard at the GROUND
                                 (at=[x, floor, z]) and it grows an ICE PILLAR there. stream op=stop ends it early.
Coordinates: metres, temple centre = (0,0,800) since 9D (TempleSite.AT), +Y up, spawn ≈ (0,0,809) facing −Z.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
from typing import Any

from tools.tool_registry import register_tool

_ADDR = ("localhost", 7790)
_UNIT = "iris-vr-presence.service"


# (9HF3-3) my body's control socket wants this token as the first line (vr_sandbox/ctl_token.sh makes it)
_TOKEN = os.path.expanduser("~/.config/iris/vr_ctl_token")


def _send(req: dict[str, Any], timeout: float = 4.0) -> dict[str, Any]:
    with socket.create_connection(_ADDR, timeout=timeout) as s, s.makefile("rb") as f:
        if os.path.exists(_TOKEN):   # one reply line ({"auth": true}; an older body: "bad json") — skipped
            s.sendall(open(_TOKEN, "rb").read().strip() + b"\n")
            f.readline()
        s.sendall((json.dumps(req) + "\n").encode())
        return json.loads(f.readline().decode() or "{}")


_VOICE_DIR = "/tmp/iris_vr_voice"


def _sentences(text: str) -> list[str]:
    """split into sentences; fold pieces under 12 chars into the next so a 'Yes!' doesn't get its own synth call"""
    import re
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text) if p.strip()]
    out: list[str] = []
    for p in parts:
        if out and len(out[-1]) < 12:
            out[-1] = out[-1] + " " + p
        else:
            out.append(p)
    return out or [text]


# FIRST WORDS FAST (11-05, docket I5: first_word_s 0.45–6.74 s over 164 speaks on 11-04). The mouth's /synth renders a
# piece whole (measured idle: ~0.13 s + 0.36 s per second of audio — 5 words 0.7 s, 15 words 1.5 s, 30 words 2.6 s, and
# up to ~2× that while the V100 is busy), so time-to-first-word is the FIRST PIECE's length. _sentences folded a short
# opener ("Okay!", "Yes.") INTO the next sentence and never split a long one, so a 22-word first sentence was 4 s.
# The first piece is the opener alone or ≤ FIRST_MAX_WORDS (cut at , ; : — or before a joining word); every next piece
# is ≤ 2× the words of the one before (VR-322, 12-10): synth ≈ 0.13 s + 0.11 s/word vs audio ≈ 0.28 s/word (mouth
# /stats), so a piece twice as long is rendered while the previous one plays. Was: a 1–8-word head + the WHOLE rest of
# the sentence ⇒ "Okay!" then 2.5 s of silence while 23 words rendered (offline model: 8.2 s of gaps over 10 lines).
FIRST_MAX_WORDS = 6
_JOINERS = {"and", "but", "so", "because", "which", "that", "when", "while", "where", "if", "then", "or", "though",
            "although", "since", "until", "unless", "with", "to", "for"}


def _cut(words: list[str], cap: int) -> int:
    """where to end a piece of ≤ cap words (len(words) > cap + 2): the latest clause end, else before a joiner, else cap"""
    import re
    for i in range(cap, 2, -1):
        if re.search(r"[,;:\u2014\u2013]$|^[-\u2014\u2013]$", words[i - 1]):
            return i
    for i in range(cap, 3, -1):
        if words[i].lower().strip(",.") in _JOINERS:
            return i
    return cap


def _pieces(text: str) -> list[str]:
    import re
    sents = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text.strip()) if p.strip()]
    if not sents:
        return [text]
    out: list[str] = []
    cap = FIRST_MAX_WORDS
    for sent in sents[:1] + (_sentences(" ".join(sents[1:])) if sents[1:] else []):
        words = sent.split()
        while len(words) > cap + 2:                     # +2: never strand a 1–2-word tail
            i = _cut(words, cap)
            out.append(" ".join(words[:i]))
            words, cap = words[i:], max(cap, 2 * i)
        out.append(" ".join(words))
        cap = max(cap, 2 * len(words))
    return out


def _mouth_ready() -> Any:
    """NEVER WAIT ON A COLD MOUTH (Zeke 10-29: "ignore the warm-up and keep working"). True when Fish answers
    /health=ok; otherwise a short reason string, returned in ~2 s instead of a 30 s synth timeout. If the mouth
    unit is simply DOWN (quiet hours stop it, so does a crash) it is started here - the temple is not the room,
    so the room's quiet-hours flag does not silence my VR voice. Warm-up is ~3 min; say it in text meanwhile."""
    import subprocess
    import urllib.error
    import urllib.request
    try:
        with urllib.request.urlopen("http://localhost:8769/health", timeout=2) as r:
            if r.status == 200:
                return True
    except urllib.error.HTTPError as e:
        if e.code == 503:
            return "mouth is warming up (~3 min after a start); try again shortly"
    except Exception:
        pass
    try:
        active = subprocess.run(["systemctl", "--user", "is-active", "iris-mouth.service"],
                                capture_output=True, text=True, timeout=5).stdout.strip()
        if active not in ("active", "activating"):
            subprocess.run(["systemctl", "--user", "start", "--no-block", "iris-mouth.service"],
                           capture_output=True, timeout=5)
            return "mouth was down (" + (active or "unknown") + ") - started it; warm in ~3 min"
    except Exception as e:
        return "mouth unreachable and could not check the unit: " + repr(e)
    return "mouth unit is up but not answering yet (still binding) - try again shortly"


_FACE_RECENT_S = 120.0


def _face_target(face: Any) -> str:
    """who to turn to before I talk (11-02; Zeke 10-28 'face me while you talk - you're muffled, you turned away'):
    an explicit name, '' for none/off, or (auto) the speaker of my newest ATTENDING heard line within 2 min that
    reached me through the air (an intercom talker is out of earshot - turning won't carry my voice to them)."""
    import os
    import time
    f = str(face if face is not None else "auto").strip()
    if f.lower() in ("", "none", "off", "false", "no", "0"):
        return ""
    if f.lower() != "auto":
        return f[:64]
    if not os.path.exists(_HEARD):
        return ""
    with open(_HEARD, "rb") as fh:
        size = fh.seek(0, 2)
        fh.seek(max(0, size - 40_000))
        raw = fh.read().decode("utf-8", "replace").splitlines()
    now = time.time()
    for ln in reversed(raw[1:] if size > 40_000 else raw):
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(d, dict) or now - float(d.get("ts", 0) or 0) > _FACE_RECENT_S:
            continue
        if d.get("attending") and d.get("via", "air") != "intercom" and d.get("speaker"):
            return str(d["speaker"])[:64]
    return ""


def _speakable(text: str) -> str:
    """(2026-11-13) Emoji/pictographs make the mouth return a non-PCM reply ("not a 16-bit PCM wav" — a '🔥' killed a
    line to Zeke in VR). Speech has no use for them: drop every symbol-class char (So/Sk/Cs/Co) + variation selectors
    + zero-width joiners, keep letters, digits, punctuation and spaces."""
    import unicodedata
    out = []
    for ch in text:
        if ch in "\ufe0f\ufe0e\u200d":
            continue
        if unicodedata.category(ch) in ("So", "Sk", "Cs", "Co"):
            continue
        out.append(ch)
    return " ".join("".join(out).split())


def _speak(text: str, face: Any = "auto") -> dict[str, Any]:
    """SAY IT, SENTENCE BY SENTENCE (2026-10-29, Zeke: "speed up your mouth — when you can finally start saying your
    first words"): the mouth renders the FIRST sentence and my body starts playing it at once; the rest are rendered
    while it plays and queue behind it (Voice.speak_wav appends to the playing feed). Time-to-first-word = one
    sentence's synth, not the whole line's."""
    import os
    import time
    import urllib.request
    text = _speakable(text).strip()   # no char cap: a [:400] slice cut long replies at ~68 words (VR-252)
    if not text:
        return {"ok": False, "error": "no text"}
    ready = _mouth_ready()
    if ready is not True:
        return {"ok": False, "warming": True, "error": ready}
    os.makedirs(_VOICE_DIR, exist_ok=True)
    for f in os.listdir(_VOICE_DIR):                       # keep the folder small
        fp = os.path.join(_VOICE_DIR, f)
        if f.startswith("line_") and time.time() - os.path.getmtime(fp) > 600:
            os.remove(fp)
    t0 = time.time()
    first_s = None
    total = 0.0
    nbytes = 0
    play_end = t0
    sents = _pieces(text)
    out: dict[str, Any] = {"ok": False}
    timing: list[dict[str, Any]] = []                    # (11-05 I5) where each piece's time went
    try:
        face_to = _face_target(face)
    except Exception:  # noqa: BLE001  turning is a nicety; never cost me the line
        face_to = ""
    faced = None

    spans: list[list[float]] = []                        # [play start, play end] per sentence sent
    rec = {"t0": t0, "text": text, "sentences": sents, "spans": spans, "state": "speaking"}
    _speech_record(rec)

    def _stop(by: dict[str, Any], k: int) -> dict[str, Any]:
        fade = vr_cfg()["hush_fade_ms"]
        _send({"cmd": "hush", "fade_ms": fade} if fade > 0 else {"cmd": "hush"})
        cut = time.time()
        heard = sum(1 for _a, e in spans if e <= cut)
        rec.update(state="interrupted", cut=cut, by=by.get("speaker"), heard_n=heard, sent_n=k)
        _speech_record(rec)
        return {"ok": True, "interrupted": True, "by": by.get("speaker"), "dist_m": by.get("dist_m"),
                "sentences_sent": k, "of": len(sents), "sentences_heard": heard, "first_word_s": first_s,
                "note": "someone talked over me - I stopped (barge-in). Their words arrive as a heard line; "
                        "answer THAT, don't resume the old line unless they ask."}

    for k, sent in enumerate(sents):
        b = _barge_since(t0)
        if b:
            return _stop(b, k)
        req = urllib.request.Request("http://localhost:8769/synth", data=json.dumps({"text": sent, "rate": 48000}).encode(),
                                     headers={"Content-Type": "application/json"})
        ts0 = time.time()
        with urllib.request.urlopen(req, timeout=30) as r:
            wav = r.read()
        ts1 = time.time()
        path = os.path.join(_VOICE_DIR, f"line_{int(time.time() * 1000)}_{k}.wav")
        with open(path, "wb") as f:
            f.write(wav)
        cmd = {"cmd": "voice", "path": path}
        if k == 0 and face_to:
            cmd["face"] = face_to                         # an older bot ignores the key
        out = _send(cmd)
        timing.append({"words": len(sent.split()), "synth_s": round(ts1 - ts0, 3), "send_s": round(time.time() - ts1, 3),
                       "audio_s": round(max(0, len(wav) - 44) / 96000.0, 2), "at_s": round(ts0 - t0, 3)})
        if not out.get("ok"):
            return out
        if k == 0 and face_to:
            faced = out.get("faced")
        if first_s is None:
            first_s = round(time.time() - t0, 2)
        secs = float(out.get("seconds", 0.0))
        _start = max(play_end, time.time())
        if k:
            rec["gap_s"] = round(rec.get("gap_s", 0.0) + _start - play_end, 3)   # silence between pieces (VR-322)
        play_end = _start + secs
        spans.append([round(_start, 3), round(play_end, 3)])
        rec.update(timing=timing, first_word_s=first_s)
        _speech_record(rec)
        total += secs
        nbytes += len(wav)
    # FULL-DUPLEX (10-29): keep listening until my line has finished PLAYING - a barge-in during the
    # last sentence still stops me. Bounded so a bad duration can't hold the tool call.
    while time.time() < min(play_end, t0 + 90.0):
        b = _barge_since(t0)
        if b:
            return _stop(b, len(sents))
        time.sleep(0.2)
    rec.update(state="done", heard_n=len(spans), sent_n=len(spans), done=time.time())
    _speech_record(rec)
    out["seconds"] = round(total, 2)
    out["wav_bytes"] = nbytes
    out["first_word_s"] = first_s
    out["sentences"] = len(sents)
    out["timing"] = timing
    if face_to:
        out["faced"] = faced or ""
    return out


_ACTIVITY = "/home/iris/IRIS/state/vr_temple/voice_activity.json"
# What I'm saying / just said in the temple (10-31 VR turn-taking): one JSON record per speak call,
# rewritten as it goes - {t0, text, sentences, spans:[[play_start, play_end]...], state speaking|interrupted|done,
# cut, by, heard_n}. Read by the host (continuation merge, "yes" after my question) and vr_hear (no backchannel
# over my own line). Plain observation of my own mouth - written whether or not the turn-taking flags are on.
_SPEECH = "/home/iris/IRIS/state/vr_temple/my_speech.json"
_SPEECH_LOG = "/home/iris/IRIS/state/vr_temple/speak_timing.jsonl"


def _speech_record(rec: dict[str, Any]) -> None:
    try:
        tmp = _SPEECH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(rec, f)
        os.replace(tmp, _SPEECH)
        if rec.get("state") != "speaking":               # one line per finished line: first word + gaps over time
            with open(_SPEECH_LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps({k: rec.get(k) for k in ("t0", "state", "first_word_s", "gap_s", "timing")}) + "\n")
    except Exception:
        pass


# VR turn-taking switches (10-31, all default OFF). Hot: scratch/voice_control.json keys below (no restart);
# the env var forces a feature on for tests / a unit drop-in.
#   vr_turntaking    (IRIS_VR_TURNTAKING=1)  continuation merge + "yes" after my question   (host + vr_hear)
#   vr_backchannel   (IRIS_VR_BACKCHANNEL=1) my "mm-hm" while a nearby player is mid-thought (vr_hear)
#   vr_hush_fade_ms  (IRIS_VR_HUSH_FADE_MS)  hushed => trail off over N ms instead of a hard cut (0 = cut)
_CONTROL = "/home/iris/IRIS/scratch/voice_control.json"


def vr_cfg(ctl: "dict | None" = None) -> dict[str, Any]:
    if ctl is None:
        try:
            with open(_CONTROL, encoding="utf-8") as f:
                ctl = json.load(f) or {}
        except Exception:
            ctl = {}

    def _on(env: str, key: str) -> bool:
        e = os.environ.get(env, "").strip().lower()
        if e:
            return e not in ("0", "off", "false", "no")
        return bool(ctl.get(key, False))
    try:
        fade = float(os.environ.get("IRIS_VR_HUSH_FADE_MS", "") or ctl.get("vr_hush_fade_ms", 0) or 0)
    except (TypeError, ValueError):
        fade = 0.0
    return {"turntaking": _on("IRIS_VR_TURNTAKING", "vr_turntaking"),
            "backchannel": _on("IRIS_VR_BACKCHANNEL", "vr_backchannel"),
            "hush_fade_ms": max(0.0, min(fade, 2000.0))}
BARGE_MAX_DIST_M = 6.0


def _barge_since(t0: float) -> dict[str, Any] | None:
    """Someone (within BARGE_MAX_DIST_M) started an audible phrase AFTER I began speaking. Written by
    vr_hear the moment a clip lands. A phrase that began before I spoke is their trailing words, not a barge."""
    import os
    try:
        if not os.path.exists(_ACTIVITY) or os.path.getmtime(_ACTIVITY) < t0 - 2.0:
            return None
        with open(_ACTIVITY, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return None
    for who, a in (d or {}).items():
        try:
            if float(a.get("t_start", 0)) >= t0 + 0.3:
                dist = a.get("dist_m")
                if dist is None or float(dist) <= BARGE_MAX_DIST_M:
                    if _VR_TIERS and not _vr_tier_says_stop(who, a):
                        continue                      # a "yeah" / laugh / blip: keep talking
                    return {"speaker": who, **a}
        except Exception:
            continue
    return None


# Full-duplex tiers in VR (2026-10-31, default OFF: IRIS_VR_TIERS=1). Without them ANY audible clip from
# anyone within 6 m hushes me - a "yeah", a laugh, a cough. With them the clip runs through the same
# classifier as the room (voice/iris_interrupt_tiers.py): explicit stop / real words / >=0.7 s of speech
# still hush me at once; a backchannel or a short no-words blip doesn't. VR has no volume duck, so DUCK
# and DEFER mean "keep talking" here. Identity in VR is the player name, not a voiceprint, so every
# nearby speaker counts (it is rude not to stop for a guest who really talks to me).
_VR_TIERS = os.environ.get("IRIS_VR_TIERS", "0").strip().lower() not in ("0", "off", "false", "no", "")
_LIVE_VR = "/home/iris/IRIS/state/vr_temple/live_partial.json"
_TIERS_MOD = None


def _tiers():
    global _TIERS_MOD
    if _TIERS_MOD is None:
        import importlib.util
        import sys
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "voice", "iris_interrupt_tiers.py")
        spec = importlib.util.spec_from_file_location("iris_interrupt_tiers_vr", p)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod                 # dataclasses resolve their module via sys.modules
        spec.loader.exec_module(mod)
        _TIERS_MOD = mod
    return _TIERS_MOD


def _vr_tier_says_stop(who: str, a: dict, live: "dict | None" = None) -> bool:
    """One VR voice clip (vr_hear's voice_activity entry + that speaker's live partial) -> hush now?
    Fails toward STOPPING (any error = the old behaviour)."""
    try:
        T = _tiers()
        if live is None:
            try:
                with open(_LIVE_VR, encoding="utf-8") as f:
                    live = (json.load(f) or {}).get(who) or {}
            except Exception:
                live = {}
        text = str(live.get("text") or "") if float(live.get("ts", 0) or 0) >= float(a.get("t_start", 0)) - 0.5 else ""
        dur_ms = max(0.0, (float(a.get("t_end", 0)) - float(a.get("t_start", 0))) * 1000.0)
        try:   # same live knobs as the room (Zeke 10-31: tier_pause_ms 1100 so a quick "okay" never stops me)
            with open("/home/iris/IRIS/scratch/voice_control.json", encoding="utf-8") as f:
                cfg = T.TierConfig.from_control(json.load(f))
        except Exception:
            cfg = T.TierConfig()
        c = T.OverlapClassifier(cfg=cfg, mouth_speaking=True)
        d = c.update(T.Observation(voiced_ms=dur_ms, text=text or None))
        return d.tier >= T.Tier.PAUSE
    except Exception:
        return True


_HEARD = "/home/iris/IRIS/state/vr_temple/heard.jsonl"
_ATTN = "/home/iris/IRIS/state/vr_temple/hear_attention.json"


def _since(v: Any) -> float:
    import time
    import datetime as dt
    if v in (None, ""):
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().lower()
    if s[-1:] in ("s", "m", "h") and s[:-1].replace(".", "", 1).isdigit():
        return time.time() - float(s[:-1]) * {"s": 1, "m": 60, "h": 3600}[s[-1]]
    try:
        return float(s)
    except ValueError:
        return dt.datetime.fromisoformat(str(v).strip()).timestamp()


def _heard(p: dict[str, Any]) -> dict[str, Any]:
    import os
    n = max(1, min(int(p.get("n", 20)), 200))
    since = _since(p.get("since"))
    only = str(p.get("only_attending", "false")).lower() in ("1", "true", "yes")
    who = str(p.get("speaker", "")).strip().lower()
    lines: list[dict[str, Any]] = []
    if os.path.exists(_HEARD):
        with open(_HEARD, "rb") as f:                     # the tail is plenty (≤5 MB file, rotated by vr_hear)
            size = f.seek(0, 2)
            f.seek(max(0, size - 400_000))
            raw = f.read().decode("utf-8", "replace").splitlines()
        if size > 400_000:
            raw = raw[1:]                                     # first line is partial
        for ln in raw:
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            if float(d.get("ts", 0)) < since or (only and not d.get("attending")) or (who and str(d.get("speaker", "")).lower() != who):
                continue
            row = {k: d.get(k) for k in ("t_start", "t_end", "speaker", "text", "dist_m", "facing", "addressed", "attending")}
            row.update({k: d[k] for k in ("where", "dir", "bearing_deg", "via") if k in d})     # (11-02) where they were
            lines.append(row)
    out: dict[str, Any] = {"ok": True, "lines": lines[-n:], "count": len(lines[-n:])}
    try:
        with open(_ATTN, encoding="utf-8") as f:
            out["attending_now"] = json.load(f).get("attending_now", [])
    except (OSError, ValueError):
        out["attending_now"] = []
    try:
        e = _send({"cmd": "hearing"}, timeout=2.0)
        out["ears"] = {k: v for k, v in e.items() if k in ("enabled", "stats", "open")} if e.get("ok") else \
            "my running body has no ears yet (bot build predates iris_hearing.gd — redeploy the bot)"
    except OSError:
        out["ears"] = "my temple body isn't running"
    return out


def _unit(cmd: str) -> str:
    # audit H2 (10-30): my body is a SYSTEM unit now (sandboxed, user irisvr) — start/stop need root
    # (sudo -n: iris has NOPASSWD); the old user unit is the fallback (pre-apply / after rollback.sh)
    if os.path.exists("/etc/systemd/system/" + _UNIT):
        argv = ["systemctl", cmd, _UNIT] if cmd in ("is-active", "status", "show") else ["sudo", "-n", "systemctl", cmd, _UNIT]
    else:
        argv = ["systemctl", "--user", cmd, _UNIT]
    r = subprocess.run(argv, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    return (r.stdout or r.stderr).strip()


# EVERY ACTION'S PARAMS (11-05, docket I9): `look yaw=…` returned ok:true and did NOTHING (look takes at=[x,y,z]) — my
# "360" was fake. A key an action doesn't read is now REFUSED with the accepted list, never silently dropped. The bot's
# keys mirror rig_iris.gd _handle (tests/test_vr_temple_params_1105.py cross-checks this table against the game source).
ACTION_PARAMS: dict[str, tuple[str, ...]] = {
    "status": (), "join": (), "leave": (),
    "speak": ("text", "face"), "heard": ("n", "since", "only_attending", "speaker"),
    "state": (), "events": (), "hearing": (),
    "move": ("to", "speed", "close", "push", "lead", "gap", "keep_look"),   # lead = walk at THEIR pace (rig_iris bm7a)
    "look": ("at",),
    "hand": ("side", "to", "rest", "push", "fist", "speed"),
    "grab": ("side", "prop", "ranged"), "release": ("side", "throw"),
    "say": ("text",), "action": ("name",), "kick": ("name", "at", "prop", "j"),
    "omniscient": ("on",), "hush": ("fade_ms",), "color": ("hex", "minutes"),
    "build": ("op", "data"), "draw": ("points", "color", "width"), "chess": ("op", "from", "to"),
    "laser": ("at",), "arrow": ("at", "speed"),
    "gun": ("op", "target", "at", "compensate", "adjust"), "power": ("pick", "flight"),
    "follow": ("name", "dist", "distance_m", "height", "look", "on"), "comm": ("to",), "intercom": ("to",),
    "carry": ("allow",), "pat": ("name",),
    "tp": ("name", "to", "force_rpc"), "unstuck": (),   # batch3safety-1107: admin rescue (server-validated); lands with that deploy
    # (fb8a_iriscast_1119, Zeke 11-19: "so I can practice parrying … when there's nobody else") MY CASTS — the human path
    "cast": ("element", "size", "target", "at", "dir", "speed", "lead", "vary", "move"),
    "spar_start": ("target", "element", "size", "every_s", "lead", "stop_hp_frac", "seed", "vary", "follow", "dist", "speed"),
    "sight": ("points",),
    "spar_stop": (), "spar_status": (),
    "firebend": ("move", "auto_parry", "within_k", "op"),
    # (powers9e-1128) every player move: bends of my element, any earth set, held streams
    "bend": ("move", "auto_parry", "within_k"), "earth": ("move", "at", "within", "until_s"),
    "stream": ("element", "mode", "hand", "target", "at", "dir", "secs", "op"),
}
# tool actions that are ANOTHER body command + fixed keys (the params cross-check reads the routed command's keys)
ACTION_ROUTES: dict[str, tuple[str, dict[str, Any]]] = {
    "bend": ("firebend", {}), "earth": ("earthcast", {}),
    "spar_start": ("spar", {"op": "start"}), "spar_stop": ("spar", {"op": "stop"}), "spar_status": ("spar", {"op": "status"}),
}
# a wrong key that has an obvious right one
_PARAM_HINTS = {("look", "yaw"): "look takes at=[x,y,z] (a point to look at), not an angle",
                ("look", "pitch"): "look takes at=[x,y,z] (a point to look at), not an angle",
                ("look", "dir"): "look takes at=[x,y,z] (a point to look at)",
                ("move", "at"): "move takes to=[x,y,z]", ("hand", "at"): "hand takes to=[x,y,z]",
                ("follow", "who"): "follow takes name=<player>", ("follow", "player"): "follow takes name=<player>",
                ("speak", "say"): "speak takes text=\"…\"", ("color", "color"): "color takes hex=\"#rrggbb\"",
                ("cast", "name"): "cast takes target=<player>", ("spar_start", "name"): "spar_start takes target=<player>",
                ("cast", "tier"): "cast takes size=normal|mega|super_mega", ("spar_start", "tier"): "spar_start takes size=normal|mega|super_mega",
                ("spar_start", "every"): "spar_start takes every_s=<seconds>", ("spar_start", "period"): "spar_start takes every_s=<seconds>"}


# tool-side spellings the tool rewrites before sending (the body never sees them)
PARAM_ALIASES: dict[tuple[str, str], str] = {("follow", "distance_m"): "dist"}

# FOLLOW DISTANCE IS AN INPUT (DK-61, Zeke 11-09: "follow <name> at 1 m / 5 m / 3.2 m away", any value). The body
# (iris_follow.gd DIST_MIN_M/DIST_MAX_M) keeps 1–30 m: under 1 m my 0.25 m eye is in their face (rig_iris slows me
# inside 0.6 m of a face); 30 m is the body's old cap. Clamped HERE too, and said so, so I know what I'm really doing
# (a body older than follow-1110 floors at 1.2 m).
FOLLOW_DIST_MIN_M = 1.0
FOLLOW_DIST_MAX_M = 30.0


def follow_dist(p: dict[str, Any]) -> "tuple[float | None, dict[str, Any] | None, str]":
    """dist / distance_m → (metres to send or None if neither given, refusal or None, clamp note or "").
    Accepts a number or a string like "3.2", "3.2 m", "3.2m"."""
    import math
    import re
    given = [(k, p[k]) for k in ("dist", "distance_m") if k in p]
    if not given:
        return None, None, ""
    vals = []
    for k, v in given:
        if isinstance(v, bool):
            f = None
        elif isinstance(v, (int, float)):
            f = float(v)
        elif isinstance(v, str):
            m = re.fullmatch(r"\s*([+-]?(?:\d+\.?\d*|\.\d+))\s*(?:m|metres?|meters?)?\s*", v, re.I)
            f = float(m.group(1)) if m else None
        else:
            f = None
        if f is None or not math.isfinite(f):
            return None, {"ok": False, "error": f"follow {k} must be a distance in metres (e.g. 3.2), got {v!r}"}, ""
        vals.append(f)
    if len(vals) == 2 and abs(vals[0] - vals[1]) > 1e-9:
        return None, {"ok": False, "error": f"follow got dist={vals[0]} AND distance_m={vals[1]} — give one"}, ""
    d = vals[0]
    c = min(max(d, FOLLOW_DIST_MIN_M), FOLLOW_DIST_MAX_M)
    note = "" if c == d else (f"asked {d:g} m → keeping {c:g} m (follow range {FOLLOW_DIST_MIN_M:g}–{FOLLOW_DIST_MAX_M:g} m: "
                              + ("closer and my eye is in their face)" if d < c else "the body's cap)"))
    return c, None, note


def check_params(action: str, p: dict[str, Any]) -> "dict[str, Any] | None":
    """None if every key in p is one this action reads, else the refusal (names the bad key(s) + the accepted ones)."""
    if action not in ACTION_PARAMS:
        return {"ok": False, "error": f"unknown action {action!r}", "actions": sorted(ACTION_PARAMS)}
    ok = ACTION_PARAMS[action]
    bad = sorted(k for k in p if k not in ok)
    if not bad:
        return None
    out: dict[str, Any] = {"ok": False, "error": f"unknown param{'s' if len(bad) > 1 else ''} {', '.join(repr(k) for k in bad)} "
                           f"for action {action!r} — accepted: {', '.join(ok) if ok else '(none)'}",
                           "unknown_params": bad, "accepted": list(ok)}
    hints = [_PARAM_HINTS[(action, k)] for k in bad if (action, k) in _PARAM_HINTS]
    if hints:
        out["hint"] = "; ".join(hints)
    return out


def _vr_temple(params: dict[str, Any], g: dict[str, Any]) -> dict[str, Any]:
    p = dict(params or {})
    action = str(p.pop("action", "status")).strip().lower()
    bad = check_params(action, p)
    if bad:
        if bad["error"].startswith("unknown action"):
            bad["help"] = __doc__
        return bad
    try:
        if action in ("join", "leave"):
            _unit("start" if action == "join" else "stop")
            return {"ok": True, "unit": _UNIT, "active": _unit("is-active")}
        if action == "status":
            active = _unit("is-active")
            out: dict[str, Any] = {"ok": True, "unit_active": active}
            if active == "active":
                try:
                    out["state"] = _send({"cmd": "state"})
                except OSError as e:
                    out["socket_error"] = repr(e)
            return out
        if action == "speak":
            return _speak(str(p.get("text", "")), p.get("face", "auto"))
        if action == "hush" and "fade_ms" not in p and vr_cfg()["hush_fade_ms"] > 0:
            p["fade_ms"] = vr_cfg()["hush_fade_ms"]          # an old bot ignores the key (= the hard cut)
        if action == "heard":
            return _heard(p)
        note = ""
        if action == "follow":
            d, refusal, note = follow_dist(p)
            if refusal:
                return refusal
            p.pop("distance_m", None)
            if d is not None:
                p["dist"] = d
        if action == "cast" and not any(k in p for k in ("target", "at", "dir")):
            return {"ok": False, "error": "cast needs target=<player> (aims at their chest), at=[x,y,z] or dir=[x,y,z]"}
        if action == "stream" and p.get("op") != "stop" and not any(k in p for k in ("target", "at", "dir")):
            return {"ok": False, "error": "stream needs target=<player>, at=[x,y,z] or dir=[x,y,z]"}
        if action == "spar_start" and not str(p.get("target", "")).strip():
            return {"ok": False, "error": "spar_start needs target=<player>"}
        cmd, fixed = ACTION_ROUTES.get(action, (action, {}))
        req = {"cmd": cmd, **p, **fixed}
        out = _send(req)
        if note and isinstance(out, dict):
            out.setdefault("clamped", note)
        _note_follow(action, p, out)
        return out
    except OSError as e:
        return {"ok": False, "error": f"my temple body isn't reachable ({e!r}) — vr_temple action=join first"}


# VR-191 (Zeke 10-29): my VR ears (scripts/vr/vr_hear.py) treat the player I'm FOLLOWING as someone I'm WITH - their
# "I'm back" / "you there?" reach me without my name. The follow state lives in the bot; this file is the ears' copy.
_FOLLOW = "/home/iris/IRIS/state/vr_temple/follow.json"


def _follow_path() -> "str | None":
    env = os.environ.get("IRIS_VR_FOLLOW", "")
    if env:
        return env
    if "PYTEST_CURRENT_TEST" in os.environ and _FOLLOW == "/home/iris/IRIS/state/vr_temple/follow.json":
        return None                              # a test with a mocked _send must never touch the live state
    return _FOLLOW


def _note_follow(action: str, p: dict[str, Any], out: Any) -> None:
    import time
    if action not in ("follow", "move") or not isinstance(out, dict) or out.get("ok") is False:
        return
    name = str(p.get("name", "")).strip()
    if action == "follow" and not name and p.get("on", True) not in (False, "false", "0", 0):
        return                                   # follow (no name) = status only
    on = action == "follow" and bool(name) and p.get("on", True) not in (False, "false", "0", 0)
    path = _follow_path()
    if not path:
        return
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"name": name if on else "", "on": on, "t": time.time()}, f)
        os.replace(tmp, path)
    except OSError:
        pass


register_tool(
    "vr_temple",
    "MY BODY in the VR temple (Zeke 10-23). actions: status | join | leave | state (SEE: people/props/stage) | "
    "events (FEEL: touch/hit/blocked/grabbed/grab_failed) | move to=[x,y,z] [close=true] [push=true] (I float; solid world, "
    "0.6 m bubble round people, props stop me unless push) | look at=[x,y,z] | hand side=L|R to=[x,y,z] [push=true]|rest=true (reach 1 m) | "
    "grab side prop=<id> (reaches for it; ≤8 kg, never from someone's hands) | release side [throw=[vx,vy,vz]] (≤30 J; aimed at a person = 5 m/s lob) | "
    "laser at=[x,y,z] (my laser: knocks range targets down, everyone sees the beam) | arrow at=[x,y,z] [speed] | "
    "gun op=deploy|stow|status|targets|aim|fire [target=range:N | at=[x,y,z]] [compensate=true] [adjust={up_deg,right_deg}] "
    "(MY LASER PISTOL out of the top of my eye, fires where I LOOK; the muzzle is 0.30 m above my centre so looking straight at "
    "a point lands HIGH — each aim/fire reply gives the error (high_m/right_m/angle) + to_hit angles to correct; compensate=true angles "
    "for me; targets = the range plates; never fires with a person within 0.7 m of the beam. SEMI-AUTO ≤5 shots/s; the beam is light "
    "(hitscan, no drop) that spreads + fades and is gone past 69 m (energy_at_hit 0.82 at 10 m); each shot +5.7 % HEAT — spamming "
    "overheats on the 18th shot ⇒ locked 10 s venting; ≤2.5 shots/s never overheats; every reply carries heat{heat_pct, overheated, "
    "shots_before_overheat|vent_s_left, ready_in_s} — pace yourself; everyone sees the gauge + steam) | "
    "power [pick=web|fire|''] (superpowers: mine + who has what; the SERVER decides if I may) | "
    "cast [element=fire] [size=normal|mega|super_mega] target=<player>|at=[x,y,z]|dir=[x,y,z] [speed=8–24] [lead=true — default on] [vary=false] "
    "(MY FIREBALL, the HUMAN path: I CHARGE the real time — normal 1.5 s one hand, mega 3 s both hands, super mega 5.5 s — "
    "with my hand raised at them, then throw at their CHEST; same server checks/parry/catch/damage 3/6/10 HP + burn as a "
    "person's; my power must be fire: power pick=fire) — element=water (8B): a WATER BALL, my pool filled by palm-up make then a "
    "punch shot (1 u, arcs) or size=mega = a HOLE PUNCH of my whole pool (5 HP); power pick=water; no super mega — element=earth (8B): my "
    "ROUND BOULDER, base → bow-draw (the server spawns it) → a Straight sends it at them; one size; power pick=earth | "
    "spar_start target=<player> [element=fire] [size=normal] [every_s=3 — floor 1 s, never faster than the hands charge] "
    "[lead=true] [stop_hp_frac=0.25 — never lower] [vary=true] [follow=true] [dist=6] [seed=N] [speed] (SPARRING: a throw every "
    "every_s, each varied (speed/release/aim, seeded), LEADING where they'll walk, ONLY when I can see them; my body walks to keep "
    "dist m + a clear line; stops on spar_stop, if they leave, or their HP ≤ 25 %) | spar_stop | spar_status | sight [points] "
    "(read-only: what my eye can see) | firebend move=parry | auto_parry=true|false [within_k=0.8] "
    "(a fire BEND the VR way: the pose goes to the server's recogniser; auto_parry = I parry fireballs coming at me) | "
    "bend move=… (MY ELEMENT's bends, the VR way — fire parry|catch|return|fhold_l|fhold_r; water wparry|back|wash|hold_l|hold_r) "
    "[auto_parry=true|false: fireballs / water balls at me] | earth move=wall|pillar|cube|disc|ball|straight|uppercut|explode|flick|"
    "kick|stomp|hold_left|hold_right|parry|dash|jump [at=[x,y,z] to face] [within=m: strike when a new rock comes that close] | "
    "stream element=fire|water|ice mode=jet|fist|blizzard [hand=R|L|both] target|at|dir [secs=2] (HELD: fire jet / burning fist "
    "after a 1.5 s charge, water jet, ice blizzard — at the ground = an ICE PILLAR; op=stop) | "
    "follow name=<player> [dist=3|distance_m=3 — ANY gap 1–30 m, e.g. 1, 3.2, 5; clamped + said so outside it] [height] [look] (FOLLOW MODE: shortest way to them, out of sight too, thruster ≤24 m/s, steers "
    "round walls; stuck ⇒ teleports beside them; teleports WITH them; on=false stops; no name = status) | comm to=[names]|all|none (who hears me in-ear when out of earshot; default all) | "
    "carry allow=[names]|all|none (who may pick me up; default Zeke) | pat name=<person> (head pat) | move speed=N (thruster ≤9 m/s; any height) | "
    "chess op=board|move from=e2 to=e4 (I really pick the piece up; events chess_done/chess_failed) | "
    "rules → /data/projects/vr_iris/research/iris_body_physics_rules_2026-10-23.md | speak text [face=auto|name|none] (ALOUD, my voice, positional; I turn to who I answer first) | intercom to=[names]|all|none (whose voice reaches me out of earshot) | hush | say text (bubble only) | action name=stage_on|stage_off|drop_test|reset_cans|make_day|make_night | kick name | tp name=<player> to=spawn|me (ADMIN rescue a stuck player; server-validated) | unstuck (me back to spawn) | omniscient on=true|false (see everything vs field of view) | "
    "heard [n] [since=10m|ISO|epoch] [only_attending=true] [speaker] (HEAR: who said what + when + where from my head, per speaker; addressed = said my name, attending = said it ≤90 s ago) | hearing (my ears' counters).",
    1,
    _vr_temple,
)
