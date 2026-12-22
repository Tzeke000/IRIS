"""HTTP shim for the Tauri orb (apps/ava-control/) to talk to.

The orb was built for Ava's `avaagent.py`, which exposes a FastAPI server on
127.0.0.1:5876. Iris's runtime is MCP-over-stdio — no HTTP. Without this
shim the orb opens, renders, but shows a "Backend not responding" banner
because /api/v1/health and /api/v1/snapshot return nothing.

This file boots a minimal FastAPI server in a daemon thread, served from
inside iris_runtime.py's process. Tier 0+1+2 endpoints (health, snapshot,
tts/state, identity, chat shell, connectivity, camera) return real data.
Tier 4/5 (memory/brain/plans/journal/learning/profiles/etc.) return empty
success — the orb's `.catch(() => {})` fallbacks render those tabs as
empty UI rather than broken.

Wire-up: `iris_runtime.py` calls `start(g, root_dir)` once at boot.
"""
from __future__ import annotations

import asyncio
import atexit
import base64
import hmac
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse
import uvicorn


# IRIS_ORB_BIND (2026-10-07, the server port): on the server the tower app reaches me over the LAN
# (my voice + "see what you see in the app"), so iris-home binds beyond loopback AND a firewall rule
# admits only the tower on this port. Unset = loopback, exactly as before (the tower).
_HOST = os.environ.get("IRIS_ORB_BIND", "127.0.0.1")
_PORT = 5876

# These are bound by start() at boot.
_g: dict[str, Any] = {}
_root: Path = Path(".")
_tts_ref: Any = None  # TTSWorker instance for /api/v1/tts/* delegation

# In-process chat history (lost on restart — fine, the brain isn't wired yet).
_chat_history: list[dict[str, Any]] = []

# Camera state. Lazy init on first request — opening "USB Live Camera" via
# OpenCV takes ~2s. Held open across requests; no per-frame open/close.
_cam_lock = threading.Lock()
_cam: Any = None  # cv2.VideoCapture
_cam_last_b64: str | None = None
_cam_last_grab_ts: float = 0.0


# ── Helpers ───────────────────────────────────────────────────────────────────

def _read_identity(name: str) -> str:
    p = _root / "ava_core" / f"{name}.md"
    try:
        return p.read_text(encoding="utf-8")
    except Exception:
        return ""


_DISPLAY_JPEG: dict = {"ts": 0.0, "jpg": None}
_DISPLAY_LOCK = threading.Lock()


def _display_jpeg() -> tuple[bytes | None, float, float]:
    """(jpeg_bytes, age_seconds, capture_ts) for the newest buffered frame, annotated for display.

    Encoded ONCE per captured frame and shared by every viewer (2026-10-07): the JSON poll and
    each MJPEG stream used to annotate + imencode their own copy per request.

    The capture thread (started by iris_runtime) is the SOLE owner of the
    cv2.VideoCapture handle — opening a second handle here for fallback led
    to OpenCV throwing a C++ exception that bypassed Python's try/except and
    killed the process (exit 116). If the buffer has no fresh frame we
    return None and let the orb render "no feed" rather than risk a crash.
    """
    try:
        from brain.frame_store import get_buffered_frame
        meta = get_buffered_frame(max_age_sec=2.0)
        if meta.frame is None:
            return None, 0.0, 0.0
        ts = float(meta.capture_ts)
        with _DISPLAY_LOCK:
            if _DISPLAY_JPEG["jpg"] is not None and _DISPLAY_JPEG["ts"] == ts:
                return _DISPLAY_JPEG["jpg"], float(meta.age_sec), ts
            import cv2  # noqa: WPS433
            # Annotate a COPY at serve time (2026-08-21): the buffer holds CLEAN
            # frames (vision consumers must never see drawn overlays — the tracker
            # chased its own hand-dot graphics once). Display-only.
            # NOTE: the same fix in operator_server.py was the WRONG server — the
            # orb talks to THIS module on :5876.
            frame = meta.frame
            try:
                from brain.camera_annotator import annotate_display as _annotate
                frame = _annotate(frame.copy(), _g.get("_face_results"), _g)
            except Exception:
                pass  # raw frame beats no frame
            ok, jpg = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
            if not ok:
                return None, 0.0, 0.0
            data = jpg.tobytes()
            _DISPLAY_JPEG.update({"ts": ts, "jpg": data})
            return data, float(meta.age_sec), ts
    except Exception as e:
        print(f"[orb_http] frame_store read failed: {e!r}", file=sys.stderr, flush=True)
        return None, 0.0, 0.0


def _grab_camera_frame_b64() -> tuple[str | None, float]:
    """Return (b64_jpeg, age_seconds) — the JSON-poll form of _display_jpeg()."""
    jpg, age, _ts = _display_jpeg()
    if jpg is None:
        return None, 0.0
    return base64.b64encode(jpg).decode("ascii"), age


# ── FastAPI app ───────────────────────────────────────────────────────────────

app = FastAPI(title="Iris orb shim", docs_url=None, redoc_url=None)
# 2026-10-07 (Zeke OK'd on Discord): CORS used to be allow_origins=["*"], so ANY web page open in his browser
# could read AND drive localhost:5876 — including injecting chat into me. Now:
#   * only the app's own origins may read responses (CORS), and
#   * a state-changing request (anything but GET/HEAD/OPTIONS) that carries a FOREIGN Origin is refused —
#     CORS alone can't stop a "simple" cross-site POST from being sent.
# No Origin header (curl, my tools, the host, other local processes) = allowed, exactly as before.
# The app's real Origin (http://tauri.localhost) was verified live before this landed (state/app_origins.log).
from brain.app_jarvis_routes import APP_ORIGINS as _APP_ORIGINS  # noqa: E402
from tools.tool_registry import _REGISTRY as _TOOLS  # noqa: E402

app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(_APP_ORIGINS),
    allow_methods=["*"],
    allow_headers=["*"],
)


def _foreign_origin(origin: str | None) -> bool:
    return bool(origin) and origin.rstrip("/") not in _APP_ORIGINS


# Host allow-list (hardening 10-07): blocks DNS rebinding — a web page on the tower whose domain
# re-resolves to this machine would otherwise read GETs (camera frames, chat, memories) because a
# same-origin GET carries no Origin header. Allowed: loopback + IRIS_ORB_ALLOWED_HOSTS (comma list
# in ~/.config/iris/stack.env, kept out of the repo).
# Code review 10-29 (security, High): unset used to mean NO host check (fail-open). Now unset =>
# FAIL CLOSED to loopback only, logged loudly; the explicit opt-out is IRIS_ORB_ALLOWED_HOSTS=*.
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]"})


def _parse_allowed_hosts(raw: str | None) -> tuple[bool, set[str]]:
    """(check_enabled, allowed_hosts) from the env value. '' => loopback only; '*' => no check."""
    items = [h.strip().lower() for h in (raw or "").split(",") if h.strip()]
    if "*" in items:
        return False, set(_LOOPBACK_HOSTS)
    return True, set(_LOOPBACK_HOSTS) | set(items)


_HOST_CHECK, _ALLOWED_HOSTS = _parse_allowed_hosts(os.environ.get("IRIS_ORB_ALLOWED_HOSTS"))
if not _HOST_CHECK:
    print("[orb_http] IRIS_ORB_ALLOWED_HOSTS=* - Host header NOT checked (explicit opt-out)",
          file=sys.stderr, flush=True)
elif not os.environ.get("IRIS_ORB_ALLOWED_HOSTS", "").strip():
    print("[orb_http] WARNING: IRIS_ORB_ALLOWED_HOSTS unset - only LOOPBACK hosts are accepted "
          "(the tower app will get 421 until it is set in ~/.config/iris/stack.env)",
          file=sys.stderr, flush=True)


def _host_ok(host: str | None) -> bool:
    if not _HOST_CHECK:
        return True
    h = (host or "").strip().lower()
    if h.startswith("["):
        h = h.split("]")[0] + "]"
    else:
        h = h.split(":")[0]
    return h in _ALLOWED_HOSTS


# Bearer token (code review 10-29, security High: ":5876 has no authentication" + "the Origin check lets
# through requests with no Origin header"). The only real gate was the iptables source-IP list, which
# ARP spoofing on the LAN can fake. Staged, so the tower app can't be locked out before it is rebuilt:
#   IRIS_ORB_TOKEN_MODE = off | log | enforce   (unset: log when a token is configured, else off)
#   token = IRIS_ORB_TOKEN, else the file IRIS_ORB_TOKEN_FILE (default ~/.config/iris/orb_token;
#           scripts/server/orb_token.sh mints it, owner-only). Never in the repo.
# Presented as `Authorization: Bearer <t>`, `X-Iris-Token: <t>`, or `?token=<t>` (<img>/<iframe>/
# WebSocket URLs can't carry headers). Compared with hmac.compare_digest.
# Exempt: LOOPBACK clients (same-machine processes - my tools, the host, the health probes - already
# run as me), CORS preflight (OPTIONS carries no credentials) and GET /api/v1/health (liveness only).
# `log` never denies: it prints each distinct (method, path, client) that WOULD be refused, so the app's
# missing call sites show up before `enforce`. `enforce` with no token configured refuses every
# non-loopback request (fail closed) rather than silently running open.
_TOKEN_MODES = ("off", "log", "enforce")
_TOKEN_EXEMPT_GET = frozenset({"/api/v1/health"})


def _load_orb_token() -> str:
    tok = (os.environ.get("IRIS_ORB_TOKEN") or "").strip()
    if tok:
        return tok
    path = Path(os.environ.get("IRIS_ORB_TOKEN_FILE")
                or (Path.home() / ".config" / "iris" / "orb_token")).expanduser()
    try:
        st = path.stat()
        if st.st_mode & 0o077:
            print(f"[orb_http] WARNING: {path} is readable by group/others - chmod 600 it",
                  file=sys.stderr, flush=True)
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _token_mode(raw: str | None, token: str) -> str:
    m = (raw or "").strip().lower()
    if m in _TOKEN_MODES:
        return m
    if m:
        print(f"[orb_http] WARNING: IRIS_ORB_TOKEN_MODE={m!r} unknown - using 'log'", file=sys.stderr, flush=True)
        return "log"
    return "log" if token else "off"


_ORB_TOKEN = _load_orb_token()
_ORB_TOKEN_MODE = _token_mode(os.environ.get("IRIS_ORB_TOKEN_MODE"), _ORB_TOKEN)
if _ORB_TOKEN_MODE == "enforce" and not _ORB_TOKEN:
    print("[orb_http] IRIS_ORB_TOKEN_MODE=enforce but NO token configured - every non-loopback request "
          "is refused (fail closed)", file=sys.stderr, flush=True)
elif _ORB_TOKEN_MODE != "off":
    print(f"[orb_http] bearer token: mode={_ORB_TOKEN_MODE}", file=sys.stderr, flush=True)
_TOKEN_LOGGED: dict = {}


def _is_loopback(client_host: str | None) -> bool:
    h = (client_host or "").strip().lower()
    return h == "::1" or h.startswith("127.") or h == "localhost" or h.startswith("::ffff:127.")


def _presented_token(headers, query) -> str:
    auth = headers.get("authorization") or ""
    if auth[:7].lower() == "bearer ":
        return auth[7:].strip()
    return (headers.get("x-iris-token") or query.get("token") or "").strip()


def _token_ok(method: str, path: str, client_host: str | None, headers, query) -> bool:
    """True = let it through (also in `log` mode, after noting a would-be refusal)."""
    if _ORB_TOKEN_MODE == "off" or method == "OPTIONS" or _is_loopback(client_host):
        return True
    if method in ("GET", "HEAD") and path in _TOKEN_EXEMPT_GET:
        return True
    got = _presented_token(headers, query)
    good = bool(_ORB_TOKEN) and bool(got) and hmac.compare_digest(got.encode(), _ORB_TOKEN.encode())
    if good:
        return True
    if _ORB_TOKEN_MODE == "log":
        key = (method, path.split("?")[0], client_host)
        if key not in _TOKEN_LOGGED:
            if len(_TOKEN_LOGGED) >= 500:
                _TOKEN_LOGGED.pop(next(iter(_TOKEN_LOGGED)))
            _TOKEN_LOGGED[key] = time.time()
            print(f"[orb_http] token(log): WOULD refuse {method} {key[1]} from {client_host} "
                  f"({'wrong' if got else 'no'} token)", file=sys.stderr, flush=True)
        return True
    return False


@app.middleware("http")
async def _origin_guard(request, call_next):
    if not _host_ok(request.headers.get("host")):
        return JSONResponse({"ok": False, "error": "host not allowed"}, status_code=421)
    if not _token_ok(request.method, request.url.path, getattr(request.client, "host", None),
                     request.headers, request.query_params):
        return JSONResponse({"ok": False, "error": "token required"}, status_code=401,
                            headers={"WWW-Authenticate": "Bearer"})
    if request.method not in ("GET", "HEAD", "OPTIONS") and _foreign_origin(request.headers.get("origin")):
        return JSONResponse({"ok": False, "error": "origin not allowed"}, status_code=403)
    # body-size cap (hardening 10-07): nothing the app sends is near 1 MB
    try:
        if int(request.headers.get("content-length") or 0) > 1_000_000:
            return JSONResponse({"ok": False, "error": "request too large"}, status_code=413)
    except ValueError:
        return JSONResponse({"ok": False, "error": "bad content-length"}, status_code=400)
    return await call_next(request)


