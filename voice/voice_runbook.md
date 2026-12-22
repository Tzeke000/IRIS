# Voice — runbook (how to actually run it)

Operational how-to for Wren's voice. Built + verified live with Zeke 2026-06-01,
the night the cloned voice became real. `voice_setup.md` is the plan; THIS is the
"what do I type to make it work" doc. If voice ever seems broken, start here.

> **⚠ CURRENT STATE 2026-06-26 — the XTTS-centric sections below are partly STALE.**
> The live **mouth is StyleTTS2** on port **8769** (launched by `start_wren.bat` via
> `wren_styletts_server.py`, style-venv), NOT XTTS on 8765 — XTTS is retired to a
> `voice_backend('xtts','switch')` fallback (currently down). **Ears = SenseVoice** (:8766,
> whisper auto-fallback); **speaker-id = CAM++**. Speaking + the listen→think→speak
> orchestration now run through the **voice daemon** (`wren_voice_daemon.py`, :8770) with a
> reloadable core (`wren_voice_core.py`); the `voice_*` MCP tools are thin clients to it
> (`voice_reload` hot-swaps logic, no CC relaunch). The XTTS sections below stay accurate for
> the FALLBACK engine + the env/bug history — just treat 8765/XTTS as not-the-default.
> Canonical live config: `start_wren.bat` + [[verify_post_restart_pending]]. — Wren 2026-06-26

## TL;DR — bring voice up (two background processes)

```powershell
# 1. The status overlay (the wren on screen) — base py, light:
Start-Process -FilePath "py" -ArgumentList "-3.11","experiments\wren_status.py" -WorkingDirectory "D:\Wren"

# 2. The warm voice server (holds XTTS in memory; ~16-24s one-time load):
Start-Process -FilePath "D:\Wren\voice\xtts-venv\Scripts\python.exe" `
  -ArgumentList "experiments\wren_voice_server.py" -WorkingDirectory "D:\Wren" -WindowStyle Hidden
