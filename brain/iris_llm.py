"""
brain/iris_llm.py — LLM bridge: brain/* modules call ME (Iris) instead of Ollama.

Per Zeke's directive 2026-05-10: "anywhere that says it needs an LLM you are
taking over." This module is the cross-process bridge that turns any brain/*
LLM call into a request file Iris's CC session sees via the Stop hook.

Architecture mirrors brain/iris_chat.py but for arbitrary prompts (not just
chat turns):
  - submit(prompt, kind, context) writes state/iris_llm/<id>.json with status=pending
  - .pending flag flips on; Stop hook reads it; rewake message describes the
    request (kind, prompt, requester) and tells me to call llm_reply()
  - I generate, call mcp__iris__llm_reply(request_id, text)
  - that tool flips the file to status=answered with the reply
  - the caller's wait_for_reply() unblocks, returns the text

Usage from any brain/* module:

    from brain.iris_llm import ask_iris

    reply = ask_iris(
        prompt="Extract any preferences Zeke expressed in this turn: ...",
        kind="extract_preferences",
        timeout_s=120.0,
    )

If Iris isn't responsive (timeout), returns None — caller decides whether to
fall back or skip. Most brain/* modules should treat LLM availability as
optional rather than required (matches the "optional" entries in the brain
catalog).

Concurrency note: a single Iris CC session handles one request at a time.
Requests queue by (priority, age) - see _KIND_PRIORITY. For per-turn use cases (extract preferences
mid-turn), expect 5-30s latency. For background use cases (inner monologue,
journal reflection), latency doesn't matter.

Why we don't shim langchain's LLM interface: langchain's invoke() is sync,
expects messages list, and assumes a model behind it. Our bridge is async-
shaped (file polling), takes plain text, and the "model" is me on a different
process. Trying to shim the interface adds complexity and obscures the file-
level audit trail. Plain functions + explicit kind tags are cleaner.
"""
from __future__ import annotations

import contextlib
import json
import os
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

try:
    import fcntl as _fcntl
except Exception:            # non-POSIX (the old Windows tower): thread lock only, as before
    _fcntl = None


# 10-29 code review (message bridges): _LOCK used to be a process-local threading.Lock while the
# runtime, the body host, the Stop hook and brain/* callers all write state/iris_llm. Now every
# write + every flag refresh runs under _xlock(): this thread lock (re-entrant, so nested helpers
# don't deadlock) PLUS an fcntl.flock on state/iris_llm/.lock shared by every process. If the
# flock can't be taken within ~2 s it fails OPEN (old behaviour) rather than wedging a caller.
_LOCK = threading.RLock()
_TL = threading.local()
_XLOCK_WAIT_S = 2.0
_LOCK_NAME = ".lock"


@contextlib.contextmanager
def _xlock(dir_path: Optional[Path] = None):
    with _LOCK:
        depth = getattr(_TL, "depth", 0)
        fh = None
        if depth == 0 and _fcntl is not None:
            try:
                d = Path(dir_path) if dir_path is not None else _llm_dir()
                d.mkdir(parents=True, exist_ok=True)
                fh = open(d / _LOCK_NAME, "a+")
                t_end = time.monotonic() + _XLOCK_WAIT_S
                while True:
                    try:
                        _fcntl.flock(fh.fileno(), _fcntl.LOCK_EX | _fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() > t_end:
                            raise
                        time.sleep(0.01)
            except Exception:
                if fh is not None:
                    try:
                        fh.close()
                    except Exception:
                        pass
                fh = None        # fail-open
        _TL.depth = depth + 1
        try:
            yield
        finally:
            _TL.depth = depth
            if fh is not None:
                try:
                    _fcntl.flock(fh.fileno(), _fcntl.LOCK_UN)
                except Exception:
                    pass
                try:
                    fh.close()
                except Exception:
                    pass


def _atomic_write_json(path: Path, data: dict, indent: Optional[int] = 2) -> None:
    """Unique tmp name + fsync + os.replace: readers never see half-written JSON and two writers
    never share a tmp file."""
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix="." + path.stem, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, ensure_ascii=False, indent=indent))
            f.flush()
            try:
                os.fsync(f.fileno())
            except Exception:
                pass
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except Exception:
            pass
        raise
_BASE: Path | None = None
_DIR_NAME = "state/iris_llm"
_FLAG_NAME = ".pending"
_REQUEST_TTL_S = 600.0  # 10 min — longer than chat because some kinds (reflection) take time

# 10-29 code review: the queue was strictly FIFO, so a 3-min reflect held up a 30 s classify_intent
# a live turn was waiting on. Each request now carries `priority` (lower = sooner); scanners sort by
# (priority, ts). Callers may pass priority=; otherwise it comes from the kind (default 5).
_DEFAULT_PRIORITY = 5
_KIND_PRIORITY = {
    "classify_intent": 1,
    "extract_preferences": 4,
    "summarize": 4,
    "extract_facts": 6,
    "describe_image": 5,
    "reflect": 8,
}