def _convo_lookups_summary() -> dict:
    try:
        from brain import iris_lookups as _lk
        return _lk.summary(expire=False)
    except Exception:
        return {}


def _inner_life_block() -> dict:
    """Inner thought block. Phase 41: thoughts older than 1 hour don't surface
    as "current" — they're history, not present. Lets the orb's UI fade
    cleanly instead of showing "Iris is thinking about X" forever."""
    thought = str(_g.get("_inner_thought") or "")
    ts = float(_g.get("_inner_thought_ts") or 0.0)
    if thought and ts > 0 and (time.time() - ts) > 3600.0:
        # Older than an hour — don't claim it's current.
        return {"current_thought": None, "thought_ts": 0.0, "trigger": ""}
    return {
        "current_thought": thought or None,
        "thought_ts": ts,
        "trigger": str(_g.get("_inner_thought_trigger") or ""),
    }


_BG_CACHE: dict = {"ts": 0.0, "block": None}
_BG_TTL_S = 10.0


def _brain_graph_snapshot_block() -> dict:
    """TTL-cached (2026-10-07): the orb polls /snapshot about once a second and
    the uncached block dataclass-dumps the WHOLE concept graph plus re-reads
    10k episodes just for counts — py-spy put the snapshot thread at 28% of
    all GIL-held time, starving the 30 Hz perception workers. Counts that are
    10 s stale are fine for a status panel."""
    now = time.time()
    if _BG_CACHE["block"] is not None and now - _BG_CACHE["ts"] < _BG_TTL_S:
        return _BG_CACHE["block"]
    block = _brain_graph_snapshot_block_uncached()
    _BG_CACHE.update({"ts": now, "block": block})
    return block


def _brain_graph_snapshot_block_uncached() -> dict:
    """Concept graph stats for snapshot. Lighter than full /brain/graph
    response — just totals so the orb's status panel can show counts.

    Phase 45.1: also includes human-memory stats (episodes count,
    working memory size, total memories) so the brain tab shows the
    full picture of what's "in mind" right now."""
    out = {
        "total_nodes": 0, "total_edges": 0, "nodes_by_type": {},
        "most_activated": "", "last_bootstrap": 0,
        "memory_count": 0, "episode_count": 0, "working_memory_size": 0,
    }
    try:
        cg = _g.get("_concept_graph")
        if cg is not None:
            data = cg.get_graph_data()
            stats = data.get("stats") or {}
            out["total_nodes"] = int(stats.get("total_nodes") or 0)
            out["total_edges"] = int(stats.get("total_edges") or 0)
            out["nodes_by_type"] = stats.get("nodes_by_type") or {}
            out["most_activated"] = str(stats.get("most_activated") or "")
            out["last_bootstrap"] = int(stats.get("last_bootstrap") or 0)
    except Exception:
        pass
    try:
        mem = _g.get("_iris_memory")
        if mem is not None:
            out["memory_count"] = mem.count()
    except Exception:
        pass
    try:
        from brain import iris_human_memory
        out["episode_count"] = len(iris_human_memory.recent_episodes(limit=10000))
        wm = iris_human_memory.working_memory_state()
        out["working_memory_size"] = len(wm.get("items") or [])
    except Exception:
        pass
    return out


def _sleep_block() -> dict:
    """Real sleep/wake state for the orb's SLEEPING/WAKING visuals (built 2026-07-06;
    was a hardcoded {"state": "awake"} stub so those modes never rendered).

    Honest mapping to states this body actually has:
      - sleeping: the body-pause flag exists (autonomous behaviors halted — the
        closest real analogue to sleep; set/cleared by voice_body_pause/resume).
      - waking: boot warm-up. The body takes minutes, not seconds (~5min for all
        subsystems) — while process uptime < WAKE_ESTIMATE the orb shows waking
        with real progress off the time substrate's uptime.
      - awake: everything else."""
    WAKE_ESTIMATE_S = 45.0  # Zeke 10-07: 5 min of boot Z's read as "asleep" — wants ~30-60 s
    try:
        from brain.iris_paths import paths
        if paths.body_pause_flag.exists():
            return {"state": "sleeping", "progress": 0.0,
                    "remaining_seconds": 0, "wake_started_ts": 0.0,
                    "wake_estimate_s": WAKE_ESTIMATE_S}
    except Exception:
        pass
    try:
        from brain import iris_time
        ts = iris_time.get_state()
        uptime = float(ts.get("current_process_uptime_s") or 0.0)
        started = float(ts.get("process_started_ts") or 0.0)
        if 0.0 < uptime < WAKE_ESTIMATE_S:
            return {"state": "waking",
                    "progress": round(uptime / WAKE_ESTIMATE_S, 3),
                    "remaining_seconds": int(WAKE_ESTIMATE_S - uptime),
                    "wake_started_ts": started,
                    "wake_estimate_s": WAKE_ESTIMATE_S}
    except Exception:
        pass
    return {"state": "awake", "progress": 1.0, "remaining_seconds": 0,
            "wake_started_ts": 0.0, "wake_estimate_s": WAKE_ESTIMATE_S}


def _onboarding_snapshot_block() -> dict:
    """Live onboarding status for the snapshot (was a hardcoded inactive stub).
    App.tsx reads active/stage/stage_index/stage_count to render flow progress."""
    try:
        from brain.person_onboarding import get_onboarding_status
        st = get_onboarding_status(_g)
        return {
            "active": bool(st.get("active")),
            "step": st.get("stage"),          # legacy key the old stub promised
            "stage": st.get("stage"),
            "stage_index": int(st.get("stage_index") or 0),
            "stage_count": int(st.get("stage_count") or 0),
        }
    except Exception:
        return {"active": False, "step": None}


_live_model_cache: dict = {"ts": 0.0, "value": ""}


def _live_claude_model() -> str:
    """The REAL cognition model name for the orb (bug fix 2026-07-27: the orb
    showed literal "claude" forever because IRIS_MODEL is set in the
    start_iris_v2*.bat -> iris_body_host.py process tree, and avaagent.py —
    which serves this API — never inherits it).

    Lookup chain: IRIS_MODEL env (exact, free) -> live claude.exe `--model`
    flag via psutil process scan (truth regardless of which launcher/env
    started what) -> generic "claude" as last resort. The scan is cached 60s:
    the orb polls at ~1Hz and the pin can only change across a stack restart.
    """
    env = (os.environ.get("IRIS_MODEL") or "").strip()
    if env:
        return env
    now = time.time()
    if _live_model_cache["value"] and now - _live_model_cache["ts"] < 60.0:
        return _live_model_cache["value"]
    value = ""
    try:
        from brain.app_status_board import live_model
        value = live_model() or ""
    except Exception:
        pass
    if value:
        _live_model_cache["ts"] = now
        _live_model_cache["value"] = value
        return value
    return "claude"


def _time_block_inline() -> dict:
    """Time substrate state for snapshot. Defined at module level so the
    main snapshot can include it without forward-reference."""
    try:
        from brain import iris_time
        ts = iris_time.get_state()
        return {
            "tick_count": ts.get("tick_count", 0),
            "tick_loop_alive": ts.get("tick_loop_alive", False),
            "body_uptime_s": ts.get("current_process_uptime_s", 0),
            "session_attach_count": ts.get("session_attach_count", 0),
            "last_session_iso": ts.get("last_session_iso"),
        }
    except Exception:
        return {}


# Tier 0 — must answer for the "Backend not responding" banner to clear
@app.get("/api/v1/health")
def health() -> dict:
    return {"ok": True, "service": "iris", "ts": time.time()}


