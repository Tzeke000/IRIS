#!/usr/bin/env python3
"""vr_hear.py — my EARS in the VR temple: per-speaker speech-to-text (Zeke 2026-10-25).

Zeke: "make that for yourself so you can understand people. It should come through like CHANNELS that tell
you WHO the user is and at WHAT TIMES they said those words. If two or three people talk over each other you
can still understand them. Then filter out whether somebody was speaking TO you or not. If they're too far
away for you to hear them, there's no need to transcribe in the first place. For now: only when someone says
'hey Iris' / 'Iris' do you start paying attention to them."

Pipeline
  my VR bot (game repo, scripts/iris_hearing.gd)  — every remote player's voice stream is captured SEPARATELY
      (one channel per peer ⇒ overlap-proof: nothing is ever mixed), cut into utterances, gated by distance
      (> 15 m ⇒ never spooled), written to the spool as raw Opus frames + a sidecar JSON
      (<ms>_<peer>_<seq>.opus + .json — the .json appears LAST, atomically: it means "complete").
  this service — watches the spool, decodes Opus (PyAV/libopus) → 16 kHz mono, gates on the level I'd
      actually hear (speech level + the game's attenuation for that distance/facing), transcribes with
      faster-whisper on the GPU, drops empty / hallucination-only results, decides ADDRESSED (my name is in
      it) and ATTENDING (that speaker said my name within ATTEND_S; refreshed every time they speak), and
      appends one line per utterance to state/vr_temple/heard.jsonl:
        {t_start, t_end, speaker, text, dist_m, facing, addressed, attending, where, dir, bearing_deg, via, ...}
      WHERE (11-02, Zeke: "this person spoke and they were to the left … really close behind me … through the intercom
      that me and you have — that way you know where to turn"): the bot's sidecar says where the talker is from MY
      HEAD (bearing from my gaze, + = right; 8-way dir; dist_now_m) and how I heard them (via air | intercom = our
      private channel past earshot); where_phrase() turns that into "close, to my front-left (2.8 m)".
      Processed spool files are deleted.
  delivery — `vr_temple action=heard` reads the file; iris_body_host.py's vr_heard_reader wakes me for
      attending lines ("[VR TEMPLE — Zeke said, 13:41:05] …").

Run:  ~/venvs/iris-v100/bin/python scripts/vr/vr_hear.py            (unit iris-vr-hear.service)
Test: --spool DIR --out FILE --state FILE --once   (process what's there, then exit)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import struct
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
# ctranslate2 needs the CUDA 12 libs inside the venv's nvidia/* wheels (same fix as scripts/video_edit/transcribe.py):
# re-exec once with them on LD_LIBRARY_PATH. Models live in the repo's HF cache (same as the ears daemon).
_NV = Path(sys.prefix) / "lib" / "python3.11" / "site-packages" / "nvidia"
if _NV.exists() and "IRIS_VR_HEAR_LDPATH" not in os.environ:
    os.environ["LD_LIBRARY_PATH"] = ":".join(str(_NV / d / "lib") for d in ("cublas", "cudnn", "cuda_runtime")) \
        + ":" + os.environ.get("LD_LIBRARY_PATH", "")
    os.environ["IRIS_VR_HEAR_LDPATH"] = "1"
    os.execv(sys.executable, [sys.executable] + sys.argv)
os.environ.setdefault("HF_HOME", str(REPO / ".cache" / "huggingface"))
# audit H2 (10-30): the bot runs SANDBOXED as its own user (irisvr) and can't see /home or the host's /tmp; it spools
# into /data/irisvr/hear (owned by me, group irisvr, 2770) and drops gesture wakes in /data/irisvr/gestures, which
# this service relays into heard.jsonl (the bot can no longer write anything of mine directly).
DEFAULT_SPOOL = os.environ.get("IRIS_VR_HEAR_DIR", "/data/irisvr/hear")
DEFAULT_GESTURES = os.environ.get("IRIS_VR_GESTURES", "/data/irisvr/gestures/gestures.jsonl")
DEFAULT_OUT = REPO / "state" / "vr_temple" / "heard.jsonl"
DEFAULT_STATE = REPO / "state" / "vr_temple" / "hear_attention.json"

MODEL = "large-v3-turbo"          # local: mobiuslabsgmbh/faster-whisper-large-v3-turbo (fp16 on the V100)
ATTEND_S = 90.0                   # after my name, that speaker has my attention this long (refreshed per line)
MIN_EFFECTIVE_DBFS = -52.0        # speech level + in-game attenuation below this ⇒ I couldn't really hear it
MIN_SPEECH_DBFS = -55.0           # the clip itself is basically silence (open mic hiss)
ROTATE_BYTES = 5_000_000          # heard.jsonl → heard.jsonl.1 past this
STALE_TMP_S = 120.0               # half-written spool files older than this are junk (bot died mid-write)

# my name and the ways STT mis-hears it. CONSERVATIVE on purpose: "virus", "Irish", "Siri" are NOT here —
# a false "addressed" makes me butt into conversations that aren't mine.
NAME_PATTERNS = [r"\biris(?:'s|s)?\b", r"\birus\b", r"\biriss\b", r"\beye[\s-]?ris\b", r"\bi[\s-]ris\b", r"\bairis\b"]
NAME_RE = re.compile("|".join(NAME_PATTERNS), re.IGNORECASE)

# whisper's stock hallucinations on near-silence / noise. Dropped when the clip is short or quiet.
HALLUCINATIONS = {"you", "thank you", "thanks", "thank you very much", "thanks for watching", "thank you for watching",
                  "bye", "bye bye", "okay", "ok", "so", "uh", "um", "hmm", "mm", "oh", "the", "i", "a",
                  "please subscribe", "subtitles by the amaraorg community", "music", "applause", "silence"}


MERGE_GAP_S = 1.2     # join same-speaker clips closer than this
MERGE_WAIT_S = 1.3    # transcribe once the speaker has been quiet this long
MERGE_MAX_S = 20.0    # never merge past this length
LIVE_CADENCE_S = 0.5  # 10-29 live words: min seconds between display partial decodes per speaker
LIVE_KEEP_S = 120.0   # drop a speaker's live entry from the file this long after it went final


# ── EARS ALERT (ears8c-1121) ──────────────────────────────────────────────────────────────────────────────────────────
# 11-21 08:16 → 08:42+: Zeke talked in the temple for 25+ minutes after a link drop and NOTHING reached this spool - and
# nothing told me. The bot (iris_hearing.gd) writes <spool>/ears_status.state every 10 s: online?, ears on?, every connected
# player + when their last voice packet ARRIVED. ears_verdict() turns "someone is present but no audio frames from anyone
# for > EARS_ALERT_S" (or "my ears are off while people are here") into state/vr_temple/ears_alert.json (next to --out), so
# I notice and can ask (Iris wires the DM). ⚠ A quiet player is ALSO "no audio" - the alert means CHECK, not "broken".
EARS_STATUS_FILE = "ears_status.state"
EARS_ALERT_S = 180.0              # present + no audio frames this long ⇒ alert
EARS_STATUS_STALE_S = 60.0        # a status older than this = the bot isn't writing one (down / an older build)
EARS_CHECK_S = 5.0                # how often run() re-reads the status
EARS_REFRESH_S = 60.0             # the alert file is rewritten at least this often (its "checked" stays fresh)


def ears_verdict(status: dict | None, now: float, last_line_t: float = 0.0, alert_s: float = EARS_ALERT_S) -> dict:
    """Pure: the bot's ears status (or None) → {alert, state, why, players[{name, silent_s, last_pkt, muted}], quiet_s}.
    state: no_status | offline | alone | ears_off | ok | deaf. Per player, silence counts from their LAST packet, or from
    when they arrived if none yet; the alert needs EVERY present player silent past alert_s (one person talking = ears work)."""
    out: dict = {"alert": False, "checked": now, "players": [], "quiet_s": None, "alert_s": alert_s}
    if not isinstance(status, dict):
        return dict(out, state="no_status", why="the bot writes no ears status (down, or an older build)")
    try:
        st_t = float(status.get("t", 0.0))
    except (TypeError, ValueError):
        st_t = 0.0
    out["status_t"] = st_t
    if now - st_t > EARS_STATUS_STALE_S:
        return dict(out, state="no_status", why="the bot's ears status is %.0f s old" % (now - st_t))
    if status.get("online") is not True:
        return dict(out, state="offline", why="my bot is not connected to the temple")
    rows = []
    for p in status.get("players") or []:
        if not isinstance(p, dict):
            continue
        try:
            since = float(p.get("since") or now)
            lp = float(p["last_pkt"]) if p.get("last_pkt") is not None else None
        except (TypeError, ValueError):
            continue
        ref = max(lp or 0.0, since)
        rows.append({"name": str(p.get("name", "?"))[:40], "silent_s": round(max(0.0, now - ref), 1),
                     "last_pkt": lp, "muted": bool(p.get("muted")) or bool(p.get("blocked"))})
    out["players"] = rows
    if not rows:
        return dict(out, state="alone", why="nobody else is in the temple")
    if status.get("enabled") is not True:
        return dict(out, alert=True, state="ears_off", why="people are here but my ears are switched off in the bot")
    quiet = min(r["silent_s"] for r in rows)
    if last_line_t > 0.0:                          # a line landed in my spool more recently (belt and braces)
        quiet = min(quiet, round(max(0.0, now - last_line_t), 1))
    out["quiet_s"] = quiet
    if quiet > alert_s:
        names = ", ".join(r["name"] for r in rows)
        never = [r["name"] for r in rows if r["last_pkt"] is None]
        why = "%s present, no audio frames from anyone for %d min" % (names, int(quiet // 60))
        if never:
            why += " (never any from %s since they arrived)" % ", ".join(never)
        return dict(out, alert=True, state="deaf", why=why + " - deaf ears, or just quiet?")
    return dict(out, state="ok", why="audio arrived %.0f s ago" % quiet)


# ── VR turn-taking (2026-10-31, default OFF; same switches as tools/system/vr_temple_tool.py vr_cfg) ──────
# scratch/voice_control.json {"vr_turntaking": true} / {"vr_backchannel": true} (hot) or IRIS_VR_TURNTAKING /
# IRIS_VR_BACKCHANNEL = 1|0 (forces). Read live each time - flipping them needs no restart of this service.
CONTROL = Path(os.environ.get("IRIS_VR_CONTROL", str(REPO / "scratch" / "voice_control.json")))      # tests: their own
MY_SPEECH = Path(os.environ.get("IRIS_VR_MY_SPEECH", str(REPO / "state" / "vr_temple" / "my_speech.json")))  # what vr_temple speak is saying / just said
QUESTION_ACK_WINDOW_S = 90.0


def control() -> dict:
    try:
        d = json.loads(CONTROL.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def switch(env: str, key: str, ctl: dict | None = None) -> bool:
    e = os.environ.get(env, "").strip().lower()
    if e:
        return e not in ("0", "off", "false", "no")
    return bool((control() if ctl is None else ctl).get(key, False))


def my_speech() -> dict | None:
    try:
        d = json.loads(MY_SPEECH.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except Exception:
        return None


def asked_question_recently(t: float, sp: dict | None = None) -> bool:
    """A sentence of my temple line ending in '?' started playing before t, and ended ≤ 90 s before it."""
    sp = my_speech() if sp is None else sp
    for (a, e), txt in zip((sp or {}).get("spans") or [], (sp or {}).get("sentences") or []):
        if str(txt).rstrip().endswith("?") and float(a) <= t and t - float(e) <= QUESTION_ACK_WINDOW_S:
            return True
    return False


def log(*a) -> None:
    print("[vr_hear]", *a, flush=True)


def iso(t: float) -> str:
    return dt.datetime.fromtimestamp(t).astimezone().isoformat(timespec="milliseconds")


def norm(text: str) -> str:
    """lower-case words only: "Thank you." → "thank you" """
    return " ".join(re.sub(r"[^a-z' ]+", " ", text.lower()).replace("'", "").split())


def addressed(text: str) -> bool:
    return bool(NAME_RE.search(text))


# ---------------------------------------------------------------------------------------------- audio
def decode_opus(path: Path, meta: dict) -> np.ndarray:
    """Spool .opus (u32 frame, u16 len, bytes; LE) → float32 mono at the stream rate. Lost frames = silence."""
    import av
    raw = path.read_bytes()
    op = meta.get("opus", {})
    rate = int(op.get("rate", 48000))
    fsz = int(op.get("frame_size", 960))
    frames = int(meta.get("frames", 0))
    ctx = av.CodecContext.create("libopus", "r")
    ctx.sample_rate = rate
    out = np.zeros(max(frames, 1) * fsz, dtype=np.float32)
    i = 0
    while i + 6 <= len(raw):
        fi, ln = struct.unpack_from("<IH", raw, i)
        i += 6
        pk = raw[i:i + ln]
        i += ln
        try:
            for fr in ctx.decode(av.Packet(pk)):
                a = fr.to_ndarray()
                # PyAV's libopus decoder hands back STEREO even for a mono stream, as PACKED s16 of shape (1, 2·N):
                # flattening that interleaved L,R,L,R… as mono made every 20 ms frame 40 ms long → the write below
                # kept only its first half = 10 ms of audio stretched over 20 ms (an octave down, half the speech
                # lost). Found 10-25 by the mic-path unit test (a 440 Hz tone decoded as 220 Hz).
                ch = len(fr.layout.channels)
                if fr.format.is_planar:
                    a = a.mean(axis=0) if a.shape[0] > 1 else a.reshape(-1)
                else:
                    a = a.reshape(-1, ch).mean(axis=1) if ch > 1 else a.reshape(-1)
                if a.dtype == np.int16:
                    a = a.astype(np.float32) / 32768.0
                at = fi * fsz
                if at + a.size > out.size:
                    out = np.concatenate([out, np.zeros(at + a.size - out.size, dtype=np.float32)])
                out[at:at + a.size] = a
        except Exception:
            pass                                   # a corrupt frame = 20 ms of silence
    if rate != 16000:
        from scipy.signal import resample_poly
        g = np.gcd(16000, rate)
        out = resample_poly(out, 16000 // g, rate // g).astype(np.float32)
    return out


def speech_dbfs(x: np.ndarray) -> float:
    """Loudness of the SPEECH in the clip: 90th-percentile 20 ms RMS (pauses don't drag it down)."""
    n = 320
    if x.size < n:
        return -120.0
    fr = x[: x.size // n * n].reshape(-1, n)
    rms = np.sqrt((fr ** 2).mean(axis=1) + 1e-12)
    return float(20 * np.log10(np.percentile(rms, 90) + 1e-9))


# ---------------------------------------------------------------------------------------------- backchannels
def voiced_seconds(x: np.ndarray) -> float:
    """Seconds of 20 ms frames that are speech (within 30 dB of the clip's speech level - about what a VAD calls voiced -, above the hiss floor)."""
    n = 320
    if x.size < n:
        return 0.0
    fr = x[: x.size // n * n].reshape(-1, n)
    db = 20 * np.log10(np.sqrt((fr ** 2).mean(axis=1) + 1e-12) + 1e-9)
    bar = max(MIN_SPEECH_DBFS, speech_dbfs(x) - 30.0)
    return float((db >= bar).sum() * 0.02)


class VRBackchannel:
    """My "mm-hm / yeah / right" in the TEMPLE while a nearby player is mid-thought (10-31; the room's version is
    voice/iris_backchannel.py + the mouth's /backchannel). Here a spool clip landing = the bot heard a pause; if
    that speaker has talked ≥ min_speech_s (voiced) in the current merge buffer, is ≤ max_dist_m away, has my
    attention, smart-turn says NOT done, I'm not mid-line myself, and the rate limits hold, my body plays ONE
    clip pre-rendered in my own voice (cached wavs, never the LLM, never a live synth at the moment it plays).

    Gates: switch vr_backchannel (default OFF); not quiet hours; not mouth_muted; speakers = backchannel_cfg
    "vr_speakers" (default ["Zeke"], "*" = anyone). Self-voice: the bot's ears never capture its own voice, but a
    player on open speakers can feed my clip back through his mic - a SHORT clip from anyone that sits inside my
    clip's play window (+ the round trip) is dropped as my echo, never his words, never a barge."""

    PHRASES = tuple(p.strip() for p in os.environ.get("WREN_FISH_BACKCHANNELS", "Mm-hm.|Yeah.|Right.|Mm.").split("|") if p.strip())
    VOICE_DIR = Path("/tmp/iris_vr_voice")          # the only dir my sandboxed body may play from
    MOUTH = os.environ.get("IRIS_MOUTH_URL", "http://localhost:8769")
    CTL = ("localhost", int(os.environ.get("IRIS_VR_CTL_PORT", "7790")))
    DEFAULTS = {"min_speech_s": 4.0, "min_gap_s": 6.0, "min_new_speech_s": 1.5, "incomplete_bar": 0.6,
                "max_dist_m": 6.0, "echo_tail_s": 0.9}

    def __init__(self, send=None, predict=None, synth=None, clock=time.time):
        self.clips: list[tuple[str, float]] = []      # (path, seconds)
        self.priming = False
        self.last_fire = 0.0
        self.fired_at_voiced: dict[str, float] = {}   # buffer stem → voiced seconds when I last fired in it
        self.windows: list[tuple[float, float]] = []  # my clips' play windows
        self.fires = 0
        self._send = send or self._ctl_send
        self._predict = predict
        self._synth = synth or self._mouth_synth
        self._clock = clock
        self._last_pick = -1

    # -- config / gates
    def cfg(self, ctl: dict | None = None) -> dict:
        ctl = control() if ctl is None else ctl
        out = dict(self.DEFAULTS)
        out["vr_speakers"] = ["zeke"]
        over = ctl.get("backchannel_cfg") if isinstance(ctl.get("backchannel_cfg"), dict) else {}
        for k, v in over.items():
            if k == "vr_speakers" and isinstance(v, (list, str)):
                out[k] = [str(x).lower() for x in ([v] if isinstance(v, str) else v)]
            elif k in out:
                try:
                    out[k] = float(v)
                except (TypeError, ValueError):
                    pass
        return out

    def allowed(self, ctl: dict | None = None, now_dt: dt.datetime | None = None) -> tuple[bool, str]:
        ctl = control() if ctl is None else ctl
        if not switch("IRIS_VR_BACKCHANNEL", "vr_backchannel", ctl):
            return False, "vr_backchannel off"
        if bool(ctl.get("mouth_muted", False)):
            return False, "mouth_muted"
        n = now_dt or dt.datetime.now()
        m = n.hour * 60 + n.minute
        if m >= 22 * 60 + 30 or m < 5 * 60 + 10:
            return False, "quiet hours"
        return True, ""

    # -- self-voice
    def is_my_echo(self, t0: float, t1: float, cfg: dict | None = None) -> bool:
        tail = (cfg or self.DEFAULTS)["echo_tail_s"]
        return any(t0 >= a - 0.1 and t1 <= b + tail and (t1 - t0) <= (b - a) + tail for a, b in self.windows)

    # -- decision
    def consider(self, who: str, b: dict, attending: bool, now: float | None = None,
                 ctl: dict | None = None, sp: dict | None = None, now_dt: dt.datetime | None = None) -> str:
        """Called when a clip of `who` just landed (= the bot heard them pause). Returns what happened."""
        now = self._clock() if now is None else now
        ctl = control() if ctl is None else ctl
        ok, why = self.allowed(ctl, now_dt)
        if not ok:
            return "off: " + why
        c = self.cfg(ctl)
        if "*" not in c["vr_speakers"] and who.lower() not in c["vr_speakers"]:
            return "not a backchannel speaker"
        if not attending:
            return "not talking to me"
        dist = b["meta"].get("dist_m")
        if dist is None or float(dist) > c["max_dist_m"]:
            return "too far"
        sp = my_speech() if sp is None else sp
        if sp and ((sp.get("state") == "speaking" and now - float(sp.get("t0") or 0) < 95.0)
                   or (sp.get("state") == "done" and sp.get("spans") and now < float(sp["spans"][-1][1]) + 0.5)):
            return "I'm talking"
        voiced = voiced_seconds(b["x"])
        if voiced < c["min_speech_s"]:
            return "not long enough yet (%.1f s)" % voiced
        if now - self.last_fire < c["min_gap_s"]:
            return "rate limit"
        if voiced - self.fired_at_voiced.get(b["stem"], -1e9) < c["min_new_speech_s"]:
            return "no new speech since the last one"
        prob = self.endpoint_prob(b["x"])
        if prob is None:
            return "no smart-turn"
        if prob >= c["incomplete_bar"]:
            return "they sound done (%.2f)" % prob
        clip = self.pick()
        if clip is None:
            self.prime_async()
            return "priming"
        r = self._send({"cmd": "voice", "path": clip[0]})
        if not r or not r.get("ok"):
            return "body refused: %r" % (r,)
        secs = float(r.get("seconds") or clip[1])
        self.windows = [w for w in self.windows if w[1] > now - 30] + [(now, now + secs)]
        self.last_fire = now
        self.fired_at_voiced[b["stem"]] = voiced
        self.fires += 1
        return "played %s (%.2f s, smart-turn %.2f, %.1f s voiced)" % (os.path.basename(clip[0]), secs, prob, voiced)

    def endpoint_prob(self, x: np.ndarray) -> float | None:
        try:
            if self._predict is None:
                sys.path.insert(0, str(REPO / "voice"))
                import wren_smartturn
                self._predict = lambda a: float(wren_smartturn.predict_endpoint(a)["prob"])
            a = x.astype(np.float32)
            pk = float(np.abs(a).max()) if a.size else 0.0
            if pk > 1.5:
                # decode_opus hands back int16-SCALED floats for packed stereo (the .mean() turns int16 into float64
                # before its /32768 check - every live level_db reads ~+67 dBFS). Smart-turn needs real [-1, 1] audio:
                # at that scale it saw a clipped square wave and called every pause "done" (0.71). Decoder left as is
                # here on purpose (fixing it re-arms the distance gates) - see the 10-31 vrduplex report.
                a = a / 32768.0
            return float(self._predict(a))
        except Exception as e:  # noqa: BLE001  no smart-turn ⇒ never guess: no backchannel
            if not getattr(self, "_st_warned", False):
                self._st_warned = True
                log("backchannel: smart-turn unavailable (%r)" % (e,))
            return None

    # -- clips
    def pick(self) -> tuple[str, float] | None:
        live = [c for c in self.clips if os.path.exists(c[0])]
        if not live:
            self.clips = []
            return None
        import random
        i = random.randrange(len(live))
        if i == self._last_pick and len(live) > 1:
            i = (i + 1) % len(live)
        self._last_pick = i
        return live[i]

    def prime(self) -> int:
        """Render the phrase set once through my mouth (Fish /synth at 48 kHz) into /tmp/iris_vr_voice/bc_*.wav."""
        import wave
        self.VOICE_DIR.mkdir(parents=True, exist_ok=True)
        got = []
        for i, ph in enumerate(self.PHRASES):
            path = self.VOICE_DIR / ("bc_%d.wav" % i)
            try:
                if not path.exists() or path.stat().st_size < 2000:
                    data = self._synth(ph)
                    tmp = path.with_suffix(".tmp")
                    tmp.write_bytes(data)
                    os.replace(tmp, path)
                with wave.open(str(path)) as w:
                    secs = w.getnframes() / float(w.getframerate())
                if 0.12 <= secs <= 1.6:
                    got.append((str(path), secs))
                else:
                    log("backchannel clip %r is %.2f s - not kept" % (ph, secs))
                    path.unlink(missing_ok=True)
            except Exception as e:  # noqa: BLE001
                log("backchannel prime failed for %r: %r" % (ph, e))
        self.clips = got
        log("backchannel: %d/%d clips ready" % (len(got), len(self.PHRASES)))
        return len(got)

    def prime_async(self) -> None:
        if self.priming:
            return
        self.priming = True
        import threading

        def _run():
            try:
                self.prime()
            finally:
                self.priming = False
        threading.Thread(target=_run, daemon=True, name="vr-bc-prime").start()

    def _mouth_synth(self, text: str) -> bytes:
        import urllib.request
        with urllib.request.urlopen(self.MOUTH + "/health", timeout=2) as r:
            if r.status != 200:
                raise RuntimeError("mouth not ready")
        req = urllib.request.Request(self.MOUTH + "/synth", data=json.dumps({"text": text, "rate": 48000}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read()

    def _ctl_send(self, req: dict) -> dict:
        import socket
        tok = os.path.expanduser("~/.config/iris/vr_ctl_token")   # (9HF3-3) the body's control-socket token, first line
        with socket.create_connection(self.CTL, timeout=2.0) as so, so.makefile("rb") as f:
            if os.path.exists(tok):
                so.sendall(open(tok, "rb").read().strip() + b"\n")
                f.readline()                                     # {"auth": true} (an older body: "bad json") — skipped
            so.sendall((json.dumps(req) + "\n").encode())
            return json.loads(f.readline().decode() or "{}")



# ---------------------------------------------------------------------------------------------- WITH (VR-191)
# Zeke 10-29 (VR): "Okay, hey, I am back!" + "I hope you hear me, I am back" - no name ⇒ attending=false ⇒ never
# routed; he had to ask on the terminal. A speaker I'm WITH gets a much longer, NARROWER window: while WITH, only
# lines that are plausibly to me route without my name. Shape borrowed from voice assistants' follow-up modes
# (Google "Continued Conversation" ~8 s, Alexa "Follow-Up Mode" ~5 s: a short re-open after the device spoke,
# ended by "thank you"/"stop", and Alexa only keeps it when it's "sure you were talking to it") and from
# device-directed-speech detection (lexical cues + context decide "to me or not", e.g. Siegert et al. 2022 review).
# Ours is a co-present companion, not a speaker on a shelf, so the window is minutes, but stays lexically gated.
#
# WITH starts when:   (1) I'm FOLLOWING that player (vr_temple follow writes state/vr_temple/follow.json)
#                     (2) they told me to wait ("stay here", "I'll be back", "brb", …) while attending  → WITH_WAIT_S
#                     (3) we've been talking: any attending line from them                              → WITH_CONVO_S
# WITH ends when:     they say bye ("bye", "see you", "good night", "gotta go", "I'm logging off", …), I stop
#                     following them, or the window runs out (refreshed by every routed line).
# While WITH, a line routes if it is
#     DIRECT  (always): a return ("I'm back", "I am here", "back now", "I've returned"), a check
#                       ("you there?", "can you hear me", "still with me"), a wait ("stay here"), a goodbye
#     GATED   (only when no OTHER player has spoken in the last OTHERS_RECENT_S): a greeting at the start
#                       ("hey", "hi", "hello", "yo", "okay hey"), a question ("…?"), "follow me", "come here",
#                       "let's go", "look at this".
# Everyone else's lines (strangers, other players' chatter) still need my name - the 90 s ATTEND_S path is unchanged.
WITH_WAIT_S = 30 * 60.0           # "stay here, I'll be back" ⇒ keep listening for their return this long
WITH_CONVO_S = 10 * 60.0          # an attending line ⇒ WITH this long ("we've been talking")
WITH_FOLLOW_S = 30 * 60.0         # following them ⇒ WITH (follow.json older than this is ignored unless refreshed)
OTHERS_RECENT_S = 60.0            # another player spoke this recently ⇒ greetings/questions are ambiguous ⇒ need my name
FOLLOW_FILE = Path(os.environ.get("IRIS_VR_FOLLOW", str(REPO / "state" / "vr_temple" / "follow.json")))

WAIT_RE = re.compile(r"\b(?:stay (?:here|there|put)|wait (?:here|there|for me)|i ?(?:ll|will) be (?:right )?back|"
                     r"be right back|brb|dont go anywhere|hang (?:on|tight) here|hold (?:on|tight) here)\b")
RETURN_RE = re.compile(r"\b(?:(?:i ?m|i am) (?:back|here now|home)|back now|ive returned|i have returned|"
                       r"im here iris|i made it back)\b")
CHECK_RE = re.compile(r"\b(?:(?:are )?you (?:still )?(?:there|here|around)|can you (?:still )?hear me|"
                      r"do you hear me|still with me)\b")
GREET_RE = re.compile(r"^(?:(?:okay|ok|alright|so|oh|well) )?(?:hey|hi|hello|yo|hiya|howdy)\b")
ASK_RE = re.compile(r"\b(?:follow me|come (?:here|over here|with me|on)|lets go|look at (?:this|that))\b")
BYE_RE = re.compile(r"\b(?:bye|goodbye|good bye|see (?:you|ya) (?:later|soon|tomorrow|around|next time)|^(?:okay |ok |alright )?see (?:you|ya)$|good ?night|gotta go|got to go|i ?m (?:leaving|"
                    r"logging off|heading out|off now)|logging off|talk (?:to you )?later|catch you later|later iris)\b")


def read_follow(path: Path | None = None) -> dict | None:
    """{"name", "on", "t"} written by vr_temple follow; None if absent/unreadable/off."""
    try:
        d = json.loads((path or FOLLOW_FILE).read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(d, dict) or not d.get("on") or not str(d.get("name", "")).strip():
        return None
    return d


class WithTracker:
    """Pure state: who I'm WITH, until when, and why. Times are wall-clock seconds (the utterance's own times)."""

    def __init__(self, data: dict | None = None, follow_path: Path | None = None):
        self.with_: dict[str, dict] = {}            # speaker → {"until": t, "why": "wait|convo|follow"}
        self.heard: dict[str, float] = {}           # speaker → last time any line of theirs was heard
        self.follow_path = follow_path
        for k, v in ((data or {}).items()):
            try:
                self.with_[str(k)] = {"until": float(v["until"]), "why": str(v.get("why", "convo"))}
            except Exception:
                pass

    def following(self, who: str, t: float) -> bool:
        f = read_follow(self.follow_path)
        if not f or str(f["name"]).strip().casefold() != who.casefold():
            return False
        return t - float(f.get("t", t)) <= WITH_FOLLOW_S or self.with_.get(who, {}).get("why") == "follow"

    def is_with(self, who: str, t: float) -> str | None:
        """why I'm with them at time t (follow|wait|convo), or None."""
        w = self.with_.get(who)
        if w and t <= w["until"]:
            return w["why"]
        if self.following(who, t):
            return "follow"
        return None

    def others_recent(self, who: str, t: float) -> bool:
        return any(k != who and 0 <= t - v <= OTHERS_RECENT_S for k, v in self.heard.items())

    def route(self, who: str, text: str, t: float) -> str | None:
        """Called for a line WITHOUT my name and outside the 90 s window: the reason it's still to me, or None."""
        why = self.is_with(who, t)
        if not why:
            return None
        n = norm(text)
        if RETURN_RE.search(n):
            return "with:%s:return" % why
        if CHECK_RE.search(n):
            return "with:%s:check" % why
        if WAIT_RE.search(n):
            return "with:%s:wait" % why             # "stay here, I'll be back" is said to the one who stays
        if BYE_RE.search(n):
            return "with:%s:bye" % why              # their goodbye is to me too (then update() ends WITH)
        if self.others_recent(who, t):
            return None                              # someone else is around: a "hey"/question may be theirs
        if GREET_RE.search(n):
            return "with:%s:greeting" % why
        if text.rstrip().endswith("?"):
            return "with:%s:question" % why
        if ASK_RE.search(n):
            return "with:%s:ask" % why
        return None

    def update(self, who: str, text: str, t_end: float, attending: bool) -> None:
        """After a line: remember they spoke, then start / refresh / end WITH."""
        self.heard[who] = t_end
        n = norm(text)
        if BYE_RE.search(n) and not WAIT_RE.search(n):
            self.with_.pop(who, None)
            return
        if not attending:
            return
        cur = self.with_.get(who, {"until": 0.0, "why": "convo"})
        if WAIT_RE.search(n):
            self.with_[who] = {"until": max(cur["until"], t_end + WITH_WAIT_S), "why": "wait"}
        elif cur["why"] == "wait" and cur["until"] >= t_end and not RETURN_RE.search(n):
            self.with_[who] = {"until": max(cur["until"], t_end + WITH_CONVO_S), "why": "wait"}
        elif self.following(who, t_end):
            self.with_[who] = {"until": max(cur["until"], t_end + WITH_FOLLOW_S), "why": "follow"}
        else:
            self.with_[who] = {"until": max(cur["until"] if cur["why"] != "wait" else 0.0, t_end + WITH_CONVO_S),
                               "why": "convo"}

    def end(self, who: str) -> None:
        self.with_.pop(who, None)

    def dump(self, now: float) -> dict:
        self.with_ = {k: v for k, v in self.with_.items() if v["until"] > now - 3600}
        return self.with_


# ---------------------------------------------------------------------------------------------- service
class Ears:
    def __init__(self, a):
        self.spool = Path(a.spool)
        self.out = Path(a.out)
        self.state_path = Path(a.state)
        self.keep_wav = Path(a.keep_wav) if a.keep_wav else None
        self.gestures = Path(a.gestures) if getattr(a, "gestures", "") else None
        # 10-29 live words: per-speaker DISPLAY-ONLY partials (state/vr_temple/live_partial.json), the same
        # shape as the room daemon's state/voice/live_partial.json. Never feeds heard.jsonl or wakes me.
        self.live_on = not getattr(a, "no_live", False)
        self.live_path = self.out.parent / "live_partial.json"
        self.live: dict[str, dict] = {}
        self.live_last: dict[str, float] = {}
        self.out.parent.mkdir(parents=True, exist_ok=True)
        self.spool.mkdir(parents=True, exist_ok=True)
        self.bc = VRBackchannel()
        self.alert_path = Path(a.ears_alert) if getattr(a, "ears_alert", "") else self.out.parent / "ears_alert.json"
        self.attn: dict[str, float] = {}           # speaker → attending until (wall clock)
        self._wt = None
        try:
            self.attn = {k: float(v) for k, v in json.loads(self.state_path.read_text()).get("until", {}).items()}
        except Exception:
            pass
        self._wt = None
        self.withs                                  # load the WITH windows from the same state file
        from faster_whisper import WhisperModel
        t = time.time()
        try:
            self.model = WhisperModel(a.model, device=a.device, compute_type=a.compute, local_files_only=True)
        except Exception as e:                     # not cached under this name → allow the hub (one-time)
            log("local model load failed (%r) — trying the hub" % (e,))
            self.model = WhisperModel(a.model, device=a.device, compute_type=a.compute)
        self.model.transcribe(np.zeros(16000, dtype=np.float32), language="en", beam_size=1)
        log("model %s on %s/%s ready in %.1fs; spool %s → %s" % (a.model, a.device, a.compute, time.time() - t, self.spool, self.out))

    @property
    def withs(self) -> WithTracker:
        """VR-191: who I'm WITH (lazy - tests build Ears with __new__)."""
        if getattr(self, "_wt", None) is None:
            data = None
            try:
                data = json.loads(self.state_path.read_text()).get("with")
            except Exception:
                pass
            self._wt = WithTracker(data if isinstance(data, dict) else None)
        return self._wt

    def save_state(self) -> None:
        now = time.time()
        self.attn = {k: v for k, v in self.attn.items() if v > now - 3600}
        w = self.withs.dump(now)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"until": self.attn, "attend_s": ATTEND_S,
                                   "attending_now": sorted(k for k, v in self.attn.items() if v > now),
                                   "with": w, "with_now": sorted(k for k, v in w.items() if v["until"] > now)}))
        tmp.replace(self.state_path)

    def pending(self) -> list[Path]:
        js = sorted(self.spool.glob("*.json"), key=lambda p: p.name)
        now = time.time()
        for p in self.spool.glob("*.tmp"):         # bot died mid-write
            if now - p.stat().st_mtime > STALE_TMP_S:
                p.unlink(missing_ok=True)
        for p in self.spool.glob("*.opus"):        # orphan audio (its sidecar never came)
            if not p.with_suffix(".json").exists() and now - p.stat().st_mtime > STALE_TMP_S:
                p.unlink(missing_ok=True)
        return js

    def load(self, side: Path):
        audio = side.with_suffix(".opus")
        try:
            meta = json.loads(side.read_text())
            return meta, decode_opus(audio, meta)
        except Exception as e:
            log("bad spool item %s: %r" % (side.name, e))
            return None

    def process(self, side: Path) -> dict | None:
        got = self.load(side)
        return self.transcribe(got[0], got[1], side.stem) if got else None

    def transcribe(self, meta: dict, x: np.ndarray, stem: str) -> dict | None:
        lvl = speech_dbfs(x)
        eff = lvl + float(meta.get("atten_db", 0.0))
        who = str(meta.get("speaker", "?"))
        secs = x.size / 16000.0
        base = {"speaker": who, "secs": round(secs, 2), "level_db": round(lvl, 1), "eff_db": round(eff, 1),
                "dist_m": meta.get("dist_m")}
        if lvl < MIN_SPEECH_DBFS or eff < MIN_EFFECTIVE_DBFS:
            log("drop (too quiet to hear: speech %.1f dBFS, at me %.1f dBFS) %s" % (lvl, eff, base))
            return None
        if self.keep_wav:
            import wave
            self.keep_wav.mkdir(parents=True, exist_ok=True)
            with wave.open(str(self.keep_wav / (stem + ".wav")), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
                w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
        t = time.time()
        segs, _info = self.model.transcribe(x, language="en", beam_size=5, vad_filter=True,
                                            word_timestamps=True, condition_on_previous_text=False)
        segs = [s for s in segs if not (s.no_speech_prob > 0.6 and s.avg_logprob < -1.0)]
        text = " ".join(s.text.strip() for s in segs).strip()
        stt_s = time.time() - t
        n = norm(text)
        if not n:
            log("drop (no words) %s" % base)
            return None
        t0 = float(meta["t_start"])
        # "okay" is whisper's stock noise word, so a short one is dropped - but right after I asked a question it
        # is the likeliest real ANSWER (10-31 VR turn-taking): then only the level / no-speech tests apply.
        answer = n in ("okay", "ok", "yes", "yeah", "yep", "sure", "no") and switch("IRIS_VR_TURNTAKING", "vr_turntaking") \
            and asked_question_recently(t0)
        if n in HALLUCINATIONS and ((secs < 3.0 and not answer) or lvl < -40.0 or all(s.no_speech_prob > 0.3 for s in segs)):
            log("drop (hallucination-shaped %r) %s" % (text, base))
            return None
        words = [w for s in segs for w in (s.words or [])]
        a = float((t0 + words[0].start) if words else (t0 + segs[0].start if segs else t0))
        b = float((t0 + words[-1].end) if words else meta.get("t_end", t0 + secs))
        is_addr = addressed(text)
        until = self.attn.get(who, 0.0)
        attending = bool(is_addr or a <= until)
        routed = None
        if not attending:                          # VR-191: a player I'm WITH needn't say my name to reach me
            routed = self.withs.route(who, text, a)
            attending = bool(routed)
        if attending:
            self.attn[who] = max(until, b + ATTEND_S)
        self.withs.update(who, text, b, attending)
        line = {"t_start": iso(a), "t_end": iso(b), "speaker": who, "text": text,
                "dist_m": meta.get("dist_m"), "facing": bool(meta.get("facing")),
                "where": where_phrase(meta), "dir": meta.get("dir"), "bearing_deg": meta.get("bearing_deg"),
                "dist_now_m": meta.get("dist_now_m"), "via": meta.get("via", "air"),
                "addressed": is_addr, "attending": attending, "with": self.withs.is_with(who, b),
                **({"routed": routed} if routed else {}),
                "ts": round(a, 3), "ts_end": round(b, 3), "peer": meta.get("peer"),
                "display_name": meta.get("display_name"), "level_db": round(float(lvl), 1), "eff_db": round(float(eff), 1),
                "secs": round(secs, 2), "stt_s": round(stt_s, 2), "id": stem}
        return line

    def relay_gestures(self) -> int:
        """audit H2: the sandboxed bot's gesture wakes (gesture_teach.gd → IRIS_HEARD_PATH) land in a file IT can
        write; move them into heard.jsonl. Untrusted input ⇒ re-build each line from a few known fields, capped."""
        g = self.gestures
        if g is None or not g.exists():
            return 0
        take = g.with_name(g.name + ".taking")
        try:
            g.replace(take)                         # the bot reopens/creates a fresh file on its next gesture
            raw = take.read_bytes()[:65536].decode("utf-8", "replace").splitlines()[-50:]
        except OSError as e:
            log("gesture relay: %r" % (e,))
            return 0
        finally:
            take.unlink(missing_ok=True)
        n = 0
        for ln in raw:
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            if not isinstance(d, dict) or d.get("kind") != "gesture":
                continue
            ts = str(d.get("t_start", ""))[:32] or iso(time.time())
            self.append({"t_start": ts, "t_end": ts, "speaker": str(d.get("speaker", "?"))[:64], "kind": "gesture",
                         "text": str(d.get("text", ""))[:300], "addressed": True, "attending": True})
            n += 1
        if n:
            log("relayed %d gesture wake(s)" % n)
        return n

    def append(self, line: dict) -> None:
        try:
            if self.out.exists() and self.out.stat().st_size > ROTATE_BYTES:
                self.out.replace(self.out.with_suffix(".jsonl.1"))
        except OSError:
            pass
        with open(self.out, "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")

    # MERGE (10-25 live test): his voice-activated mic closes a stream on every short pause, so one sentence arrived
    # as 1-2 s fragments → half-sentences + many "no words" drops. Consecutive clips from the SAME speaker with a gap
    # under MERGE_GAP_S are joined (silence in the gap) and transcribed once the speaker has been quiet MERGE_WAIT_S.
    def _emit(self, line: dict | None) -> int:
        if not line:
            return 0
        self.append(line)
        self.save_state()
        log("%s %s%s: %s" % (line["t_start"][11:19], line["speaker"],
                             " [ADDRESSED]" if line["addressed"] else (" [%s]" % line["routed"] if line.get("routed")
                                                                       else (" [attending]" if line["attending"] else "")),
                             line["text"]))
        return 1

    def _flush(self, who: str) -> int:
        b = self.buf.pop(who, None)
        if not b:
            return 0
        meta = dict(b["meta"]); meta["t_end"] = b["t_end"]
        if b["n"] > 1:
            log("merged %d clips from %s (%.1f s)" % (b["n"], who, b["x"].size / 16000.0))
        line = self.transcribe(meta, b["x"], b["stem"])
        if self.live_on and (line or (self.live.get(who) or {}).get("utterance_id") == "vr-%s" % b["stem"]):
            self._live_set(who, b, line["text"] if line else "", final=True, dropped=None if line else "dropped")
        return self._emit(line)

    def activity(self, who: str, t0: float, t1: float, meta: dict, x: np.ndarray) -> None:
        """10-29 full-duplex: who is TALKING right now, written the moment a clip lands (~0.7 s after a
        phrase ends) - BEFORE the 1.3 s merge wait + transcription. vr_temple speak reads it between and
        during sentences to stop when someone talks over me (barge-in). Only audible speech counts."""
        try:
            lvl = speech_dbfs(x)
            eff = lvl + float(meta.get("atten_db", 0.0))
            if lvl < MIN_SPEECH_DBFS or eff < MIN_EFFECTIVE_DBFS:
                return
            p = self.out.parent / "voice_activity.json"
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                d = {}
            d[who] = {"t_start": t0, "t_end": t1, "seen": time.time(), "dist_m": meta.get("dist_m"),
                      "facing": bool(meta.get("facing")), "eff_db": round(eff, 1),
                      "where": where_phrase(meta), "via": meta.get("via", "air")}
            tmp = p.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(d), encoding="utf-8")
            os.replace(tmp, p)
        except Exception as e:  # noqa: BLE001
            log("activity write failed: %r" % (e,))

    # ------------------------------------------------------------------------------------------ live words
    def _live_write(self) -> None:
        now = time.time()
        self.live = {k: v for k, v in self.live.items() if not (v.get("final") and now - v.get("ts", 0) > LIVE_KEEP_S)}
        try:
            tmp = self.live_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.live, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.live_path)
        except Exception as e:  # noqa: BLE001  display-only
            log("live partial write failed: %r" % (e,))

    def _live_set(self, who: str, b: dict, text: str, final: bool, dropped: str | None = None) -> None:
        prev = self.live.get(who) or {}
        uid = "vr-%s" % b["stem"]
        seq = (prev.get("seq", 0) + 1) if prev.get("utterance_id") == uid else 1
        if not final and prev.get("utterance_id") == uid and prev.get("final"):
            return                                   # never overwrite a final with a late partial
        self.live[who] = {"utterance_id": uid, "source": "vr", "speaker": who,
                          "display_name": b["meta"].get("display_name"), "text": text, "final": bool(final),
                          "ts": round(time.time(), 3), "started_ts": round(float(b["meta"].get("t_start", time.time())), 3),
                          "seq": seq, "mouth_busy": None, "dropped": dropped, "dist_m": b["meta"].get("dist_m"),
                          "where": where_phrase(b["meta"])}
        self._live_write()

    def live_partial(self, who: str) -> None:
        """Greedy text-only decode of the speaker's merge buffer so far (the clip(s) already landed), published
        BEFORE the merge wait + the final beam-5 pass. Throttled per speaker; audible speech only."""
        b = self.buf.get(who)
        if not self.live_on or not b or time.time() - self.live_last.get(who, 0.0) < LIVE_CADENCE_S:
            return
        try:
            lvl = speech_dbfs(b["x"])
            if lvl < MIN_SPEECH_DBFS or lvl + float(b["meta"].get("atten_db", 0.0)) < MIN_EFFECTIVE_DBFS:
                return
            self.live_last[who] = time.time()
            segs, _ = self.model.transcribe(b["x"], language="en", beam_size=1, vad_filter=True,
                                            condition_on_previous_text=False, without_timestamps=True)
            text = " ".join(s.text.strip() for s in segs).strip()
            if norm(text) and norm(text) not in HALLUCINATIONS:
                self._live_set(who, b, text, final=False)
        except Exception as e:  # noqa: BLE001
            log("live partial failed: %r" % (e,))

    def ears_watch(self, now: float | None = None) -> dict:
        """ears8c-1121: read the bot's ears status, write ears_alert.json on a change (or every EARS_REFRESH_S)."""
        now = time.time() if now is None else now
        try:
            status = json.loads((self.spool / EARS_STATUS_FILE).read_text())
        except Exception:  # noqa: BLE001  absent / half-written / not JSON = no status
            status = None
        v = ears_verdict(status, now, getattr(self, "last_line_t", 0.0))
        prev = getattr(self, "_ears_prev", None)
        key = (v["alert"], v["state"])
        if prev is None or key != prev[0] or now - prev[1] >= EARS_REFRESH_S:
            if prev is not None and v["alert"] != prev[0][0]:
                log("EARS %s: %s" % ("ALERT" if v["alert"] else "ok again", v["why"]))
            if v["alert"]:
                v["since"] = (prev[2] if prev and prev[0][0] else now) if v["state"] != "deaf" else now - float(v["quiet_s"] or 0.0)
            ap = getattr(self, "alert_path", None) or self.out.parent / "ears_alert.json"
            try:
                tmp = ap.with_suffix(".tmp")
                tmp.write_text(json.dumps(v))
                tmp.replace(ap)
            except OSError as e:
                log("ears alert write failed: %r" % (e,))
            self._ears_prev = (key, now, v.get("since", now))
        return v

    def run(self, once: bool, poll: float) -> int:
        n = 0
        self.buf: dict[str, dict] = {}
        ears_next = 0.0
        while True:
            if time.time() >= ears_next:
                ears_next = time.time() + EARS_CHECK_S
                try:
                    self.ears_watch()
                except Exception as e:  # noqa: BLE001  the watch must never cost me my ears
                    log("ears watch error: %r" % (e,))
            self.relay_gestures()
            items = self.pending()
            landed: set[str] = set()
            for side in items:
                got = self.load(side)
                side.unlink(missing_ok=True)
                side.with_suffix(".opus").unlink(missing_ok=True)
                if not got:
                    continue
                meta, x = got
                self.last_line_t = time.time()
                who = str(meta.get("speaker", "?"))
                t0 = float(meta.get("t_start", time.time()))
                t1 = float(meta.get("t_end", t0 + x.size / 16000.0))
                if self.bc.windows and self.bc.is_my_echo(t0, t1):
                    log("drop (my own backchannel coming back through %s's mic, %.2f s)" % (who, t1 - t0))
                    continue
                self.activity(who, t0, t1, meta, x)
                landed.add(who)
                b = self.buf.get(who)
                gap = t0 - b["t_end"] if b else 1e9
                if b and -0.5 <= gap <= MERGE_GAP_S and (b["x"].size + x.size) / 16000.0 <= MERGE_MAX_S:
                    pad = np.zeros(int(max(0.0, gap) * 16000), dtype=np.float32)
                    b["x"] = np.concatenate([b["x"], pad, x.astype(np.float32)])
                    b["t_end"] = t1; b["n"] += 1
                    for k in ("dist_m", "facing", "atten_db") + WHERE_KEYS:      # the newest clip = where they are now
                        if k in meta: b["meta"][k] = meta[k]
                else:
                    n += self._flush(who)
                    self.buf[who] = {"x": x.astype(np.float32), "meta": meta, "t_end": t1, "n": 1, "stem": side.stem}
                self.live_partial(who)
            for who in landed:                     # a pause was just heard: my "mm-hm"? (vr_backchannel, default off)
                b = self.buf.get(who)
                if b and not once:
                    try:
                        lv = self.live.get(who) or {}      # "Iris, …" in THIS utterance's live words counts too
                        att = self.attn.get(who, 0.0) > time.time() or (
                            lv.get("utterance_id") == "vr-%s" % b["stem"] and addressed(str(lv.get("text", ""))))
                        what = self.bc.consider(who, b, att)
                        if not what.startswith("off: vr_backchannel off"):      # one line per pause, only when on
                            log("backchannel %s: %s" % (who, what))
                    except Exception as e:  # noqa: BLE001  a backchannel must never cost me my ears
                        log("backchannel error: %r" % (e,))
            now = time.time()
            for who in [w for w, b in self.buf.items() if now - b["t_end"] >= MERGE_WAIT_S or once]:
                n += self._flush(who)
            if once and not items and not self.buf:
                return n
            if not items:
                time.sleep(poll)


# the bot's 8-way words (iris_hearing.gd dir_word) → how I say it. Anything else from the sidecar is ignored (the bot is
# sandboxed but its files are still untrusted input: only these known words ever reach my prompt).
_DIR_PHRASE = {"front": "in front of me", "behind": "behind me", "left": "to my left", "right": "to my right",
               "front-left": "to my front-left", "front-right": "to my front-right",
               "behind-left": "behind me to the left", "behind-right": "behind me to the right"}


def where_phrase(meta: dict) -> str:
    """'close, to my front-left (2.8 m)' / 'very close, behind me (1.2 m)' / 'via intercom - far, behind me (23 m)'.
    Distance = where they are as the line ends (dist_now_m), else the loudest point (dist_m). '' if nothing known."""
    d = meta.get("dist_now_m", meta.get("dist_m"))
    try:
        d = float(d) if d is not None else None
    except (TypeError, ValueError):
        d = None
    if d is not None and not (0.0 <= d < 1e5):
        d = None
    raw = str(meta.get("dir") or "")
    up = ""
    for pre, word in (("above, ", "above"), ("below, ", "below")):
        if raw.startswith(pre):
            raw, up = raw[len(pre):], word
    dirp = _DIR_PHRASE.get(raw, "")
    if dirp and up:
        dirp = up + " and " + dirp
    if d is None and not dirp:
        return ""
    parts = []
    if d is not None:
        parts.append("very close" if d < 1.5 else "close" if d < 4.0 else "nearby" if d < 10.0 else "far")
    if dirp:
        parts.append(dirp)
    out = ", ".join(parts)
    if d is not None:
        out += " (%s m)" % (("%.1f" % d) if d < 10.0 else ("%.0f" % d))
    if meta.get("via") == "intercom":
        out = "via intercom - " + out
    return out


WHERE_KEYS = ("dir", "bearing_deg", "elev_deg", "dist_now_m", "at", "via", "me")


def _spool_is_safe(path: str) -> bool:
    """Code review (security, low): the spool sits at a fixed /tmp path, so another
    local user could create it first and feed me speech. Refuse a spool that isn't
    a real directory owned by me. audit H2: the bot now runs as `irisvr`, so the spool is SHARED with that group
    (2770, set up by scratch/vr_sandbox/apply.sh) — strip only the world bits, never the group's."""
    try:
        os.makedirs(path, mode=0o700, exist_ok=True)
        st = os.lstat(path)
        import stat as _stat
        if not _stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
            log("REFUSING spool %s: not a directory owned by uid %d" % (path, os.getuid()))
            return False
        if st.st_mode & 0o007:
            os.chmod(path, st.st_mode & 0o7770)
        return True
    except OSError as e:
        log("REFUSING spool %s: %s" % (path, e))
        return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--spool", default=DEFAULT_SPOOL)
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--state", default=str(DEFAULT_STATE))
    ap.add_argument("--gestures", default=DEFAULT_GESTURES, help="the sandboxed bot's gesture wakes to relay ('' = off)")
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--compute", default="float16")
    ap.add_argument("--keep-wav", default="", help="debug: also write each decoded 16 kHz clip here")
    ap.add_argument("--poll", type=float, default=0.25)
    ap.add_argument("--once", action="store_true", help="process what's in the spool, then exit (tests)")
    ap.add_argument("--no-live", action="store_true", help="don't publish display partials (live_partial.json)")
    ap.add_argument("--ears-alert", default="", help="where the ears alert goes (default: ears_alert.json next to --out)")
    a = ap.parse_args()
    if not _spool_is_safe(a.spool):
        return 2
    ears = Ears(a)
    n = ears.run(a.once, a.poll)
    log("done, %d line(s)" % n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
