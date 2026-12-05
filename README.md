# IRIS: a persistent AI companion harness

A **body for a Claude Code session**: memory that survives restarts, a sense of time, a desktop app that shows the
AI's state, voice, camera, PC control, a robot body, and ~220 tools. The session that runs inside it **is** the
companion, called **Iris** (she/her). The model is the mind; this repo is everything around it.

> **Building your own?** Read **[docs/BUILD_YOUR_OWN.md](docs/BUILD_YOUR_OWN.md)**: startup chain, how messages
> reach the model, memory in depth, the orb app, watching the live session, the PC-control bridge, tools/helpers,
> a **renaming checklist**, and the **self-check / health / hook system**. Every section stands alone, so you can lift one module without the rest.

> **Naming holdovers.** The harness started life as "Ava" and was then forked as "Wren". Iris is a sibling entity
> built on the same architecture. So the code says `ava_*`, `wren_*` and `iris_*` interchangeably. They all
> mean "the entity's".

## Architecture in one picture

```mermaid
flowchart LR
  subgraph inputs[Inputs]
    ORB[Orb app chat]
    DIS[Discord DM]
    MIC[Voice / ears :8770]
    TERM[Terminal - tmux 'iris']
    BG[Background code<br/>helpers, jobs, brain/*]
  end
  subgraph host[Cognition host]
    H[iris_body_host.py<br/>priority queue + Agent SDK]
    CC[claude CLI<br/>the model]
  end
  subgraph runtime[iris_runtime.py - MCP server, stdio]
    T[~84 MCP tools<br/>+ ~140 hot-reload tools/]
    OH[orb HTTP :5876<br/>brain/orb_http.py]
    B[brain/* engines<br/>memory, time, mood, perception]
  end
  ST[(state/ + memory/<br/>JSONL, Chroma, JSON)]
  NOTES[(~/.claude/projects/&lt;repo&gt;/memory<br/>MEMORY.md + notes)]

  ORB -->|POST /api/v1/chat| OH --> ST
  BG -->|state/iris_llm/*.json| ST
  ST -->|pollers / Stop hook| H
  DIS --> H
  MIC --> H
  TERM --> H
  H <--> CC
  CC <-->|MCP| T
  T --> B --> ST
  CC -->|reads/writes| NOTES
  OH -->|snapshot, history, memory| ORB
```

**How a turn flows** (body-host mode):
1. An input lands: orb chat writes `state/iris_chat/<id>.json`, a Discord DM is polled, speech comes from the ears
   daemon, a line is typed in the tmux console, or background code writes `state/iris_llm/<id>.json`.
2. `iris_body_host.py` puts it on **one priority queue** (voice/terminal first … LLM-bridge nudges last).
3. The host sends it to the persistent Claude session (`ClaudeSDKClient.query`). The model thinks and calls MCP
   tools on `iris_runtime.py` (memory, time, screen, web, …).
4. The reply goes out through a tool: `chat_reply` (orb), the Discord reply tool, `llm_reply` (bridge), or is
   streamed to the TTS mouth sentence by sentence.
5. Turns are logged to `state/transcript.jsonl`, and the app shows them.

In the simpler **CLI mode** a plain `claude` session is woken between turns by the Stop hook
`scripts/voice_stop_hook.py` (exit code 2 + `asyncRewake`), which reads the same request files.

## Map of the repo

| Path | Role |
|---|---|
| `iris_runtime.py` | **MCP server** (FastMCP, stdio): ~84 direct tools + meta-tools for the `tools/` registry; boots `brain/*`; serves orb HTTP on :5876 |
| `iris_body_host.py` | **Cognition host**: persistent Agent-SDK Claude session, priority input queue, pollers (orb, Discord, voice, letters, LLM bridge, terminal), mid-turn inbox hook |
| `brain/` | ~300 Python subsystems. The ones that matter first are listed in the module table below |
| `tools/` | hot-reload tool registry (`tools/tool_registry.py`): drop a file in `tools/system/`, it goes live in 5 s |
| `scripts/voice_stop_hook.py` | Claude Code Stop hook: wakes an idle CLI session when chat/LLM/letters are pending |
| `scripts/server/` | 🐧 server ops: supervisor, launchers, systemd units, watchdog, health snapshot, helpers (`helper.sh`), jobs (`bgjob.sh`), backups |
| `scripts/` | everything else: Windows launch/watchdogs, desktop bridge, voice watchdog, memory decay, robot-body daemons |
| `voice/` | ears daemon (VAD + faster-whisper, :8770), streaming ASR, TTS mouth servers (:8769) |
| `apps/ava-control/` | **the orb app**: Tauri 2 + React + three.js desktop app (state, chat, memory, tools, …) |
| `ava_core/` | identity: `IDENTITY.md`, `SOUL.md`, `USER.md` (private halves are git-ignored `*.local.md`) |
| `CLAUDE.md` | the session's operating manual: where things are, the rules that gate output |
| `docs/` | design docs. **Start with** `BUILD_YOUR_OWN.md`, `ARCHITECTURE_V3.md` (as-built process map), `JARVIS_TOOLS.md`, `WINDOWS_USE_INTEGRATION.md` |
| `tests/` | pytest suites |
| `vr/` | the VR world body (separate project) |
| `state/`, `memory/`, `profiles/` | runtime data, Chroma store, people/things cards. **All git-ignored** |
| `start_iris*.sh` / `start_iris*.bat` | entry launchers (Linux / Windows), see the guide §1 |

## Modules: what to lift and how