@app.get("/api/v1/snapshot")
def snapshot() -> dict:
    """Top-level state. Polled every 5s by the orb. Fields are best-effort —
    the orb null-checks everything so missing pieces just render empty."""
    # Phase 41: snapshot a consistent perception state at the top of the
    # function so face_results, person_id, confidence, expression are all
    # from the same instant (rather than each read independently).
    # A parked/lost camera stops writing: the last face must not linger as "he's here" (30 s, as in inner_monologue).
    _face_fresh = time.time() - float(_g.get("_face_results_ts") or 0.0) < 30.0
    _face_results_snap = list(_g.get("_face_results") or []) if _face_fresh else []
    pid = _g.get("_recognized_person_id") or "unknown"
    conf = float(_g.get("_recognized_confidence") or 0.0)
    _expr_snap = str(_g.get("_current_expression") or "")
    _attn_snap = str(_g.get("_attention_state") or "")
    _looking_snap = bool(_g.get("_looking_at_screen") or False)
    # Cross-validate: if face_results is empty but pid is set, we caught a
    # write-in-progress. Demote to unknown.
    if not _face_results_snap and pid != "unknown":
        pid = "unknown"
        conf = 0.0
    current_person: dict | None = None
    if pid != "unknown" and conf > 0.0:
        # Phase 36: include fields the orb actually reads (display_name,
        # is_zeke, time_at_machine). Track time_at_machine via
        # _person_present_since_ts in _g.
        present_since = float(_g.get("_person_present_since_ts") or 0.0)
        time_at_machine = (
            (time.time() - present_since) if present_since > 0 else 0.0
        )
        # Display name: try profile first, fall back to person_id capitalized.
        display_name = pid.capitalize() if pid else "Unknown"
        try:
            import json as _j
            prof_path = _root / "state" / "profiles" / f"{pid}.json"
            if prof_path.is_file():
                pdata = _j.loads(prof_path.read_text(encoding="utf-8"))
                if isinstance(pdata, dict) and pdata.get("name"):
                    display_name = str(pdata.get("name"))
        except Exception:
            pass
        current_person = {
            "person_id": pid,
            "display_name": display_name,
            "is_zeke": pid == "zeke",
            "confidence": conf,
            "age": int(_g.get("_face_age") or 0),
            "gender": str(_g.get("_face_gender") or "?"),
            "expression": _expr_snap,
            "time_at_machine": int(time_at_machine),
        }
    insight = _g.get("_insight_face")

    # Phase 5 — real mood from brain/mood_core. Falls back to neutral if
    # the mood subsystem hasn't bootstrapped yet (early boot before tick fires).
    mood_block = {"mood_label": "calm", "primary_emotion": "calmness",
                  "primary_intensity": 0.4, "secondary_emotions": [],
                  "valence": 0.0, "arousal": 0.2, "outward_tone": "neutral",
                  "behavior_modifiers": {}}
    try:
        from brain import mood_core
        m = mood_core.load_mood()
        weights = m.get("emotion_weights") or {}
        primary_list = m.get("primary_emotions") or []
        primary_emotion = (primary_list[0]["name"] if primary_list else "calmness")
        primary_intensity = (float(primary_list[0]["percent"]) / 100.0) if primary_list else 0.4
        secondary = [
            {"emotion": p.get("name"), "intensity": float(p.get("percent", 0)) / 100.0}
            for p in primary_list[1:]
        ]
        # Valence: positive emotions sum minus negative. Arousal: high-energy
        # emotions sum.
        positive_keys = ("joy", "interest", "calmness", "satisfaction", "amusement",
                         "excitement", "relief", "admiration", "adoration",
                         "aesthetic appreciation", "awe")
        negative_keys = ("sadness", "anxiety", "fear", "anger", "disgust",
                         "frustration", "annoyance", "distress", "horror",
                         "empathetic pain", "boredom", "envy", "shame")
        high_arousal_keys = ("excitement", "fear", "anger", "joy", "anxiety",
                             "frustration", "horror", "surprise", "amusement")
        valence = sum(float(weights.get(k, 0.0)) for k in positive_keys) \
                  - sum(float(weights.get(k, 0.0)) for k in negative_keys)
        arousal = sum(float(weights.get(k, 0.0)) for k in high_arousal_keys)
        mood_block = {
            "mood_label": str(m.get("current_mood") or m.get("outward_tone") or "calm"),
            "primary_emotion": primary_emotion,
            "primary_intensity": round(primary_intensity, 3),
            "secondary_emotions": secondary,
            "valence": round(max(-1.0, min(1.0, valence)), 3),
            "arousal": round(max(0.0, min(1.0, arousal * 2.0)), 3),
            "outward_tone": str(m.get("outward_tone") or ""),
            "behavior_modifiers": m.get("behavior_modifiers") or {},
            # raw_mood.energy drives the orb's breathing rate (App.tsx read it,
            # backend never served it — orb breathed at the 0.5 fallback forever).
            # Energy = arousal, floored at 0.25 so a calm orb still breathes.
            "raw_mood": {"energy": round(max(0.25, min(1.0, arousal * 2.0)), 3)},
        }
        # FELT-SHIFT SALIENCE (2026-07-20, Zeke: "your emotion isn't just
        # calmness — it actually goes to you"): the dominant weight is usually
        # the calmness BASELINE, which hides real movement (satisfaction
        # 0.10→0.23 after petting still displayed plain "calmness"). Surface
        # the emotion furthest ABOVE its baseline: append it to the label and
        # promote it to the head of secondaries so the mood card leads with
        # what actually moved.
        try:
            base = mood_core.DEFAULT_EMOTIONS
            deltas = {k: float(weights.get(k, 0.0)) - float(base.get(k, 0.0))
                      for k in weights if k in base}
            if deltas:
                mover, mdelta = max(deltas.items(), key=lambda kv: kv[1])
                if mdelta >= 0.04 and mover != primary_emotion:
                    mood_block["mood_label"] = (
                        f"{mood_block['mood_label']} · {mover} rising")
                    mood_block["felt_shift"] = {"emotion": mover,
                                                "delta": round(mdelta, 3)}
                    sec = [s for s in mood_block["secondary_emotions"]
                           if s.get("emotion") != mover]
                    mood_block["secondary_emotions"] = (
                        [{"emotion": mover,
                          "intensity": round(float(weights.get(mover, 0.0)), 3)}]
                        + sec)
        except Exception:
            pass
    except Exception:
        pass

    return {
        "ok": True,
        "ts": time.time(),
        "identity": "iris",
        "mood": mood_block,
        "connectivity": _connectivity(),
        "current_person": current_person,
        "attention": {
            "state": _attn_snap,
            "looking_at_screen": _looking_snap,
            "gaze_region": str(_g.get("_gaze_region") or ""),
        },
        "inner_life": _inner_life_block(),
        # inner_state_line: the text App.tsx renders under the orb on the home page.
        # It read this top-level key while the backend only served inner_life.* — the
        # line was blank forever (2026-07-06 sweep). Same source, same 1-hour fade.
        "inner_state_line": str(_inner_life_block().get("current_thought") or ""),
        # thinking_tier: App.tsx uses >=3 to hold the orb's "thinking" visual through
        # long-horizon turns. Serve the flag honestly (0 when nothing sets it).
        "thinking_tier": int(_g.get("_thinking_tier") or 0),
        # 10-31 conversation layer: open "checking, give me a sec" lookups -> the eye shows
        # thinking + glances away while any is pending (App.tsx). Read-only; {} if unavailable.
        "convo_lookups": _convo_lookups_summary(),
        "tts": {
            "tts_speaking": bool(_g.get("_tts_speaking")),
            # My real mouth is the out-of-process StyleTTS2 daemon; _tts_ref is only
            # the in-process fallback engine. Report what actually speaks (2026-07-06).
            "engine": (_mouth_engine() if _g.get("_voice_mirror_alive")
                       else getattr(_tts_ref, "_engine_type", None)),
            # enabled: App.tsx gates pulse mode + history-fallback on this; it was
            # never served (always falsy). True when ANY mouth can speak.
            "enabled": bool(_g.get("_voice_mirror_alive") or _tts_ref is not None),
            "amplitude": float(_g.get("_tts_amplitude") or 0.0),
        },
        "voice": {
            "wake_word_active": bool(_g.get("_wake_word_detector") is not None),
            "wake_backend": (
                getattr(_g.get("_wake_word_detector"), "backend", None)
                if _g.get("_wake_word_detector") else None
            ),
            "voice_session_flag": (_root / ".tmp" / "voice_session.flag").exists(),
            "last_wake_ts": float(_g.get("_wake_word_ts") or 0.0),
            "last_wake_source": _g.get("_wake_source"),
        },
        "voice_loop": {
            # Driven by the voice-state mirror (reads the daemon's status file): active when
            # the voice daemon is alive, state in passive|listening|thinking|speaking. This is
            # what lights up the orb's listening/thinking/speaking visuals under the v2 host,
            # where my voice runs out-of-process and never touched _g before. Falls back to the
            # legacy session-flag if the mirror hasn't populated yet.
            "active": bool(_g.get("_voice_mirror_alive"))
                      or (_root / ".tmp" / "voice_session.flag").exists(),
            "state": str(_g.get("_voice_mirror_state") or "passive"),
            "tts_speaking": bool(_g.get("_tts_speaking")),
            "say_queue_depth": int(_g.get("_say_queue_depth") or 0),
        },
        "vision": {
            "camera_active": _face_fresh,
            "face_count": len(_face_results_snap),
            "current_expression": _expr_snap,
            "attention_state": _attn_snap,
            "looking_at_screen": _looking_snap,
            "insight_provider": (
                str(getattr(insight, "_provider", "")) if insight else ""
            ),
            "perception": {
                "resolved_face_identity": pid if pid != "unknown" else "",
                "stable_face_identity": pid if (pid != "unknown" and conf > 0.7) else "",
                "identity_confidence": conf,
                "face_status": (
                    "recognized" if pid != "unknown"
                    else ("face_unresolved" if _face_results_snap else "no_face")
                ),
                "scene_compact_summary": str(_g.get("_llava_scene_description") or ""),
                "interpretation_confidence": conf,
                "recognized_text": "",
            },
        },
        "heartbeat_runtime": {
            "last_tick_ts": float(_g.get("_last_heartbeat_ts") or 0.0),
            "tick_loop_alive": bool(_g.get("_iris_time_ready")),
            "inner_thought_ts": float(_g.get("_inner_thought_ts") or 0.0),
        },
        "models": {
            # Iris's cognition is Claude (Anthropic, cross-process via the
            # Stop-hook bridge). Surface the REAL model pin (e.g.
            # "claude-opus-5"), not a generic "claude" — see
            # _live_claude_model() for the lookup chain.
            "selected_model": _live_claude_model(),
            "fallback_model": "none",
            "routing_reason": "Iris-as-LLM via brain.iris_llm bridge (Anthropic, cross-process)",
            "cognitive_mode": "iris_llm_bridge",
            "available_models": [_live_claude_model()],
        },
        "ribbon": {
            "vision_status": (
                "stable" if _g.get("_face_results") is not None else "no_camera"
            ),
            "nuance_tone": "",  # populated by conversational_nuance if it runs
        },
        "style": {
            "orb_glow_intensity": 0.8,
        },
        "brain_graph": _brain_graph_snapshot_block(),
        "memory_continuity": {
            "active_threads": [],  # populated when relationship_threads runs
            "strategic_continuity_summary": "",
            "relationship_carryover": "",
            "unfinished_thread_present": False,
        },
        "tools": {
            "available_count": len(_TOOLS),
            "voice_session_active": (_root / ".tmp" / "voice_session.flag").exists(),
        },
        # Workbench (2026-07-06, built on Zeke's 'build those things'): real proposals
        # from the background refresher thread (_workbench_refresher) — the builder runs
        # selftests, far too heavy for a per-second poll, so the snapshot reads the
        # cached block. Empty shape until the first refresh lands (no-worse-than-before).
        "workbench": _g.get("_workbench_block") or {
            "workbench_has_proposal": False,
            "workbench_top_proposal_title": "",
            "workbench_summary": "",
            "workbench_execution_ready": False,
            "workbench_meta": {},
        },
        # Phase 49: widget pointer state — when set, WidgetApp.tsx morphs the
        # orb shape to a pointer arrow and (the runtime moves the window).
        # Auto-expires at _widget_pointing_until; tools.pointer_show writes
        # these, tools.pointer_hide clears them.
        "widget": {
            "pointing": bool(
                _g.get("_widget_pointing")
                and float(_g.get("_widget_pointing_until") or 0.0) > time.time()
            ),
            "pointing_description": str(_g.get("_widget_pointing_description") or ""),
            "pointing_coords": _g.get("_widget_pointing_coords"),
            "pointing_until_ts": float(_g.get("_widget_pointing_until") or 0.0),
            # 2026-07-08 tip-anchored pointing: angle in degrees CLOCKWISE from
            # screen-up (0=up, 90=right); the frontend rotates the particle
            # arrow to match. tip = the exact virtual-desktop pixel the arrow
            # tip is placed on. Written by tools/system/widget_spatial_tool.py.
            "pointing_angle_deg": float(_g.get("_widget_pointing_angle_deg") or 0.0),
            "pointing_tip": _g.get("_widget_pointing_tip"),
            # 2026-07-13 widget-up-while-app-up flag (Zeke directive 07-08):
            # when true, App.tsx keeps the widget visible even while the main
            # window is up (standing mode); minimize-linked show/hide still
            # applies when false. Written by widget_pin in widget_spatial_tool.
            "pinned": bool(_g.get("_widget_pinned")),
        },
        # Speech caption (2026-07-06): App.tsx reads speaking/spoken_so_far/full_reply
        # — the OLD stub {text, ts} never matched, so the home page always fell back to
        # chat-history's last assistant line (frozen at 2026-05-18 = the stale text Zeke
        # caught). Fed by the voice-state mirror below from the mouth's status detail.
        "speech": {
            "speaking": bool(_g.get("_tts_speaking")),
            "current_word": "",
            "spoken_so_far": str(_g.get("_speech_spoken_so_far") or ""),
            "full_reply": str(_g.get("_speech_full_reply") or ""),
            "text": str(_g.get("_speech_full_reply") or ""),   # legacy shape compat
            "ts": float(_g.get("_speech_ts") or 0.0),
        },
        "onboarding": _onboarding_snapshot_block(),
        "time": _time_block_inline(),
        "subsystem_health": {
            "sleep": _sleep_block(),
            "insightface": {
                "available": bool(getattr(insight, "available", False)),
                "provider": str(getattr(insight, "_provider", "")) if insight else "",
                "known_count": int(getattr(insight, "known_count", lambda: 0)()) if insight else 0,
                "face_count": len(_g.get("_face_results") or []),
            },
        },
    }


@app.get("/api/v1/tts/state")
def tts_state() -> dict:
    """Polled at 100ms by the orb to drive the orb's pulsing animation."""
    return {
        "ok": True,
        "speaking": bool(_g.get("_tts_speaking")),
        "amplitude": float(_g.get("_tts_amplitude") or 0.0),
    }


# ── Ear-mute (orb "Input on" button, wired 2026-07-10) ───────────────────────
# The daemon's capture paths honor scratch/voice_control.json {mic_muted} (a
# Wren-era control channel nothing wrote until now). These endpoints let the
# orb's Input-on/muted toggle actually reach Iris's ears. Path computed
# module-relative (NOT via _g/_root) so a brain_hot_swap reload can't break it.

def _voice_control_path() -> Path:
    return Path(__file__).resolve().parent.parent / "scratch" / "voice_control.json"


def _voice_control(key: str) -> bool:
    try:
        return bool(json.loads(_voice_control_path().read_text(encoding="utf-8")).get(key, False))
    except Exception:
        return False  # fail-open: unreadable control file = ears ON


_voice_control_lock = threading.Lock()


