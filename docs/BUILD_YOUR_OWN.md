# Build your own companion from this repo

This guide is for someone building their own AI companion (call it `<your-name>`) who wants to
**copy parts of this repo** rather than run it as-is. Every section stands alone: read the one you need.

The entity in this repo is called **Iris**. Wherever you see `iris_*` (or the older `ava_*` / `wren_*`), read it as
"the entity's". Section 8 is the rename checklist.

> **Platform tags.** 🐧 = Linux only, 🪟 = Windows only, no tag = both (per-module table and macOS notes: §12). Today the live system runs on a Linux
> server (systemd + tmux). The Windows launchers are the older, tower-era path. They are kept and still work on a
> Windows PC, but they get less testing.

**Contents**

0. [Quick start: a minimal companion you can run today](#0-quick-start-a-minimal-companion-you-can-run-today)
1. [Startup chain](#1-startup-chain)
2. [The cognition host: how messages reach the model](#2-the-cognition-host-how-messages-reach-the-model)
3. [Memory, in depth](#3-memory-in-depth)
4. [The orb app + orb HTTP (:5876)](#4-the-orb-app--orb-http-5876)
5. [Over-the-shoulder: watching the live session](#5-over-the-shoulder-watching-the-live-session)
6. [PC-control bridge](#6-pc-control-bridge)
7. [Tools, the MCP server, web, helpers, other sessions](#7-tools-the-mcp-server-web-helpers-other-sessions)
8. [Renaming checklist: make it yours](#8-renaming-checklist-make-it-yours)
9. [Self-checks, health and startup checks](#9-self-checks-health-and-startup-checks-the-extensible-check-system)
10. [Optional subsystems: eyes, ears, mouth, mood, monologue, siblings, Vector, VR, little brain, backups](#10-optional-subsystems-pick-what-you-want)
11. [Gotchas learned the hard way](#11-gotchas-learned-the-hard-way)
12. [Platforms: what runs where, and how to port it](#12-platforms-what-runs-where-and-how-to-port-it)
13. [Tools in depth: the catalogue and the top 30](#13-tools-in-depth-the-catalogue-and-the-top-30) (full list: [TOOLS.md](TOOLS.md))
14. [Who is here: presence, profiles and identity fusion](#14-who-is-here-presence-profiles-and-identity-fusion)
15. [Blender tooling: making pictures and scenes](#15-blender-tooling-making-pictures-and-scenes)

---

## 0. Quick start: a minimal companion you can run today

The smallest useful build is **Claude Code + one MCP server holding memory and time + a [`CLAUDE.md`](../CLAUDE.md)**. The server
below is built from four modules of this repo. It was run against this commit: it remembers, does semantic
recall, and reports time and gaps.

**1. The server** (`companion_mcp.py`, next to a checkout of this repo):

```python
"""companion_mcp.py: a minimal companion MCP server built from IRIS modules (memory + time + transcript)."""
import sys
from pathlib import Path
from mcp.server.fastmcp import FastMCP

IRIS = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()   # a checkout of IRIS (for brain/*)
BASE = Path(__file__).resolve().parent / "base"                    # where state/ and memory/ go
sys.path.insert(0, str(IRIS))
from brain import iris_memory, iris_semantic_memory, iris_time, iris_transcript  # noqa: E402

g = {"BASE_DIR": str(BASE)}
iris_semantic_memory.configure(BASE)
mem = iris_memory.bootstrap_iris_memory(g)
iris_time.bootstrap_iris_time(g)          # starts the 1 Hz heartbeat → base/state/iris_time.json
iris_transcript.configure(BASE)

mcp = FastMCP("companion")

@mcp.tool()
def memory_remember(text: str, tags: list[str] | None = None) -> dict:
    """Save something worth keeping."""
    return {"ok": True, "entry": mem.add(text, tags=tags, source="mcp")}

@mcp.tool()
def memory_search(query: str, k: int = 5) -> dict:
    """Semantic recall (falls back to substring search if chromadb is missing)."""
    hits = iris_semantic_memory.search(query, k=k) or mem.search(query, limit=k)
    return {"ok": True, "results": hits}

@mcp.tool()
def time_check() -> dict:
    """Current time substrate. Call before saying any time or duration."""
    iris_time.mark_session_attached()
    return {"ok": True, "state": iris_time.get_state()}

@mcp.tool()
def time_awareness() -> dict:
    """How long since the last session, and what happened in the gap."""
    return iris_time.time_awareness_report()

if __name__ == "__main__" and "--selftest" not in sys.argv:
    mcp.run()   # stdio; never print() to stdout in an MCP server
```

Dependencies: `pip install mcp chromadb` (chromadb is optional: without it, search falls back to substring).

**2. Register it.** Put a [`.mcp.json`](../.mcp.json) in the folder you run `claude` from:

```json
{ "mcpServers": { "companion": { "type": "stdio",
    "command": "/path/to/venv/bin/python", "args": ["/path/to/companion_mcp.py", "/path/to/IRIS"] } } }
```

**3. Give it a manual.** A [`CLAUDE.md`](../CLAUDE.md) in the same folder, loaded on every session:

```markdown
# You are <your-name>
Read IDENTITY.md (who you are) and USER.md (who I am) at the start of each session.
- Before saying any time, duration or "N minutes ago", call time_check.
- At the start of a session, call time_awareness and tell me how long you were away.
- Save anything worth keeping with memory_remember. Before answering about the past, use memory_search.
- Before a restart, write a handoff note to your memory folder (MEMORY.md links to it).
```

**4. Run** `claude` in that folder. At this point you have persistent memory, a sense of time, and
cross-session notes (Claude Code's own auto-memory, §3.2). From here, add pieces in this order:
**orb chat + Stop hook** (§2.1, §2.4) → **the app** (§4) → **tools registry** (§7.2) → **supervision** (§1, §9)
→ **PC control** (§6) → optional senses (§10).

---

## 1. Startup chain

The big idea: **the model is not a library call. It is a long-running Claude Code process.** Startup gets that
process running with the right tools (MCP), hooks and memory, and restarts it when it dies. Ordinary
supervision (systemd/tmux, or Windows watchdogs) sits around the outside.

### 1.1 🐧 Linux (current)

```mermaid
flowchart TD
  SD["systemd --user<br/>iris-stack.service"] --> TM["tmux session 'iris'"]
  TM --> SUP["scripts/server/iris_supervise.sh MODE<br/>restart loop · restart flag · 5/h cap"]
  SUP -->|runs| GATE["~/iris_start.sh MODE<br/>one-instance gate"]
  GATE -->|opus| V2["start_iris_v2.sh"]
  GATE -->|fable| V2F["start_iris_v2_fable.sh"]
  GATE -->|cli| CLI["start_iris.sh"]
  V2 --> LNX["scripts/server/start_iris_linux.sh<br/>flock · IRIS_MODEL · free :5876"]
  V2F --> LNX
  CLI --> LNXC["scripts/server/start_iris_cli_linux.sh"]
  LNX --> HOST["iris_body_host.py<br/>Agent SDK host"]
  HOST -->|spawns| CC["claude CLI (stream-json)"]
  LNXC -->|exec| CC2["claude CLI (interactive)"]
  CC -->|MCP stdio, from .mcp.json| RT["iris_runtime.py<br/>tools + orb HTTP :5876"]
  CC2 -->|MCP stdio| RT
  WD["iris-watchdog.timer (60 s)<br/>scripts/server/iris_watchdog.py"] -. stale heartbeat .-> FLAG[".tmp/restart_cc.flag"]
  RT -. restart_self tool .-> FLAG
  FLAG -. polled every 2 s .-> SUP
  subgraph own["separate units, own lifecycle (optional)"]
    M["iris-mouth :8769"]
    E["iris-ears :8770"]
    T["integrity / backup / quiet-hours / aging timers"]
  end
```

Files in this diagram: [`iris-stack.service`](../scripts/server/systemd/iris-stack.service) ·
[`iris_supervise.sh`](../scripts/server/iris_supervise.sh) · gate (repo copy)
[`scripts/zorin_launcher/iris_start.sh`](../scripts/zorin_launcher/iris_start.sh) ·
[`start_iris_v2.sh`](../start_iris_v2.sh) · [`start_iris_v2_fable.sh`](../start_iris_v2_fable.sh) ·
[`start_iris.sh`](../start_iris.sh) · [`start_iris_linux.sh`](../scripts/server/start_iris_linux.sh) ·
[`start_iris_cli_linux.sh`](../scripts/server/start_iris_cli_linux.sh) · [`iris_body_host.py`](../iris_body_host.py) ·
[`iris_runtime.py`](../iris_runtime.py) · [`iris_watchdog.py`](../scripts/server/iris_watchdog.py) ·
[systemd units](../scripts/server/systemd/)

| Step | File | What it does | Change it for yours? |
|---|---|---|---|
| Install | [`scripts/server/install_supervision.sh`](../scripts/server/install_supervision.sh) | enables linger and the user units (stack, mouth, ears, timers) and the nightly backup timer (which needs a backup host in `config/private.local.json`) | copy only the units you use and `systemctl --user enable` them by hand |
| Claude config | [`scripts/server/install_claude_config.py`](../scripts/server/install_claude_config.py) | writes Linux [`.mcp.json`](../.mcp.json), `.claude/settings.local.json`, and **merges** the Stop hook (`asyncRewake`) + permission settings into `~/.claude/settings.json` | **yes**: this is the one script that wires hooks + MCP. Run it with your venv python |
| Boot | [`scripts/server/systemd/iris-stack.service`](../scripts/server/systemd/iris-stack.service) | `Type=oneshot`, starts tmux `iris` running the supervisor | rename session/unit |
| Supervise | [`scripts/server/iris_supervise.sh`](../scripts/server/iris_supervise.sh) | loops the gate. Restarts after 30 s, at most `IRIS_MAX_RESTARTS` (5) per hour, then stands down. Polls `.tmp/restart_cc.flag` every 2 s and, when it appears, stops the launcher's whole process tree and restarts it. Gate exit codes 4–7/10 stop the loop | keep as-is |
| Gate | `~/iris_start.sh` (repo copy in [`scripts/zorin_launcher/`](../scripts/zorin_launcher/)) | refuses to start if another copy of the entity is alive elsewhere (heartbeat file / ping), then execs the launcher for the mode inside tmux | **replace it**: the full gate only matters if your entity can live on two machines. The supervisor calls `~/iris_start.sh`, and the launcher refuses to start unless `IRIS_START_GATE` is set, so a one-machine build needs only the 3-line gate below |
| Launch | [`scripts/server/start_iris_linux.sh`](../scripts/server/start_iris_linux.sh) | flock on `.tmp/launcher.lock` (exit 10 if already running). Sets `IRIS_MODEL`, sources `~/.config/iris/stack.env`, sets `IRIS_CLI_PATH`. Kills stale runtime/host/claude, frees :5876, runs [`iris_body_host.py`](../iris_body_host.py) | set your model, python (`IRIS_PYTHON`) and paths |
| CLI mode | [`scripts/server/start_iris_cli_linux.sh`](../scripts/server/start_iris_cli_linux.sh) | same gate + lock, then `exec claude --model … --channels … -- "<first message>"`. The first message comes from the git-ignored `scripts/iris_cold_wake_msg.local.txt` | write your own first message |
| Watchdog | [`scripts/server/iris_watchdog.py`](../scripts/server/iris_watchdog.py) + [`iris-watchdog.timer`](../scripts/server/iris-watchdog.timer) | every 60 s: a stale runtime heartbeat → touch the restart flag. Sends alerts when the entity is down and writes `state/health/now.json` | optional |

Minimal one-machine gate (`~/iris_start.sh`, `chmod +x`):

```bash
#!/usr/bin/env bash
export IRIS_START_GATE=single
case "${1:-opus}" in fable) exec ~/IRIS/start_iris_v2_fable.sh ;; cli) exec ~/IRIS/start_iris.sh ;; *) exec ~/IRIS/start_iris_v2.sh ;; esac
```

**Restarts.** The MCP tool `restart_self` (in [`iris_runtime.py`](../iris_runtime.py)) writes `.tmp/restart_cc.flag`, and the
supervisor does the rest. Have the model save a handoff note *before* it restarts itself (§3.2).

### 1.2 🪟 Windows (tower-era, still present)

| File | What it starts |
|---|---|
| [`start_iris.bat`](../start_iris.bat) | **CLI mode.** [`scripts/voice_watchdog.py`](../scripts/voice_watchdog.py) (mouth+ears keeper) → [`start_postoffice_stack.bat`](../start_postoffice_stack.bat) → [`scripts/iris_cold_wake.py`](../scripts/iris_cold_wake.py), which spawns `claude` in a pseudo-terminal (pywinpty), presses Enter through the channel prompts and sends the first message |
| [`start_iris_v2.bat`](../start_iris_v2.bat) / [`start_iris_v2_fable.bat`](../start_iris_v2_fable.bat) | **Agent SDK mode.** Self-elevates (UAC), pins `IRIS_MODEL`, runs [`scripts/launcher_claim_ownership.py`](../scripts/launcher_claim_ownership.py) (exit ≥10 = another healthy instance already owns cognition). Kills stale processes and frees ports 5876/8769/8770. Starts the voice watchdog, [`scripts/iris_runtime_watchdog.py`](../scripts/iris_runtime_watchdog.py), the post-office, then the orb app `apps/ava-control/src-tauri/target/release/iris-control.exe` once :5876 answers. Finally runs [`iris_body_host.py`](../iris_body_host.py) in the foreground. (It also starts the robot-body services, which you can delete.) |
| [`start_iris_test.bat`](../start_iris_test.bat) | CLI mode with `IRIS_TEST_MODE=1`, for automated restart tests |
| [`body_on.bat`](../body_on.bat) → `scripts/body_switch.ps1 on` | idempotent "start whatever is down" (runtime/orb, post-office) |
| [`scripts/iris_watchdog.ps1`](../scripts/iris_watchdog.ps1), `ensure_watchdog.ps1`, `iris_keepalive.ps1` | the Windows restart-flag poller and its keep-alives (Task Scheduler) |

### 1.3 Startup environment that matters

`IRIS_MODEL` (model id) · `IRIS_CLI_PATH` (which `claude` binary) · `IRIS_PYTHON` (venv) · `IRIS_START_GATE` /
`IRIS_ROLE` (`live` or `staging`; staging touches nothing outside the box) · `IRIS_MAX_RESTARTS` · `MCP_TIMEOUT` /
`MCP_TOOL_TIMEOUT` (set by the host because [`iris_runtime.py`](../iris_runtime.py) takes 20–60 s to import) · `IRIS_MEMORY_DIR`
(override the notes folder, §3.2).

---

## 2. The cognition host: how messages reach the model

There are two ways to host the model. Both read the **same request files on disk**, so every input source
(orb chat, LLM bridge, sibling letters) works with either.

### 2.1 Mode A: plain Claude Code CLI + Stop hook (simplest to copy)

You run `claude` in the repo. Between turns the CLI is idle, so something has to wake it when a message
arrives. That is the **Stop hook**, [`scripts/voice_stop_hook.py`](../scripts/voice_stop_hook.py):

- It is registered in `~/.claude/settings.json` as a `Stop` hook with `"asyncRewake": true`
  ([`install_claude_config.py`](../scripts/server/install_claude_config.py) writes it).
- When a turn ends, it looks for pending work: orb chat (`state/iris_chat/*.json` with `status=pending`), LLM-bridge
  requests (`state/iris_llm/*.json`), sibling letters (`state/iris_sibling/inbox/`) and escalations.
- If it finds work, it **prints the wake text to stdout and exits with code 2**, and Claude Code feeds that text
  back to the model as a new turn. Several pending items are batched into one wake. A time block from
  `state/iris_time.json` is appended so the model knows the current time.
- It checks the runtime's `GET :5876/api/v1/health` first. If the runtime is down, it leaves everything pending.
- `_claim_chat()` takes a lease so two deliverers can't hand the same chat to the model twice.

Copy this if you want the smallest working loop: CLI + MCP server + Stop hook.

### 2.2 Mode B: the Agent SDK body host (what runs today)

[`iris_body_host.py`](../iris_body_host.py) keeps **one persistent `ClaudeSDKClient`** (Python `claude_agent_sdk`, which runs the
Claude Code CLI as a subprocess in stream-json mode).

- **Options** (`main()`, `ClaudeAgentOptions`): `permission_mode="bypassPermissions"`, `cwd` = repo root,
  `setting_sources=["user","project","local"]` (so it loads [`.mcp.json`](../.mcp.json), plugins and [`CLAUDE.md`](../CLAUDE.md) exactly as the
  CLI would), `model` = `$IRIS_MODEL`, `cli_path` = `$IRIS_CLI_PATH`, plus its own hooks.
- **One priority queue** for every input (`_SOURCE_PRIORITY`): voice/terminal 1 · orb/lookup/VR 2 ·
  Discord/relay 3 · perception 4 · letter 5 · LLM nudge 6.
- **Producers**, each run under `_supervised()` (restarted with back-off if it crashes): `terminal_reader`
  (stdin `you>` prompt), `orb_reader` (orb chat files), `discord_poller` (Discord REST, every 3 s), `letters_poller`,
  `voice_reader`, `perception_reader`, `llm_pending_poller`, `lookup_reader`, `vr_heard_reader`.
- **Consumer:** take the highest-priority item, `await client.query(prompt)`, stream the reply text. Replies go
  out through tools: `chat_reply` for orb chat, the Discord plugin's reply tool for Discord, and speech is streamed
  to TTS sentence by sentence.
- **Mid-turn inbox** (`_inbox_post_tool_hook`, a PostToolUse hook): input that arrives during a long turn is
  offered to the model at the next tool boundary (now / after / defer), so a DM isn't stuck behind a 10-minute job.
- **Untrusted senders** are enqueued as `relay`, a talk-only turn, and a pre-tool hook fails closed for them.

```mermaid
sequenceDiagram
  autonumber
  participant U as User (orb / Discord / voice / tmux)
  participant D as state/ request files
  participant H as iris_body_host.py
  participant C as claude (the model)
  participant R as iris_runtime.py (MCP)
  U->>D: orb chat → POST /api/v1/chat → state/iris_chat/{id}.json
  U->>H: Discord poll · ears daemon · terminal "you>"
  D->>H: orb_reader / llm_pending_poller pick it up
  H->>H: priority queue (voice 1 … llm 6)
  H->>C: client.query(prompt + source tag)
  loop the turn
    C->>R: tool calls (memory_search, time_check, web_fetch, …)
    R-->>C: results
    H-->>C: PostToolUse hook offers anything new that arrived (now/after/defer)
  end
  C->>R: chat_reply / llm_reply  (or Discord reply tool)
  R->>D: mark answered + append state/transcript.jsonl
  D-->>U: the HTTP long-poll returns · the orb shows it
  C-->>H: streamed text → TTS mouth, sentence by sentence (voice turns)
```

**Pick B** when you need several input channels, priorities and streaming speech. **Pick A** for a
terminal-first assistant.

### 2.3 The LLM bridge: background code asking the model a question

[`brain/iris_llm.py`](../brain/iris_llm.py) lets any Python module call the model as if it were a function:

```
ask_iris(prompt, kind=..., timeout_s=120)
  └─ submit()  → writes state/iris_llm/<12-hex>.json  {id, prompt, kind, priority, deadline_ts, status:"pending", ...}
                 (atomic write under a flock; refreshes state/iris_llm/.pending)
  └─ wait_for_reply() polls the file every 0.5 s → returns the reply text, or None on timeout (marks it abandoned)

the model sees it  ← Stop hook (mode A) or llm_pending_poller in the host (mode B, every 10 s while idle)
the model answers  → MCP tool llm_reply(id, text)  → iris_llm.mark_answered() → status "answered"
```

Callers must treat the model as **optional**: `None` means "busy, fall back". Requests expire after 600 s. Helper
"I'm done" notices (§7.4) use the same path. Wrappers: `describe_image`, `classify_intent`, `reflect`.

### 2.4 Orb chat

`POST /api/v1/chat` ([`brain/orb_http.py`](../brain/orb_http.py)) → `brain/iris_chat.submit()` → `state/iris_chat/{id}.json` → delivered
by the Stop hook or the host's `orb_reader` → the model calls the `chat_reply` tool → the HTTP request (which
long-polls up to 60 s) returns the reply. Both sides are appended to `state/transcript.jsonl`.

### 2.5 Discord (optional)

- Mode A: the official Discord **plugin channel** (`--channels plugin:discord@claude-plugins-official`) puts DMs
  into the session. The Stop hook has a safety net that forwards the last reply if the model forgot to call the
  reply tool.
- Mode B: `discord_poller` reads the DM channel over REST, because SDK sessions don't get channel notifications.
  The bot token and owner ids live in git-ignored config. Never in tracked files.

### 2.6 SDK host vs plain CLI: startup, message paths, pros and cons

Both modes run the same `claude` binary with the same [`CLAUDE.md`](../CLAUDE.md), [`.mcp.json`](../.mcp.json) and user settings. The difference
is **who drives it**: in mode A a human-style interactive session is woken by a hook, and in mode B a Python
program owns the session and feeds it a queue. On the Linux server mode B (`opus`) is what runs today. Mode A
(`cli`) is the fallback, one word away in the same supervisor.

**Startup, step by step (Linux).** Steps 1–3 are shared (§1.1).

| # | Mode A: CLI (`iris_supervise.sh cli`) | Mode B: SDK host (`iris_supervise.sh opus`) |
|---|---|---|
| 1 | `iris-stack.service` → tmux `iris` → [`iris_supervise.sh`](../scripts/server/iris_supervise.sh) | same |
| 2 | gate `~/iris_start.sh` sets `IRIS_START_GATE`, then [`stack_launch.sh`](../scripts/server/stack_launch.sh) picks the launcher | same |
| 3 | [`start_iris.sh`](../start_iris.sh) → [`start_iris_cli_linux.sh`](../scripts/server/start_iris_cli_linux.sh) | [`start_iris_v2.sh`](../start_iris_v2.sh) → [`start_iris_linux.sh`](../scripts/server/start_iris_linux.sh) `opus` |
| 4 | refuses without the gate var, `flock .tmp/launcher.lock`, kills a stale `iris_runtime.py`, frees :5876 | same lock and clean-up, plus stale host / orphaned SDK `claude` processes; sets `IRIS_MODEL`, sources `~/.config/iris/stack.env`, sets `IRIS_CLI_PATH` |
| 5 | reads the first message from the git-ignored `scripts/iris_cold_wake_msg.local.txt` (or a default) | runs [`iris_body_host.py`](../iris_body_host.py) as a waited child, with a trap that kills the whole tree on exit |
| 6 | `exec claude --model … --dangerously-skip-permissions --dangerously-load-development-channels server:iris --channels plugin:discord@claude-plugins-official server:iris -- "$MSG"`; a background `tmux send-keys Enter` ×2 accepts the two dev-channel prompts | `ClaudeSDKClient(ClaudeAgentOptions(permission_mode="bypassPermissions", cwd=repo, setting_sources=["user","project","local"], system_prompt=…, model=$IRIS_MODEL, cli_path=$IRIS_CLI_PATH, include_partial_messages=True, hooks=…))` (`main()`); the SDK spawns `claude` in stream-json mode |
| 7 | `claude` starts `iris_runtime.py` from `.mcp.json` (stdio) | same; the host raises `MCP_TIMEOUT` to 120 s and keeps calling `reconnect_mcp_server("iris")` until the server is attached |
| 8 | the session sits at its TUI prompt; the Stop hook wakes it | the host starts its producers and consumer (§2.2) and waits for the mouth |

Neither mode resumes the previous conversation (`--continue`/`--resume` are not used). Continuity comes from the
memory notes (§3.2), so every restart is a cold read of CORE + the handoff note.

**Windows** (§1.2): mode A is [`start_iris.bat`](../start_iris.bat) → [`scripts/iris_cold_wake.py`](../scripts/iris_cold_wake.py), which runs
`claude` inside a pseudo-terminal (pywinpty) and answers the same prompts. Note that it passes **no `--model`**, so it
uses whatever `/model` last saved. Mode B is [`start_iris_v2.bat`](../start_iris_v2.bat): UAC self-elevation, model pin, ownership mutex,
then `iris_body_host.py` in the foreground.

**How things reach the model**

| | Mode A: CLI | Mode B: SDK host |
|---|---|---|
| A new message | Stop hook ([`voice_stop_hook.py`](../scripts/voice_stop_hook.py), `asyncRewake`) prints the batched wake text and exits 2 when a turn ends | producer → `asyncio.PriorityQueue` → `await client.query(prompt)` |
| Background code (`ask_iris`) | only when a turn **ends**; an idle session never sees it | `llm_pending_poller` nudges an idle session every 10 s |
| Something new arrives mid-turn | waits until the turn ends | PostToolUse hook offers it at the next tool boundary (now / after / defer) |
| Discord | plugin channel tags, live in the session | REST poller (the SDK host does not receive channel notifications); unacknowledged DMs are re-queued after a restart |
| Hooks | JSON in `~/.claude/settings.json` (written by [`install_claude_config.py`](../scripts/server/install_claude_config.py)) | the same settings hooks **plus** Python `HookMatcher` hooks in code (mid-turn inbox, talk-only gate for guests) |
| Speech out | the hook POSTs the **finished** reply to TTS when a voice session is on, or the model calls `voice_speak` | partial text is streamed, cut into sentences and spoken while the model is still writing; only voice-sourced turns auto-speak |
| A human at the keyboard | the full Claude Code TUI in tmux | a `you>` line reader (only when the host has a terminal) |

The Stop hook still fires in mode B (user settings are loaded), so the host claims orb chats to stop the two
paths delivering the same message twice.

**Pros and cons**

| | Mode A: CLI + Stop hook | Mode B: Agent SDK host |
|---|---|---|
| **Pros** | smallest moving part: one hook script; the interactive TUI (slash commands, `/model`, approvals if you want them); Discord works through the official plugin unchanged; fewer things to break | one queue with priorities for every input; streamed speech (the first sentence plays while the rest is written); mid-turn inbox; idle sessions still answer background code; per-turn trust gates in code; model and CLI path pinned by env |
| **Cons** | idle = deaf to `ask_iris` callers until a turn ends; no priorities (a voice line waits behind a long job); speech only after the whole reply; the dev-channel prompts need scripted Enter presses; on Windows no model pin | ~4,500 lines of host to own; you re-implement channels the CLI gives for free (Discord REST polling); stream-consumer and turn-wedge watchdogs needed (the host exits so the supervisor restarts it); needs a CLI version the SDK can drive (`IRIS_CLI_PATH` when the bundled one is too old for the model) |
| **Pick it when** | a terminal-first or chat-only companion, or while you are still building | voice in and out, several channels, and background code that must reach the model at any time |

Sources: the design note [`docs/IRIS_AGENT_SDK_MIGRATION_DESIGN.md`](IRIS_AGENT_SDK_MIGRATION_DESIGN.md) ("the CLI won't expose its token stream"), the host's
`llm_pending_poller` and `_inbox_post_tool_hook`, and `git log -- iris_body_host.py` (mid-turn inbox, guest gate,
stream-consumer exit).

## 3. Memory, in depth

Memory is the part most worth copying. It is several layers. Each one has one job, and they are wired so that
nothing has to be loaded all at once.

### 3.1 The layers

| # | Layer | Where it lives | Written by | Read by | Format |
|---|---|---|---|---|---|
| L1 | **Claude Code auto-memory (the notes cascade)** | `~/.claude/projects/<encoded-repo-path>/memory/` (outside the repo) | the model itself, with Write/Edit, during a session | Claude Code (auto-loads `MEMORY.md` at session start); the model on demand | Markdown notes with frontmatter |
| L2 | **Identity files** | [`ava_core/IDENTITY.md`](../ava_core/IDENTITY.md), [`SOUL.md`](../ava_core/SOUL.md), [`USER.md`](../ava_core/USER.md) (+ git-ignored `*.local.md` halves) | you (and the model, rarely) | the model at boot ([`CLAUDE.md`](../CLAUDE.md) tells it to); [`brain/identity_loader.py`](../brain/identity_loader.py) | Markdown |
| L3 | **Canonical memory log** | `state/iris_memory.jsonl` | [`brain/iris_memory.py`](../brain/iris_memory.py) (`IrisMemory.add`), MCP tool `memory_remember`, scene captions, inner monologue | `memory_search`, the orb's memory tab, decay script | JSONL, one entry per line |
| L4 | **Semantic index** | `memory/chroma/` (collection `iris_memories`) | write-through from L3 (`iris_semantic_memory.upsert` / `delete`) + `reconcile_from_jsonl()` at boot | MCP tool `memory_search` | ChromaDB, bundled all-MiniLM-L6-v2 ONNX on CPU |
| L5 | **Human-shaped dynamics** | `state/iris_working_memory.json` + episode files | [`brain/iris_human_memory.py`](../brain/iris_human_memory.py) (working-memory ring, revisit/reconsolidation, decay maths) | [`scripts/memory_decay.py`](../scripts/memory_decay.py), recall ranking | JSON / JSONL |
| L6 | **Transcript** | `state/transcript.jsonl` | [`brain/iris_transcript.py`](../brain/iris_transcript.py) `append()` from both voice and orb chat | orb history view (`recent(n)`), time awareness | JSONL `{role, source, modality, content, ts}` |
| L7 | **Journal** | `state/journal.jsonl` | [`brain/journal.py`](../brain/journal.py), MCP tool `journal_write` | the model, on demand | JSONL |
| L8 | **Scene memory** (camera diary) | `state/scene_memory/keyframes.jsonl` + small JPEGs | [`brain/scene_memory.py`](../brain/scene_memory.py) (keyframe when the room changes, or hourly) | `memory_search` (captions are also pushed into L3 with category `scene`) | JSONL + JPEG |
| L9 | **Temporal substrate** | `state/iris_time.json` | [`brain/iris_time.py`](../brain/iris_time.py) 1 Hz heartbeat thread | MCP tools `time_check`, `time_awareness` | JSON |
| L10 | **Profiles** | `profiles/` (git-ignored) | the model | the model on demand ("open the card first") | Markdown hub cards with `[[links]]` |

```mermaid
flowchart LR
  subgraph session["Claude session (the model)"]
    M["model"]
  end
  subgraph cc["Claude Code auto-memory (outside the repo)"]
    CORE["MEMORY.md (CORE)<br/>auto-loaded"]
    HO["handoff_*.md"]
    HUB["hub_*.md"] --> NOTE["notes *.md"]
  end
  subgraph rt["iris_runtime.py + brain/*"]
    MR["memory_remember"] --> IM["IrisMemory.add<br/>brain/iris_memory.py"]
    MS["memory_search"] --> SEM["brain/iris_semantic_memory.py"]
    TC["time_check / time_awareness"] --> TIME["brain/iris_time.py<br/>1 Hz heartbeat"]
    SCN["brain/scene_memory.py"] -->|caption via LLM bridge| IM
    TR["brain/iris_transcript.py"]
  end
  IM --> JL[("state/iris_memory.jsonl<br/>CANONICAL")]
  IM -->|write-through upsert| CH[("memory/chroma<br/>semantic index")]
  JL -. reconcile at boot .-> CH
  SEM --> CH
  TIME --> TJ[("state/iris_time.json")]
  TR --> TX[("state/transcript.jsonl")]
  DEC["scripts/memory_decay.py"] -->|archive stale| JL
  M -->|Write/Edit| CORE
  M -->|Write/Edit| HO
  M -->|reads on demand| HUB
  M -->|MCP| MR
  M -->|MCP| MS
  M -->|MCP| TC
  CORE -->|session start| M
```

L3, L4, L6 and L9 are plain Python with no LLM in them. You can lift them as they are.

### 3.2 L1: the notes cascade (how the model remembers across sessions)

This layer uses a stock Claude Code feature, not code in this repo. Claude Code keeps one memory folder per
project path. The path is encoded by turning every non-alphanumeric character into `-`. `/home/me/companion`
becomes `~/.claude/projects/-home-me-companion/memory/`. [`brain/iris_paths.py`](../brain/iris_paths.py) (`paths.memory_dir`) computes the
same name, and `IRIS_MEMORY_DIR` overrides it.

The folder is organized as a **cascade**. You load a layer only when you need it:

```
CLAUDE.md (repo, always loaded)         → the map: where everything is, the rules that must gate output
  └─ MEMORY.md (memory dir, auto-loaded) → CORE: current state + one line per standing rule, links down
       ├─ handoff_YYYY-MM-DD_*.md        → "READ FIRST" after a restart: what was in flight
       ├─ hub_<topic>.md                 → topic hubs (voice, ops, memory system, ...), each routes to notes
       │    └─ <note>.md                 → one fact / rule / incident per file, frontmatter + [[wikilinks]]
       └─ index_archive.md               → flat index of every note (for the long tail)
```

Rules that keep it working (learned the hard way):

- **Keep `MEMORY.md` small.** It loads on every session, so it is a budget. Here it is capped near 24 KB,
  measured in bytes. Move detail down into notes, and keep one line plus a link in CORE.
- **Lean load.** At boot, read CORE plus the handoff it marks READ FIRST, and nothing else. Pull other notes when
  a topic comes up. (Loading the whole corpus once filled the context window.)
- **A rule that must change output belongs in [`CLAUDE.md`](../CLAUDE.md) or CORE, not only in a note.** Notes don't fire by
  themselves. The wall-clock rule had to move up into [`CLAUDE.md`](../CLAUDE.md) before the model obeyed it.
- **Handoffs before restarts.** Before any restart the model writes `handoff_<date>_<context>.md` and links it
  from CORE. After the restart it reads the handoff first. This is the only bridge across a restart.
- **Integrity sweeps.** [`scripts/index_sweep.py`](../scripts/index_sweep.py) checks both directions: every note is linked from an index, and
  every link resolves. ⚠ Its `MEMORY_DIR` is hardcoded to an old Windows path, so edit it before you use it.

### 3.3 L3 + L4: the JSONL log and its semantic mirror

```
memory_remember(text, tags)          (MCP tool, iris_runtime.py)
   └─ IrisMemory.add()               (brain/iris_memory.py)
        ├─ _jsonl_store.append_jsonl → state/iris_memory.jsonl   ← canonical, durable
        └─ iris_semantic_memory.upsert(entry) → memory/chroma/   ← search index (write-through)

memory_search(query, k)              (MCP tool)
   └─ iris_semantic_memory.search()  → Chroma similarity, blended with importance → rows from the JSONL
```

- **The JSONL is the truth and Chroma is only an index.** At boot, `reconcile_from_jsonl()` backfills entries
  that are missing from Chroma and deletes ids that no longer exist in the JSONL. If you lose `memory/chroma/`,
  it rebuilds from the JSONL.
- [`brain/_jsonl_store.py`](../brain/_jsonl_store.py) is the shared writer: a flock'd sidecar lock, fsync'd appends, line-tolerant decoding,
  and atomic `mkstemp` + `os.replace` rewrites. Use it for any JSONL that two processes touch.
- Embeddings use Chroma's bundled MiniLM ONNX on the CPU: no API key, no Ollama, about 80 MB cached under
  `~/.cache/chroma/`.
- Decay: [`scripts/memory_decay.py`](../scripts/memory_decay.py) is a dry run by default. With `--commit` it moves low-importance, old,
  non-`permanent` entries to `state/iris_memory_archive.jsonl`, under the same lock.
- The orb reads the same store through `GET /api/v1/memory/mem0`, `POST /api/v1/memory/mem0/search` and
  `DELETE /api/v1/memory/mem0/{id}` (served by [`brain/orb_http.py`](../brain/orb_http.py)).

### 3.4 L9: temporal memory (knowing what time it is, and how long it has been)

A language model has no clock. It will make up a confident elapsed time. [`brain/iris_time.py`](../brain/iris_time.py) gives the body a
clock that keeps running whether or not a session is attached:

- A **1 Hz heartbeat thread** (`start_tick_thread`) rewrites `state/iris_time.json` every second:
  `tick_count`, `last_tick_ts`, `process_started_ts`, `last_session_attached_ts`, `longest_gap_s`, uptime.
- **Session attach.** Every MCP tool call runs `iris_time.mark_session_attached()`, which records the gap since
  the last attached session.
- **Gap honesty.** `time_awareness_report()` tells two cases apart. If the runtime stayed up while no session was
  attached, ticks continued and "the night happened". If the runtime was down too, there were no ticks, so it was
  a real gap. It also counts what happened in the gap: new memories, transcript turns and inner thoughts, read
  from the JSONL files above.
- **MCP tools:** `time_check` is a cheap read with no side effects. `time_awareness` is the full report, and calling
  it counts as a session attach.
- **The wall-clock rule** (in [`CLAUDE.md`](../CLAUDE.md)) makes the model call `time_check` before it writes any time,
  duration or "N minutes ago". Its own sense of elapsed time is unreliable, and so are timestamps quoted in old
  messages. Copy this rule along with the code. The code is useless if the model doesn't ask it.

### 3.5 How the layers intertwine

| Moment | What happens |
|---|---|
| **Runtime boot** ([`iris_runtime.py`](../iris_runtime.py) → [`brain/iris_bootstrap.py`](../brain/iris_bootstrap.py)) | memory bootstrapped, Chroma reconciled against the JSONL, time heartbeat started, scene memory thread started (if a camera exists) |
| **Session start** | Claude Code auto-loads [`CLAUDE.md`](../CLAUDE.md) + `MEMORY.md`. The model reads the READ-FIRST handoff and identity files, and nothing more |
| **During a turn** | `memory_search` for recall (L4 → L3 rows); `memory_remember` to save (L3 + L4); voice/chat append to the transcript (L6); every tool call stamps session attach (L9) |
| **In the background** | scene keyframes get a caption from the model through the LLM bridge (`iris_llm.describe_image`), and the caption is written into L3; inner monologue writes thoughts; decay archives stale entries |
| **Before a restart** | the model writes a handoff note + updates `MEMORY.md` (L1) |
| **After a restart** | `time_awareness` says how long it was away; the handoff says what it was doing |

To lift memory into your own project, copy [`brain/_jsonl_store.py`](../brain/_jsonl_store.py), [`brain/iris_memory.py`](../brain/iris_memory.py),
[`brain/iris_semantic_memory.py`](../brain/iris_semantic_memory.py), [`brain/iris_time.py`](../brain/iris_time.py), [`brain/iris_transcript.py`](../brain/iris_transcript.py) and [`brain/iris_paths.py`](../brain/iris_paths.py). Then
expose `memory_remember`, `memory_search`, `time_check` and `time_awareness` as MCP tools (copy those four
functions out of [`iris_runtime.py`](../iris_runtime.py)), and copy the cascade rules from [`CLAUDE.md`](../CLAUDE.md). Dependencies: `chromadb`
(optional, since search degrades to substring without it) and the standard library.

---

## 4. The orb app + orb HTTP (:5876)

```mermaid
flowchart LR
  subgraph pc["Desktop PC"]
    APP["apps/ava-control (Tauri 2)<br/>React tabs + three.js orb"]
    SINK["scripts/audio_sink.py :8775<br/>(spawned by the app, optional)"]
  end
  subgraph srv["Runtime process: iris_runtime.py"]
    OH["brain/orb_http.py<br/>FastAPI :5876"]
    XR["brain/app_extra_routes.py<br/>jarvis + guide routes"]
    ENG["brain/* engines<br/>mood · memory · camera · voice state"]
  end
  APP -->|"GET /api/v1/snapshot (poll)"| OH
  APP -->|"POST /api/v1/chat (long-poll)"| OH
  APP -->|"/api/v1/memory/mem0*"| OH
  APP -->|WS /ws| OH
  APP -->|"Tauri invoke: server_open, desk_*"| APP
  OH --> ENG
  OH --> XR
  MOUTH["mouth :8769"] -->|audio stream| SINK
```

### 4.1 Server side: [`brain/orb_http.py`](../brain/orb_http.py)

- FastAPI + uvicorn in a daemon thread **inside the MCP server process** ([`iris_runtime.py`](../iris_runtime.py) calls
  `brain.orb_http.start()` during boot). Port `_PORT = 5876`. It binds `IRIS_ORB_BIND`, which defaults to
  `127.0.0.1`. Set it to a LAN address only if the app runs on a different machine.
- About 70 routes. The ones to know:

| Route | What it is for |
|---|---|
| `GET /api/v1/health` | liveness (the Stop hook checks it) |
| `GET /api/v1/snapshot` | one blob of state the app polls: mood, voice state, attention, etc. |
| `POST /api/v1/chat` · `GET /api/v1/chat/history` | chat with the model (§2.4) · recent transcript |
| `GET/POST/DELETE /api/v1/memory/mem0…` | browse, search and delete the memory log (§3.3) |
| `GET /api/v1/voice/live_partial` | live words while the user is speaking |
| `GET /api/v1/camera/mjpeg`, `/api/v1/vision/latest_frame` | camera (skip if you have no eyes) |
| `/api/v1/journal/*`, `/api/v1/identity/*`, `/api/v1/plans`, `/api/v1/tools`, `/api/v1/brain/graph` | the other tabs |
| `WS /ws` | push channel |

- Extra routes are mounted by [`brain/app_extra_routes.py`](../brain/app_extra_routes.py) `install()` ([`app_jarvis_routes.py`](../brain/app_jarvis_routes.py) = PC volume/media,
  weather, reminders, bridge status; [`app_guide_routes.py`](../brain/app_guide_routes.py)).
- **Auth.** There is a bearer-token middleware with `IRIS_ORB_TOKEN_MODE` = `off | log | enforce`
  ([`scripts/server/orb_token.sh`](../scripts/server/orb_token.sh) makes the token), and state-changing routes check the request Origin. If you bind
  beyond localhost, use `enforce`.

### 4.2 Client side: [`apps/ava-control/`](../apps/ava-control/) (the "orb")

- **Stack:** Tauri 2 (Rust shell in `src-tauri/`) + React 18 + Vite 5 + TypeScript + three.js (the animated 3D
  orb, [`src/OrbCanvas.tsx`](../apps/ava-control/src/OrbCanvas.tsx), whose look is derived from mood in [`src/orbDerive.ts`](../apps/ava-control/src/orbDerive.ts)). It has two windows: `main` and a
  small always-on-top `widget` ([`src/WidgetApp.tsx`](../apps/ava-control/src/WidgetApp.tsx)).
- **Tabs** ([`src/App.tsx`](../apps/ava-control/src/App.tsx)): Voice, Server, Chat, Brain, Status, Memory, Tools, Journal, Plans, Identity,
  People, PC, Reminders, Debug, … Each tab is one component in [`src/components/`](../apps/ava-control/src/components/). The backend can add custom tabs
  (`/api/v1/ui/custom_tabs`).
- **Talking to the runtime:** [`src/api.ts`](../apps/ava-control/src/api.ts). `getJson` / `postJson` against `http://127.0.0.1:5876` by default.
  A remote backend URL and token come from the git-ignored `.env.local` (`VITE_IRIS_ORB_TOKEN`, …).
- **Build:** `cd apps/ava-control && npm install && npm run tauri:build` (needs Rust + the Tauri 2 prerequisites).
  For UI work without Rust, use `npm run dev` (Vite on :5173).
- 🪟 The app also spawns [`scripts/audio_sink.py`](../scripts/audio_sink.py) (:8775), the speaker the entity's voice plays through on that
  PC. If the app is closed, speech plays nowhere even though `voice_speak` reports ok. Drop this if you have no
  voice.

**To lift just "an app that shows the AI's state":** copy [`apps/ava-control/`](../apps/ava-control/) and keep [`api.ts`](../apps/ava-control/src/api.ts), `OrbCanvas.tsx`,
[`orbDerive.ts`](../apps/ava-control/src/orbDerive.ts), the Chat/Status/Memory components, and on the server `GET /api/v1/snapshot`, `/api/v1/chat*` and
`/api/v1/memory/*` from [`orb_http.py`](../brain/orb_http.py). Delete the camera/Vector/VR/finetune tabs.

### 4.3 What it looks like: every tab

These screenshots were rendered **headless on the server against a mock backend** with made-up demo data: no
real chat, camera frame, face, name or room. The app was built with `VITE_OPERATOR_API` pointed at a tiny mock
HTTP server, opened in headless Chromium (Playwright), and each tab was selected through the app's own
`GET /api/v1/ui/tab` hook. In the People tab, one built-in label that names the owner was replaced with "Is owner".
Empty panels are empty because the mock had nothing to show for them.

**The main window** (the orb, live stats along the top, the server/PC link lights, and the chat line):

<img src="img/app/home.jpg" alt="Main window: the orb and status" width="860">

**The panel** (the menu button, top right) holds the tabs, grouped Me / Around me / Workshop / System:

<table>
<tr><td width="50%"><b>Chat</b>: talk to the companion; the same messages appear in `state/transcript.jsonl`<br><img src="img/app/chat.jpg" alt="Chat tab" width="420"></td><td width="50%"><b>Memory</b>: browse, search and delete entries in the memory log (§3.3)<br><img src="img/app/memory.jpg" alt="Memory tab" width="420"></td></tr>
<tr><td width="50%"><b>Tools</b>: every registry tool, grouped, with a search box (§7.2, §13)<br><img src="img/app/tools.jpg" alt="Tools tab" width="420"></td><td width="50%"><b>People</b>: who is in front of the camera now, and the person cards (§14)<br><img src="img/app/people.jpg" alt="People tab" width="420"></td></tr>
<tr><td width="50%"><b>Server</b>: which machine the companion runs on, the server↔PC links, start/console buttons (§5)<br><img src="img/app/server.jpg" alt="Server tab" width="420"></td><td width="50%"><b>Status / Heartbeat</b>: runtime, vision and onboarding state from `GET /api/v1/snapshot`<br><img src="img/app/status.jpg" alt="Status / Heartbeat tab" width="420"></td></tr>
<tr><td width="50%"><b>Vector</b>: the optional robot body: battery, session, senses (§10.7)<br><img src="img/app/vector.jpg" alt="Vector tab" width="420"></td><td width="50%"><b>Reminders</b>: timed reminders that survive restarts<br><img src="img/app/reminders.jpg" alt="Reminders tab" width="420"></td></tr>
<tr><td width="50%"><b>PC</b>: volume, per-app volume and now-playing on the desktop PC (§6)<br><img src="img/app/pc.jpg" alt="PC tab" width="420"></td><td width="50%"><b>Plans</b>: long-horizon plans with progress notes<br><img src="img/app/plans.jpg" alt="Plans tab" width="420"></td></tr>
<tr><td width="50%"><b>Journal</b>: the companion's journal entries<br><img src="img/app/journal.jpg" alt="Journal tab" width="420"></td><td width="50%"><b>Learning</b>: what it learned recently, and known gaps<br><img src="img/app/learning.jpg" alt="Learning tab" width="420"></td></tr>
<tr><td width="50%"><b>Identity</b>: the identity files (`ava_core/IDENTITY.md`, `SOUL.md`, `USER.md`)<br><img src="img/app/identity.jpg" alt="Identity tab" width="420"></td><td width="50%"><b>Brain</b>: the concept graph (memories, topics, people) as a 3D force graph<br><img src="img/app/brain.jpg" alt="Brain tab" width="420"></td></tr>
<tr><td width="50%"><b>Models / Brains</b>: what actually thinks: the host model and the parked local model<br><img src="img/app/models.jpg" alt="Models / Brains tab" width="420"></td><td width="50%"><b>Workbench</b>: self-improvement proposals from the self-tests<br><img src="img/app/workbench.jpg" alt="Workbench tab" width="420"></td></tr>
<tr><td width="50%"><b>Proposals</b>: identity additions the companion proposes, for the owner to approve<br><img src="img/app/proposals.jpg" alt="Proposals tab" width="420"></td><td width="50%"><b>Creative</b>: generated images<br><img src="img/app/creative.jpg" alt="Creative tab" width="420"></td></tr>
<tr><td width="50%"><b>Finetune</b>: the retired local-model fine-tuning pipeline<br><img src="img/app/finetune.jpg" alt="Finetune tab" width="420"></td><td width="50%"><b>World</b>: weather and maps for any place<br><img src="img/app/world.jpg" alt="World tab" width="420"></td></tr>
<tr><td width="50%"><b>Debug</b>: every API call the app made, with the raw response<br><img src="img/app/debug.jpg" alt="Debug tab" width="420"></td></tr>
</table>

---

## 5. Over-the-shoulder: watching the live session

The live session runs **inside a tmux session named `iris`** (§1.1). Watching it is just attaching:

```bash
tmux attach -t iris          # on the server; detach with Ctrl-b d (does NOT stop it)
```

- In body-host mode (§2.2) you see the host's console: each incoming item, the streamed reply text, tool-activity
  lines, and a `you>` prompt (`terminal_reader`). **You can type into it.** A terminal line is a priority-1 input,
  like voice.
- In CLI mode you see the normal Claude Code TUI.
- 🐧 [`scripts/zorin_launcher/iris_console.sh`](../scripts/zorin_launcher/iris_console.sh) is the "open my console" helper. It runs `tmux attach -t iris`, or
  says plainly that the entity isn't running. The orb app's **Server** tab ([`ServerPanel.tsx`](../apps/ava-control/src/components/ServerPanel.tsx)) has an "Open my
  console" button that runs `ssh -t <server> ~/iris_console.sh` (Tauri command `server_open` in
  [`src-tauri/src/main.rs`](../apps/ava-control/src-tauri/src/main.rs)). The same tab's start buttons call `scripts/server/iris_start_detached.sh <mode>`.
- Web-only alternatives (no terminal): `GET /api/v1/chat/history` (conversation) and
  `GET /api/v1/voice/live_partial` (live words, [`LiveWords.tsx`](../apps/ava-control/src/components/LiveWords.tsx)). There is no web view of the raw Claude session.
  Claude Code's own session JSONL lives under `~/.claude/projects/<encoded-path>/`.

---

## 6. PC-control bridge

There are three layers. Pick the one that matches where your runtime runs.

| Layer | Where | How it reaches the desktop |
|---|---|---|
| **A. In-process tools** 🪟 | [`iris_runtime.py`](../iris_runtime.py) direct tools: `screen_grab`, `screen_region_grab`, `mouse_move`, `mouse_click`, `mouse_position`, `list_windows`, `focus_window`, `open_app`, `close_app`, `type_text`, `paste_at`, `hotkey_at`, `select_all_clear`. Registry tools: `cu_*` in [`tools/system/computer_use.py`](../tools/system/computer_use.py) (backed by [`brain/windows_use/`](../brain/windows_use/): pywinauto + uiautomation, with a deny-list and retry cascade), `pc` in [`tools/system/pc_control_tool.py`](../tools/system/pc_control_tool.py) (volume, media, windows, launch), [`computer_control.py`](../tools/system/computer_control.py), [`app_launcher.py`](../tools/system/app_launcher.py), [`accessibility_tool.py`](../tools/system/accessibility_tool.py) | the runtime **is** on the Windows desktop, so calls go straight to the OS. Design: [`docs/WINDOWS_USE_INTEGRATION.md`](WINDOWS_USE_INTEGRATION.md) |
| **B. SSH desktop bridge** 🐧→🪟 | [`scripts/desktop_bridge.py`](../scripts/desktop_bridge.py) (copy on the Windows PC) | Windows runs SSH sessions apart from the logged-in desktop, so an SSH command can't click. The bridge works around that **without a resident agent**: `ssh pc python desktop_bridge.py submit <action> '<json>'` writes a request into `state/desktop_bridge/`, then starts the on-demand scheduled task `Iris-Desktop-Bridge`. That task is set to *interactive only*, so it runs inside the user's desktop session, handles the queue (`pythonw desktop_bridge.py serve`) and exits. Actions: `ping, screenshot, monitors, pc, open, click, type, keys`. Install once with `python desktop_bridge.py install`. Hardening (allow-list, ACL'd folder, request log, key-only SSH): [`docs/JARVIS_TOOLS.md`](JARVIS_TOOLS.md) |
| **C. The app's own hands** | Tauri commands `desk_move/click/scroll/type/keys/open/…` in [`apps/ava-control/src-tauri/src/main.rs`](../apps/ava-control/src-tauri/src/main.rs), called from [`src/guide/WidgetGuide.tsx`](../apps/ava-control/src/guide/WidgetGuide.tsx) | the app runs on the desktop. 🪟 only: on Linux these are stubs ("no desktop hands on Linux yet") |

Helpers around B (🐧): [`scripts/server/tower_screen.sh`](../scripts/server/tower_screen.sh) (screenshot through the bridge → scp → downscale) and
`scripts/server/remote_ps.sh HOST FILE.ps1` (run a PowerShell file on the PC without quote-escaping misery).

**For a server-hosted AI that drives a home PC, B is the piece to copy.** Rename the task, and keep the action
allow-list.

### 6.1 Code first, eyes second

The rule this repo settled on: **drive the PC with code whenever the OS offers an API, and fall back to "look at
the screen and click" only when nothing else works.** Code paths are exact, repeatable and cheap. A click from
a screenshot is a guess at pixel coordinates.

```mermaid
flowchart TD
  ASK["the model wants something done on the PC"] --> Q1{"is there a command for it?<br/>(launch, URL, volume, media, a script)"}
  Q1 -->|yes| PS["run code on the PC<br/>remote_ps.sh / desktop_bridge pc,open / pc tool"]
  Q1 -->|no| Q2{"is it a control in a window?"}
  Q2 -->|yes| UIA["UI Automation<br/>find the element by name/role → Invoke"]
  Q2 -->|no / UIA can't see it| VIS["vision fallback<br/>screenshot → read coordinates → click / type"]
  PS --> CHECK["verify: new window? value changed? fresh screenshot"]
  UIA --> CHECK
  VIS --> CHECK
```

**Code-first tools** (all of them end in a Windows API):

| Need | Tool | How it is built |
|---|---|---|
| Run anything on the PC from the server | [`scripts/server/remote_ps.sh`](../scripts/server/remote_ps.sh) `HOST FILE.ps1` | `scp` the script, then `ssh HOST powershell -NoProfile -ExecutionPolicy Bypass -File …`. No quoting through two shells |
| Open an app | `open_app` (MCP), `cu_open_app` (registry) | [`brain/windows_use/primitives.py`](../brain/windows_use/primitives.py): PowerShell `Start-Process` → Win-key search typed with `uiautomation.SendKeys` → `pywinauto Application.start`. [`retry_cascade.py`](../brain/windows_use/retry_cascade.py) tries the three in order, 3 attempts with 250/500/1000 ms back-off, and only counts success if a **new** window appears |
| Open a URL on the user's screen from the server | [`scripts/server/tower_open_url.sh`](../scripts/server/tower_open_url.sh) | ssh can't show windows (see 6.3), so it creates a one-shot **interactive** scheduled task that opens a `.url` file with `explorer.exe`. Accepts http(s) only |
| Find / focus a window | `list_windows`, `focus_window` | `EnumWindows` over ctypes; focus uses `AttachThreadInput` + `SetForegroundWindow`, because Windows refuses a plain foreground request from a background process |
| Click a button by name | `cu_click` | UI Automation tree search (`uiautomation` / `pywinauto` `backend="uia"`), prefers the control's `InvokePattern` over a mouse click |
| Read a window | `cu_read_window`, `get_window_elements`, `find_element` | the accessibility tree ([`tools/system/accessibility_tool.py`](../tools/system/accessibility_tool.py)) |
| Type / paste / shortcuts | `type_text`, `paste_at`, `hotkey_at`, `select_all_clear` | clipboard paste by default (reliable for any text), `SendInput` key chords |
| Volume, per-app volume, media keys | `pc` ([`pc_control_tool.py`](../tools/system/pc_control_tool.py)), `cu_set_volume` | pycaw (Core Audio COM) for volume; WinRT media session control with media-key fallback |
| Close an app | `close_app`, `cu_close_app` | `WM_CLOSE` to the window, or psutil terminate/kill with `force` |

A UI deny-list ([`brain/windows_use/deny_list.py`](../brain/windows_use/deny_list.py)) protects the identity files and sensitive paths, but it is only
enforced on the `navigate` action today, not on open/click/type.

### 6.2 The vision fallback

| Tool | How it is built |
|---|---|
| `screen_grab` (`monitor`=1 / 2 / all) | PIL `ImageGrab` (or `mss` for one monitor) → base64 PNG to the model |
| `screen_region_grab` | `ImageGrab.grab(bbox, all_screens=True)`, for a closer look before clicking |
| `mouse_move`, `mouse_click`, `mouse_position` | ctypes `SetCursorPos` + `mouse_event`, `GetCursorPos` |
| from the server: [`scripts/server/tower_screen.sh`](../scripts/server/tower_screen.sh) | `desktop_bridge.py submit screenshot` over ssh → `scp` the JPEG back → downscale to ≤ 1000 px |

There is **no OCR or grounding model**: the model reads coordinates off the image itself. The only helpers are
the accessibility-tree search above (which returns an element's centre), a saved-landmarks store
([`screen_landmarks_tool.py`](../tools/system/screen_landmarks_tool.py)) and one OpenCV template match that finds the orb app's taskbar icon
([`brain/app_guide_routes.py`](../brain/app_guide_routes.py)). Two traps if you copy this:

- **Scale.** A downscaled or DPI-scaled screenshot gives coordinates in the wrong space. Return the scale factor
  with the image and convert before clicking. Only the bridge calls `SetProcessDPIAware` today.
- **Verify after acting.** Take a fresh screenshot (or check the window list) after every click. A success return
  from `mouse_click` means the click was sent, not that the right thing happened.

### 6.3 Permissions, Windows

| What | Why it is needed | How it is set up here |
|---|---|---|
| OpenSSH Server on the PC + a key | the server reaches the PC at all | key-only login; for an Administrators-group account Windows reads `C:\ProgramData\ssh\administrators_authorized_keys`, not the user's own file. The key is restricted to the server's address (`from=` option) and the PC is reached over a private VPN ([`docs/JARVIS_TOOLS.md`](JARVIS_TOOLS.md)) |
| **Session 0 isolation** | anything started by ssh or a service runs in session 0 with **no desktop**: it can't see, click or show windows | an on-demand scheduled task with `-LogonType Interactive -RunLevel Limited` runs inside the logged-in user's session ([`desktop_bridge.py`](../scripts/desktop_bridge.py) `install`). Background jobs that should stay invisible (builds, tests) are run from ssh on purpose |
| User vs admin | input into an **elevated** window is blocked from a non-elevated process (UIPI), and UAC prompts sit on the secure desktop | the bridge runs as the normal user and **detects** a locked screen or UAC prompt (`OpenInputDesktop`) and refuses instead of clicking blind. Elevation is never automated |
| Folder ACL | the request queue is a file drop, so it must not be writable by others | `icacls /inheritance:r`: only the user, SYSTEM and Administrators |
| Action allow-list | the bridge is a remote input channel | only `ping, screenshot, monitors, pc, open, click, type, keys`; every request is logged |
| Firewall | inbound ports on the PC | only ssh (and the post-office port if you run it there); everything else goes over ssh |
| Python libs | | `pywin32`, `pywinauto`, `uiautomation`, `comtypes` are in [`requirements.txt`](../requirements.txt); `pyautogui`, `pycaw`, `winrt`, `mss` are imported but **not** listed. Install them by hand |

### 6.4 Network watching

This repo does **not** capture or inspect network traffic. What it does watch is *which devices are on the home
network*, as a presence signal; that is described in §14.2. If you want packet inspection, it would be an
external MCP server (the optional reverse-engineering server REA, configured per machine and not in the tracked
[`.mcp.json`](../.mcp.json), has offline pcap-inspection tools), and live capture needs Wireshark's `dumpcap` with capture rights (Npcap
on Windows, `cap_net_raw` or the `wireshark` group on Linux). None of that is wired into the companion.

### 6.5 Porting PC control

- **macOS (not built):** `open -a App` / `open URL` for launching, AppleScript (`osascript`) or pyobjc
  Accessibility (`AXUIElement`) in place of UI Automation, `screencapture` or `mss` for screenshots, Quartz events
  for the mouse. The terminal or Python process needs **Accessibility** and **Screen Recording** permission.
- **Linux desktop (not built):** `xdotool` / `wmctrl` on X11; on Wayland `ydotool` (needs the `uinput` group)
  and the compositor's own screenshot portal. AT-SPI is the accessibility tree.
- Keep the same shape either way: an allow-listed action set, a code path before a vision path, and a check
  after every action.

---

## 7. Tools, the MCP server, web, helpers, other sessions

### 7.1 The MCP server: [`iris_runtime.py`](../iris_runtime.py)

- `mcp = FastMCP("iris", lifespan=_iris_lifespan)` over **stdio**. Claude Code starts it from [`.mcp.json`](../.mcp.json):

  ```json
  { "mcpServers": { "iris": { "type": "stdio",
      "command": "/path/to/venv/bin/python", "args": ["/path/to/repo/iris_runtime.py"] } } }
  ```
  (The tracked [`.mcp.json`](../.mcp.json) holds Windows paths. On Linux, [`scripts/server/install_claude_config.py`](../scripts/server/install_claude_config.py) rewrites it and
  marks it `skip-worktree`.)
- About 84 direct `@mcp.tool()` functions (voice, memory, time, screen/mouse, web, chat/LLM replies, restart).
  The model sees them as `mcp__iris__<name>`.
- **stdout is sacred.** On stdio, stdout *is* the JSON-RPC stream. [`brain/stdio_guard.py`](../brain/stdio_guard.py) sends every stray
  `print()` to stderr. Copy that if you copy the server.
- Single instance: an exclusive flock plus a :5876 probe. Heavy engines boot in [`brain/iris_bootstrap.py`](../brain/iris_bootstrap.py).

### 7.2 The hot-reload tool registry: [`tools/`](../tools/)

The second tool tier is for tools you want to add **without restarting the session**:

```python
# tools/system/my_tool.py
# SELF_ASSESSMENT: I do the thing.
from tools.tool_registry import register_tool

def _handler(params: dict, g: dict) -> dict:
    return {"ok": True, "echo": params.get("text", "")}

register_tool("my_tool", "Echo text back.", 1, _handler)   # name, description, tier, handler
```

- [`tools/tool_registry.py`](../tools/tool_registry.py) scans only `tools/{system,web,creative,games,ava_built,dev}/` plus top-level
  `tools/*.py`, and a watcher re-scans every 5 s. About 140 tools are registered.
- The model reaches them through three MCP meta-tools: `iris_tool_list(tier_max)`,
  `iris_tool_call(name, params)` and `iris_tool_reload()`. So one MCP server exposes an open-ended,
  hot-reloadable set of tools, and the model can write a new tool file and then use it in the same session.

### 7.3 Web

- `web_search`: [`tools/web/web_search.py`](../tools/web/web_search.py), DuckDuckGo Instant Answer JSON, no key, 300 s cache.
- `web_fetch`: [`tools/web/web_fetch.py`](../tools/web/web_fetch.py), `requests.get`, 20 s timeout, truncated text.
- Both are also direct MCP tools in [`iris_runtime.py`](../iris_runtime.py). [`tools/web/weather.py`](../tools/web/weather.py) and [`place_map.py`](../tools/web/place_map.py) live alongside.
- A real browser (JS, logins) is an **external** MCP server (`cloak-browser`, configured in the user-level Claude
  config, not in this repo). Any browser MCP works there.

### 7.4 Helpers and background jobs (other Claude sessions) 🐧

Why they exist: a long job inside the live session (an in-session sub-agent, or a Bash command that waits) leaves
the host's turn open, so **every other input waits**. Long work therefore runs **outside** the session, and it
reports back through the LLM bridge (§2.3).

```mermaid
sequenceDiagram
  participant I as Main session (model)
  participant HS as scripts/server/helper.sh
  participant W as scripts/server/worker.py
  participant U as systemd --user transient unit (iris-workers.slice)
  participant HC as helper: claude -p
  participant B as brain/iris_llm.py (state/iris_llm)
  I->>HS: helper.sh NAME brief.md --mem 8G --timeout 2h
  HS->>W: worker.py run --kind helper (admission: RAM, cap, slice headroom)
  W->>U: systemd-run --user (MemoryMax, RuntimeMaxSec, lockdown)
  U->>HC: claude -p with the brief, in its own worktree
  I-->>I: turn ends, the main session stays responsive
  I->>HC: helper.sh tell NAME "msg" (appends to state/helpers/NAME.inbox)
  HC->>HC: work, commit, write state/helpers/NAME.report.md
  HC->>B: on exit: submit(kind="helper_done")
  B->>I: Stop hook / llm_pending_poller wakes the main session
  I->>I: read the report, verify, reply llm_reply
```

| Script | What it runs | How you hear back |
|---|---|---|
| `scripts/server/helper.sh NAME PROMPT_FILE [--mem 8G] [--timeout 2h] [--trusted-ssh]` | a separate `claude -p` session, inside its own transient systemd unit ([`scripts/server/worker.py`](../scripts/server/worker.py) → [`iris-workers.slice`](../scripts/server/systemd/iris-workers.slice): memory cap, runtime cap, admission check). Locked down by default: no sudo, secrets or ssh keys | report → `state/helpers/NAME.report.md`; on exit it calls `iris_llm.submit(kind="helper_done")`, which wakes the main session. `helper.sh tell NAME "msg"` → the helper's inbox file |
| `scripts/server/bgjob.sh NAME SCRIPT` (or `-- CMD`) | any shell job in its own `systemd-run --user` unit (survives a stack restart). It runs a private snapshot of the script. `--serial` queues jobs on one lock | output → `scratch/jobs/NAME.out`; [`scripts/server/job_notify.sh`](../scripts/server/job_notify.sh) posts `kind="job_done"` with the exit code + tail |

- [`brain/claude_code_subagent.py`](../brain/claude_code_subagent.py) `delegate_build()` runs a one-off `claude --print` in `state/builds/<ts>-<slug>/`
  (a voice "build me X" command).
- There is no MCP tool that spawns a session. Helpers are started from the shell.

**Minimal version to copy** (run from the repo root so `brain` imports):

```bash
systemd-run --user --unit=companion-job-X --working-directory="$PWD" bash -c \
  'long_command; rc=$?; python -c "from brain import iris_llm; iris_llm.submit(\"[JOB DONE] X rc=$rc\", kind=\"job_done\")"'
```

That gives you a detached job that wakes the model when it ends.

---

## 8. Renaming checklist: make it yours

Work top to bottom. Items marked **must** break or mislead if left alone. **Optional** items are cosmetic.

**Identity (must)**
- [ ] [`ava_core/IDENTITY.md`](../ava_core/IDENTITY.md): name, pronouns, framing. [`ava_core/SOUL.md`](../ava_core/SOUL.md): how it behaves. [`ava_core/USER.md`](../ava_core/USER.md): who the user is.
      Put anything private in git-ignored `*.local.md` siblings (the `.gitignore` already covers `*.local.*`).
- [ ] [`CLAUDE.md`](../CLAUDE.md): the session's operating manual. Replace the name, the map, and the rules you keep. Keep the
      wall-clock, source-check and pre-restart rules: they are what make memory and time work (§3).
- [ ] [`iris_body_host.py`](../iris_body_host.py) → `SYSTEM_PROMPT`: hardcodes the name and the user's name.
- [ ] [`brain/iris_memory.py`](../brain/iris_memory.py) → `IrisMemory.add(person_id=…)` default: set your user's id.
- [ ] `scripts/iris_cold_wake_msg.local.txt` (git-ignored): the first message after a cold start.

**Plumbing (must, if you rename the repo/folders)**
- [ ] Repo folder: the memory notes dir is derived from the repo path (`~/.claude/projects/<repo path with every non-alphanumeric turned into ->/memory/`). If you move the repo, copy that folder to the new key or set `IRIS_MEMORY_DIR`. ([`scripts/server/rename_to_iris.sh`](../scripts/server/rename_to_iris.sh) is a worked example of a move.)
- [ ] [`.mcp.json`](../.mcp.json) server key `"iris"` and `FastMCP("iris", …)` in [`iris_runtime.py`](../iris_runtime.py): these set the tool prefix
      `mcp__iris__…`. If you rename, grep `mcp__iris__` (hooks, [`CLAUDE.md`](../CLAUDE.md), prompts) and update every match.
- [ ] systemd units `scripts/server/systemd/iris-*.service` and `scripts/server/iris-*.{service,timer}`: unit names
      and `%h/IRIS/...` paths. The venv path `~/venvs/iris-v100/` is in [`start_iris_linux.sh`](../scripts/server/start_iris_linux.sh) (`IRIS_PYTHON`).
- [ ] tmux session name `iris` in [`iris-stack.service`](../scripts/server/systemd/iris-stack.service), [`iris_supervise.sh`](../scripts/server/iris_supervise.sh), [`iris_start_detached.sh`](../scripts/server/iris_start_detached.sh), [`iris_console.sh`](../scripts/zorin_launcher/iris_console.sh), [`start_iris_cli_linux.sh`](../scripts/server/start_iris_cli_linux.sh).
- [ ] `~/.config/iris/stack.env`, `~/iris_start.sh`, `~/.iris_private.env`: per-user config outside the repo.
- [ ] 🪟 scheduled task name `Iris-Desktop-Bridge` in [`scripts/desktop_bridge.py`](../scripts/desktop_bridge.py); Windows paths in the `.bat` files
      and in [`scripts/index_sweep.py`](../scripts/index_sweep.py) (`MEMORY_DIR`).
- [ ] `IRIS_MODEL` in the launchers ([`start_iris_linux.sh`](../scripts/server/start_iris_linux.sh), `start_iris_v2*.bat`).

**Ports (only if they clash)**
- [ ] 5876 orb HTTP: [`brain/orb_http.py`](../brain/orb_http.py) `_PORT`, [`apps/ava-control/src/api.ts`](../apps/ava-control/src/api.ts), [`scripts/voice_stop_hook.py`](../scripts/voice_stop_hook.py), the launchers' port-free step.
- [ ] 8769 mouth, 8770 ears, 8775 audio sink, 5877 post-office: only if you keep voice / sibling letters.

**App (optional)**
- [ ] [`apps/ava-control/src-tauri/tauri.conf.json`](../apps/ava-control/src-tauri/tauri.conf.json): `productName`, window titles, `identifier` (`com.iris.control`).
      [`package.json`](../apps/ava-control/package.json) / [`Cargo.toml`](../apps/ava-control/src-tauri/Cargo.toml) name `iris-control` (the built exe name, which the Windows launcher references).

**Leave alone (works fine with the old names)**
- `IRIS_*` env vars, `brain/iris_*.py` module names, `state/iris_*` files, the `ava*` / `wren*` holdovers. Renaming
  them touches hundreds of lines for no functional gain. Do it later with a single `git grep` pass, if at all.

**After renaming:** start once in staging (`IRIS_ROLE=staging` touches nothing outside the box), check
`curl http://127.0.0.1:5876/api/v1/health`, then start for real and ask the model to call `time_check` and
`memory_search` to prove the MCP wiring.

---

## 9. Self-checks, health and startup checks: the extensible check system

A companion that runs for months breaks in quiet ways: a service is up but deaf, a heartbeat stops, a file is
half-written, or the model says "all good" from a stale cache. The harness answers this with **layers of checks**,
each with a fixed contract. You add a new check by writing one function or one script line in the right layer.
You don't need a new subsystem.

**The one rule across all layers: running ≠ healthy.** A live pid is only a precondition. Each check either
*exercises* the thing (opens the port, reads a fresh frame, does a write round-trip) or measures the *age* of
something the thing must keep producing (heartbeat, frame, last backup). A subsystem that was turned off on purpose
reports `off` / `disabled`, never a failure, so nobody "heals" something that was stopped deliberately. Each
service records that decision in a flag file under [`state/`](../state/) (e.g. `state/voice_deliberately_off.json`), and
checks read the flag.

### 9.1 The layers

| Layer | When it runs | Who runs it | Output | Where results land |
|---|---|---|---|---|
| **Claude Code hooks** | on every matching tool call / turn end | Claude Code (configured in `~/.claude/settings.json` + `.claude/settings.local.json`; the SDK host adds its own in [`iris_body_host.py`](../iris_body_host.py)) | allow / deny with a reason, or a rewake | in the model's context (deny reason), and the hook's own log |
| **Startup checks** | each start | [`iris_supervise.sh`](../scripts/server/iris_supervise.sh) → gate `~/iris_start.sh` → [`start_iris_linux.sh`](../scripts/server/start_iris_linux.sh) | exit codes | `state/supervise.log`, `state/launcher_boot.log` |
| **Health snapshot** 🐧 | every 60 s, **outside** the model's process tree | [`iris-watchdog.timer`](../scripts/server/iris-watchdog.timer) → [`scripts/server/iris_watchdog.py`](../scripts/server/iris_watchdog.py) → [`scripts/server/health_snapshot.py`](../scripts/server/health_snapshot.py) | one entry per subsystem: `ok/warn/red/off/parked/n/a` | `state/health/now.json` (+ one line in `state/health/history.jsonl`) |
| **In-process verdict** | on demand | MCP tool `iris_health` → `brain/iris_health_probes.compute_health()` | `verdict: ok/degraded/down` + per-probe `state` | tool result |
| **Integrity / aging** 🐧 | hourly / every 30 min (timers) | [`scripts/server/state_integrity.py`](../scripts/server/state_integrity.py), [`scripts/server/aging_probe.py`](../scripts/server/aging_probe.py) | torn writes and NUL bytes in state + memory files; RSS/thread/fd trend per long-lived process | `state/health/integrity.json`, `state/health/aging.json` |
| **Self-check** | every 6 h (a recurring prompt) + by hand | the model runs [`scripts/server/selfcheck.sh`](../scripts/server/selfcheck.sh) and the MCP-side checks | `✓` / `⚠` lines + one `BASELINE` row | the model reads it and acts / reports |
| **Regression gate** 🐧 | before a risky change lands | `scripts/server/regress_gate.py [--quick] [--json]` | PASS/FAIL per check vs `state/v3/baselines.json` | exit code + JSON |

```mermaid
flowchart TD
  subgraph inproc["Inside the session"]
    HK["Claude Code hooks<br/>Stop · PreToolUse Read/Edit · SDK hooks"]
    IH["iris_health tool<br/>brain/iris_health_probes.py"]
    SC["selfcheck.sh (run by the model every 6 h)"]
  end
  subgraph outside["Outside the model's process tree (systemd timers)"]
    WDT["iris-watchdog.timer, 60 s"] --> WD["scripts/server/iris_watchdog.py"]
    WD --> HSN["scripts/server/health_snapshot.py<br/>PROBES: ears, mouth, runtime, sdk_stream,<br/>memory_index, storage, backup, gpu, events, aging, llm_bridge…"]
    HSN --> NOW[("state/health/now.json<br/>+ history.jsonl")]
    WD -->|stale runtime heartbeat| FLAG[".tmp/restart_cc.flag"]
    WD -->|down / recovered| ALERT["Discord DM (REST)"]
    WD -.->|red, opt-in| INC["scripts/server/incident.py"]
    INT["iris-integrity.timer"] --> SI["state_integrity.py"] --> IJ[("state/health/integrity.json")]
    AGT["iris-aging-probe.timer"] --> AP["aging_probe.py"] --> AJ[("state/health/aging.json")]
  end
  subgraph start["At start"]
    SUP["iris_supervise.sh"] --> G["gate: one instance / failover"] --> L["launcher: flock + IRIS_START_GATE"]
  end
  NOW --> SC
  SI --> SC
  NOW --> RG["regress_gate.py (before risky changes)"]
  FLAG --> SUP
  ADV["scripts/test_health_adversarial.py<br/>take a subsystem away → must go red"] -. guards .-> IH
```

### 9.2 Claude Code hooks (in-session gates)

| Event | Script | What it does |
|---|---|---|
| `Stop` (`asyncRewake: true`) | [`scripts/voice_stop_hook.py`](../scripts/voice_stop_hook.py) | wakes an idle session when work is pending (§2.1) |
| `PreToolUse` `Read` | [`scripts/hooks/read_image_guard.py`](../scripts/hooks/read_image_guard.py) | denies reading an image over 150 KB and replies with a downscale command (a tool result over ~1 MB kills the SDK pipe) |
| `PreToolUse` `Edit\|Write\|MultiEdit\|NotebookEdit` | [`scripts/hooks/lease_guard.py`](../scripts/hooks/lease_guard.py) | for out-of-session helpers only (`IRIS_TASK_ID` set): logs edits to files another task holds. Log-only, never denies |
| `PostToolUse` / `PreToolUse` on Discord tools | `.claude/settings.local.json` (written by [`install_claude_config.py`](../scripts/server/install_claude_config.py)) | reply bookkeeping + an attachment-download guard |
| SDK hooks (host only) | [`iris_body_host.py`](../iris_body_host.py) `_inbox_hooks()` | mid-turn inbox checkpoint, guest-turn tool guard, lease check |

**Hook contract** (Claude Code): the event arrives as JSON on **stdin** (`tool_name`, `tool_input`, …).
- Allow: exit 0 and print nothing.
- Deny a tool call: print
  `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "<why + what to do instead>"}}`
  and exit 0. The reason is shown to the model, so make it an instruction.
- Stop-hook rewake: print the wake text and exit 2.
- **Fail open:** wrap everything in `try/except` → exit 0. A broken guard must never block work.
- Register it in `~/.claude/settings.json` under `hooks.<Event>[] = {matcher, hooks:[{type:"command", command, timeout}]}`.
  [`install_claude_config.py`](../scripts/server/install_claude_config.py) shows how to merge an entry idempotently.

### 9.3 Startup checks

- **One instance only:** [`start_iris_linux.sh`](../scripts/server/start_iris_linux.sh) takes an flock on `.tmp/launcher.lock` (exit 10 if held) and refuses
  without `IRIS_START_GATE`. [`iris_runtime.py`](../iris_runtime.py) holds its own exclusive lock and probes :5876. The 🪟 path uses
  [`scripts/launcher_claim_ownership.py`](../scripts/launcher_claim_ownership.py) (exit ≥10 = a healthy instance already owns cognition).
- **Failover gate (two machines):** the full `~/iris_start.sh` refuses (exit 5–7) when the *other* machine's
  heartbeat is fresh, so two copies of the entity never run at once. The supervisor treats exit 4–7/10 as
  "stop, don't loop".
- **Restart budget:** the supervisor restarts at most `IRIS_MAX_RESTARTS` per hour, then stands down. The watchdog
  notices "supervisor not running while it should be" and alerts.
- **Boot grace:** [`health_snapshot.py`](../scripts/server/health_snapshot.py) reports stack failures as `warn` for `BOOT_GRACE_S` (600 s) after a start,
  because voice/camera/models take minutes. `iris-integrity` runs 4 min after each supervised start.
- **Wedge detection:** the runtime writes `state/runtime_loop_heartbeat.json` every ~5 s. If the process is alive but
  the heartbeat is stale, the watchdog touches `.tmp/restart_cc.flag` (alive-but-hung was nobody's job before).

### 9.4 The health snapshot contract ([`scripts/server/health_snapshot.py`](../scripts/server/health_snapshot.py)) 🐧

A probe is a function `probe_<name>(ctx) -> dict` registered in the `PROBES` dict.

- **Input `ctx`:** `root`, `now`, `live` (is `~/LIVE` present, i.e. *should* the stack be running?), `in_grace`
  (inside the boot window), `voice_off`, `quiet`, … Read files and ports. **stdlib only**: no torch, chromadb or
  GPU, because it runs every minute from a CPU-only timer.
- **Output:** `_r(status, probe, error=None, age=None, **detail)`, where `status` ∈ `ok | warn | red | off | parked | n/a`
  and `probe` is a sentence saying *what was actually exercised* (so a green is auditable). Use
  `_stack_red(ctx, probe, error)` for things the stack owns: it returns `off` without `~/LIVE`, `warn` during
  grace, and `red` otherwise.
- **Safety:** each probe runs in its own thread with `PROBE_TIMEOUT_S` (8 s). A probe that raises or hangs turns
  only *its* entry red. The file is written atomically.
- **Where results go:** `state/health/now.json` → printed by [`selfcheck.sh`](../scripts/server/selfcheck.sh) (every non-ok entry), read by
  [`regress_gate.py`](../scripts/server/regress_gate.py) (no red in 24 h of `history.jsonl`), and, if opted in, a red triggers an incident bundle
  ([`scripts/server/incident.py`](../scripts/server/incident.py)).

### 9.5 The in-process verdict ([`brain/iris_health_probes.py`](../brain/iris_health_probes.py))

`iris_health` used to report "ok" because an object existed (`_tts is not None`): a **false green**. The probes in
[`brain/iris_health_probes.py`](../brain/iris_health_probes.py) exercise the thing instead (tick loop advancing, fresh camera frame, memory read +
write, voice ports accepting). Each returns `_mk(name, state, detail, probe)` with `state` ∈
`ok | degraded | down | disabled | unknown`. `compute_health()` takes the **worst non-disabled probe in `_CRITICAL`**
as the verdict, and stamps `false_green_guard: True`.

The guard is **[`scripts/test_health_adversarial.py`](../scripts/test_health_adversarial.py)**: it *takes each subsystem away* (a dead port, a stale file,
an unwritable dir) and asserts the probe goes red. It also asserts that a deliberately-off subsystem reports
`disabled` and does not drag the verdict. A new probe must ship with its own adversarial case.

### 9.6 The self-check ([`scripts/server/selfcheck.sh`](../scripts/server/selfcheck.sh)) and the recurring prompt

- [`selfcheck.sh`](../scripts/server/selfcheck.sh) collects every shell-side check into one compact report. It defines `ok() { echo "✓ $*"; }` and
  `warn() { echo "⚠ $*"; }`, and each check is one line ending in one of them. It covers one instance running,
  the model actually running (read from the live process args, not the config), units, listening ports, the health
  snapshot (stale > 180 s is itself a ⚠), integrity, and a `BASELINE` row of GPU/RAM/disk/RSS that you append to
  a log to see trends.
- The **recurring prompt** is a Claude Code cron (`CronCreate`) every 6 h. Its prompt is a **one-line pointer to a
  file** (`scratch/self_cron_prompt_live_linux.txt`, git-ignored), so editing the file changes the check without
  re-creating the cron. The file says: run [`selfcheck.sh`](../scripts/server/selfcheck.sh), run the MCP-side checks (`iris_health`, …), fix what's
  fixable, report the rest. ⚠ Session crons die with the session, so the post-restart routine must re-create it
  and note its id in memory.
- Rule learned the hard way: **audit the checks, not just what they report.** A check that can never fail (wrong
  path, never-enabled timer, cached field) is worse than none. When you add a check, break the thing once and see
  the ⚠.

### 9.7 Worked example: adding one check end to end ("memory has stopped growing")

1. **Health snapshot** (minute-by-minute, outside the model). `probe_storage` already exists. A new one looks like:

   ```python
   def probe_notes_dir(ctx: dict) -> dict:
       p = ctx["root"] / "state" / "iris_memory.jsonl"
       probe = "age of the last write to state/iris_memory.jsonl (warn > 3 d)"
       if not p.exists():
           return _r("red", probe, "memory log missing")
       age = ctx["now"] - p.stat().st_mtime
       return _r("ok" if age < 3 * 86400 else "warn", probe, None if age < 3 * 86400 else "no new memory in 3 d", age=age)

   PROBES["notes_dir"] = probe_notes_dir     # or add the key to the PROBES dict literal
   ```
   Run `python scripts/server/health_snapshot.py --print`. The new entry appears, and [`selfcheck.sh`](../scripts/server/selfcheck.sh) shows it
   whenever it isn't `ok`.
2. **In-process verdict** (only if the model should treat it as critical): write `probe_x()` returning `_mk(...)`
   in [`brain/iris_health_probes.py`](../brain/iris_health_probes.py), add it to the list in `compute_health()` (or pass it as `extra_probes`), add
   its name to `_CRITICAL` if it should gate the verdict, and add a "take it away → expect red" case to
   [`scripts/test_health_adversarial.py`](../scripts/test_health_adversarial.py).
3. **Self-check line** (cheap shell probe, same idea):
   `find $R/state/iris_memory.jsonl -mtime -3 | grep -q . && ok "memory log written in the last 3 d" || warn "no new memory in 3 d"`
4. **Hook** (if the check should *prevent* an action, not just report it): a `PreToolUse` script per §9.2, e.g. deny
   `Write` into [`state/`](../state/) when the disk is ≥ 98%.
5. **Prove it:** point the probe at a missing or old file (`touch -d '5 days ago' …` on a copy), and confirm you get red/⚠. A check you have
   never seen fail is unverified.

---

## 10. Optional subsystems (pick what you want)

Everything above works with **no** camera, microphone, speaker, robot or VR. The parts below are optional extras,
and each one can be turned off on its own. The convention is: **a deliberate-off flag file under [`state/`](../state/) means
"off on purpose"**. Health checks report that as `off` / `disabled`, never as a fault, and nothing tries to heal it.

```mermaid
flowchart LR
  subgraph core["Core (copy these)"]
    RT["iris_runtime.py"] --- HOST["iris_body_host.py"]
    MEM["memory + time"] --- RT
    APP["orb app"] --- RT
  end
  EYES["Eyes: camera, faces, PTZ head, scene memory"] -.-> RT
  EARS["Ears: VAD + whisper daemon :8770"] -.-> HOST
  MOUTH["Mouth: Fish / StyleTTS / Piper :8769"] -.-> HOST
  MOOD["Mood"] -.-> RT
  MONO["Inner monologue"] -.-> RT
  PO["Sibling post-office :5877"] -.-> HOST
  VEC["Vector robot: nerves + brain server :8772"] -.-> RT
  VR["VR presence (separate game)"] -.-> RT
  LB["Little brain (local LLM, parked)"] -.-> VEC
  BK["Backups"] -.-> MEM
```

### 10.1 Eyes (camera, faces, head, scene memory)
- **Does:** camera frames → face ID (InsightFace RetinaFace + ArcFace, CPU fallback) → a PTZ head that turns toward
  people → a diary of how the room changed (§3, L8) → silent photos of unknown faces.
- **Files:** [`brain/camera.py`](../brain/camera.py), [`brain/camera_device.py`](../brain/camera_device.py) (finds the webcam by stable id; `IRIS_CAMERA_DEVICE`
  overrides), [`brain/frame_store.py`](../brain/frame_store.py), [`brain/insight_face_engine.py`](../brain/insight_face_engine.py), [`brain/face_recognizer.py`](../brain/face_recognizer.py),
  [`brain/visual_attention.py`](../brain/visual_attention.py) (actuator: `IRIS_ATTENTION_ACTUATOR`=auto|v4l2|winrt|fixed), [`brain/attention_arbiter.py`](../brain/attention_arbiter.py),
  `tools/system/attention_*_tool.py`, [`brain/scene_memory.py`](../brain/scene_memory.py), [`brain/unknown_capture.py`](../brain/unknown_capture.py). Enrolled faces live in
  `faces/<person>/` (git-ignored).
- **Runs:** threads inside [`iris_runtime.py`](../iris_runtime.py), so no extra unit and no extra port. The GPU is used through onnxruntime
  CUDA (CPU fallback).
- **Off:** `IRIS_UNKNOWN_CAPTURE=0`; the night park `state/eyes_quiet_hours.json`
  ([`tools/system/eyes_quiet_hours_tool.py`](../tools/system/eyes_quiet_hours_tool.py)); the servo flag `state/attention/servo_deliberately_off.json`.
- **Gotcha:** the runtime holds the camera exclusively, so probing it from another process fails even when it
  works. Ask the runtime instead: `GET /api/v1/vision/latest_frame`.

### 10.2 Ears (speech in)
- **Does:** always-on mic → Silero VAD → faster-whisper `small` (fp16 CUDA / int8 CPU) → voice-ID → a `voice` event
  on the host queue. There is **no wake word** by design: the orb's mute button is the control.
- **Files:** [`voice/wren_voice_daemon.py`](../voice/wren_voice_daemon.py) (TCP JSON, :8770, `WREN_VOICE_DAEMON_PORT`), [`voice/wren_voice_core.py`](../voice/wren_voice_core.py),
  [`voice/wren_listen.py`](../voice/wren_listen.py), voice-ID [`voice/wren_voiceid.py`](../voice/wren_voiceid.py), streaming ASR [`voice/iris_stream_asr_server.py`](../voice/iris_stream_asr_server.py) (own venv,
  unix socket). Remote mic: [`scripts/mic_source.py`](../scripts/mic_source.py) (on the PC) + [`voice/net_audio.py`](../voice/net_audio.py).
- **Units:** `iris-ears` ([unit](../scripts/server/systemd/iris-ears.service); runs behind [`gpu_admit.py`](../scripts/server/gpu_admit.py)),
  `iris-stream-asr`.
- **Off:** `scratch/voice_control.json` `{"mic_muted": true}` (and `"stream_asr": "off"`), or `state/voice_deliberately_off.json`.
  If `IRIS_MIC_SOURCE` is unset, the local mic is used.
- Runbook: [`voice/voice_runbook.md`](../voice/voice_runbook.md).

### 10.3 Mouth (speech out)
- **Does:** a warm TTS server that can be stopped mid-sentence (barge-in). The host streams the reply to it sentence
  by sentence.
- **Files:** [`voice/wren_fish_server.py`](../voice/wren_fish_server.py) (Fish S2 Pro voice clone, ~9 GB VRAM), [`voice/wren_styletts_server.py`](../voice/wren_styletts_server.py)
  (~1.7 GB, the fallback engine), Piper via [`brain/tts_worker.py`](../brain/tts_worker.py). [`scripts/server/mouth_launch.sh`](../scripts/server/mouth_launch.sh) picks the engine
  from `~/.config/iris/mouth_engine` and falls back to StyleTTS2 if Fish dies twice in 10 min.
  [`scripts/server/mouth_switch.sh`](../scripts/server/mouth_switch.sh) switches engines.
- **Unit/port:** `iris-mouth` ([unit](../scripts/server/systemd/iris-mouth.service)), :8769.
- **Where the sound plays:** `IRIS_AUDIO_SINK` → [`scripts/audio_sink.py`](../scripts/audio_sink.py) on the PC (:8775, raw f32 PCM over TCP),
  spawned by the orb app. ⚠ If the app is closed, `voice_speak` still returns ok but nothing plays.
  `voice_delivery_check` and [`selfcheck.sh`](../scripts/server/selfcheck.sh) catch this.
- **Off:** `scratch/voice_control.json` `mouth_muted: true`. Quiet hours: [`scripts/server/voice_quiet_hours.sh`](../scripts/server/voice_quiet_hours.sh) runs
  every 5 min ([`iris-quiet-hours.timer`](../scripts/server/systemd/iris-quiet-hours.timer)), uses the window in `state/voice_quiet_hours.json`, and writes or removes
  `state/voice_deliberately_off.json` (only a flag it set itself).

### 10.4 Mood
- **Does:** a weighted emotion state that decays toward a baseline and is nudged by turns, perception and the
  `feel` tool. The orb's colour, shape and pulse come from it.
- **Files:** [`brain/mood_core.py`](../brain/mood_core.py) → `state/iris_mood.json` (atomic writes); [`brain/mood_influence.py`](../brain/mood_influence.py),
  [`tools/system/mood_tune.py`](../tools/system/mood_tune.py). Orb mapping: `GET /api/v1/snapshot` → [`apps/ava-control/src/orbDerive.ts`](../apps/ava-control/src/orbDerive.ts)
  (`EMOTION_VISUALS` table; blends toward the strongest secondary emotion, capped at 0.45). See also
  [`docs/ORB_COLOR_LEGEND.md`](ORB_COLOR_LEGEND.md).
- **Runs:** in-process, on a heartbeat tick from [`brain/iris_bootstrap.py`](../brain/iris_bootstrap.py). Cheap to keep.

### 10.5 Inner monologue
- **Does:** when idle, it reads perception, mood and the last topic, then asks the model for one thought
  (`iris_llm.reflect`) about every 15 min (minimum 10, never silent longer than 60). It skips overnight idle.
- **Files:** [`brain/iris_inner_monologue.py`](../brain/iris_inner_monologue.py) → `state/iris_inner_monologue.jsonl`. ([`brain/inner_monologue.py`](../brain/inner_monologue.py) is an
  older Ollama version.)
- **Cost:** model tokens. Turn it down or off if that matters to you.

### 10.6 Sibling post-office (agent-to-agent letters)
- **Does:** a small FastAPI service where several companion instances (on different machines) exchange letters and
  chat. Letters reach the host as source `letter` (priority 5).
- **Files:** [`scripts/sibling_postoffice.py`](../scripts/sibling_postoffice.py) (:5877, HTML at `/`, shared secret header `X-Sibling-Secret`),
  [`scripts/postoffice_monitor.py`](../scripts/postoffice_monitor.py), [`scripts/sibling_letter_cli.py`](../scripts/sibling_letter_cli.py); Windows starter [`start_postoffice_stack.bat`](../start_postoffice_stack.bat).
  Inbox: `state/iris_sibling/inbox/`.
- **Off:** don't run the units. You only need this if you run more than one entity.

### 10.7 Vector robot body
- **Does:** an Anki/DDL Vector (rooted, running wire-pod) becomes a body. Its senses arrive as events, its
  voice questions go to the brain, and the model can drive it.
- **Files:** [`scripts/vector_inhabit_daemon.py`](../scripts/vector_inhabit_daemon.py) (the "nerves", ~5 Hz senses), [`scripts/vector_brain_server.py`](../scripts/vector_brain_server.py)
  (OpenAI-compatible `/v1/chat/completions` on :8772 for wire-pod), [`scripts/little_pilot.py`](../scripts/little_pilot.py), `brain/vector_*.py`
  (pilot, planner, map, odometry, vision …), `tools/system/vector_*` tools. Docs: [`docs/VECTOR_DEV_UNLOCK_RUNBOOK.md`](VECTOR_DEV_UNLOCK_RUNBOOK.md),
  [`docs/VECTOR_PILOT_DESIGN.md`](VECTOR_PILOT_DESIGN.md).
- **Units:** `iris-vector-nerves`, `iris-vector-brain`, `iris-wirepod`.
- **Off:** `state/vector_deliberately_off.json`, `state/wirepod_deliberately_off.json`; motion gated by `IRIS_VECTOR_MOVE_OK`.

### 10.8 VR presence
- **Does:** a headless game client acts as the entity's body in a self-hosted multiplayer VR world, with
  per-speaker hearing. The game itself is in a **separate repository**. [`vr/iris_home/`](../vr/iris_home/) here is only the early
  v0 Godot/OpenXR scene.
- **Files:** `scripts/server/vr_presence.sh on|off|status` (body + ears + mood mirror together),
  [`scripts/vr/vr_hear.py`](../scripts/vr/vr_hear.py) (unit `iris-vr-hear`, whisper per player → `state/vr_temple/heard.jsonl`),
  [`tools/system/vr_temple_tool.py`](../tools/system/vr_temple_tool.py) (see / move / speak / act through a localhost control socket),
  [`scripts/server/vr_sandbox/`](../scripts/server/vr_sandbox/) (the body runs as its own locked-down system user with an egress firewall:
  [`apply.sh`](../scripts/server/vr_sandbox/apply.sh) / [`verify.sh`](../scripts/server/vr_sandbox/verify.sh) / [`rollback.sh`](../scripts/server/vr_sandbox/rollback.sh)).
- **Off by default:** `state/vr_temple/presence_deliberately_off.json`. It runs only while someone is in VR.

### 10.9 Little brain (local LLM), parked
- A fine-tuned small local model (Ollama) that once ran the robot in real time while the main model was busy.
  **Parked since 2026-08-27** (`state/little_brain/pilot_deliberately_off.json`). Training/eval scripts:
  [`scripts/little_brain_finetune.py`](../scripts/little_brain_finetune.py), [`scripts/eval_little_brain.py`](../scripts/eval_little_brain.py), `scripts/little_brain_corpus_v*.py`.
  When parked, [`vector_brain_server.py`](../scripts/vector_brain_server.py) sees the flag and replies with a canned fallback.

### 10.10 Backups and restore 🐧
- [`scripts/server/backup_to_tower.sh`](../scripts/server/backup_to_tower.sh) ([`iris-backup.timer`](../scripts/server/iris-backup.timer), nightly) writes one `tar.zst` per night: [`state/`](../state/),
  memory and identity (required: the run fails if any is missing), plus faces and profiles. SQLite is copied with the
  backup API, a sha256 manifest goes inside, `age` encryption is optional, and [`scripts/server/backup_retention.py`](../scripts/server/backup_retention.py)
  prunes old archives. The target host comes from git-ignored config.
- `scripts/server/restore_from_tower.sh --list | --into DIR | --live --yes`: fetch → check sha → decrypt →
  `zstd -t` → extract → check manifest → SQLite `integrity_check`. Full procedure: [`docs/RESTORE_RUNBOOK.md`](RESTORE_RUNBOOK.md).
- **Back up your memory folder too** (Claude Code auto-memory lives outside the repo, §3.2).

### 10.11 V3 infrastructure (advanced)
- **Event store** [`brain/iris_events.py`](../brain/iris_events.py) → `state/v3/events.sqlite`: every input's lifecycle
  (received → admitted → assigned → running → output_pending → verified → committed), fenced task claims, file
  leases. It runs as a shadow copy today (`IRIS_V3_EVENTS=1`). Read [`docs/ARCHITECTURE_V3.md`](ARCHITECTURE_V3.md) §2.4.
- **Workers** [`scripts/server/worker.py`](../scripts/server/worker.py): transient systemd units in [`iris-workers.slice`](../scripts/server/systemd/iris-workers.slice) with per-job memory and
  time caps and admission from measured peaks (`state/workers/jobs.sqlite`). Helpers (§7.4) are built on it.
- **GPU admission** [`scripts/server/gpu_admit.py`](../scripts/server/gpu_admit.py): checks free VRAM plus a 1 GiB reserve before a model loads. Core
  units back off and retry, then start anyway after 20 min. Decisions go to `state/health/gpu_admission.jsonl`.

---

## 11. Gotchas learned the hard way

Each one below cost real downtime. Each has a guard in the repo you can copy.

| # | Trap | What happens | Guard / fix |
|---|---|---|---|
| 1 | Anything printed to **stdout** in an stdio MCP server | it corrupts the JSON-RPC stream and the tools vanish | [`brain/stdio_guard.py`](../brain/stdio_guard.py) sends stray `print()` to stderr |
| 2 | A **tool result over ~1 MB** (a big image `Read`, a huge file dump) | the SDK pipe breaks and the host dies; images wedge it well below 1 MB | [`scripts/hooks/read_image_guard.py`](../scripts/hooks/read_image_guard.py) denies images over 150 KB with a downscale recipe. Write big payloads to disk and return the path |
| 3 | **Long work inside the live session** (in-session sub-agents, a Bash command that waits) | the host's turn stays open, so every DM/voice/chat waits behind it ("deaf") | run long work out of session: [`scripts/server/helper.sh`](../scripts/server/helper.sh), [`scripts/server/bgjob.sh`](../scripts/server/bgjob.sh) (§7.4) |
| 4 | **"Running" taken as "healthy"** | a live pid with a dead loop, a port that accepts but never answers, a cached "ok" field | probes that exercise the thing or measure an age (§9). Adversarial test: take it away → must go red |
| 5 | **Healing something that was turned off on purpose** | the watchdog fights the user (voice back on at night, a servo moving while they sleep) | deliberate-off flag files under [`state/`](../state/); every check reports `off` / `disabled` |
| 6 | Checking a flag file's **existence** instead of its **content** | `{"off": false}` was read as "off", and the ears slept for weeks | parse the key, and treat a missing file as on, the same way in every reader |
| 7 | Probing a device the runtime **holds exclusively** (camera) | an outside probe fails and looks like "camera dead" | ask the owner process (`GET /api/v1/vision/latest_frame`) |
| 8 | Editing `brain/*.py` and expecting it live | the runtime imported the old module, so nothing changes | hot-swap, or restart the stack (with a handoff saved first, §3.2) |
| 9 | The model's **own sense of time** | confident, wrong durations ("30 minutes ago") | `time_check` before any time statement; the rule lives in [`CLAUDE.md`](../CLAUDE.md) because a note alone doesn't fire |
| 10 | A **rule stored only in a memory note** | the model doesn't follow it at the moment it matters | output-gating rules go in [`CLAUDE.md`](../CLAUDE.md) or the top of `MEMORY.md` |
| 11 | **Restart without a handoff** | the new session has no idea what was in flight | pre-restart contract: write `handoff_*.md` and link it from `MEMORY.md`, then touch the restart flag |
| 12 | **Two copies of the entity** (two machines, or a launcher started twice) | double replies, fights over the mic, the camera and the memory files | launcher flock + the one-instance gate (§9.3) |
| 13 | Private data in a **public repo** | names, addresses and ids end up in git history | personal data only in git-ignored `*.local.*` / `config/private*` / [`state/`](../state/); [`scripts/privacy_guard.py`](../scripts/privacy_guard.py) runs as pre-commit **and** pre-push hook (install: `python scripts/privacy_guard.py install` or `sh scripts/install_git_hooks.sh`). It reads your own regex list from the git-ignored `config/privacy_guard.local.txt` and **fails closed** if the list is missing |
| 14 | Health reported from **inside** the thing being checked | when the process wedges, so does its health report | the snapshot runs from a separate timer, outside the process tree (§9.4) |

---

## 12. Platforms: what runs where, and how to port it

**What "tested" means here.** 🐧 = runs today on the Linux server (Ubuntu, systemd, one NVIDIA GPU). 🪟 = ran
for months on a Windows 11 desktop (the "tower era") and is still in the repo. **Nothing in this repo has been run
on macOS.** The macOS column says what *should* port and what you would have to replace. Treat all of it as
untested.

### 12.1 Works-on table

| Module | Linux | Windows | macOS (untested) | Platform-specific part |
|---|---|---|---|---|
| MCP server [`iris_runtime.py`](../iris_runtime.py) | ✅ live | ✅ tower-era | should run | the screen/mouse/window/clipboard tools are Windows-only (§6) and simply fail elsewhere |
| SDK host [`iris_body_host.py`](../iris_body_host.py) | ✅ live | ✅ | should run (pure Python + `claude_agent_sdk`) | none in the host; its launchers are per-OS |
| Stop hook [`voice_stop_hook.py`](../scripts/voice_stop_hook.py) | ✅ | ✅ | should run | none |
| Startup + supervision | ✅ systemd + tmux (§1.1) | ✅ `.bat` launchers + Task Scheduler + PowerShell watchdogs (§1.2) | ❌ write a launchd agent | all of it |
| Memory (notes, JSONL, Chroma) | ✅ | ✅ | should run | Chroma's bundled MiniLM is CPU ONNX, so no GPU is needed |
| Time substrate, mood, monologue | ✅ | ✅ | should run | none |
| Orb app [`apps/ava-control/`](../apps/ava-control/) | ✅ (Linux desktop build, talks to the server) | ✅ | Tauri 2 builds on macOS; never built here | the app's own "hands" (`desk_*`) are Windows-only; [`audio_sink.py`](../scripts/audio_sink.py) uses `sounddevice` (PortAudio, cross-platform) |
| Ears (VAD + faster-whisper) | ✅ CUDA | ✅ CUDA | ❌ no CUDA: use CPU `int8` or an Apple-silicon Whisper port | the mic can be remote: [`scripts/mic_source.py`](../scripts/mic_source.py) on the PC streams to [`voice/net_audio.py`](../voice/net_audio.py) |
| Mouth (Fish S2 Pro / StyleTTS2) | ✅ CUDA | ✅ (StyleTTS2) | ❌ no CUDA | Piper is the CPU fallback on every OS |
| Eyes: camera + faces | ✅ V4L2 | ✅ DirectShow | ❌ needs an AVFoundation path in [`brain/camera_device.py`](../brain/camera_device.py) | device discovery is per-OS (`sys.platform == "win32"` branches) |
| Eyes: PTZ head | ✅ `v4l2-ctl` | ✅ WinRT | ❌ | [`brain/visual_attention.py`](../brain/visual_attention.py) actuators |
| PC control | the server *drives* a Windows PC over ssh | ✅ the target | ❌ no Mac back end (§6.5) | all of it |
| Helpers / background jobs (§7.4) | ✅ `systemd-run --user` | ❌ | ❌ | systemd only |
| Health snapshot + self-check (§9) | ✅ | partial (the in-process verdict only) | ❌ | `scripts/server/*` are bash + systemd timers |
| Sibling post-office, Vector, VR presence | ✅ | ✅ (post-office, Vector) | untested | Python services; VR is a separate game |

### 12.2 Only a Windows PC

The tower era ran exactly this way, so it is the best-trodden path after Linux.

- **Launch:** [`start_iris_v2.bat`](../start_iris_v2.bat) (SDK host) or [`start_iris.bat`](../start_iris.bat) (CLI). The tracked [`.mcp.json`](../.mcp.json) already holds
  Windows-style paths. Point them at your venv.
- **Services and restarts:** Task Scheduler instead of systemd. The repo's PowerShell keepers
  ([`scripts/iris_watchdog.ps1`](../scripts/iris_watchdog.ps1), `ensure_watchdog.ps1`, `iris_keepalive.ps1`) poll the same `.tmp/restart_cc.flag`.
- **Run it in your desktop session, not as a service.** A Windows service (or anything started over ssh) runs in
  session 0 and cannot see or click your desktop. Started from your login, the PC-control tools work directly (§6.1,
  layer A) and you do not need the ssh bridge at all.
- **Helpers:** there is no `systemd-run`. Start `claude -p` with `Start-Process` and give it a memory cap with a Job
  Object if you need one (not built here).
- **Config files:** write JSON from Python, not PowerShell 5's `Set-Content -Encoding utf8` (it adds a BOM that
  loaders reject).
- **GPU voice:** NVIDIA RTX 50-series needs a CUDA 12.8 torch build (see [`CLAUDE.md`](../CLAUDE.md) "Common issues").

### 12.3 Only a MacBook (untested map)

| Linux piece | macOS replacement | Permission you will be asked for |
|---|---|---|
| systemd unit + tmux | a launchd agent in `~/Library/LaunchAgents/` (`RunAtLoad`, `KeepAlive`) that runs tmux + the supervisor; tmux from Homebrew | none |
| `systemd-run --user` helpers | plain background processes (`nohup`, or a launchd job per helper); no cgroup memory cap | none |
| CUDA whisper / TTS | Whisper on CPU (`int8`) or an Apple-silicon port; Piper for speech | **Microphone** for the terminal / Python that opens the mic |
| V4L2 camera | OpenCV's AVFoundation back end | **Camera** |
| Windows PC control | AppleScript (`osascript`), `open -a`, and pyobjc for the accessibility tree | **Accessibility** (to click/type) and **Screen Recording** (to take screenshots), granted per app under System Settings > Privacy & Security |
| `.bat` / `.ps1` launchers | a small `start_iris_mac.sh` modelled on [`scripts/server/start_iris_linux.sh`](../scripts/server/start_iris_linux.sh) | none |

Claude Code itself, the Agent SDK, the MCP server, memory and the orb app's web UI have no Windows- or
Linux-specific code in their core paths, so they are the part most likely to work as-is.

---

## 13. Tools in depth: the catalogue and the top 30

**The full list** of every tool is generated, not hand-written: [`docs/TOOLS.md`](TOOLS.md), produced by
[`scripts/gen_tool_catalog.py`](../scripts/gen_tool_catalog.py). It reads the source statically (nothing is imported): the `@mcp.tool()` functions in
[`iris_runtime.py`](../iris_runtime.py) (83), every `register_tool(...)` call in the folders the hot-reload registry scans (287 declared; fewer
load on any one machine, because some need Windows-only libraries), and the servers in the tracked [`.mcp.json`](../.mcp.json).
Re-run it after adding a tool.

### 13.1 How the top 30 were ranked

[`scripts/tool_usage_counts.py`](../scripts/tool_usage_counts.py) counts `tool_use` blocks in the Claude Code session transcripts
(`~/.claude/projects/<repo-path>/*.jsonl`) and prints **counts only**. Registry tools reached through `iris_tool_call` are
counted under their own name. The window here is the 642 sessions from 2026-11-04 to 2026-12-05 (about 113,000
tool calls), which covers the live session and the helpers started from the repo root. It was a month of
building a VR game, so VR and helper tools rank high; a companion without that project would see a different
order.

Claude Code's built-in tools dominate the raw count (Bash ~84,800, Read ~3,100, Skill ~2,100, Write ~1,500, Monitor
~700, WebSearch ~370, Edit ~220). Most real work goes through **repo scripts run from Bash**. The most-run ones in
the same window: [`helper.sh`](../scripts/server/helper.sh) (~2,000), [`bgjob.sh`](../scripts/server/bgjob.sh) (~990), [`remote_ps.sh`](../scripts/server/remote_ps.sh) (~440), [`worker.py`](../scripts/server/worker.py),
[`tower_job.sh`](../scripts/server/tower_job.sh), [`selfcheck.sh`](../scripts/server/selfcheck.sh) (~180), [`render.sh`](../scripts/server/render.sh), [`decision_catcher.py`](../scripts/server/decision_catcher.py) (pulls the user's answers out of the
transcript into a decision log), [`list_ids.py`](../scripts/server/list_ids.py) (keeps the to-do list in step with commits),
[`job_notify.sh`](../scripts/server/job_notify.sh), [`render_judge.sh`](../scripts/server/render_judge.sh), [`media_check.sh`](../scripts/server/media_check.sh) (checks audio/video plays before it is sent). Lesson: a
companion that does real work needs a **toolbox of scripts** as much as MCP tools.

The table below ranks the tools this repo provides or wires in (MCP, registry, plugins, external servers). Same-named
MCP and registry tools are merged, and the browser and Blender servers are grouped.

### 13.2 Five patterns cover almost every tool

| Pattern | Shape | Build your own |
|---|---|---|
| **P1 reply-to-file** | the model answers a request that some other process left on disk; the tool writes the answer and flips a status, the waiting caller unblocks | a JSON file per request with `status: pending → answered`, written atomically (temp file + rename) under a lock; the tool validates the id and refuses a second answer |
| **P2 socket client** | the tool is a thin client for a long-running local service that owns hardware or a game (camera head, VR body, browser) | the service keeps the state and the device; the tool sends one JSON command over localhost and returns the reply. The tool never holds the device itself |
| **P3 ledger** | an append-only JSONL store with a lifecycle (open → close with evidence, hold → challenge → revise) | one module owns the file and the rules; the tool is a thin `action=` dispatcher over it (§7.2 shows the registry form) |
| **P4 check / audit** | answers "is X really working?" by measuring, not by trusting a status field | compare what was meant with what happened (e.g. text sent vs audio played), report ✓/⚠ with numbers, never "ok" from a cached flag |
| **P5 off-the-shelf** | a plugin or MCP server someone else maintains | configure it per machine; keep its secrets in git-ignored config |

### 13.3 The top 30

| # | Tool | Calls | What it does, and why it matters | How it is built | Pattern |
|---|---|---|---|---|---|
| 1 | `vr_temple` | 6,571 | the companion's body in a multiplayer VR world: join, see (players/props), feel (touches), move, look, speak, build | [`tools/system/vr_temple_tool.py`](../tools/system/vr_temple_tool.py) → a headless game client (its own systemd unit) that listens on a localhost control socket | P2 |
| 2 | Discord `reply` | 4,503 | the out-of-the-room channel: answers DMs | official Claude Code Discord plugin (§2.5) | P5 |
| 3 | `llm_reply` | 4,373 | answers background code that called `ask_iris()` (helpers' "done" notices, reflections, classifiers) | [`iris_runtime.py`](../iris_runtime.py) `llm_reply` → [`brain/iris_llm.py`](../brain/iris_llm.py) `get()` + `mark_answered()` on `state/iris_llm/<id>.json` (§2.3) | P1 |
| 4 | `act` | 1,692 | verification-first action ledger: open an action with the result you *expect to see*; it closes only with evidence, and failures leave a lesson that is shown next time | [`tools/system/act_tool.py`](../tools/system/act_tool.py) over [`brain/action_ledger.py`](../brain/action_ledger.py) | P3 |
| 5 | `wake_verdict` | 277 | after a camera event woke the model, record "acted" or "nothing" so the wake gate learns what is worth waking for | [`wake_verdict_tool.py`](../tools/system/wake_verdict_tool.py) → [`brain/wake_salience.py`](../brain/wake_salience.py) | P3 |
| 6 | `attention_smooth` | 262 | smooth camera-head pursuit of a person or object | [`attention_smooth_tool.py`](../tools/system/attention_smooth_tool.py): a ~12 Hz visual servo loop that sends the camera's own jog commands | P2 |
| 7 | `time_check` | 233 | the only trusted clock: tick count, uptime, quiet time since the user last spoke | `time_check` in [`iris_runtime.py`](../iris_runtime.py) → `brain.iris_time.get_state()`; the 1 Hz heartbeat writes `state/iris_time.json` (§3.4) | P4 |
| 8 | `chat_reply` | 221 | answers the orb app's chat box | `chat_reply` → `brain/iris_chat` marks `state/iris_chat/<id>.json` answered; the app's long-poll returns (§2.4) | P1 |
| 9 | `voice_delivery_check` | 110 | did the spoken line actually play on the speakers? (a stuck mute once ate 14 minutes of speech while `voice_speak` said ok) | [`voice_delivery_check_tool.py`](../tools/system/voice_delivery_check_tool.py): transcript vs mouth journal vs the speaker sink's log | P4 |
| 10 | `identity_stability` | 92 | daily drift audit: compares recent journal/monologue/replies with the identity files, flags only | [`identity_stability_tool.py`](../tools/system/identity_stability_tool.py) → [`brain/identity_stability.py`](../brain/identity_stability.py) | P4 |
| 11 | `malloc_trim` | 76 | hands freed native heap back to the OS and reports memory before/after | [`malloc_trim_tool.py`](../tools/system/malloc_trim_tool.py): `ctypes` call to glibc `malloc_trim(0)` + RSS from `/proc` | P4 |
| 12 | `friend_request` | 60 | a guest's request for real action is stored as an untrusted note for the owner, never executed | [`friend_request_tool.py`](../tools/system/friend_request_tool.py) → [`brain/friend_requests.py`](../brain/friend_requests.py); the only extra thing the guest gate allows | P3 |
| 13 | `adaptive_learning` | 51 | turns evidence (wake verdicts, barge-ins, memory use) into bounded weights that tune pacing and recall | [`adaptive_learning_tool.py`](../tools/system/adaptive_learning_tool.py): EWMA-bounded weights in a state file | P3 |
| 14 | Discord `react` | 43 | a quick acknowledgement (👀) without a full reply | Discord plugin | P5 |
| 15 | Discord `fetch_messages` | 42 | reads recent channel history after a restart | Discord plugin | P5 |
| 16 | `voice_speak` | 41 | speaks out loud (only when the user is in the room) | `voice_speak` → POST to the voice daemon, which drives the TTS mouth (§10.3) | P2 |
| 17 | `iris_tool_reload` | 36 | re-scans `tools/` so a tool written this minute can be called this minute | [`tools/tool_registry.py`](../tools/tool_registry.py) mtime rescan (§7.2) | — |
| 18 | `attention_follow` | 36 | keep facing a person as they move (slower, deadband pursuit) | [`attention_follow_tool.py`](../tools/system/attention_follow_tool.py) over [`brain/visual_attention.py`](../brain/visual_attention.py) | P2 |
| 19 | `study_face` | 35 | an unknown face while the owner is away: point the head, capture a burst + sheet, DM the owner, never speak | [`study_face_tool.py`](../tools/system/study_face_tool.py) (§14.5) | P2 |
| 20 | cloak-browser (`navigate`, `read_page`, `launch`, `close`, …) | 72 | a real browser for pages that need JavaScript or a login | external MCP server, configured per machine (§7.3) | P5 |
| 21 | `restart_self` | 26 | restart the session (after saving a handoff note) | writes `.tmp/restart_cc.flag`; the supervisor polls it (§1.1) | — |
| 22 | `episode_record` | 22 | records an autobiographical episode (what happened, who, how it felt) | `episode_record` in [`iris_runtime.py`](../iris_runtime.py) → the episodic store | P3 |
| 23 | Blender `search_sketchfab_models` / status | 21 | find licensable 3D models from inside Blender | `blender-mcp` (§15.1) | P5 |
| 24 | `iris_health` | 17 | ready/missing for every subsystem, with reasons | `iris_health` → the in-process verdict (§9.5) | P4 |
| 25 | `attention_gesture` | 7 | nod / shake / glide with the camera head | [`attention_follow_tool.py`](../tools/system/attention_follow_tool.py) | P2 |
| 26 | `goal` | 7 | the companion's own long-horizon goals; "next" = what to work on in free time | [`goal_tool.py`](../tools/system/goal_tool.py) | P3 |
| 27 | `memory_correct` | 5 | fixes a wrong memory in place in both the JSONL log and the vector store, keeping an audit trail | [`memory_correct_tool.py`](../tools/system/memory_correct_tool.py) → [`brain/memory_correct.py`](../brain/memory_correct.py) | P3 |
| 28 | `gpu_park` | 4 | park/un-park the GPU body (camera, servo, models) in one verified step | [`gpu_park_tool.py`](../tools/system/gpu_park_tool.py): runs each step, then checks threads and engine state live | P4 |
| 29 | `eyes_reload` | 4 | reload the camera pipeline without a stack restart, then verify fresh frames | [`eyes_reload_tool.py`](../tools/system/eyes_reload_tool.py) | P4 |
| 30 | `belief` | 4 | beliefs with provenance and confidence: hold, challenge, revise, retire | [`belief_tool.py`](../tools/system/belief_tool.py) | P3 |

Two notable gaps: `memory_search` and `memory_remember` were called only a handful of times directly in this window,
because recall mostly happens by reading the notes cascade (§3.2) and through the host's own prompts. Counting
doesn't show what is *loaded*, only what is *called*.

### 13.4 Walk-through: a P1 tool end to end (`llm_reply`)

```python
@mcp.tool()
def llm_reply(request_id: str, text: str) -> dict:
    req = iris_llm.get(request_id)                  # read state/iris_llm/<id>.json
    if req is None:                return {"ok": False, "error": "request not found"}
    if req["status"] == "answered": return {"ok": False, "error": "request already answered"}
    iris_llm.mark_answered(request_id, text)        # atomic rewrite: status=answered, reply=text
    return {"ok": True, "request_id": request_id, "kind": req.get("kind")}
```

(Simplified from [`iris_runtime.py`](../iris_runtime.py); the real one also marks the session active.) The other half is
`ask_iris()` in [`brain/iris_llm.py`](../brain/iris_llm.py), which wrote the file and is polling it. The model learns the `request_id` from the
wake text the Stop hook or the host built. To build your own: one module that owns the request files (submit, get,
mark_answered, expire), one reply tool, and one deliverer that shows pending requests to the model. Copy
`chat_reply` the same way for any other inbox.

### 13.5 Walk-through: a P3 tool (`act`)

The ledger idea is the most reusable thing on this list. The model opens an action with the **observable result
it expects** ("the orb shows the new tab"), does the work, and can only close it as `success` by citing evidence
(a test output, a screenshot path). Otherwise it closes as `failure`, `uncertain` or `abandoned`, and a failure
must carry a short lesson. The next time an action of the same kind is opened, the old lessons come back in the
reply. [`brain/action_ledger.py`](../brain/action_ledger.py) holds the JSONL store and the rules; [`tools/system/act_tool.py`](../tools/system/act_tool.py) is ~100 lines of
`action=` dispatch. It exists because the failure it guards against is real: recording *intent* as *completion*.

---

## 14. Who is here: presence, profiles and identity fusion

This section describes **mechanisms only**. The data these systems hold (person cards, face photos, voiceprints,
device addresses) is private and lives in git-ignored folders; none of it is in the repo.

There is **no single "who is here" score**. Each sensor gives its own verdict, and per-situation rules decide how
much each one counts. That keeps each signal easy to check on its own, and it means a stale or wrong sensor can
only spoil the decisions that use it.

```mermaid
flowchart LR
  subgraph net["Network (slow, coarse)"]
    ARP["presence watcher<br/>ARP table + ping sweep, 60 s"] --> DEV{"tracked device<br/>on the LAN?"}
  end
  subgraph cam["Camera (fast, needs a face)"]
    DET["RetinaFace detect"] --> EMB["ArcFace embedding"] --> FM{"max cosine vs<br/>gallery faces/person ≥ 0.45"}
    FM -->|no: frontal, sharp, below 0.30, 5× in 2 s| STR["stranger gate"]
  end
  subgraph mic["Voice (per utterance)"]
    VE["speaker embedding<br/>(WeSpeaker ONNX)"] --> VM{"max cosine vs<br/>enrolled voiceprints ≥ threshold"}
  end
  DEV -->|present / away / unknown if stale| RULES
  FM -->|current_person + confidence<br/>(sticky 8 s)| RULES
  STR --> RULES
  VM -->|matched / unknown / skipped| RULES
  RULES["per-situation rules"] --> T["tool trust for a voice turn"]
  RULES --> G["greet once on arrival (camera first, wifi as fallback)"]
  RULES --> S["unknown face + owner away ⇒ study silently + DM the owner"]
  RULES --> W["wake / don't wake the model"]
  CARDS["profiles/ person cards<br/>([[links]] → concept graph)"] -.-> RULES
```

### 14.1 Profiles: the people model

Person and topic cards are Markdown files under `profiles/<topic>/` (git-ignored), written as a **hub card** that
links out to more specific notes with `[[wikilinks]]`, the same cascade as the memory notes (§3.2).
[`brain/graph_ingest.py`](../brain/graph_ingest.py) mirrors them into the concept graph (cards → nodes, links → edges; links to nothing are dropped).
An older per-person JSON registry sits behind [`brain/person_registry.py`](../brain/person_registry.py). The working rule for the model is "open the
person's card before saying anything about them".

### 14.2 Device → person: the presence watcher (the "network watching")

The presence watcher (`scripts/*_presence.py`, cross-platform Python) answers one question: *is the owner's phone
on the home network?*

- **Detection:** every 60 s it pings the device's last-known address (to refresh the ARP cache) and reads the OS
  neighbour table (`ip neigh show` on Linux, `arp -a` on Windows), keeping only the home subnet. Every 5 polls it
  runs a parallel ping sweep of the subnet, so a device that got a new address from DHCP is found again. No
  packet capture, router API or mDNS is used.
- **Mapping:** the MAC address is the identity anchor (phones randomise MACs per network but keep one stable per
  network). One tracked MAC maps to the owner, set in a git-ignored config. A separate roster of known MACs lets
  the watcher log `unknown_device` once per run when something new joins.
- **Debounce:** present on the first hit; away only after 5 misses in a row (~5 min). The first reading after a
  start never notifies.
- **Output:** a small state file (`present`, `since`, `last_check`, `misses`, …) and an event log (`arrived`,
  `left`, `unknown_device`, …). Arrival/departure messages go through [`brain/attention_arbiter.py`](../brain/attention_arbiter.py), which makes the
  camera the primary source for "arrived" and the network the primary source for "left", with dedupe windows so
  the model doesn't greet twice.
- **Stale = unknown, never away.** Every reader treats a state file older than ~10 min as *unknown*.
  [`brain/resilience_supervisor.py`](../brain/resilience_supervisor.py) restarts a stale watcher (with a heal budget, and it respects a deliberate-off flag).

### 14.3 Face → person

- [`brain/insight_face_engine.py`](../brain/insight_face_engine.py): InsightFace `buffalo_l` (RetinaFace detector + ArcFace embedding), CUDA with CPU
  fallback. The gallery is `faces/<person_id>/*.jpg` (git-ignored); one embedding per photo, and a match is the
  **max** cosine across them (averaging hid unusual head angles). Positive ID at cosine ≥ 0.45.
- **Sticky identity:** a confident identity keeps its place in the frame for 8 s, down to a 0.30 floor, so a
  headset or a turned head doesn't flicker the name.
- **Enrolment:** the `enroll_face` MCP tool saves frames from the live video loop and hot-reloads the gallery;
  `face_db_reload` rebuilds it (and refuses to wipe the gallery if the folder is missing).
- The host only believes a change after a face has been there 5 s (or gone 15 s), and reads the settled
  `current_person` + confidence from `GET /api/v1/snapshot`.

### 14.4 Voice → person

[`voice/wren_voiceid.py`](../voice/wren_voiceid.py): a WeSpeaker ResNet34 ONNX model makes a 256-d embedding per utterance and compares it (max
cosine) against enrolled voiceprints. Tools `voiceid_status / enroll / test / config`
([`tools/system/voiceid_tool.py`](../tools/system/voiceid_tool.py)) manage it; the threshold and minimum clip length live in a small config. Verdicts:
`matched`, `unknown`, `skipped` (too short), `cold`.

In the SDK host, **only a matched voiceprint with a margin above the threshold gets full tools**; every other voice
turn is talk-only and the gate fails closed. A voiceprint is treated as a hint, not a password. Very short clips
(< 1.2 s, ≤ 4 words, no action words) can be labelled "most likely the owner" only if the owner was verified in
the last 2 minutes, no other voice was heard since, and the network says the owner is home. Even then the turn
stays untrusted.

### 14.5 Unknown faces and the stranger gate

- **Stranger gate** ([`brain/person_any.py`](../brain/person_any.py)): a face counts as a fair recognition attempt only if it is frontal
  (yaw and pitch within 20°), ≥ 64 px, detector score ≥ 0.60, sharp, best similarity to everyone < 0.30, and not
  a known fake (the liveness gate drops photos, screens and decoys). It has to be seen 5 times over ≥ 2 s before
  it is a "stranger". One alert per stranger per 10 min.
- **Study, silently** ([`tools/system/study_face_tool.py`](../tools/system/study_face_tool.py), [`brain/unknown_capture.py`](../brain/unknown_capture.py)): when an unknown face is seen and the
  owner is away (or the network state is unknown), the head turns to the face, a burst of frames and a small
  contact sheet are saved to a drafts folder, the stranger's embeddings are kept so a repeat visitor is
  recognised as the same unknown, and the owner gets a DM. **The companion never speaks to the visitor.**

### 14.6 Where it is weak (from the code's own comments)

- "Unrecognised" usually means *can't see the face from here* (angle, helmet, VR headset, gaming headset), not
  *stranger*. That is why the frontal stranger gate and the sticky identity exist; helmets and VR headsets were
  the standing false alarms.
- The network signal is slow (minutes) and only as good as one phone being on Wi-Fi; a person at the door can
  beat their phone onto the network.
- Short voice clips are unreliable (roughly 18 % error at 1 s vs 2 % at 3 s in the host's own measurement).
- InsightFace's gender/age outputs are not loaded by default and are never treated as facts.
- A dead watcher can leave a stale "present"; hence the stale-means-unknown rule and the age check in the
  self-check (§9.6).

---

## 15. Blender tooling: making pictures and scenes

The companion builds 3D scenes, renders and short music videos with Blender. There are two ways in: **live**,
through MCP servers that talk to a running Blender, and **headless**, as batch jobs on the server. A separate judge
grades the pictures before a person sees them.

```mermaid
flowchart LR
  M["the model"] -->|MCP tools| BM["blender-mcp<br/>(+ a second instance)"]
  M -->|MCP tools| BA["blender-animation-mcp"]
  BM -->|TCP localhost| AD1["add-on inside a running Blender<br/>'MCP for Blender'"]
  BA -->|TCP localhost| AD2["add-on 'Animation MCP Bridge'"]
  M -->|bash| F["fetch.py<br/>licence-gated asset download"]
  F --> R["render.sh → blender -b --python scene.py<br/>(capped systemd unit)"]
  R --> S["sheet.py<br/>contact sheet ≤ 900 px"]
  S --> J["render_judge.sh<br/>fresh claude -p, Read only"]
  J -->|score ≥ 8| H["a person looks"]
  J -->|gaps| R
```

### 15.1 Live Blender over MCP

| Server | Package | Talks to | Tool families |
|---|---|---|---|
| `blender` (and `blender-kleer`, the same package pointed at a second Blender on another port) | the open-source `blender-mcp` (FastMCP) | the "MCP for Blender" add-on, a socket server inside the Blender GUI (default `localhost:9876`) | scene/object info, viewport screenshot, `execute_blender_code`; asset search/download from Poly Haven, Sketchfab and Poly Pizza; optional AI model generators that need their own paid keys |
| `blender-anim` | `blender-animation-mcp` | its own "Animation MCP Bridge" add-on (also a localhost socket, 120 s timeout) | rig inspection (bones, limb chains, deformation probes), IK set-up, keyframes and timeline, walk-cycle validation, frame/video renders and visual review |

These servers are **not** in the tracked [`.mcp.json`](../.mcp.json): they are added per machine with
`claude mcp add` (local scope, stored in the user's Claude config) because their install paths and ports differ per
PC. The Sketchfab key lives in a git-ignored env file (`SKETCHFAB_TOKEN` / `BLENDERMCP_SKETCHFAB_API_KEY`) and is
never printed.

Use live MCP for **looking and small edits** (inspect a rig, place one object, grab a viewport shot). Anything
big goes headless.

### 15.2 Headless batch rendering: [`scripts/server/render.sh`](../scripts/server/render.sh)

`render.sh <unit-name> <command…>` is the only way a render starts on the server. It wraps the command in
`systemd-run --user --slice=iris-workers-render.slice -p MemoryMax=${MEM:-20G} -p MemorySwapMax=${SWAP:-2G}
-p OOMScoreAdjust=500 -p Nice=10`, under the shared worker slice (one memory cap for all workers together). A
runaway render is killed alone instead of taking the companion down with it; that exact crash is why the script
exists. Inside a locked-down helper (no user bus) it renders in place, inside the helper's own capped unit.

The command itself is always headless Blender:
`blender -b --factory-startup --python-exit-code 1 --python scene.py -- <args>` (`--python-exit-code` makes a Python
traceback fail the job instead of exiting 0). Scene scripts live in [`scripts/lyric_scenes/`](../scripts/lyric_scenes/) ([README](../scripts/lyric_scenes/README.md)).

### 15.3 Assets with licences: [`scripts/lyric_scenes/lib/assets/fetch.py`](../scripts/lyric_scenes/lib/assets/fetch.py)

- `fetch.py sketchfab SLUG UID`, `fetch.py polyhaven model|hdri|tex ID RES`, `fetch.py ambientcg ID RES`.
- **Licence gate first:** only CC0 and CC-BY ([`licence.py`](../scripts/lyric_scenes/lib/assets/licence.py)), checked from the site's metadata *before* downloading;
  anything else exits 3.
- **Downloaded files are untrusted:** each asset gets its own new folder, files land as `*.partial` then rename,
  zip members are checked (no absolute paths, no `..`, only allowed extensions), Poly Haven md5s are verified, and
  HTTP 429 backs off. Run it with `python3 -I`.
- **Credits:** each asset gets a `SOURCE.json`; [`credits.py`](../scripts/lyric_scenes/lib/assets/credits.py) builds `ASSETS.md` and the video-description credits, and
  fails if a CC-BY asset is missing its author or link.

### 15.4 Seeing the result without trusting yourself

- [`lib/qa/sheet.py`](../scripts/lyric_scenes/lib/qa/sheet.py) makes labelled contact sheets from files, folders or video timestamps, always ≤ 900 px and
  < 150 KB, so a picture can be read by the model without breaking the session (§11, trap 2).
- [`scripts/server/render_judge.sh`](../scripts/server/render_judge.sh) `BRIEF.md IMG… [--target REF] [--prev VERDICT.json]` runs a **fresh** `claude -p` with
  only the `Read` tool, no MCP servers and no hooks. It sees the brief and the images, never the code. It returns
  JSON: composition 0–3, lighting 0–3, materials 0–3, details 0–1, a total, and a list of fixable gaps. Exit 0 =
  ship (total ≥ 8), 1 = iterate, 2 = error. The builder never grades its own picture.
- [`scripts/server/vfx_judge.sh`](../scripts/server/vfx_judge.sh) does the same for particle effects through the effect tool's own review CLI.

**To build your own:** a socket add-on + MCP server pair for live work (or just install `blender-mcp`), one
wrapper that caps memory for headless renders, a licence-checking fetcher, and a separate judge process with no
access to the code.
