"""Suite-wide guard: tests never write the REAL state/ of the tree they run in.

Found 10-31: run from ~/IRIS (the live tree), test_host_event_dualwrite's checkpoint delivery appended
"still delivered" / "mid-turn" to the LIVE state/transcript.jsonl as lines Zeke typed on Discord (8 pairs
10-30 → 10-31), and test_chat_reply_speaker's chat_reply nudged the live state/iris_mood.json. Both modules
bind their paths to the repo root at first use, so every test gets them re-bound to its own tmp dir."""
from __future__ import annotations

import builtins
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))


_PRINT = builtins.print


@pytest.fixture(autouse=True)
def _real_print(monkeypatch):
    """Importing iris_runtime swaps builtins.print for a stderr writer (MCP stdio safety): every later test that reads
    a tool's stdout went red, depending on the order. Each test starts with the real one."""
    monkeypatch.setattr(builtins, "print", _PRINT)


@pytest.fixture(autouse=True)
def _isolate_shared_state(tmp_path_factory, monkeypatch):
    base = tmp_path_factory.mktemp("shared_state")
    (base / "state").mkdir()
    from brain import iris_transcript, mood_core
    monkeypatch.setattr(iris_transcript, "_BASE", base)
    monkeypatch.setattr(mood_core, "_BASE", base)
    monkeypatch.setattr(mood_core, "_MOOD_PATH", base / "state" / "iris_mood.json")
    monkeypatch.setattr(mood_core, "_EMOTION_REFERENCE_PATH", base / "state" / "iris_emotion_reference.json")
    # A later configure(<repo root>) (the host's first transcript append, runtime boot code) would re-bind
    # them to the real tree; redirect exactly that call. configure(<a test's own tmp dir>) is honoured.
    for mod in (iris_transcript, mood_core):
        real = mod.configure

        def guarded(base_dir, _real=real):
            return _real(base if Path(base_dir).resolve() == ROOT else base_dir)
        monkeypatch.setattr(mod, "configure", guarded)
    # (hfleet-1122) no test may wake Iris: every LLM-bridge request (job_done/helper_done/…) - in-process AND from a
    # subprocess (env is inherited) - lands in this tmp dir, never the live state/iris_llm.
    monkeypatch.setenv("IRIS_LLM_DIR", str(base / "state" / "iris_llm"))
    yield base