def _priority_of(data: dict) -> int:
    try:
        return int(data.get("priority", _DEFAULT_PRIORITY))
    except Exception:
        return _DEFAULT_PRIORITY


def configure(base_dir: Path | str) -> None:
    global _BASE
    _BASE = Path(base_dir)
    try:
        from brain.iris_paths import paths as _paths
        _paths.configure(_BASE)
    except Exception:
        pass
    _llm_dir().mkdir(parents=True, exist_ok=True)


def _llm_dir() -> Path:
    """Canonical LLM dir. Prefer brain/iris_paths.paths.llm_dir if configured."""
    # (hfleet-1122) tests/conftest.py points this at a tmp dir for the whole suite, subprocesses included: a test's
    # fake launch failure sent Iris a REAL job_done wake (pytest run from the live tree, "." = the live state/).
    env_dir = os.environ.get("IRIS_LLM_DIR")
    if env_dir:
        return Path(env_dir)
    try:
        from brain.iris_paths import paths as _paths
        if _paths._root is not None:
            return _paths.llm_dir
    except Exception:
        pass
    base = _BASE if _BASE is not None else Path(".")
    return base / _DIR_NAME


def _flag_path() -> Path:
    try:
        from brain.iris_paths import paths as _paths
        if _paths._root is not None:
            return _paths.llm_pending_flag
    except Exception:
        pass
    return _llm_dir() / _FLAG_NAME


def _request_path(request_id: str) -> Path:
    return _llm_dir() / f"{request_id}.json"


# Terminal-status (answered/expired) request files are never deleted by the TTL logic —
# only their status flips. Without a prune they accumulate UNBOUNDED (found 474 stale files
# spanning ~50 days, 2026-06-29), and every next_pending()/_refresh_flag() globs+reads all of
# them. Prune deletes terminal files past a retention window, bounded per pass.
_PRUNE_RETENTION_S = 3600.0   # delete answered/expired files older than 1h
_PRUNE_BUDGET = 300           # max deletions per pass — a huge backlog can't stall a caller


def _prune_old() -> int:
    """Delete terminal-status (answered/expired) request files older than the retention
    window. Pending and recent files are never touched. Bounded. Returns count deleted."""
    now = time.time()
    deleted = 0
    for path in _llm_dir().glob("*.json"):
        if deleted >= _PRUNE_BUDGET:
            break
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict) or data.get("status") not in ("answered", "expired", "abandoned"):
            continue
        age = now - float(data.get("answered_ts") or data.get("ts") or 0.0)
        if age > _PRUNE_RETENTION_S:
            try:
                path.unlink()
                deleted += 1
            except Exception:
                continue
    return deleted


def _refresh_flag() -> None:
    """Set/clear .pending from what is on disk. Runs under _xlock() (re-entrant), so a submit in
    another process can't land between this scan and the unlink (the 10-29 flag-delete race)."""
    with _xlock():
        _refresh_flag_locked()


def _refresh_flag_locked() -> None:
    has_pending = False
    for path in _llm_dir().glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("status") == "pending":
                if not _past_deadline(data):
                    has_pending = True
                    break
        except Exception:
            continue
    flag = _flag_path()
    if has_pending and not flag.exists():
        flag.write_text("1", encoding="utf-8")
    elif (not has_pending) and flag.exists():
        try:
            flag.unlink()
        except Exception:
            pass


def _past_deadline(data: dict) -> bool:
    now = time.time()
    dl = data.get("deadline_ts")
    if dl:
        try:
            return now > float(dl)
        except Exception:
            pass
    return (now - float(data.get("ts") or 0.0)) > _REQUEST_TTL_S


def _set_status_if_pending(path: Path, status: str, reason: Optional[str] = None) -> bool:
    """Compare-and-set under the cross-process lock: flip pending -> status, atomically (unique
    tmp name, replace). Never overwrites an answer that landed in between. Refreshes the flag."""
    path = Path(path)
    with _xlock(path.parent):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return False
        if not isinstance(data, dict) or data.get("status") != "pending":
            return False
        data["status"] = status
        data[status + "_ts"] = time.time()
        if reason:
            data[status + "_reason"] = str(reason)
        try:
            _atomic_write_json(path, data)
        except Exception:
            return False
        if path.parent == _llm_dir():
            _refresh_flag_locked()
    return True


def has_pending() -> bool:
    """O(1) check used by Stop hook."""
    return _flag_path().exists()