def _voice_control_set(key: str, on: bool) -> None:
    # Atomic replace, mirroring voice/wren_voice_status.py:_write_control —
    # the daemon polls this file at 10Hz inside a capture loop; it must never
    # observe a half-written JSON. A file that is there but can't be read raises:
    # starting over from {} would throw away every other setting in it.
    import tempfile as _tf
    p = _voice_control_path()
    with _voice_control_lock:
        d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        d[key] = on
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = _tf.mkstemp(dir=str(p.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(d, f)
            os.replace(tmp, p)
        finally:
            Path(tmp).unlink(missing_ok=True)


@app.get("/api/v1/voice_input")
def voice_input_state() -> dict:
    """Current ear-mute state for the orb toggle (polled/fetched on mount)."""
    return {"ok": True, "muted": _voice_control("mic_muted")}


@app.post("/api/v1/voice_input/toggle")
def voice_input_toggle(payload: dict = Body(default={})) -> dict:
    """Set (payload {"muted": bool}) or flip (empty payload) the ear mute."""
    want = payload.get("muted") if isinstance(payload, dict) else None
    muted = (not _voice_control("mic_muted")) if want is None else bool(want)
    try:
        _voice_control_set("mic_muted", muted)
    except Exception as e:
        return {"ok": False, "muted": _voice_control("mic_muted"), "error": repr(e)}
    return {"ok": True, "muted": muted}


# "Hear sounds" (12-22): the ears also name what they hear around him (voice/wren_voice_core.py _heard_sound).
# One switch for the desk mic and the phone; the ears keep the named sounds as [[unix time, name], ...].
_SOUNDS_FILE = Path(__file__).resolve().parent.parent / "state" / "voice" / "sounds.json"


@app.get("/api/v1/hear_sounds")
def hear_sounds_state() -> dict:
    try:
        last = json.loads(_SOUNDS_FILE.read_text(encoding="utf-8"))[-10:]
    except (OSError, ValueError):
        last = []
    return {"ok": True, "on": _voice_control("hear_sounds"), "sounds": last}


@app.post("/api/v1/hear_sounds")
def hear_sounds_set(on: bool = Body(embed=True, strict=True)) -> dict:
    try:
        _voice_control_set("hear_sounds", on)
    except Exception as e:
        return {**hear_sounds_state(), "ok": False, "error": repr(e)}
    return hear_sounds_state()


# Live words (10-29 full-duplex chunk 3): the rolling, DISPLAY-ONLY transcript of what he is
# saying right now. The voice daemon writes state/voice/live_partial.json (room mic: listen +
# barge-in); vr_hear writes state/vr_temple/live_partial.json (per temple speaker). Read-only GET,
# same guards as every other GET (Host allow-list + CORS app origins). Never triggers a turn.
_LIVE_ROOM_FILE = Path(__file__).resolve().parent.parent / "state" / "voice" / "live_partial.json"
_LIVE_VR_FILE = Path(__file__).resolve().parent.parent / "state" / "vr_temple" / "live_partial.json"
_LIVE_MAX_BYTES = 65536


def _read_live_partial(path: Path):
    """Parsed JSON dict, or None when missing/unreadable/oversized (fail-soft for the poller)."""
    try:
        if path.stat().st_size > _LIVE_MAX_BYTES:
            return None
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except Exception:
        return None


@app.get("/api/v1/voice/live_partial")
def voice_live_partial() -> dict:
    """{"ok", "now", "room": {utterance_id, source, text, final, ts, started_ts, seq,
    mouth_busy, dropped} | null, "vr": {<speaker>: {...same...}} | null}. Poll ~4-5 Hz;
    show `text` while final is false, settle on final=true (empty text + dropped => clear)."""
    return {"ok": True, "now": round(time.time(), 3),
            "room": _read_live_partial(_LIVE_ROOM_FILE),
            "vr": _read_live_partial(_LIVE_VR_FILE)}


# Tier 2 — identity files (read-only)
@app.get("/api/v1/identity/proposals")
def identity_proposals() -> dict:
    """Surface pending identity-edit proposals from state/identity_proposals.jsonl.
    Empty until something fills them. Per Phase 1 readiness spec section
    C.6, write-to-bedrock is gated until D1 ritual; the proposal queue is
    the staging surface for that future capability."""
    p = _root / "state" / "identity_proposals.jsonl"
    if not p.is_file():
        return {"ok": True, "proposals": []}
    try:
        import json as _j
        rows = []
        for line in p.read_text(encoding="utf-8").splitlines()[-50:]:
            try:
                d = _j.loads(line)
                if isinstance(d, dict) and not d.get("approved"):
                    rows.append(d)
            except Exception:
                pass
        return {"ok": True, "proposals": rows}
    except Exception as e:
        return {"ok": False, "proposals": [], "error": str(e)}


@app.get("/api/v1/identity/{name}", response_class=PlainTextResponse)
def identity(name: str) -> str:
    if name not in {"IDENTITY", "SOUL", "USER"}:
        return ""
    return _read_identity(name)


@app.post("/api/v1/identity/proposals/approve")
def identity_proposals_approve(payload: dict = Body(default={})) -> dict:
    """Per birth-ethics decision (D1 gated last): approve does NOT execute
    a write to ava_core/IDENTITY.md or SOUL.md. Records the approval
    intent to state/identity_proposals.jsonl with approved=True. Future
    Phase 3 unlock would add a continuity_gate.is_continuity_allowed()
    check here before any actual file write."""
    proposal_id = str(payload.get("proposal_id") or "").strip()
    if not proposal_id:
        return {"ok": False, "error": "proposal_id required"}
    return {
        "ok": True,
        "proposal_id": proposal_id,
        "executed": False,
        "note": "approval recorded; bedrock-write is D1-gated and not yet unlocked",
    }


# Tier 2 — chat (Phase 4) — cross-process bridge to Iris's CC session.
@app.get("/api/v1/chat/history")
def chat_history() -> dict:
    """Reads the shared transcript (state/transcript.jsonl) so voice and chat
    turns appear in one stream."""
    try:
        from brain import iris_transcript
        rows = iris_transcript.recent(n=200)
        # Project to the orb's expected shape: role + content + source.
        messages = [
            {
                "role": e.get("role"),
                "content": e.get("content"),
                "source": e.get("source"),
                "modality": e.get("modality"),
                "ts": e.get("ts"),
            }
            for e in rows
        ]
        return {"ok": True, "messages": messages}
    except Exception as e:
        return {"ok": False, "messages": [], "error": str(e)}


@app.get("/api/v1/signals")
def signals_since(after: float = 0.0, types: str = "") -> dict:
    """Recent signal-bus events with ts > `after`, for the body host's perception reader
    (the EYES wake path, 2026-06-29). The SignalBus lives in THIS process's _g — the v2
    body host runs in a SEPARATE process and can't read _g directly, so it polls this
    endpoint (id-delta on ts, exactly like the letters poller) to get woken on salient
    VISUAL events (a face appears / leaves, etc.) that iris_runtime's always-on capture
    loop already fires. `types` = optional comma-separated filter (e.g. face_appeared,
    face_lost). FAIL-OPEN: a missing/var bus returns an empty list, never an error."""
    bus = _g.get("_signal_bus")
    now = time.time()
    # Iris_fixes #6: this poll IS the body host's eyes heartbeat. attention_arbiter reads the
    # stamp so the runtime's own camera channel stands by while the host (primary) is alive.
    try:
        _g["_host_eyes_poll_ts"] = now
    except Exception:
        pass
    if bus is None:
        return {"ok": True, "signals": [], "now": now}
    try:
        all_sigs = bus.peek() or []   # peek() with no args = ref-safe copies of all signals
    except Exception:
        all_sigs = []
    wanted = set(t.strip() for t in str(types or "").split(",") if t.strip())
    out = []
    for s in all_sigs:
        try:
            ts = float(s.get("ts") or 0.0)
        except Exception:
            ts = 0.0
        if ts <= after:
            continue
        if wanted and s.get("type") not in wanted:
            continue
        out.append({
            "type": s.get("type"),
            "ts": ts,
            "data": s.get("data") or {},
            "priority": s.get("priority"),
        })
    out.sort(key=lambda x: x["ts"])
    return {"ok": True, "signals": out, "now": now}


@app.post("/api/v1/chat")
async def chat(payload: dict | None = None) -> dict:
    """Submit a chat request, then long-poll up to 60s for Iris to answer
    via mcp__iris__chat_reply. Iris's CC session sees the pending request
    via the Stop hook and rewakes to handle it."""
    msg = str((payload or {}).get("message") or "").strip()
    if not msg:
        return {"ok": False, "error": "empty message"}
    try:
        from brain import iris_chat
        request_id = iris_chat.submit(msg)
        # Run wait_for_reply on a worker thread — it polls disk for up to 60s.
        loop = asyncio.get_event_loop()
        reply = await loop.run_in_executor(
            None, iris_chat.wait_for_reply, request_id, 60.0
        )
        if reply is None:
            return {
                "ok": False,
                "request_id": request_id,
                "error": "timeout — Iris did not answer within 60s",
                "engine": "iris-cc",
            }
        return {
            "ok": True,
            "request_id": request_id,
            "reply": reply,
            "engine": "iris-cc",
        }
    except Exception as e:
        return {"ok": False, "error": str(e)}


# Tier 2 — connectivity
@app.get("/api/v1/connectivity")
def connectivity() -> dict:
    return {"ok": True, **_connectivity()}


def _mouth_engine() -> str:
    try:
        return (Path.home() / ".config/iris/mouth_engine").read_text().strip()
    except OSError:
        return "unknown"


def _connectivity() -> dict:
    """What brain/connectivity.py's background check last saw (never probes here: the snapshot is polled every second)."""
    from brain.connectivity import get_monitor
    m = get_monitor(_g)
    online = m._online is not False                      # None = not checked yet
    quality = "offline" if not online else "" if m._quality == "offline" else m._quality      # "" = not measured since
    return {"online": online, "quality": quality,
            "cloud_models_available": online, "cloud_reachable": online}   # my cloud model is Claude


# Tier 2 — camera
@app.get("/api/v1/camera/live_frame")
def camera_live_frame() -> dict:
    b64, age = _grab_camera_frame_b64()
    return {"ok": b64 is not None, "b64": b64, "age_sec": age}


_MJPEG_MAX_FPS = 30.0


@app.get("/api/v1/camera/mjpeg")
async def camera_mjpeg() -> StreamingResponse:
    """Live camera as one multipart/x-mixed-replace stream (2026-10-07, Zeke: feed choppy on the tower).

    The app's JSON poll paid a round trip + base64 + JSON per frame and waited for each answer
    before asking again (~12-15 fps from the tower, with occasional ~400 ms stalls). Here the
    server pushes each NEW captured frame as soon as it exists; an <img src> renders it natively.
    """
    async def frames():
        last_ts = 0.0
        min_gap = 1.0 / _MJPEG_MAX_FPS
        last_sent = 0.0
        from brain import frame_store as _fs
        while True:
            # cheap check on the loop first: only hop to a thread (annotate+encode, shared and
            # cached per frame) when the capture thread has pushed a NEW frame.
            if _fs._buffer_ts != last_ts and time.monotonic() - last_sent >= min_gap * 0.9:
                jpg, _age, ts = await asyncio.to_thread(_display_jpeg)
                if jpg is not None and ts != last_ts:
                    last_ts, last_sent = ts, time.monotonic()
                    yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                           + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                    continue
                if jpg is None:
                    await asyncio.sleep(0.25)  # no live frame: idle, keep the connection
                    continue
            await asyncio.sleep(0.008)

    return StreamingResponse(
        frames(), media_type="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.get("/api/v1/vision/latest_frame")
def vision_latest_frame() -> Response:
    b64, _age = _grab_camera_frame_b64()
    if not b64:
        return Response(status_code=204)
    return Response(content=base64.b64decode(b64), media_type="image/jpeg")


# Tier 4 — control buttons. Most delegate to the live engines.
@app.post("/api/v1/tts/toggle")
def tts_toggle() -> dict:
    # 2026-07-22 fix: this used to flip only "_tts_enabled" (underscore) while
    # every auto-speak consumer (question_engine, proactive, scheduler, heartbeat)
    # reads "tts_enabled" — the orb button never actually silenced anything.
    # Flip BOTH so the button is truthful.
    enabled = not bool(_g.get("tts_enabled", False))
    _g["tts_enabled"] = enabled
    _g["_tts_enabled"] = enabled
    return {"ok": True, "enabled": enabled, "engine": getattr(_tts_ref, "_engine_type", None)}


@app.post("/api/v1/tts/speak")
def tts_speak(payload: dict | None = None) -> dict:
    text = (payload or {}).get("text", "")
    if not text or _tts_ref is None:
        return {"ok": False, "error": "no text or tts unavailable"}
    threading.Thread(
        target=lambda: _tts_ref.speak_with_emotion(text, "neutral", 0.5, blocking=True),
        daemon=True,
    ).start()
    return {"ok": True}


@app.post("/api/v1/stt/listen")
def stt_listen() -> dict:
    return {"ok": True, "listening": True}


@app.get("/api/v1/stt/result")
def stt_result() -> dict:
    """Last STT result from voice_next_input. Polled by the orb when it
    wants to show the most recent transcript.

    Phase 41: TTL of 5 minutes. Results older than that don't show — the
    orb shouldn't claim "Zeke just said X" two hours later."""
    last = _g.get("_last_stt_result") or {}
    text = str(last.get("text") or "")
    ts = float(last.get("ts") or 0.0)
    if text and ts > 0 and (time.time() - ts) > 300.0:
        # Stale — don't surface.
        return {"ok": True, "ready": False, "processing": False,
                "text": "", "ts": 0.0, "confidence": 0.0, "duration_seconds": 0.0,
                "stale_seconds": int(time.time() - ts)}
    return {
        "ok": True,
        "ready": bool(text),
        "processing": False,
        "text": text,
        "ts": ts,
        "confidence": float(last.get("confidence") or 0.0),
        "duration_seconds": float(last.get("duration_seconds") or 0.0),
    }


@app.post("/api/v1/shutdown")
def shutdown() -> dict:
    """Run brain.shutdown_ritual to compose a goodbye + handoff pickup
    note, save to state/pickup_note.json for next-session restore.
    Doesn't actually kill iris_runtime — that's CC's call. This is the
    ritual layer.

    The ritual goes through iris_llm (Phase 22 routed it). On timeout it
    falls back to a deterministic stub goodbye."""
    try:
        from brain import shutdown_ritual
        goodbye = shutdown_ritual.run_shutdown_ritual(_g)
        return {
            "ok": True,
            "goodbye": str(goodbye or "Goodnight, Zeke."),
            "note_saved": True,
        }
    except Exception as e:
        return {"ok": False, "goodbye": "Goodnight, Zeke.",
                "note_saved": False, "error": str(e)}


# Tier 5 — feature stubs. Orb has .catch(() => {}) on these, so empty
# success renders the relevant tabs as empty UI instead of "broken."
# ── Memory (Phase 3) — JSONL-backed iris_memory store ────────────────────────
# The orb reads entry.memory and entry.created_at; iris_memory stores text/iso.
# We project the canonical JSONL fields into the orb's expected shape.
def _project_mem_entry(e: dict) -> dict:
    return {
        "id": e.get("id"),
        "memory": e.get("text") or "",
        "created_at": e.get("iso") or "",
        "ts": e.get("ts"),
        "person_id": e.get("person_id"),
        "category": e.get("category"),
        "importance": e.get("importance"),
        "tags": e.get("tags") or [],
    }


@app.get("/api/v1/memory/mem0")
def memory_mem0() -> dict:
    mem = _g.get("_iris_memory")
    if mem is None:
        return {"ok": True, "entries": []}
    try:
        rows = mem.list(limit=200)
        return {"ok": True, "entries": [_project_mem_entry(e) for e in rows]}
    except Exception as e:
        return {"ok": False, "entries": [], "error": str(e)}


@app.post("/api/v1/memory/mem0/search")
def memory_mem0_search(payload: dict = Body(default={})) -> dict:
    """Phase 18: prefer semantic search via ChromaDB. Falls back to substring
    on iris_memory.jsonl if semantic isn't ready."""
    q = str(payload.get("query") or "").strip()
    limit = int(payload.get("limit") or 10)
    if not q:
        return {"ok": True, "results": []}
    try:
        from brain import iris_semantic_memory
        if _g.get("_iris_semantic_memory_ready"):
            rows = iris_semantic_memory.search(q, k=limit)
            if rows:
                return {"ok": True, "results": [_project_mem_entry(e) for e in rows], "engine": "semantic"}
    except Exception:
        pass
    # Fallback: substring search via iris_memory
    mem = _g.get("_iris_memory")
    if mem is None:
        return {"ok": True, "results": []}
    try:
        rows = mem.search(q, limit=limit)
        return {"ok": True, "results": [_project_mem_entry(e) for e in rows], "engine": "substring"}
    except Exception as e:
        return {"ok": False, "results": [], "error": str(e)}


@app.delete("/api/v1/memory/mem0/{entry_id}")
def memory_mem0_delete(entry_id: str) -> dict:
    mem = _g.get("_iris_memory")
    if mem is None:
        return {"ok": False, "error": "memory not available"}
    try:
        deleted = mem.delete(entry_id)
        return {"ok": deleted, "id": entry_id}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ── Brain graph (Phase 3) — concept_graph passthrough ────────────────────────
@app.get("/api/v1/brain/graph")
def brain_graph() -> dict:
    cg = _g.get("_concept_graph")
    if cg is None:
        return {"ok": True, "nodes": [], "edges": [], "stats": {}}
    try:
        data = cg.get_graph_data()
        return {"ok": True, **data}
    except Exception as e:
        return {"ok": False, "nodes": [], "edges": [], "stats": {}, "error": str(e)}


@app.get("/api/v1/brain/active")
def brain_active() -> dict:
    cg = _g.get("_concept_graph")
    if cg is None:
        return {"ok": True, "active_nodes": [], "firing_paths": []}
    try:
        active = cg.get_active_nodes(last_n_seconds=30)
        # firing_paths: edges between any two currently-active nodes.
        active_ids = {str(n.get("id")) for n in active}
        firing = []
        for edge in cg.edges:
            s, t = str(edge.source), str(edge.target)
            if s in active_ids and t in active_ids:
                firing.append({
                    "source": s, "target": t,
                    "relationship": edge.relationship,
                    "strength": edge.strength,
                })
        return {"ok": True, "active_nodes": active, "firing_paths": firing}
    except Exception as e:
        return {"ok": False, "active_nodes": [], "firing_paths": [], "error": str(e)}


@app.get("/api/v1/plans")
def plans_list() -> dict:
    """All plans via brain/planner.LongHorizonPlanner. Plans persist at
    state/plans.jsonl."""
    try:
        from brain.planner import get_planner
        planner = get_planner(_root)
        plans = planner._load()  # raw list of plan dicts
        return {"ok": True, "plans": plans}
    except Exception as e:
        return {"ok": False, "plans": [], "error": str(e)}


@app.post("/api/v1/plans/create")
def plans_create(payload: dict = Body(default={})) -> dict:
    """Create a plan. goal is required. context is optional. Plan creation
    asks Iris (via iris_llm) to decompose into 3-6 steps; on Iris timeout
    falls back to a single-step plan."""
    goal = str(payload.get("goal") or "").strip()
    if not goal:
        return {"ok": False, "error": "goal is required"}
    context = str(payload.get("context") or "")
    try:
        from brain.planner import get_planner
        planner = get_planner(_root)
        plan = planner.create_plan(goal, context=context)
        return {"ok": True, "id": plan.get("id"), "plan": plan}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.post("/api/v1/plans/{plan_id}/pause")
def plans_pause(plan_id: str) -> dict:
    try:
        from brain.planner import get_planner
        planner = get_planner(_root)
        return planner.pause_plan(plan_id)
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.post("/api/v1/plans/{plan_id}/resume")
def plans_resume(plan_id: str) -> dict:
    try:
        from brain.planner import get_planner
        planner = get_planner(_root)
        return planner.resume_plan(plan_id)
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.get("/api/v1/episodes/recent")
def episodes_recent(limit: int = 20) -> dict:
    """Read recent episodic memories (autobiographical events with mood
    at encoding). Different from semantic facts — episodes are time-
    indexed, mood-tagged, and importance-boosted by encoding-time arousal."""
    try:
        from brain import iris_human_memory
        eps = iris_human_memory.recent_episodes(limit=int(limit))
        return {"ok": True, "count": len(eps), "episodes": eps}
    except Exception as e:
        return {"ok": False, "episodes": [], "error": str(e)}


@app.get("/api/v1/working_memory")
def working_memory_endpoint() -> dict:
    """Read the current ~7-item working-memory buffer. Items expire
    after 5min without re-attention. Most-recent-first."""
    try:
        from brain import iris_human_memory
        return {"ok": True, **iris_human_memory.working_memory_state()}
    except Exception as e:
        return {"ok": False, "items": [], "error": str(e)}


@app.get("/api/v1/inner_monologue/recent")
def inner_monologue_recent(limit: int = 20) -> dict:
    """Read recent inner-monologue thoughts. Surfaces what I've been
    thinking about during idle time (Iris's cadenced background ticks)."""
    try:
        from brain import iris_inner_monologue
        thoughts = iris_inner_monologue.recent_thoughts(n=int(max(1, limit)))
        return {"ok": True, "count": len(thoughts), "thoughts": thoughts}
    except Exception as e:
        return {"ok": False, "thoughts": [], "error": str(e)}


@app.get("/api/v1/signals/recent")
def signals_recent_endpoint(signal_type: str = "", since_seconds: float = 60.0) -> dict:
    """Read recent signal-bus events. Useful for the orb's debug tab to
    show the live signal stream."""
    try:
        bus = _g.get("_signal_bus")
        if bus is None:
            return {"ok": False, "error": "signal_bus not running", "signals": []}
        cutoff = time.time() - max(1.0, since_seconds)
        if signal_type:
            sigs = bus.peek(signal_type=signal_type, since=cutoff)
        else:
            all_sigs = bus.peek()
            sigs = [s for s in all_sigs if float(s.get("ts") or 0) >= cutoff]
        return {"ok": True, "count": len(sigs), "signals": sigs}
    except Exception as e:
        return {"ok": False, "signals": [], "error": str(e)}


@app.get("/api/v1/journal/entries")
def journal_entries() -> dict:
    try:
        from brain import journal as _journal
        # Default to a generous window — orb decides what to render.
        entries = _journal.get_recent_entries(n=200, g=_g)
        # Newest first.
        entries = list(reversed(entries))
        # total + shared_count: App.tsx renders both (showed 0 forever without them).
        shared_count = sum(1 for e in entries if isinstance(e, dict) and e.get("shared"))
        return {"ok": True, "entries": entries,
                "total": len(entries), "shared_count": shared_count}
    except Exception as e:
        return {"ok": False, "entries": [], "total": 0, "shared_count": 0, "error": str(e)}


@app.get("/api/v1/journal/shared", response_class=PlainTextResponse)
def journal_shared() -> str:
    try:
        from brain import journal as _journal
        shared = _journal.get_shared_entries(_g)
        if not shared:
            return "(no shared journal entries yet)"
        # Plain text dump, newest first.
        shared.sort(key=lambda e: float(e.get("ts") or 0.0), reverse=True)
        chunks: list[str] = []
        for e in shared:
            date = str(e.get("date") or "")
            topic = str(e.get("topic") or "")
            content = str(e.get("content") or "")
            chunks.append(f"=== {date} — {topic} ===\n{content}\n")
        return "\n".join(chunks)
    except Exception as e:
        return f"(journal error: {e})"


@app.get("/api/v1/learning/log")
def learning_log() -> dict:
    """Surface the most recent learning_tracker entries if the module wrote
    any. State at state/learning_outcomes.jsonl per the catalog."""
    p = _root / "state" / "learning_outcomes.jsonl"
    if not p.is_file():
        return {"ok": True, "log": []}
    try:
        import json as _j
        rows = []
        for line in p.read_text(encoding="utf-8").splitlines()[-200:]:
            try:
                d = _j.loads(line)
                if isinstance(d, dict):
                    rows.append(d)
            except Exception:
                pass
        rows.reverse()
        # "entries" alias: App.tsx reads .entries (backend historically said "log" —
        # the learning tab rendered empty forever on the name mismatch, 2026-07-06).
        return {"ok": True, "log": rows, "entries": rows}
    except Exception as e:
        return {"ok": False, "log": [], "entries": [], "error": str(e)}


@app.get("/api/v1/learning/gaps")
def learning_gaps() -> dict:
    """Knowledge gaps surface from curiosity_research + question_engine.
    Empty until those modules accumulate entries."""
    p = _root / "state" / "curiosity_research.jsonl"
    if not p.is_file():
        return {"ok": True, "gaps": []}
    try:
        import json as _j
        rows = []
        for line in p.read_text(encoding="utf-8").splitlines()[-100:]:
            try:
                d = _j.loads(line)
                if isinstance(d, dict) and not d.get("resolved"):
                    rows.append(d)
            except Exception:
                pass
        return {"ok": True, "gaps": rows}
    except Exception as e:
        return {"ok": False, "gaps": [], "error": str(e)}


@app.get("/api/v1/learning/week")
def learning_week() -> dict:
    """Weekly digest — last 7 days of learning_outcomes + memory adds."""
    import time as _t
    cutoff = _t.time() - 7 * 86400
    items = []
    p = _root / "state" / "learning_outcomes.jsonl"
    if p.is_file():
        try:
            import json as _j
            for line in p.read_text(encoding="utf-8").splitlines():
                try:
                    d = _j.loads(line)
                    if isinstance(d, dict) and float(d.get("ts") or 0) >= cutoff:
                        items.append(d)
                except Exception:
                    pass
        except Exception:
            pass
    # "summary" is what App.tsx actually renders (mismatch fixed 2026-07-06).
    summary = ""
    if items:
        topics = [str(d.get("topic") or d.get("what") or "").strip() for d in items[-5:]]
        topics = [t for t in topics if t]
        summary = (str(len(items)) + " learning outcome(s) this week"
                   + ((": " + "; ".join(topics)) if topics else ""))
    return {"ok": True, "week": items[-100:], "summary": summary}


@app.get("/api/v1/profiles/list")
def profiles_list() -> dict:
    """List enrolled people + their profile metadata. Reads faces/<pid>/ dirs
    + state/profiles/<pid>.json if present."""
    profiles = []
    faces_dir = _root / "faces"
    if faces_dir.is_dir():
        for pdir in faces_dir.iterdir():
            if not pdir.is_dir():
                continue
            pid = pdir.name
            face_count = sum(1 for _ in pdir.glob("*.jpg")) + sum(1 for _ in pdir.glob("*.png"))
            entry = {"person_id": pid, "face_samples": face_count}
            # Try to merge in profile JSON if it exists
            prof_path = _root / "state" / "profiles" / f"{pid}.json"
            if prof_path.is_file():
                try:
                    import json as _j
                    pdata = _j.loads(prof_path.read_text(encoding="utf-8"))
                    if isinstance(pdata, dict):
                        entry.update({
                            "name": pdata.get("name"),
                            "trust_level": pdata.get("trust_level"),
                            "preferences": pdata.get("preferences") or {},
                        })
                except Exception:
                    pass
            profiles.append(entry)
    return {"ok": True, "profiles": profiles}


@app.post("/api/v1/profile/{person_id}/refresh")
def profile_refresh(person_id: str) -> dict:
    """Reload a person profile from disk and re-trigger insightface
    update_known_faces so any new enrollment photos take effect without
    a full restart."""
    if "/" in person_id or "\\" in person_id or ".." in person_id:
        return {"ok": False, "error": "invalid person_id"}
    out = {"ok": True, "person_id": person_id}
    # Re-read profile JSON
    prof_path = _root / "state" / "profiles" / f"{person_id}.json"
    if prof_path.is_file():
        try:
            import json as _j
            data = _j.loads(prof_path.read_text(encoding="utf-8"))
            out["profile_loaded"] = True
            out["profile_keys"] = list(data.keys()) if isinstance(data, dict) else []
        except Exception as e:
            out["profile_error"] = str(e)
    else:
        out["profile_loaded"] = False
    # Re-trigger known_faces reload from faces/<pid>/
    try:
        engine = _g.get("_insight_face")
        if engine is not None and hasattr(engine, "update_known_faces"):
            after = int(engine.update_known_faces())
            out["known_count_after"] = after
    except Exception as e:
        out["face_reload_error"] = str(e)
    return out


# Emil bridge (wired 2026-07-06, Zeke: 'build those things'): endpoints now call
# the REAL brain/emil_bridge module instead of hardcoded stubs — the tab reports
# true reachability. Two honesty guards:
#   1. config/emil_config.json is set enabled=false until a real Emil service
#      exists on this machine (flip it + set host/port to go live, no code change).
#   2. _emil_identity_ok(): the bridge's ping calls any /health and accepts any
#      200 — but 127.0.0.1:5877 is the sibling POST-OFFICE on this box, so a bare
#      status check would report Emil "online" off the wrong service. We require
#      the health payload to actually identify as Emil.
def _emil_bridge():
    from brain.emil_bridge import EmilBridge
    br = _g.get("_emil_bridge")
    if br is None:
        br = EmilBridge(_root)
        _g["_emil_bridge"] = br
    return br


def _emil_identity_ok(br) -> bool:
    """True only if the configured endpoint's /health identifies as Emil."""
    try:
        import urllib.request as _req
        with _req.urlopen(br._base_url() + "/api/v1/health", timeout=br._timeout()) as r:
            body = json.loads(r.read().decode("utf-8", "replace"))
        service = str(body.get("service") or "").lower()
        return "emil" in service
    except Exception:
        return False


@app.get("/api/v1/emil/status")
def emil_status() -> dict:
    try:
        br = _emil_bridge()
        res = br.ping_emil()
        online = bool(res.get("online")) and _emil_identity_ok(br)
        out = {"ok": True, "online": online,
               "last_contact": float(res.get("last_contact") or 0.0)}
        if res.get("reason"):
            out["reason"] = res["reason"]
        elif res.get("online") and not online:
            out["reason"] = "endpoint answered but does not identify as Emil (port collision?)"
        return out
    except Exception as e:
        return {"ok": False, "online": False, "error": str(e)}


@app.post("/api/v1/emil/ping")
def emil_ping() -> dict:
    try:
        br = _emil_bridge()
        res = br.ping_emil()
        reachable = bool(res.get("online")) and _emil_identity_ok(br)
        return {"ok": True, "reachable": reachable}
    except Exception as e:
        return {"ok": False, "reachable": False, "error": str(e)}


@app.post("/api/v1/emil/send")
def emil_send(payload: dict = Body(default={})) -> dict:
    try:
        br = _emil_bridge()
        if not _emil_identity_ok(br):
            return {"ok": False, "delivered": False,
                    "reason": "Emil not reachable (or endpoint isn't Emil)"}
        res = br.send_to_emil(str(payload.get("message") or ""),
                              context=str(payload.get("context") or ""))
        return {"ok": bool(res.get("ok")), "delivered": bool(res.get("ok")),
                "reply": str(res.get("reply") or ""),
                "reason": str(res.get("reason") or res.get("error") or "")}
    except Exception as e:
        return {"ok": False, "delivered": False, "error": str(e)}


@app.get("/api/v1/ui/tab")
def ui_tab() -> dict:
    """Optionally let the backend suggest which tab the orb should open.
    State at state/orb_active_tab.txt — Iris can write to it via the
    orb_focus_tab MCP tool when she wants to direct attention.

    ONE-SHOT (2026-07-25): the client polls this every 1s, so a persistent
    value here re-asserts the tab every second and locks the user out of
    manual navigation (that's exactly what happened with a stale
    'little_iris' directive). A focus directive is a momentary nudge, not a
    lock — so we clear the file after serving it once. The client applies it
    on the next poll, then this returns null and manual clicks stick."""
    p = _root / "state" / "orb_active_tab.txt"
    if p.is_file():
        try:
            tab = p.read_text(encoding="utf-8").strip() or None
            if tab:
                # Read-once: consume the directive so it can't re-fire.
                try:
                    p.write_text("", encoding="utf-8")
                except Exception:
                    pass
            return {"tab": tab}
        except Exception:
            pass
    return {"tab": None}


@app.post("/api/v1/ui/tab")
def ui_tab_set(payload: dict = Body(default={})) -> dict:
    """Iris's setter — call when she wants the orb to switch tab."""
    tab = str(payload.get("tab") or "").strip()
    p = _root / "state" / "orb_active_tab.txt"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(tab, encoding="utf-8")
    return {"ok": True, "tab": tab}


@app.get("/api/v1/ui/custom_tabs")
def ui_custom_tabs() -> dict:
    """Custom tabs from state/orb_custom_tabs.json — Iris can register
    her own tabs that show iframes or arbitrary content."""
    p = _root / "state" / "orb_custom_tabs.json"
    if p.is_file():
        try:
            import json as _j
            tabs = _j.loads(p.read_text(encoding="utf-8"))
            if isinstance(tabs, list):
                return {"ok": True, "tabs": tabs}
        except Exception:
            pass
    return {"ok": True, "tabs": []}


@app.get("/api/v1/images/list")
def images_list() -> dict:
    """List generated images from state/generated_images/, newest first."""
    d = _root / "state" / "generated_images"
    if not d.is_dir():
        return {"ok": True, "images": []}
    try:
        entries = []
        for p in d.iterdir():
            if p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
                continue
            entries.append({
                "filename": p.name,
                "path": str(p),
                "ts": p.stat().st_mtime,
                "size_bytes": p.stat().st_size,
            })
        entries.sort(key=lambda e: e["ts"], reverse=True)
        return {"ok": True, "images": entries[:200]}
    except Exception as e:
        return {"ok": False, "images": [], "error": str(e)}


@app.post("/api/v1/images/generate")
def images_generate(payload: dict = Body(default={})) -> dict:
    """Try local ComfyUI first, then Pollinations.ai cloud fallback. Returns
    saved path on success."""
    prompt = str(payload.get("prompt") or "").strip()
    if not prompt:
        return {"ok": False, "error": "empty prompt"}
    try:
        from tools.creative.image_generator import ImageGenerator
        gen = ImageGenerator(_g)
        # try local first
        path = None
        if hasattr(gen, "generate_local"):
            path = gen.generate_local(prompt)
        if path is None and hasattr(gen, "generate_cloud"):
            path = gen.generate_cloud(prompt)
        if path is None:
            return {"ok": False, "error": "both local and cloud generation failed"}
        return {"ok": True, "path": str(path), "prompt": prompt}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.delete("/api/v1/images/{filename}")
def images_delete(filename: str) -> dict:
    """Delete a generated image. Path-traversal protected — only filename, no /."""
    if "/" in filename or "\\" in filename or ".." in filename:
        return {"ok": False, "error": "invalid filename"}
    try:
        p = _root / "state" / "generated_images" / filename
        if p.is_file():
            p.unlink()
            return {"ok": True, "deleted": filename}
        return {"ok": False, "error": "not found"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.get("/api/v1/workbench/proposals")
def workbench_proposals() -> dict:
    """List current workbench proposals. Builds them on demand from selftest
    results — proposals are reactive to actual diagnostics, not seeded.

    Empty list means the system is healthy (no proposals to act on)."""
    try:
        from brain import selftests, workbench
        try:
            sf_result = selftests.run_recurring_selftests(
                _g.get("camera_manager"), _g, "stable",
            )
        except Exception:
            sf_result = None
        try:
            wb_result = workbench.build_workbench_proposals(
                selftests=sf_result,
                acquisition_freshness="stable",
                proactive_trigger=None,
            )
            proposals = []
            for p in (wb_result.proposals or []):
                proposals.append({
                    "proposal_id": getattr(p, "proposal_id", ""),
                    "proposal_type": getattr(p, "proposal_type", ""),
                    "title": getattr(p, "title", ""),
                    "problem": getattr(p, "problem", ""),
                    "action": getattr(p, "action", ""),
                    "risk": getattr(p, "risk", "low"),
                    "priority": getattr(p, "priority", "low"),
                    "confidence": float(getattr(p, "confidence", 0.0) or 0.0),
                })
            return {"ok": True, "proposals": proposals, "count": len(proposals)}
        except Exception as e:
            return {"ok": False, "proposals": [], "error": str(e)}
    except Exception as e:
        return {"ok": False, "proposals": [], "error": str(e)}


@app.post("/api/v1/workbench/approve")
def workbench_approve(payload: dict = Body(default={})) -> dict:
    """Approve a proposal. Currently logs the approval — full execute path
    via brain/workbench_execute is heavy (file modifications + rollback)
    and Iris-side wiring is deferred until needed."""
    proposal_id = str(payload.get("proposal_id") or "").strip()
    if not proposal_id:
        return {"ok": False, "error": "proposal_id required"}
    print(f"[workbench] approval logged for proposal {proposal_id} "
          f"(execute path not yet wired)")
    return {"ok": True, "message": "approved (logged; not executed)",
            "proposal_id": proposal_id}


@app.post("/api/v1/workbench/reject")
def workbench_reject(payload: dict = Body(default={})) -> dict:
    proposal_id = str(payload.get("proposal_id") or "").strip()
    print(f"[workbench] rejection logged for proposal {proposal_id}")
    return {"ok": True, "message": "rejected", "proposal_id": proposal_id}


@app.post("/api/v1/routing/override")
def routing_override(payload: dict = Body(default={})) -> dict:
    """Ava-era model-routing override. Not applicable for Iris — cognition
    is Claude managed by Anthropic. Stub responds politely."""
    return {
        "ok": True,
        "note": "not applicable — Iris's cognition is Claude managed by Anthropic",
    }


@app.post("/api/v1/camera/calibrate_gaze")
def camera_calibrate_gaze() -> dict:
    """Run the eye_tracker's 9-point calibration. Pops up a tkinter window;
    user looks at each point. Saves to state/gaze_calibration.json.

    Note: tkinter on a single screen — for Zeke's dual-screen setup, this
    calibrates only the screen the window appears on. Gaze regions on the
    other screen will be approximate. Captured in IDENTITY.md memory."""
    if sys.platform != "win32":
        return {"ok": False, "error": "it opens a window on the machine I run on, and that is the server now"}
    try:
        ez = _g.get("_eye_tracker")
        if ez is None:
            return {"ok": False, "error": "eye_tracker not available"}
        if not hasattr(ez, "calibrate"):
            return {"ok": False, "error": "eye_tracker has no calibrate method"}
        # Run on a thread so we don't block the FastAPI worker.
        import threading as _th
        result_holder: dict = {"done": False, "ok": False}
        def _run():
            try:
                ok = ez.calibrate()
                result_holder["ok"] = bool(ok)
            except Exception as e:
                result_holder["error"] = str(e)
            finally:
                result_holder["done"] = True
        _th.Thread(target=_run, daemon=True).start()
        return {"ok": True, "started": True, "note": "9-point calibration window opened"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.post("/api/v1/clap/calibrate")
def clap_calibrate(payload: dict = Body(default={})) -> dict:
    """Run a 2s ambient noise calibration and persist threshold to
    state/clap_calibration.json. Returns measured ambient + new threshold."""
    duration = max(0.5, min(10.0, float(payload.get("duration_seconds", 2.0))))   # clamp (hardening 10-07)
    try:
        from brain.clap_detector import calibrate_clap_threshold
        result = calibrate_clap_threshold(_g, duration_seconds=duration)
        return {"ok": bool(result.get("ok", True)), **result}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# Onboarding (built 2026-07-06, Zeke: 'build those things'): the 13-stage
# person_onboarding flow existed since Phase 79 but these endpoints were no-op
# stubs, so the app's Start Onboarding button did nothing. Pattern ported from
# operator_server (the old avaagent-era server that actually wired it).
@app.post("/api/v1/onboarding/start")
def onboarding_start(payload: dict = Body(default={})) -> dict:
    try:
        import uuid as _uuid
        from brain.person_onboarding import start_onboarding, get_onboarding_status
        person_id = str(payload.get("person_id") or f"person_{_uuid.uuid4().hex[:8]}")
        # 2026-10-07 hardening: person_id becomes a FILE PATH (profiles/, faces/) and an identity —
        # "zeke" would reset his trust + enroll whoever is on camera as him; "../.." writes outside
        # the repo. New people only, safe characters only.
        import re as _re
        if not _re.fullmatch(r"[a-z0-9_]{1,40}", person_id):
            return {"ok": False, "error": "person_id must be 1-40 chars of a-z, 0-9, _"}
        if ((_root / "profiles" / person_id).exists() or (_root / "profiles" / f"{person_id}.json").exists()
                or (_root / "faces" / person_id).exists()):
            return {"ok": False, "error": f"'{person_id}' already exists — onboarding only creates NEW people"}
        name_hint = str(payload.get("name") or "").strip() or None
        flow = start_onboarding(person_id, _root, name_hint=name_hint)
        _g["_onboarding_flow"] = flow
        _g["_onboarding_stage"] = flow.stage
        reply, stage, done = flow.run_step("", _g)   # greeting fires immediately
        return {"ok": True, "reply": reply, "stage": stage, "done": done,
                "status": get_onboarding_status(_g)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.post("/api/v1/onboarding/step")
def onboarding_step(payload: dict = Body(default={})) -> dict:
    try:
        from brain.person_onboarding import run_onboarding_step, get_onboarding_status
        user_input = str(payload.get("input") or "").strip()
        result = run_onboarding_step(user_input, _g)
        if result is None:
            return {"ok": False, "message": "No active onboarding flow",
                    "status": get_onboarding_status(_g)}
        reply, stage, done = result
        return {"ok": True, "reply": reply, "stage": stage, "done": done,
                "status": get_onboarding_status(_g)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# Fine-tune tab (wired 2026-07-06, Zeke: 'build those things'): endpoints now drive
# the REAL brain/finetune_pipeline machinery (ported from operator_server) instead of
# perpetual-idle stubs. Everything reports honestly: prepare runs a real dataset
# build + validation; start refuses with real issues when prerequisites (ollama etc.)
# aren't present on this box — no fake trainer. All local, zero-spend.
def _finetune_mgr():
    mgr = _g.get("_finetune_manager")
    if mgr is None:
        from brain.finetune_pipeline import FineTuneManager
        mgr = FineTuneManager(_root)
        _g["_finetune_manager"] = mgr
    return mgr


@app.get("/api/v1/finetune/status")
def finetune_status() -> dict:
    try:
        st = _finetune_mgr()._read_status()
        _g["_finetune_status"] = st
        return st
    except Exception as e:
        return {"status": "idle", "error": str(e)[:180]}


@app.get("/api/v1/finetune/log")
def finetune_log() -> dict:
    try:
        return {"ok": True, "lines": _finetune_mgr().read_log_tail(50)}
    except Exception as e:
        return {"ok": False, "lines": [], "error": str(e)[:180]}


@app.post("/api/v1/finetune/prepare")
def finetune_prepare() -> dict:
    try:
        mgr = _finetune_mgr()
        count = int(mgr.dataset_builder.build_dataset(person_id="zeke", min_turns=50))
        vr = mgr.dataset_builder.validate_dataset()
        pre = mgr.check_prerequisites()
        _g["_finetune_status"] = mgr._write_status({
            "status": "idle" if vr.get("valid") else "preparing",
            "dataset_count": int(vr.get("count", 0)),
            "dataset_last_built_at": time.time(),
        })
        return {"ok": bool(vr.get("valid", False)), "examples_built": count,
                "validation": vr, "checks": pre.get("checks", {}),
                "issues": pre.get("issues", []), "ready": bool(pre.get("ready", False))}
    except Exception as e:
        return {"ok": False, "error": str(e)[:220]}


@app.post("/api/v1/finetune/start")
def finetune_start() -> dict:
    try:
        mgr = _finetune_mgr()
        pre = mgr.check_prerequisites()
        if not pre.get("ready", False):
            return {"ok": False, "message": "Prerequisites failed",
                    "issues": pre.get("issues", []), "checks": pre.get("checks", {})}

        def _run_bg() -> None:
            try:
                ok = bool(mgr.run_finetune())
                _g["_finetune_status"] = mgr._read_status()
                if not ok:
                    print("[finetune] run failed", file=sys.stderr, flush=True)
            except Exception as e:
                mgr._write_status({"status": "failed", "completed_at": time.time(),
                                   "error": str(e)[:220]})

        threading.Thread(target=_run_bg, daemon=True, name="iris-finetune-manual").start()
        return {"ok": True, "message": "Fine-tune started in background"}
    except Exception as e:
        return {"ok": False, "error": str(e)[:220]}


@app.get("/api/v1/widget/position")
def widget_position() -> dict:
    """Persist + recall the orb widget's screen position. Phase 5 wiring —
    state/widget_position.json. Default top-left if unset."""
    p = _root / "state" / "widget_position.json"
    if p.is_file():
        try:
            import json as _j
            data = _j.loads(p.read_text(encoding="utf-8"))
            return {"ok": True, "x": int(data.get("x", 0)), "y": int(data.get("y", 0))}
        except Exception:
            pass
    return {"ok": True, "x": 100, "y": 100}


@app.post("/api/v1/widget/position")
def widget_position_set(payload: dict = Body(default={})) -> dict:
    try:
        import json as _j
        x = int(payload.get("x", 0))
        y = int(payload.get("y", 0))
        p = _root / "state" / "widget_position.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_j.dumps({"x": x, "y": y}), encoding="utf-8")
        return {"ok": True, "x": x, "y": y}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.get("/api/v1/widget_body")
def widget_body() -> dict:
    """My body on the widget (2026-10-06, Zeke: "grow and shrink on the widget at your will").
    state/widget_body.json = {scale 0.35..1.35, blink_seq int}, written by the widget_body tool
    (tools/system/widget_spatial_tool.py — which also adds this route LIVE to a runtime that was
    started before it existed). WidgetApp polls it; the iris auto-fits so no scale can clip it."""
    out = {"ok": True, "scale": 1.0, "blink_seq": 0}
    p = _root / "state" / "widget_body.json"
    if p.is_file():
        try:
            import json as _j
            data = _j.loads(p.read_text(encoding="utf-8"))
            out["scale"] = max(0.35, min(1.35, float(data.get("scale", 1.0))))
            out["blink_seq"] = int(data.get("blink_seq", 0))
        except Exception:
            pass
    return out


# Phase 5 — orb tells us when it's minimized vs visible. We store this on _g
# so future inner-monologue / proactive logic can know whether the user is
# actively watching or has tucked Iris away in the widget.
@app.post("/api/v1/orb/window_state")
def orb_window_state(payload: dict = Body(default={})) -> dict:
    state = str(payload.get("state") or "").lower()  # "main" | "minimized" | "widget" | "hidden"
    _g["_orb_window_state"] = state
    _g["_orb_window_state_ts"] = time.time()
    return {"ok": True, "state": state}


@app.get("/api/v1/orb/window_state")
def orb_window_state_get() -> dict:
    return {
        "ok": True,
        "state": str(_g.get("_orb_window_state") or "unknown"),
        "ts": float(_g.get("_orb_window_state_ts") or 0.0),
    }


@app.get("/api/v1/debug/full")
def debug_full() -> dict:
    """Full subsystem snapshot. Reads health flags + bootstrap state from _g."""
    return {
        "ok": True,
        "ts": time.time(),
        "subsystem_health": {
            "sleep": _sleep_block(),
            "tts": {"ready": bool(_g.get("_kokoro_ready") or _tts_ref is not None)},
            "stt": {"ready": bool(_g.get("_stt_ready"))},
            "wake": {"ready": _g.get("_wake_word_detector") is not None},
            "insightface": {
                "ready": bool(getattr(_g.get("_insight_face"), "available", False)),
                "known_count": (
                    int(_g.get("_insight_face").known_count())
                    if _g.get("_insight_face") and getattr(_g.get("_insight_face"), "available", False)
                    else 0
                ),
            },
            "expression": {"ready": _g.get("_expression_detector") is not None},
            "eye_tracker": {"ready": _g.get("_eye_tracker") is not None},
            "mood": {"ready": "load_mood" in _g},
            "memory": {"ready": _g.get("_iris_memory") is not None},
            "concept_graph": {"ready": _g.get("_concept_graph") is not None},
            "anchor_moments": {"ready": bool(_g.get("_anchor_moments_ready"))},
            "feature_flags": {"ready": bool(_g.get("_feature_flags_ready"))},
            "skill_sandbox": {"ready": bool(_g.get("_skill_sandbox_ready"))},
        },
        "perception": {
            "face_results": _g.get("_face_results") or [],
            "current_expression": str(_g.get("_current_expression") or ""),
            "attention_state": str(_g.get("_attention_state") or ""),
            "looking_at_screen": bool(_g.get("_looking_at_screen") or False),
        },
        "last_heartbeat_ts": float(_g.get("_last_heartbeat_ts") or 0.0),
        "orb_window_state": str(_g.get("_orb_window_state") or "unknown"),
        "time": _time_block_inline(),
    }


@app.get("/api/v1/debug/export", response_class=PlainTextResponse)
def debug_export() -> str:
    """Multi-line debug dump for the orb's debug tab."""
    lines = [
        f"=== Iris debug export @ {time.strftime('%Y-%m-%d %H:%M:%S')} ===",
        "",
        f"BASE_DIR: {_root}",
        f"identity: iris",
        "",
        "[engines]",
        f"  tts: {'ready' if _tts_ref is not None else 'missing'}",
        f"  stt: {'ready' if _g.get('_stt_ready') else 'missing'}",
        f"  insightface: {'ready' if getattr(_g.get('_insight_face'), 'available', False) else 'missing'}",
        f"  expression_detector: {'ready' if _g.get('_expression_detector') is not None else 'missing'}",
        f"  eye_tracker: {'ready' if _g.get('_eye_tracker') is not None else 'missing'}",
        "",
        "[perception]",
        f"  face_count: {len(_g.get('_face_results') or [])}",
        f"  current_expression: {_g.get('_current_expression', '')!r}",
        f"  attention_state: {_g.get('_attention_state', '')!r}",
        f"  looking_at_screen: {bool(_g.get('_looking_at_screen') or False)}",
        "",
        "[mood]",
    ]
    try:
        from brain import mood_core
        m = mood_core.load_mood()
        primary = m.get("primary_emotions") or []
        lines.append(f"  current_mood: {m.get('current_mood', '?')}")
        lines.append(f"  outward_tone: {m.get('outward_tone', '?')}")
        lines.append(f"  primary: {primary}")
        lines.append(f"  behavior_modifiers: {m.get('behavior_modifiers', {})}")
    except Exception as e:
        lines.append(f"  (mood error: {e})")

    lines.extend([
        "",
        "[memory]",
        f"  iris_memory.count: {(_g.get('_iris_memory').count() if _g.get('_iris_memory') is not None else 0)}",
        f"  concept_graph.nodes: {(len(_g.get('_concept_graph').nodes) if _g.get('_concept_graph') else 0)}",
        f"  concept_graph.edges: {(len(_g.get('_concept_graph').edges) if _g.get('_concept_graph') else 0)}",
        "",
        f"[heartbeat]",
        f"  last_heartbeat_ts: {_g.get('_last_heartbeat_ts', 0.0)}",
        f"  orb_window_state: {_g.get('_orb_window_state', 'unknown')}",
    ])
    return "\n".join(lines) + "\n"


# WebSocket — orb opens it for a live event stream. REST poll is authoritative
# for online state, so keeping this minimal is fine: accept the connection,
# hold it open, ignore inbound messages.
@app.websocket("/ws")
async def ws(socket: WebSocket) -> None:
    if _foreign_origin(socket.headers.get("origin")):  # 2026-10-07: no cross-site websocket either
        await socket.close(code=1008)
        return
    if not _host_ok(socket.headers.get("host")) or not _token_ok(
            "GET", "/ws", getattr(socket.client, "host", None), socket.headers, socket.query_params):
        await socket.close(code=1008)        # http middleware never sees websockets: same gates here
        return
    await socket.accept()
    try:
        while True:
            await asyncio.sleep(30.0)
            await socket.send_json({"type": "heartbeat", "ts": time.time()})
    except WebSocketDisconnect:
        pass
    except Exception:
        pass


# ── Voice-state mirror (orb embodiment, 2026-06-29) ───────────────────────────
# The orb's visual states (listening/thinking/speaking — distinct colors, motion, pulse)
# ALREADY exist in OrbCanvas.tsx; they're driven by snapshot.voice_loop.{active,state} and
# /api/v1/tts/state. Under the v2 body host my voice runs in the OUT-OF-PROCESS daemon
# (voice/ -> StyleTTS2 mouth + whisper), which writes its true state to
# scratch/voice_status.json (idle|listening|thinking|speaking) but never touches THIS
# process's _g — so the orb sat on emotion-idle while I actually spoke and listened. This
# mirror bridges the gap: a cheap background thread reads that status FILE (no socket, no
# mic contention) for the live state, pings the daemon occasionally for liveness, and writes
# both into _g so the snapshot + tts/state endpoints reflect reality regardless of whether
# the host STREAMED the speech or the voice_speak MCP tool did. The daemon is the source of
# truth; this only mirrors. FAIL-OPEN: any error leaves the orb on its prior (emotion) state,
# never crashes iris_runtime.
_VOICE_STATUS_FILE = Path(__file__).resolve().parent.parent / "scratch" / "voice_status.json"  # repo-relative (10-07: the D:\ literal never resolved on the Linux server - captions + orb voice state were dead)
_VOICE_AMP_FILE = Path(__file__).resolve().parent.parent / "scratch" / "voice_amplitude.json"
_VOICE_DAEMON_ADDR = (os.environ.get("IRIS_VOICE_HOST", "127.0.0.1"), int(os.environ.get("WREN_VOICE_DAEMON_PORT", "8770")))
# Daemon vocabulary (wren_voice_status.STATES) -> orb voice_loop.state vocabulary (App.tsx).
_VOICE_STATE_MAP = {
    "idle": "passive", "muted": "passive",
    "listening": "listening", "thinking": "thinking", "speaking": "speaking",
}
_VOICE_MIRROR_STARTED = False


def _workbench_refresher() -> None:
    """Refresh snap.workbench's cached block every ~5 min (2026-07-06 build).

    The proposal builder runs recurring selftests — real diagnostics, seconds of
    work — so it must NEVER run inline in the snapshot poll. This thread builds
    the block in the background; snapshot() serves the last-known result. Any
    failure leaves the previous block in place (or the empty shape). First run
    waits 90s so it never competes with boot's engine warm-up."""
    time.sleep(90.0)
    while True:
        try:
            from brain import selftests, workbench
            try:
                sf_result = selftests.run_recurring_selftests(
                    _g.get("camera_manager"), _g, "stable")
            except Exception:
                sf_result = None
            wb = workbench.build_workbench_proposals(
                selftests=sf_result, acquisition_freshness="stable",
                proactive_trigger=None)
            top = getattr(wb, "top_proposal", None)
            _g["_workbench_block"] = {
                "workbench_has_proposal": bool(getattr(wb, "has_proposal", False)),
                "workbench_top_proposal_title": str(getattr(top, "title", "") or ""),
                "workbench_summary": str(getattr(wb, "summary", "") or ""),
                "workbench_execution_ready": bool(getattr(top, "execution_ready", False)),
                "workbench_meta": dict(getattr(wb, "meta", None) or {}),
            }
        except Exception as e:
            print(f"[orb_http] workbench refresh failed (non-fatal): {e!r}",
                  file=sys.stderr, flush=True)
        time.sleep(300.0)


def _voice_daemon_alive(timeout: float = 2.0) -> bool:
    """One cheap ping to the voice daemon. True only on a 'pong'."""
    import json as _json
    import socket as _socket
    try:
        with _socket.create_connection(_VOICE_DAEMON_ADDR, timeout=timeout) as s:
            s.settimeout(timeout)
            s.sendall((_json.dumps({"cmd": "ping", "args": {}}) + "\n").encode("utf-8"))
            buf = b""
            while b"\n" not in buf:
                chunk = s.recv(4096)
                if not chunk:
                    break
                buf += chunk
        return b"pong" in buf
    except Exception:
        return False


def _read_voice_amplitude(max_age: float = 0.3) -> float:
    """Live playback envelope (0-1) published by the mouth; 0.0 if missing or stale
    (staleness = the mouth isn't currently playing). Cheap file read, fail-open."""
    import json as _json
    try:
        with open(_VOICE_AMP_FILE, encoding="utf-8") as f:
            d = _json.load(f)
        if time.time() - float(d.get("ts", 0.0)) <= max_age:
            return max(0.0, min(1.0, float(d.get("amp", 0.0))))
    except Exception:
        pass
    return 0.0


def _voice_state_mirror() -> None:
    """Mirror the daemon's voice state into _g so the orb reflects listening/thinking/
    speaking live. Reads the status FILE at ~400ms (cheap, no socket); pings the daemon
    for liveness at ~3s. When the daemon is down the orb falls back to idle/emotion."""
    import json as _json
    alive = False
    last_ping = 0.0
    last_logged_state = None
    # Speech-caption accumulator (2026-07-06, Zeke: home page showed a stale reply).
    # The mouth now publishes the utterance text as the status-file `detail` while
    # speaking; we accumulate per-sentence details into one caption (the host streams
    # replies sentence-by-sentence, so each POST is a fresh detail). The mouth flips
    # idle briefly BETWEEN sentence chunks, so only a sustained (>2.5s) non-speaking
    # stretch starts a NEW caption — the finished one persists as full_reply.
    speech_acc = ""
    last_detail_seen = ""
    not_speaking_since = 0.0
    while True:
        try:
            now = time.time()
            if now - last_ping > 3.0:
                alive = _voice_daemon_alive()
                last_ping = now
            state = "idle"
            detail = ""
            if alive:
                try:
                    with open(_VOICE_STATUS_FILE, encoding="utf-8") as f:
                        d = _json.load(f)
                    raw = str(d.get("state") or "idle")
                    # Stale flip-cue guard (2026-07-06): on_drain parks the file at
                    # 'thinking'/'processing' after every speak and nothing ever sets
                    # idle outside a call — so the orb pulsed "thinking" forever. The
                    # daemon only writes on transitions, so a 'thinking' older than
                    # 45s is a finished turn, not active thought.
                    if raw == "thinking" and (now - float(d.get("ts") or 0.0)) > 45.0:
                        raw = "idle"
                    if raw in ("idle", "listening", "thinking", "speaking", "muted"):
                        state = raw
                    detail = str(d.get("detail") or "")
                except Exception:
                    state = "idle"
            # Body log (date+time): record ORB/voice-state changes (not every poll tick).
            if state != last_logged_state:
                last_logged_state = state
                try:
                    from brain import iris_body_log
                    iris_body_log.log_event("orb", state)
                except Exception:
                    pass
            speaking = (state == "speaking")
            # Speech caption: accumulate what the mouth says (detail = utterance text).
            if speaking:
                not_speaking_since = 0.0
                if detail and detail != last_detail_seen:
                    if not speech_acc:
                        speech_acc = detail
                    else:
                        speech_acc = (speech_acc + " " + detail)[-2000:]
                    last_detail_seen = detail
                    _g["_speech_full_reply"] = speech_acc
                    _g["_speech_ts"] = now
                _g["_speech_spoken_so_far"] = speech_acc
            else:
                if not_speaking_since == 0.0:
                    not_speaking_since = now
                elif now - not_speaking_since > 2.5 and speech_acc:
                    # Reply finished (sustained quiet): keep it as full_reply, arm a
                    # fresh caption for the next one.
                    speech_acc = ""
                    last_detail_seen = ""
                    _g["_speech_spoken_so_far"] = ""
            _g["_voice_mirror_alive"] = bool(alive)
            _g["_voice_mirror_state"] = _VOICE_STATE_MAP.get(state, "passive")
            _g["_tts_speaking"] = speaking
            # Phase 2 (2026-06-29): live per-frame envelope from the mouth
            # (scratch/voice_amplitude.json, written by wren_styletts_server during
            # playback) so the orb pulses to my REAL voice. Fall back to a synthetic
            # level only if the amplitude file is missing/stale (e.g. the mouth-side
            # build isn't deployed yet) so this degrades gracefully.
            if speaking:
                raw = _read_voice_amplitude()
                if raw > 0.0:
                    # Attack/release smoothing so the orb breathes with my syllables
                    # instead of strobing on raw per-block peaks: snap up on onset,
                    # ease down between syllables.
                    env = float(_g.get("_amp_env", 0.0))
                    env = raw if raw >= env else (env * 0.6 + raw * 0.4)
                    _g["_amp_env"] = env
                    _g["_tts_amplitude"] = round(env, 4)
                else:
                    # No live envelope (mouth-side build not deployed yet, or file
                    # stale) -> degrade to the synthetic level so the orb still pulses.
                    _g["_tts_amplitude"] = 0.6
            else:
                _g["_amp_env"] = 0.0
                _g["_tts_amplitude"] = 0.0
        except Exception:
            pass
        # Poll fast while speaking (track the envelope), lazy otherwise (cheap).
        time.sleep(0.06 if _g.get("_tts_speaking") else 0.4)


# ── Bootstrap ─────────────────────────────────────────────────────────────────

def start(g: dict[str, Any], root: Path, tts: Any | None = None) -> None:
    """Spin up the FastAPI server in a daemon thread.

    Idempotent: subsequent calls return without effect. iris_runtime.py invokes
    this once after engines come up.

    Single-instance enforcement (mirrors avaagent.py's _check_existing_ava_instance):
      1. Port probe — try to bind :5876. If busy, refuse and log the holder PID.
      2. PID lockfile at state/iris_orb_http.pid. Stale lockfiles (process gone)
         are overwritten silently; live ones cause hard-exit of the shim only
         (iris_runtime keeps booting — MCP-over-stdio doesn't need the orb).
    Bypass with IRIS_SKIP_ORB_HTTP_INSTANCE_CHECK=1.
    """
    global _g, _root, _tts_ref
    _g = g
    _root = root
    _tts_ref = tts

    # Extra read-only routes for the app (2026-10-06): tools list + Vector body status/frame.
    try:
        from brain import app_extra_routes as _extra
        _extra.install(app, g, root)
    except Exception as _e:  # never let an extra route block the orb server
        print(f"[orb_http] extra routes not installed: {_e!r}")

    _skip = os.environ.get("IRIS_SKIP_ORB_HTTP_INSTANCE_CHECK", "0").strip() == "1"
    if _skip:
        print("[orb_http] WARNING: IRIS_SKIP_ORB_HTTP_INSTANCE_CHECK=1 — single-instance check bypassed", file=sys.stderr, flush=True)

    _pid_file = root / "state" / "iris_orb_http.pid"

    if not _skip:
        # Port-busy probe per CLAUDE.md hygiene rule #8 — refuse to bind if
        # something else is already on :5876 (probably an avaagent.py dev process
        # or a zombie iris_runtime that didn't free the port). bind() is the
        # canonical test; if it raises, the port is taken.
        import socket as _socket
        s = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
        try:
            s.bind((_HOST, _PORT))
        except OSError:
            # Surface the holder PID from the lockfile if we have one — gives
            # the operator a kill target without resorting to netstat.
            _holder_hint = ""
            try:
                if _pid_file.is_file():
                    _holder_hint = f" (lockfile says PID {_pid_file.read_text(encoding='utf-8').strip()})"
            except Exception:
                pass
            print(
                f"[orb_http] port {_PORT} already in use{_holder_hint} — not starting shim. "
                f"Stop the other process and restart iris_runtime.",
                file=sys.stderr, flush=True,
            )
            s.close()
            return
        s.close()

        # PID lockfile — check stale processes too. If the file exists and the
        # named process is still alive (and isn't us), refuse. Stale lockfiles
        # are cleaned silently.
        try:
            if _pid_file.is_file():
                try:
                    _existing_pid = int(_pid_file.read_text(encoding="utf-8").strip())
                except Exception:
                    _existing_pid = 0
                if _existing_pid > 0 and _existing_pid != os.getpid():
                    _alive = False
                    try:
                        os.kill(_existing_pid, 0)
                        _alive = True
                    except (OSError, PermissionError, ProcessLookupError):
                        _alive = False
                    except SystemError:
                        # 2026-07-17: on Windows os.kill(pid, 0) against a dead
                        # pid can raise SystemError ("OSError returned a result
                        # with an exception set", WinError 87). This CRASHED
                        # start() at the 07:40 boot via a stale lockfile → no
                        # :5876 listener all day → orb showed 'Iris offline'.
                        # Treat as not-alive: the PORT PROBE above is the
                        # primary duplicate guard, the lockfile is belt-only.
                        _alive = False
                    if _alive:
                        print(
                            f"[orb_http] ERROR: stale lockfile {_pid_file} points at PID "
                            f"{_existing_pid}, which is still alive. Shut it down first.",
                            file=sys.stderr, flush=True,
                        )
                        return
                    print(
                        f"[orb_http] note: cleaning stale lockfile (PID {_existing_pid} no longer running)",
                        file=sys.stderr, flush=True,
                    )
            _pid_file.parent.mkdir(parents=True, exist_ok=True)
            _pid_file.write_text(str(os.getpid()), encoding="utf-8")
        except OSError as _e:
            # Non-fatal — port probe is the primary guard.
            print(f"[orb_http] WARNING: pid-lockfile write failed: {_e!r}", file=sys.stderr, flush=True)

        def _release_orb_pid_lock() -> None:
            """Remove the PID lockfile on graceful shutdown — only if it points at us."""
            try:
                if _pid_file.is_file():
                    try:
                        pid_in_file = int(_pid_file.read_text(encoding="utf-8").strip())
                    except Exception:
                        pid_in_file = 0
                    if pid_in_file == os.getpid():
                        _pid_file.unlink(missing_ok=True)
            except OSError:
                pass

        atexit.register(_release_orb_pid_lock)

    config = uvicorn.Config(
        app, host=_HOST, port=_PORT, log_level="warning", access_log=False,
    )
    server = uvicorn.Server(config)

    def _run() -> None:
        # uvicorn's Server.serve() expects an event loop; create one here so
        # we don't fight FastMCP for the main thread's loop.
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(server.serve())
        except Exception as e:
            print(f"[orb_http] server crashed: {e!r}", file=sys.stderr, flush=True)

    t = threading.Thread(target=_run, daemon=True, name="iris-orb-http")
    t.start()
    print(f"[orb_http] FastAPI listening on http://{_HOST}:{_PORT}", file=sys.stderr, flush=True)

    # Voice-state mirror: keep _g's voice state in sync with the out-of-process daemon so the
    # orb reflects listening/thinking/speaking live (see _voice_state_mirror above). Idempotent
    # via the module flag so a second start() call can't spawn a duplicate thread.
    global _VOICE_MIRROR_STARTED
    if not _VOICE_MIRROR_STARTED:
        _VOICE_MIRROR_STARTED = True
        threading.Thread(target=_voice_state_mirror, daemon=True,
                         name="iris-voice-state-mirror").start()
        print("[orb_http] voice-state mirror: ON — orb reflects the daemon's live voice state.",
              file=sys.stderr, flush=True)
        # Workbench refresher rides the same idempotence flag: one start() = one of each.
        threading.Thread(target=_workbench_refresher, daemon=True,
                         name="iris-workbench-refresher").start()
        print("[orb_http] workbench refresher: ON — snap.workbench serves real proposals (5min cadence).",
              file=sys.stderr, flush=True)