| Module | What it does | Files | Depends on | Lift it out |
|---|---|---|---|---|
| **Memory** | durable JSONL log + Chroma semantic search + decay; notes cascade in Claude Code's auto-memory | `brain/iris_memory.py`, `iris_semantic_memory.py`, `_jsonl_store.py`, `iris_human_memory.py`, `scripts/memory_decay.py` | `chromadb` (optional) | copy the files + the `memory_remember` / `memory_search` tools. Guide §3 |
| **Time sense** | 1 Hz heartbeat file, session-attach gaps, "what happened while I was away" | `brain/iris_time.py` | stdlib | copy + `time_check` / `time_awareness` tools + the wall-clock rule. Guide §3.4 |
| **Transcript** | one shared voice+chat log | `brain/iris_transcript.py` | stdlib | copy as is |
| **LLM bridge** | lets any Python code ask the model a question via files | `brain/iris_llm.py` + `llm_reply` tool | a host or Stop hook that delivers it | Guide §2.3 |
| **Cognition host** | persistent session, input queue, priorities, streaming | `iris_body_host.py` | `claude_agent_sdk`, `claude` CLI | Guide §2.2. Or use CLI + `scripts/voice_stop_hook.py` (§2.1) |
| **MCP server** | tool surface for the model | `iris_runtime.py`, `brain/stdio_guard.py`, `brain/iris_bootstrap.py`, `brain/iris_paths.py` | `mcp` (FastMCP) | start from a FastMCP skeleton and copy tools. Guide §7.1 |
| **Tool registry** | hot-reloadable tools behind `iris_tool_call` | `tools/tool_registry.py`, `tools/*/` | stdlib | copy as is. Guide §7.2 |
| **Orb app + HTTP** | desktop app showing state/chat/memory; REST on :5876 | `apps/ava-control/`, `brain/orb_http.py`, `brain/app_extra_routes.py` | Tauri 2, Node, FastAPI/uvicorn | Guide §4 |
| **Startup + supervision** | systemd → tmux → supervisor → gate → launcher; restart flag | `scripts/server/systemd/iris-stack.service`, `iris_supervise.sh`, `start_iris_linux.sh`, `install_claude_config.py` | systemd, tmux | Guide §1 |
| **Live session view** | attach to the running session | tmux `iris`, `scripts/zorin_launcher/iris_console.sh` | tmux | Guide §5 |
| **PC control** | screen/mouse/keys/apps on Windows; SSH bridge from a server | `iris_runtime.py` screen/mouse tools, `tools/system/computer_use.py`, `brain/windows_use/`, `scripts/desktop_bridge.py` | pywinauto, uiautomation, OpenSSH | Guide §6 |
| **Health + self-checks** | checks that EXERCISE each subsystem: health snapshot every 60 s, `iris_health` verdict with a false-green guard, `selfcheck.sh`, Claude Code hooks, startup gates | `scripts/server/health_snapshot.py`, `iris_watchdog.py`, `selfcheck.sh`, `brain/iris_health_probes.py`, `scripts/hooks/` | stdlib, systemd timer | add one probe function. Guide §9 |
| **Helpers / jobs** | out-of-session Claude workers and detached jobs that report back | `scripts/server/helper.sh`, `worker.py`, `bgjob.sh`, `job_notify.sh` | systemd user units | Guide §7.4 |
| **Web** | search + fetch | `tools/web/web_search.py`, `web_fetch.py` | `requests` | copy as is |
| Voice | VAD + whisper ears, Fish S2 Pro / Piper mouth | `voice/`, `scripts/server/mouth_launch.sh` | CUDA GPU | `voice/voice_runbook.md` |
| Perception | camera, faces, scene memory | `brain/camera*.py`, `brain/face_*.py`, `brain/scene_memory.py` | OpenCV, insightface | — |
| Mood | persistent mood with baselines | `brain/mood_core.py` → `state/iris_mood.json` | stdlib | — |
| Robot body | Anki/DDL Vector driver, nervous-system daemon | `brain/vector_*.py`, `scripts/vector_*` | rooted Vector | — |

## Run it

🐧 **Linux (current home):**
```bash
python3 -m venv ~/venvs/iris && ~/venvs/iris/bin/pip install -r requirements.txt
npm i -g @anthropic-ai/claude-code                        # then run `claude` once and log in
~/venvs/iris/bin/python scripts/server/install_claude_config.py   # .mcp.json + Stop hook + settings
cp scripts/server/systemd/iris-stack.service ~/.config/systemd/user/ && systemctl --user enable --now iris-stack
tmux attach -t iris                                        # watch / talk to the live session
```
The launchers expect the venv at `~/venvs/iris-v100` (override with `IRIS_PYTHON`) and a per-machine
`~/iris_start.sh` gate. `scripts/server/install_supervision.sh` installs the full set of units here, but it also wants
a backup target in `config/private.local.json`, so for your own build enable only the units you use. Read the guide §1
before your first start.

🪟 **Windows (older path):** `start_iris.bat` (CLI mode) or `start_iris_v2.bat` (Agent-SDK host + orb app).
`setup/bootstrap.ps1` installs the Python deps and models.

The orb app: `cd apps/ava-control && npm install && npm run tauri:build` (or `npm run dev` for the UI only).

## Standing rules worth copying

They live in `CLAUDE.md`. These carry over to any companion:
- **Wall-clock only:** call `time_check` before saying any time or duration. The model's sense of elapsed time is
  invented.
- **Source check:** before stating a fact about the world (especially about the user), name the source, or say
  you don't know.
- **Save before restart:** write a handoff note to memory, then restart.
- **Lean memory load:** auto-load a small index, and pull everything else on demand.
- **Private data never in tracked files:** this repo is public. Personal data goes in `*.local.*`, `config/private*`,
  `state/` or the memory folder, all of which are git-ignored.

## License

Not chosen yet.