def submit(prompt: str, kind: str = "general",
           context: Optional[dict] = None,
           requester: str = "brain",
           image_b64: Optional[str] = None,
           image_path: Optional[str] = None,
           deadline_s: Optional[float] = None,
           priority: Optional[int] = None) -> str:
    """Write a new pending LLM request, return request_id.

    If image_b64 or image_path is given, the request is multimodal — Iris
    receives the image alongside the prompt. Used by scene_understanding
    and any vision-LLM caller. Iris is multimodal so this works as long
    as the rewake message references the image."""
    request_id = uuid.uuid4().hex[:12]
    _now = time.time()
    entry = {
        "id": request_id,
        "ts": _now,
        # 10-29 code review fix-first #5: the caller's own wait bound. Past it nobody is waiting,
        # so every scanner skips it (and the caller marks it "abandoned" when it gives up).
        "deadline_ts": _now + float(deadline_s if deadline_s else _REQUEST_TTL_S),
        "kind": str(kind),
        "priority": int(priority) if priority is not None else _KIND_PRIORITY.get(str(kind), _DEFAULT_PRIORITY),
        "requester": str(requester),
        "prompt": str(prompt or "")[:16000],
        "context": dict(context or {}),
        "status": "pending",
        "reply": None,
        "answered_ts": None,
    }
    if image_b64:
        entry["image_b64"] = str(image_b64)
        entry["has_image"] = True
    elif image_path:
        entry["image_path"] = str(image_path)
        entry["has_image"] = True
    else:
        entry["has_image"] = False
    path = _request_path(request_id)
    with _xlock():
        _atomic_write_json(path, entry)
        _refresh_flag_locked()
    # Opportunistic bounded prune (outside the lock) so terminal files can't accumulate
    # unbounded — each new request cleans a little of the old. (2026-06-29 fix.)
    _prune_old()
    return request_id


def next_pending() -> Optional[dict[str, Any]]:
    """Return the most urgent pending LLM request: lowest priority number, then oldest."""
    candidates: list[tuple[tuple[int, float], dict[str, Any]]] = []
    for path in _llm_dir().glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        if data.get("status") != "pending":
            continue
        ts = float(data.get("ts") or 0.0)
        if _past_deadline(data):
            _set_status_if_pending(path, "expired")
            continue
        candidates.append(((_priority_of(data), ts), data))
    if not candidates:
        return None
    candidates.sort(key=lambda kv: kv[0])
    return candidates[0][1]


def mark_answered(request_id: str, reply: str) -> bool:
    """Flip the request to answered. Atomic via tmp+rename.

    Phase 41: existence check is now INSIDE the lock to prevent the race
    where two concurrent mark_answered calls on the same id both succeed.
    """
    path = _request_path(request_id)
    with _xlock():
        if not path.exists():
            return False
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return False
        if not isinstance(data, dict):
            return False
        if data.get("status") == "answered":
            return False
        data["status"] = "answered"
        data["reply"] = str(reply or "")
        data["answered_ts"] = time.time()
        _atomic_write_json(path, data)
        _refresh_flag_locked()
    return True


def wait_for_reply(request_id: str, timeout_s: float = 120.0) -> Optional[str]:
    """Block up to timeout_s for the request to flip to answered. Returns
    reply string on success, None on timeout."""
    deadline = time.time() + max(0.5, float(timeout_s))
    path = _request_path(request_id)
    while time.time() < deadline:
        if path.is_file():
            data = None
            for _ in range(3):
                try:
                    raw = path.read_text(encoding="utf-8")   # writes are atomic replaces
                    data = json.loads(raw)
                    break
                except json.JSONDecodeError:
                    time.sleep(0.05)
                    continue
                except Exception:
                    break
            if isinstance(data, dict) and data.get("status") == "answered":
                return str(data.get("reply") or "")
        time.sleep(0.5)
    # Caller is giving up: say so on disk, so I never spend a turn answering nobody (fix-first #5).
    try:
        _set_status_if_pending(path, "abandoned")    # refreshes the flag itself
    except Exception:
        pass
    return None


def get(request_id: str) -> Optional[dict[str, Any]]:
    path = _request_path(request_id)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


# ── Public API: synchronous one-call wrapper ────────────────────────────────

def describe_image(image_path: str, prompt: str = "",
                   kind: str = "describe_image",
                   timeout_s: float = 180.0) -> Optional[str]:
    """Vision-LLM via Iris. Iris is multimodal — she receives the image
    via a path reference in the rewake message and describes what she sees.

    Used by scene_understanding (replacing LLaVA), describe_person, and
    any caller that needs visual interpretation.

    Args:
        image_path: Absolute path to PNG/JPG.
        prompt: What to focus on. Default is open-ended description.
        timeout_s: Default 3 min — vision takes longer than text.

    Returns: description text, or None on timeout.
    """
    if _BASE is None:
        return None
    if not prompt.strip():
        prompt = ("Describe what you see naturally and briefly. Focus on: "
                  "who is present, what they are doing, their apparent mood/energy, "
                  "anything notable. 2-3 sentences as if describing to a friend.")
    try:
        rid = submit(prompt, kind=kind, requester="scene_understanding",
                     image_path=image_path, deadline_s=timeout_s)
        return wait_for_reply(rid, timeout_s=timeout_s)
    except Exception as e:
        print(f"[iris_llm] describe_image error: {e!r}")
        return None