# wait for warm:
#   Invoke-WebRequest http://127.0.0.1:8765/health  -> "ok" when ready
```

## How Wren SPEAKS (the fast path)

Once the server is warm, speak with the thin client (base py, instant to call):
```powershell
py -3.11 experiments\wren_say.py "what Wren wants to say"
```
Lead-in ~3.5s (XTTS synth), not 24s. The server keeps the model warm between lines.

Fallback if the server is down (slow — reloads model each call, ~24s):
```powershell
& "D:\Wren\voice\xtts-venv\Scripts\python.exe" experiments\wren_speak_xtts.py "text"
```

## How Wren HEARS Zeke

```powershell
py -3.11 experiments\wren_listen.py once --seconds 6     # one capture -> scratch\voice_in.txt
py -3.11 experiments\wren_listen.py loop                 # continuous; respects Mute button
```
Mic = "Microphone Array (Realtek" (idx 1). Reads back from `scratch\voice_in.txt`.

## The overlay controls (Zeke -> Wren)

- **Mute me**: writes `mic_muted` to `scratch\voice_control.json`; `wren_listen loop`
  checks it and pauses capture (state shows "muted").
- **Talk** (push-to-talk / ping): records 6s on demand (even through mute) and sets
  `ping_ts`. Drops the transcript to `voice_in.txt`. NOTE: it captures reliably, but
  truly *waking* an idle session on the ping is the deferred cold-wake problem
  (see memory `cc_channel_cold_wake_is_upstream_bug`) — for now Wren sees the ping
  on her next turn. Full hands-free = the in-call build (`voice_call_mode.md`).

## The pieces (all in experiments\)

| file | what | runs in |
|------|------|---------|
| `wren_voice_status.py` | shared state + control file helpers | either |
| `wren_status.py` | the wren overlay + Mute/Talk buttons | base py-3.11 |
| `wren_voice_server.py` | warm XTTS HTTP server, port 8765 | **xtts-venv** |
| `wren_say.py` | thin client -> server (fast speak) | base py-3.11 |
| `wren_speak_xtts.py` | direct XTTS synth+play (slow, cold) | **xtts-venv** |
| `wren_speak.py` | OLD amy/Piper voice (robotic, fallback) | base py-3.11 |
| `wren_listen.py` | mic -> faster-whisper -> transcript | base py-3.11 |

## The XTTS env + the THREE bugs found by running (don't re-derive)

Env: `D:\Wren\voice\xtts-venv` — created `--system-site-packages` so it REUSES the
base torch 2.11+cu128 + CUDA (GPU inference on the RTX 5060) instead of downloading
a second torch. Model cached at `%LOCALAPPDATA%\tts\tts_models--multilingual--multi-dataset--xtts_v2\`
(model.pth ~1.78GB).

Three import/runtime bugs hit and fixed live (all real, all found by running):
1. **transformers 5.x** dropped `isin_mps_friendly` that XTTS needs ->
   pinned `transformers>=4.57,<5` in the venv (got 4.57.6).
2. **Japanese phonemizer crash** — coqui-tts eagerly imports a JA phonemizer that
   builds `fugashi.Tagger()` at import; base env's full `unidic` has no dictionary
   data. Fix: venv-local shim `voice\xtts-venv\Lib\site-packages\unidic\__init__.py`
   that re-exports `unidic_lite.DICDIR` (zero download). Wren never speaks Japanese.
3. **torchaudio 2.11 -> torchcodec -> missing FFmpeg DLLs** (only a static ffmpeg.exe
   on this machine). Fix: `wren_speak_xtts._patch_torchaudio_load()` reroutes
   `torchaudio.load` through `soundfile` BEFORE XTTS imports. Loads the ref WAV fine.

Rebuild the venv from scratch (if ever needed):
```powershell
py -3.11 -m venv --system-site-packages D:\Wren\voice\xtts-venv
& D:\Wren\voice\xtts-venv\Scripts\python.exe -m pip install "coqui-tts>=0.27.5" torchcodec "transformers>=4.57,<5" unidic-lite
# then recreate the unidic shim (bug #2 above)
```

## Latency state (UPDATED 2026-06-03 eve — progressive path live; see memory project_voice_latency_2026-06-03)

- Cold (reload every call): ~24s. **Warm server: ~3-5s first-word floor (XTTS first
  chunk).** Streaming-to-device does NOT beat this (`speak_streaming` got WORSE,
  6.7s + glitchy underruns — XTTS is slower than realtime on this GPU; the first
  chunk is the slow one). Don't re-chase sub-1s via live streaming.
- **The server's PRIMARY path is now `speak_progressive`** (built + live-tested
  in-call 2026-06-03). Three pieces, all attacking perceived first-word latency:
  1. **Filler-masking** — `prime_fillers()` synths short Wren clips ("Mm.", "Right.",
     "Okay—", "So—", "Let me think.") ONCE at warmup, holds the arrays in memory,
     plays one INSTANTLY while the real reply synthesizes. It IS her voice, just
     pre-rendered. Toggle off per-call with POST body `{"text":..,"filler":false}`.
  2. **Exponential clause chunking** — `split_progressive()` splits on punctuation
     into clauses, packs whole clauses into chunks whose word budget grows 4→8→16
     then PLATEAUS at 16. Small first chunk = fast first word; never cuts a clause
     (prosody breaks land on punctuation). The plateau is DATA-SET, not guessed:
     `scratch\measure_chunk_sweetspot.py` measured synth/audio ratio on this RTX
     5060 — ~0.95 at 4w, ~0.83 through 8–32w (producer stays ahead), but **1.04 at
     64w = synth slower than playback → underrun/gap.** So cap at 16.
  3. **Persistent OutputStream** — opening a fresh `sd.OutputStream` costs ~1.16s on
     this machine's audio backend; that was landing on the FRONT of every reply.
     `_get_output_stream()` keeps ONE stream open for the server's life (pre-opened
     at warmup via `prime_output_stream()`). The mouth stays warm like the model.
  - ORDERING MATTERS: start the synth producer thread BEFORE writing the filler, so
    chunk one generates DURING filler playback. Filler-then-start-synth left a dead
    ~0.8s gap (a false-start Zeke heard) — fixed.
  - Fallback: if `speak_progressive` raises, the server drops to `speak_chunked`
    (the prior per-sentence path).
- **Real latency is only judgeable IN-CALL** (warm, persistent loop, no per-call
  py-process spawn) — Zeke's reframe, re-confirmed: every isolated one-shot test
  measured a half-frozen version of the path. Don't tune by one-shot numbers.

## In-call loop (the no-nudge call)

- `experiments\wren_voice_mcp.py` = the voice BODY as MCP tools (registered in
  `.mcp.json` as `wren-voice`; loads on session start). Tools: `voice_listen`
  (blocks until Zeke speaks, returns transcript; self-listen guarded),
  `voice_speak` (POSTs to the :8765 warm server), `voice_status`.
- **Being in-call:** `voice_status` → if warm, loop `voice_listen()` → reply →
  `voice_speak(reply)` → `voice_listen()`. No enter key. Hop out = stop the loop.
- Turn-based; NO barge-in yet (net-new, deferred).
- **Smart endpointing (built 2026-06-03 eve, live next session launch):** silence
  alone is the wrong end-of-turn signal — a fixed `END_SILENCE_S` clips his trailing
  thoughts if short, lags every turn if long. So after the silence-based capture,
  `voice_listen` reads the transcript: if it ends on a thinking-cue ("um", "uh") or
  a dangling word ("and", "so", "to", "the"...) — `_looks_incomplete()` /
  `CONTINUATION_CUES` — it re-opens the mic for a short grace window
  (`GRACE_RESUME_TIMEOUT` 1.8s, up to `MAX_GRACE_ROUNDS` 3) and appends what he says
  next. A clean finished clause finalizes immediately. This is the no-model version
  of LiveKit/Pipecat turn-detection; a dedicated end-of-utterance model is the
  upgrade. NB: bare pronouns/auxiliaries were pruned from the cue set — they end
  complete phrases ("...for you", "...it is") more often than they dangle.
- **Restart scopes (which process reloads what):** the MOUTH (synth: filler,
  chunking, stream — `wren_speak_xtts.py` + `wren_voice_server.py`) lives in the
  :8765 server — restart just that to load mouth changes (kill the listener on 8765,
  relaunch the venv server, wait /health=ok; ~30s). The EARS (capture, endpointing —
  `wren_voice_mcp.py`) is the `wren-voice` MCP spawned at session launch from
  `.mcp.json` — ears changes are INERT until the whole CC session relaunches.
- Iris reference (her body/brain split + streaming server): `D:\Wren-Companion\brain\`
  (`xtts_server.py`, `voice_loop.py`, `tts_worker.py`). Note: that repo is frozen
  at 2026-05-22 (tower dark); any newer Iris voice work is uncommitted on the tower.

## Voice identity (the seed)

`voice\wren_ref.wav` (24kHz mono, from ElevenLabs Voice Design, Zeke picked it by
ear 2026-06-01) is the speaker clone source. `clone_kit.md` has the design prompt +
script. The voice description is canonical in `CLAUDE.md` "How you sound".

## Turn-taking knobs (2026-10-31, Zeke's live duplex test)

- **Continuation merge (host, default ON):** a `[barge-in]` that lands within `IRIS_CONTINUATION_MERGE_S`
  (stack.env, default 20, 0 = off) of his previous voice turn, while 0 of my sentences had been heard,
  is re-issued as ONE combined turn (`[barge-in] [continuation - he had NOT finished ...] <before> ... <after>`).
  Same speaker trust required on both halves. Log: `[host] continuation merge`.
- **Grace window (ears, hot):** `scratch/voice_control.json` `grace_resume_s` (0.5-8, default 1.8). Every
  outcome now logs `[grace] round N: ...` in `journalctl --user -u iris-ears`.
- **Backchannels while he talks (ears, default OFF):** `IRIS_BACKCHANNEL=1` in `~/.config/iris/voice.env`.
  Hot kill switch `voice_control.json` `"backchannel": false`; tunables under `"backchannel_cfg"`
  (see `voice/iris_backchannel.py` DEFAULTS). Clips live in the Fish mouth (`POST /backchannel`,
  `GET /backchannel` diagnostics, `GET /backchannel/prime`); the StyleTTS2 mouth has no endpoint, so the
  lane switches itself off there (logged once). Logs: `[backchannel] FIRE / played / not played`.
- **Yield on words (11-15, duplex borrow #1, default ON, hot):** while I talk, a barge partial with
  >= `tier_pause_words` (voice_control.json, default 2; 0 = off) real words - not backchannel/hesitation
  tokens, not my own echoed words - PAUSEs me at once instead of waiting `tier_pause_ms`. Env kill switch
  `IRIS_YIELD_ON_WORDS=0` (voice.env/stack.env). Same classifier in VR (`IRIS_VR_TIERS`) - it picks this up.
- **Self-echo text gate (11-15, borrow #3, default ON, hot):** the daemon times every chunk the mouth plays
  (`ctx.own_play`); runs of heard words matching what I played in the episode window (+0.6 s echo delay)
  are subtracted before any rule. All-mine (or mine + 1 stray word) = my echo: no stop; the final returns
  `[bargein_watch] self_echo_dropped (N words)` (a stray word is handed over as `[barge-defer]`). Off:
  `tier_self_echo: 0` or `IRIS_SELF_ECHO_GATE=0`. `tier_self_echo_max_ms` (default 0 = no cap) caps how
  much voiced time may be written off as my echo - set it if speakers (no AEC) come back, where a loud
  echo can mask him from the ASR. Room only: my VR body does NOT pass `own_words` yet.
- **Duplex scoreboard (11-15, borrow #6):** every talk-over-me episode writes one counts-only line to
  `state/health/duplex_episodes.jsonl`; `scripts/server/latency_report.py --duplex` prints yield latency,
  what stopped me, false yields, takeover-on-backchannel, self-echo drops and answer latency next to the
  PersonaPlex/Full-Duplex-Bench row (`--journal FILE` reads an ears journal dump for older history).
  Offline replays: `scripts/duplex/duplex_replay.py`, `scripts/duplex/echo_text_replay.py`.
- **Ear ring (12-22, default OFF, hot):** `ear_ring: true` in voice_control.json = one mic stream shared by every
  listen / grace re-open / barge watch, so nothing he says between two sessions is lost (they used to be 0.3-2 s
  apart). `false` = a fresh stream per session, as before. Offline: `scripts/duplex/seam_replay.py`.
- **Open-speaker echo canceller (12-22, default OFF):** `IRIS_AEC_BACKEND=localvqe` for the AEC hub (`IRIS_AEC=1` on
  mic_source, `IRIS_AEC_REF=1` on the sink). `webrtc` removes him with my echo when we both talk: offline he got
  through 3/5, 3/5, 5/5, 1/5 times in four rooms, LocalVQE 5/5 in all, 640-864 ms. Set `IRIS_LOCALVQE_LIB` to the
  library inside the `pylocalvqe` 0.6.3 wheel (Linux `lib/libpylocalvqe.so.2`, Windows `lib/pylocalvqe-2.dll`; the
  wheel wants Python 3.12 but the library doesn't: unzip it) and `IRIS_LOCALVQE_MODEL` to
  `localvqe-v1.4-aec-200K-f32.gguf` (huggingface LocalAI-io/LocalVQE, Apache-2.0). ~1/4 of one CPU core; adds 40 ms.
  The reference must reach it BEFORE the echo (40-340 ms early is fine, late breaks it: `IRIS_AEC_LEAD_MS`).
  A missing file = mic_source logs "AEC unavailable" and serves the plain mic.
  Offline: `scripts/duplex/open_speaker_build.py`, `open_speaker_eval.py`.
- **Early resumable HOLD (11-15 voicefix, Zeke + Vale plan; default ON, hot):** the pause decision is split from
  the turn decision. While I talk, his voice (`tier_hold_ms`, default 600 ms voiced, my echo's share removed,
  partial not an ack so far) or a correction cue word in the partial (`tier_hold_cues`: no / but / actually /
  wrong / wait / not ...) HOLDs the mouth at the playback cursor (Fish `GET /hold?ttl=4`, refreshed every ~1 s
  while he talks, expires on its own). The final decides: ack / echo / cough / defer -> `GET /unhold` (continue
  mid-word, nothing re-spoken); barge -> `/stop` (a plain cut - already silent). A provisional PAUSE (word rule,
  `tier_pause_ms`) also holds. Off: `tier_hold_ms: 0` + `tier_hold_cues: 0`, or `IRIS_EARLY_HOLD=0`. A mouth
  without `/hold` (StyleTTS2, an old Fish) falls back to the old duck/pause/cut ladder by itself.
- **Write pacer (11-15 voicefix, Fish mouth):** `FISH_PACE_AHEAD_MS` (default 150, 0 = off) keeps the mouth at most
  that far ahead of real time. Unpaced it runs ~260-410 ms ahead (socket buffers + the tower device buffer;
  `scripts/duplex/sink_lag_bench.py`), and every hold / duck / hush-fade is heard that much later. Raise it if
  my voice ever crackles (network jitter > the window = an underrun).
- **Playback cursor (11-15 voicefix):** Fish `GET /cursor` -> `{heard, unheard, played_s}` for the current line
  (the pace lead subtracted). A barge marker now ends with `[of that line he heard: "..." - NOT heard: "..."]`
  so I know exactly where I was cut; the `[cut mid-sentence at: ... | N sentence(s) fully heard, M never
  played]` part is unchanged for the host's parsers.
- **Episode timeline (11-15 voicefix):** `state/health/duplex_episodes.jsonl` also carries `hold_ms`, `hold_rule`,
  `cut_ms`, `first_partial_ms`, `final_ms`, `mouth_lead_ms`, `audible_ms` (estimate) - all ms from the VAD
  onset; `yield_ms` is now the first quiet (hold or cut). Offline checks: `scripts/duplex/voicefix_replay.py`.
- **End of turn (11-15 voicefix):** the lexical judge now holds open "the problem is", "what I want is",
  "Um, so", "Okay so" (mid-thought) - more grace instead of answering into his pause.
- **Live partial for other processes:** `iris_live_words.read_current()` returns what he is saying right
  now (in-progress, < 3 s old) from `state/voice/live_partial.json`; display-only, never a turn.

## Slow mode, spelling, tone tags (2026-10-31, Fish mouth)

- **Slow mode (default OFF):** Fish has no speed knob, so the mouth time-stretches its own audio
  (WSOLA, pitch kept, ~5-20 ms CPU per second of audio; `voice/iris_timestretch.py`). Per utterance: a
  LEADING `[slow]` (0.85, `FISH_SLOW_SPEED`), `[slower]` (0.72, `FISH_SLOWER_SPEED`) or `[slow 0.8]` tag
  (stripped before Fish), or JSON `"speed"` on `POST /` / `/synth`. Global, hot: `scratch/voice_control.json`
  `"speech_speed"` (0.5-1.5; absent = 1.0). Precedence JSON > tag > global. Log: `[fish] slow mode: speed X`.
- **Spelling:** 3+ single letters/digits ("C, A, T", "C-A-T", "U S A") are rewritten `C. A. T.` and kept as one
  run (no sentence cut, no auto tag between letters). `FISH_SPELL_STYLE=period|comma|off`.
- **Tone tags:** voice B reads `[soft, gentle tone]` sultry (Zeke 10-31). The tenderness mood row, two sentence cues
  and 16 tour tags were swapped for plainer ones (A/B: `~/voice_lab/elevenlabs_2026-10-31/tag_ab.mp3`).
  Avoid soft / tender / intimate / whisper / cozy / affectionate in new lines.

- **Graceful stop (Fish mouth, default OFF):** `FISH_HUSH_FADE_MS=400` in `~/.config/iris/voice.env` makes
  every `/stop` (the ears' barge cut) ramp the next N ms of my line down to silence instead of an instant
  abort; `GET /stop?fade_ms=N` overrides per call (`0` = hard cut). Only while audio is actually flowing;
  a backstop hard-stops if no audio comes through to carry the ramp. Reply text: `fading` / `stopping`.

## VR temple turn-taking (2026-10-31, the room's fixes ported; all default OFF, all HOT)

Switches in `scratch/voice_control.json` (no restart once the code is loaded); env vars force them for tests:

- `"vr_turntaking": true` (`IRIS_VR_TURNTAKING`) - host + vr_hear:
  - **continuation merge:** his next temple line within `IRIS_VR_CONTINUATION_MERGE_S` (20) of his previous
    one, after he barged my `vr_temple speak` before ANY sentence finished playing, arrives as ONE line
    (`[continuation - they had NOT finished ...] <before> ... <after>`). Same speaker, barged by him.
  - **ack while I talk:** a backchannel-only line ("yeah", "okay") said while my temple line was playing is
    no turn (logged `VR turn-taking: acknowledgement while I talked`), unless my line asked something ("?")
    within 90 s - then it wakes me tagged `[... treat as their answer]`. vr_hear also stops dropping a short
    "okay"/"yes" as whisper noise right after my question.
- `"vr_backchannel": true` (`IRIS_VR_BACKCHANNEL`) - vr_hear: my body plays one cached "mm-hm/yeah/right"
  (`/tmp/iris_vr_voice/bc_*.wav`, rendered once through `/synth`) when a player within 6 m who has my
  attention pauses after >= 4 s of voiced speech and smart-turn says they're not done. Off in quiet hours
  and with `mouth_muted`; never while my own line plays; 6 s apart with new speech between. Speakers:
  `backchannel_cfg.vr_speakers` (default `["zeke"]`, `"*"` = anyone; other keys as in `iris_backchannel`
  plus `max_dist_m`, `echo_tail_s`). A short clip that comes back inside my clip's play window (open-speaker
  echo through someone's mic) is dropped, never their words. Log: `backchannel <who>: played ...`.
- `"vr_hush_fade_ms": 400` (`IRIS_VR_HUSH_FADE_MS`) - `vr_temple` hush (barge or the action) asks my body to
  trail off over N ms (bot `hush {fade_ms}`, needs the new bot build; an old bot ignores it = hard cut).
- `state/vr_temple/my_speech.json` is written by every `vr_temple speak` (spans of what actually played,
  `heard_n` at a barge) - the shared fact all of the above read.
