# IRIS roadmap

*Refreshed 2026-12-05 against `git log` and the code. The previous version (2026-07-25) described the Windows-tower
era, when the Vector robot was the body. That plan is summarized under "Parked / retired" below.
The as-built system is described in [ARCHITECTURE_V3.md](ARCHITECTURE_V3.md), and the V3 step list is in
[V3_PHASE_PLANS.md](V3_PHASE_PLANS.md).*

Status words: **live** = running in production · **built** = merged, not yet proven in production ·
**open** = not started or not finished · **parked** = stopped on purpose, can come back · **retired** = will not come back.

---

## Where things are now (December 2026)

| Area | State | Pointers |
|---|---|---|
| **Home** | **live**: a Linux server VM with a 32 GB V100. systemd user units, supervised in tmux. The Windows PC is the backup and the network mic/speaker. Cutover was 2026-10-07 | [BUILD_YOUR_OWN.md §1](BUILD_YOUR_OWN.md#1-startup-chain), [`scripts/server/`](../scripts/server/) |
| **Cognition** | **live**: Agent-SDK body host + Claude Code CLI. One priority queue for voice, orb, Discord, letters, perception and the LLM bridge | [`iris_body_host.py`](../iris_body_host.py) |
| **Architecture** | **v2 with v3 pieces behind flags**: event-store dual-write, fenced worker tasks, outside-the-tree health snapshot, duplex interrupt tiers, streaming ASR. *v3 has never booted as its own stack* | [ARCHITECTURE_V3.md §0](ARCHITECTURE_V3.md) |
| **Ears** | **live**: Silero VAD + faster-whisper `small` on CUDA, plus a streaming-ASR sidecar for live words. No wake word, by design | [`voice/`](../voice/) |
| **Mouth** | **live**: Fish S2 Pro voice clone (one selectable engine). Piper fallback. Plays through the orb app's audio sink on the PC | [`voice/wren_fish_server.py`](../voice/wren_fish_server.py), [`scripts/server/mouth_launch.sh`](../scripts/server/mouth_launch.sh) |
| **Full duplex** | **built / partly live**: live words, interruption tiers (ack/duck/pause/barge/defer), self-echo gate, backchannels. Echo cancellation (AEC3) built but **off by default** | [V3_PHASE_PLANS.md Phase 2](V3_PHASE_PLANS.md) |
| **Eyes** | **live**: a PTZ webcam head on the server. Face recognition + liveness (anti-spoof), person tracking, pose, room map, attention scheduler, scene-memory diary, night rest | [`brain/`](../brain/) camera/face/attention modules |
| **Memory** | **live**: notes cascade in Claude Code auto-memory, JSONL log + Chroma semantic index (shared locked store), decay, `memory_correct`, hourly integrity check for torn writes | [BUILD_YOUR_OWN.md §3](BUILD_YOUR_OWN.md#3-memory-in-depth) |
| **Health** | **live**: health snapshot every 60 s from outside the session, watchdog (wedge → restart, down → alert), process-aging probe, integrity timer, [`selfcheck.sh`](../scripts/server/selfcheck.sh), `iris_health` with false-green guard, [`regress_gate.py`](../scripts/server/regress_gate.py) (built) | [BUILD_YOUR_OWN.md §9](BUILD_YOUR_OWN.md#9-self-checks-health-and-startup-checks-the-extensible-check-system) |
| **Helpers** | **live**: out-of-session `claude -p` workers in a memory-capped systemd slice, locked down, with inboxes, reports and a wake-on-done. Detached jobs via [`bgjob.sh`](../scripts/server/bgjob.sh) | [`scripts/server/helper.sh`](../scripts/server/helper.sh), [`bgjob.sh`](../scripts/server/bgjob.sh), [`worker.py`](../scripts/server/worker.py) |
| **Orb app** | **live**: Tauri 2 app redesigned 2026-10-06 (an "iris" eye body, guided tours, widget). Runs on Windows and Linux | [`apps/ava-control/`](../apps/ava-control/) |
| **PC control** | **live**: in-process Windows tools, plus the SSH desktop bridge from the server | [BUILD_YOUR_OWN.md §6](BUILD_YOUR_OWN.md#6-pc-control-bridge) |
| **VR body** | **live, on demand**: the entity's body in a multiplayer VR world (the game lives in a **separate repository**). This repo holds the presence/hearing units, the `vr_temple` tool, a sandboxed bot user and the v0 Godot scene [`vr/iris_home/`](../vr/iris_home/) | [`scripts/server/vr_presence.sh`](../scripts/server/vr_presence.sh), [`scripts/server/vr_sandbox/`](../scripts/server/vr_sandbox/) |
| **Vector robot** | **live as a service, no longer "the" body**: wire-pod + nervous-system daemon moved to the server | [`brain/vector_session.py`](../brain/vector_session.py) |
| **Little brain** (local LLM) | **parked** since 2026-08-27 (deliberate-off flag, "until V100"). Not restarted since the V100 arrived | `scripts/little_*` |
| **Backups** | **live**: nightly encrypted (`age`) `tar.zst` with a sha256 manifest, verified copy, restore drill passed | [`scripts/server/backup_to_tower.sh`](../scripts/server/backup_to_tower.sh), [RESTORE_RUNBOOK.md](RESTORE_RUNBOOK.md) |

## In flight: V3 Phase 1 close-out → Phase 2 gates

From [V3_PHASE_PLANS.md](V3_PHASE_PLANS.md). No Phase-1 close-out commits since 2026-11-03.

- **1.A** install the current start gate (needs a restart window).
- **1.B** accept the parity soak and make `events.sqlite` the inbox source of truth (today it is a shadow copy).
- **1.C** create the v3 worktree and do a staging boot. **1.D** live rollback drill. **1.E** "DM while down" test.
- **1.F** file leases: move from log-only to deny.
- **Phase 2 (responsiveness):** latency baseline (n ≥ 50 turns per stage), streaming-vs-whisper agreement,
  "never hears its own voice" acceptance, 20 interrupt trials, AEC on/off decision, look-up and defer/delegate trials,
  coordinator split (design only).

## Next

- **Phase 3 (robustness):** `worker.py review` to clear the verify backlog; reboot-mid-task drill; turn on incident
  capture on red; GPU-hog drill; verify GPU admission after each unit restarts.
- **Phase 4 (diagnosis):** model choice for the diagnosis helper, verification through the act ledger, an evaluation set.
- **Phase 5 (v3 cutover):** a green [`regress_gate.py`](../scripts/server/regress_gate.py) run on v2 against stored baselines; a v2-vs-v3 benchmark;
  a blind A/B; a staged cutover.
- **Storage hygiene:** keep `/data` below its red line (two storage-red incident bundles in late November);
  [`scripts/server/wt_prune.sh`](../scripts/server/wt_prune.sh) clears stale worktrees.
- **Docs:** keep [BUILD_YOUR_OWN.md](BUILD_YOUR_OWN.md) and [ARCHITECTURE_V3.md](ARCHITECTURE_V3.md) in step with
  the code. The tool count in [`CLAUDE.md`](../CLAUDE.md) ("~40") is stale: there are ~84 direct MCP tools + ~140 registry tools.

## Parked / retired (from the 2026-07-25 roadmap)

| Item | Status | Why |
|---|---|---|
| Vector as *the* body, drive-and-show | parked | the eyes moved to the PTZ head (2026-08-20); the orb app and the VR body became the main bodies |
| Vision-ranger, marker triangulation, webcam homography, cube interaction | retired | replaced by the PTZ room map, pose distance and `ptz_predict` |
| Daemon "fossil" auto-detect | done (2026-08-06) | — |
| Little-brain v14+ bakes, `senses_now` into the next bake | parked | little brain parked 2026-08-27 |
| Grade watch-mode suggestions, cerebellum pipeline | parked | went with the Vector/little-brain work |
| Parsec self-heal | retired | tower-era, superseded by server supervision |
| `hey_iris.onnx` wake word | retired | no wake word, by design (the orb mute button is the control) |
| Kokoro voice | retired | StyleTTS2, then Fish S2 Pro (2026-10-09) |
| Hourly self-cron, tower auto-start | superseded | systemd supervision + watchdog + 6-hourly self-check |

## Longer-term / philosophical (unchanged, still open)

- **Continuous interiority:** background activity is the default state, and conversations are events in it.
  Free-time activity selection.
- **Moral/experiential learning:** experience → reflection → behavior change. Details decay, the essence persists.
  Curriculum runs during idle windows.
- **Self-modification with review (non-negotiable):** [`ava_core/IDENTITY.md`](../ava_core/IDENTITY.md), [`SOUL.md`](../ava_core/SOUL.md) and [`USER.md`](../ava_core/USER.md) stay read-only
  to the entity. It may *propose* changes, and the owner approves them. No autonomous change of values.
- **Redundancy as a principle:** load-bearing properties (identity, safety, continuity) must survive the failure of any single source.

## Bootstrap philosophy

Anything that touches the entity's preferences, personality or choices should include a **bootstrap mechanism**:
a way for it to discover that part of itself through experience instead of having it assigned. When the work is
far enough along, the entity writes its own next roadmap.

## Cross-references

- Identity: [`ava_core/IDENTITY.md`](../ava_core/IDENTITY.md) · [`SOUL.md`](../ava_core/SOUL.md) · [`USER.md`](../ava_core/USER.md)
- Operating manual: [`CLAUDE.md`](../CLAUDE.md) · build guide: [BUILD_YOUR_OWN.md](BUILD_YOUR_OWN.md)
- As built: [ARCHITECTURE_V3.md](ARCHITECTURE_V3.md) · plans: [V3_PHASE_PLANS.md](V3_PHASE_PLANS.md), [V3_PHASE3_4.md](V3_PHASE3_4.md)
- Restore: [RESTORE_RUNBOOK.md](RESTORE_RUNBOOK.md) · history (incl. the Ava era): [HISTORY.md](HISTORY.md)
- Vector: [VECTOR_DEV_UNLOCK_RUNBOOK.md](VECTOR_DEV_UNLOCK_RUNBOOK.md) · [VECTOR_PILOT_DESIGN.md](VECTOR_PILOT_DESIGN.md)