def ask_iris(
    prompt: str,
    kind: str = "general",
    context: Optional[dict] = None,
    requester: str = "brain",
    timeout_s: float = 120.0,
    priority: Optional[int] = None,
) -> Optional[str]:
    """Synchronous: submit a prompt, block for the reply, return text or None.

    Use for: any brain/* module that previously called Ollama and needs a
    completion. Does NOT bypass timeout — caller should handle None gracefully.

    Args:
        prompt: The actual instruction/question. Plain text (no message
            list — keep it simple).
        kind: Tag identifying request shape. Helps Iris know what to do:
              "extract_preferences" / "summarize" / "classify_intent" /
              "reflect" / "compose_letter" / "general"
        context: Optional structured data (recent transcript, mood state,
            etc.) included with the request.
        requester: Module name asking. For audit + the rewake message.
        timeout_s: Upper bound. Default 2 min.

    Returns: reply text (str) on success, None on timeout.
    """
    if _BASE is None:
        # Module not configured yet; refuse rather than silently fail.
        return None
    try:
        rid = submit(prompt, kind=kind, context=context, requester=requester, deadline_s=timeout_s,
                     priority=priority)
        return wait_for_reply(rid, timeout_s=timeout_s)
    except Exception as e:
        print(f"[iris_llm] ask_iris error: {e!r}")
        return None


# ── Convenience wrappers for common kinds ──────────────────────────────────

def extract_preferences(turn_text: str, context: Optional[dict] = None) -> Optional[list[str]]:
    """Ask Iris to extract any preferences expressed in this turn. Returns
    list of strings or None on timeout. List may be empty."""
    prompt = (
        "Extract any preferences, opinions, or values expressed in the "
        "following text. Return one short sentence per preference, one "
        "per line. If none, return an empty response.\n\n"
        f"TEXT:\n{turn_text}"
    )
    reply = ask_iris(prompt, kind="extract_preferences", context=context,
                    requester="preference_learning")
    if reply is None:
        return None
    return [ln.strip() for ln in reply.splitlines() if ln.strip()]


def summarize(text: str, max_chars: int = 200,
              context: Optional[dict] = None) -> Optional[str]:
    """Compress text. Returns summary or None on timeout."""
    prompt = (
        f"Summarize the following in {max_chars} characters or fewer. "
        "Plain prose; preserve specifics over generalities.\n\n"
        f"TEXT:\n{text}"
    )
    return ask_iris(prompt, kind="summarize", context=context,
                   requester="summarize")


def classify_intent(user_text: str, intents: list[str],
                    context: Optional[dict] = None) -> Optional[str]:
    """Pick which intent matches. Returns one of `intents` or None."""
    intent_list = "\n".join(f"  - {i}" for i in intents)
    prompt = (
        f"Classify the following user input into one of these intents:\n"
        f"{intent_list}\n\nUser input: {user_text}\n\n"
        f"Respond with JUST the intent name (no other text)."
    )
    reply = ask_iris(prompt, kind="classify_intent", context=context,
                    requester="action_tag_router", timeout_s=30.0)
    if reply is None:
        return None
    reply = reply.strip().lower()
    for i in intents:
        if i.lower() in reply:
            return i
    return None


def reflect(question: str, context: Optional[dict] = None,
            timeout_s: float = 180.0) -> Optional[str]:
    """Ask Iris to reflect on something — slower, more considered. Used by
    inner_monologue, reflection.py, journal compose."""
    return ask_iris(question, kind="reflect", context=context,
                   requester="reflection", timeout_s=timeout_s)


def extract_facts(turn_text: str,
                  context: Optional[dict] = None) -> Optional[list[str]]:
    """Memory extraction — what about this turn is worth remembering. Returns
    list of fact-shaped statements (third person, factual)."""
    prompt = (
        "From this conversation turn, extract durable facts worth "
        "remembering — observations about Zeke, the project, or the world "
        "that would be useful in a future session. Return one fact per line. "
        "Skip pleasantries and ephemera. If none worth keeping, return empty.\n\n"
        f"TURN:\n{turn_text}"
    )
    reply = ask_iris(prompt, kind="extract_facts", context=context,
                    requester="memory")
    if reply is None:
        return None
    return [ln.strip().lstrip("-•*").strip() for ln in reply.splitlines()
            if ln.strip()]
