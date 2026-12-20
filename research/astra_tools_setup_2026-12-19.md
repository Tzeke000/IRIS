# Astra top-5 — open-source tools found, installed, smoke-tested (2026-12-19, helper astratools_1219)

Zeke 12-19: *"are there skills or GitHub repos for 1-5 — if so get them and set them up."* Ideas from
`research/astra63_ideas_2026-12-19.md` §3: **#2 hum→MIDI+sheet, #1 mix notes, #4 cut-to-music, #6 bot-vs-bot balance,
#9 auto highlights.** All $0, all local, no sudo. Branch **`astratools-1219`** (worktree `/data/projects/iris_wt_astratools`).

**Reuse first.** Most of the stack was already here: `~/venvs/musicai` had basic-pitch, beat_this, torchcrepe, essentia,
librosa, madmom, pretty_midi. `~/venvs/iris-v100` already had PySceneDetect (used by `video_edit/analyze.py`). The new
scripts import `analyze_song.py`'s own functions (`run_crepe`, `contour_to_notes`, `notes_to_midi`, `run_beats`, the
section map) instead of copying them.

## What was installed (all user-space)

| Tool | Version | Licence | Where | Why this one |
|---|---|---|---|---|
| **music21** | 10.5.2 | BSD-3 | pip → `~/venvs/musicai` | quantise, key-guess, MusicXML out; the standard Python notation lib (MIT/Cuthbert, active). Alternative `mido`/`pretty_midi` can't engrave or spell notes |
| **pyloudnorm** | 0.2.0 | MIT | pip → `~/venvs/musicai` | ITU-R BS.1770-4 integrated LUFS per section in numpy (ffmpeg `ebur128` only does whole files in one pass) |
| **LilyPond** | 2.24.4 (stable) | GPL-3 (tool only; the scores are ours) | tarball → `/home/iris/opt/lilypond/lilypond-2.24.4/`, symlink `~/.local/bin/lilypond` | official static Linux build, no sudo. **sha256 `53bc1df8…a68641` matched GitLab's package registry** (lilypond.org publishes no separate signature). MuseScore 4's CLI is an AppImage needing FUSE or an extract plus a display for some exports, so it's heavier. LilyPond is pure CLI and its bundled `musicxml2ly` converts music21 output |
| **openskill** | 6.2.0 | MIT | pip → `~/venvs/iris-v100` (pure Python, no deps) | Weng-Lin (TrueSkill-like) ratings for ranking MANY configs or loadouts. TrueSkill itself is Microsoft-patented, and openskill is the free re-derivation |
| scipy (had) | 1.17.1 | BSD | iris-v100 + musicai | `binomtest` + Wilson CIs for win rates |
| PySceneDetect (had) | 0.6.6 | BSD-3 | iris-v100 | shot boundaries for #4 |
| beat_this / torchcrepe / basic-pitch / essentia (had) | — | MIT / MIT / Apache-2.0 / AGPL-3 | musicai | downbeats / hum pitch / polyphonic fallback / key profiles |

Looked at and **not** added: **auto-editor** (Unlicense; it cuts silences and dead air, but our cutting is beat- and
event-driven, so it's not needed now); **Essentia's TF music models** (bigger, not needed for notes); **MuseScore CLI** (see
above); **TrueSkill** (patent). pip dry-runs showed none of the installs changed an existing package version.

## 1. Hum → MIDI → sheet (`scripts/music/hum_to_score.py`)

```bash
~/venvs/musicai/bin/python -I scripts/music/hum_to_score.py HUM.(wav|ogg|m4a) OUTDIR [--bpm 100] [--title "riff 3"]
# → OUTDIR/<name>.mid .musicxml .ly .pdf .png, prints note names + key + BPM
```
The audio goes through ffmpeg to 16 kHz mono, so Discord voice notes work. Then torchcrepe (viterbi, the same settings as
analyze_song) → notes → MIDI. music21 quantises to 16ths, guesses the key (Krumhansl) and writes MusicXML.
`musicxml2ly` + `lilypond` then render a PDF and PNG. The BPM is guessed from note spacing (folded into 60–140) unless
`--bpm` is given. Polyphonic input (a chord, or a guitar) → use basic-pitch instead (analyze_song already calls it).

**Smoke: PASS.** Synthetic hum (ffmpeg sine + 2nd harmonic, C4 D4 E4 F4 G4, 0.5 s each, 120 BPM):
`[hum_to_score] 5 notes @ 121 BPM, key C major: C4 D4 E4 F4 G4`. The .ly has `\key c \major … c4 d4 e4 f4 | g4`, and the
PNG engraving was checked by eye (treble clef, 4/4, ♩=121, five quarter notes). ~15 s CPU.
Caveats: my first test tone had a broken vibrato term (pitch drifted with t) and came back as 2 notes. That was a test
bug, not the tool, but **real humming with heavy vibrato or scoops is untested.** The 120→121 BPM is crepe onset
jitter; pass `--bpm` when he knows the tempo.

## 2. Mix notes (`scripts/music/mix_notes.py`)

```bash
~/venvs/musicai/bin/python -I scripts/music/mix_notes.py BOUNCE.wav [--map song_map.json] [--json notes.json]
```
Without `--map` it runs `analyze_song.py --skip chords,melody,midi,drums,curves,plot` first (stems + beats + sections +
key; ~30 s for a 25 s clip, a few min for a full song on CPU). It measures integrated LUFS and **4×-oversampled true
peak** (pyloudnorm, BS.1770), full-scale samples and L/R correlation. **Per section** it gives LUFS, vocal-stem level
vs the mix, and an essentia key vote (4 profiles). Tempo is measured per section (median beat gap). It prints a table
and numbered plain-language notes: loudness vs −14 streaming, TP > −1 dBTP, clipping, a drop quieter than the loudest
section, a drop with < 2 dB contrast over the section before it, a vocal that moves > 6 dB between sections **with the
same label**, a section key ≠ song key (≥ 3/4 profiles), ambiguous key, and a tempo difference > 1 BPM between sections.

**Smoke: PASS.**
- Be My One master: −14.4 LUFS, −3.0 dBTP, 134.08 BPM, Eb minor. Notes: on target, peak fine, vocal 7 dB further back
  in drop 2 than drop 3, a key read of Eb major in the last two drops (a real major-lift or a profile wobble; **his ear
  decides**), key ambiguous across profiles.
- **Positive control**: the same file with drop 2 at −4 dB and +6 dB overall gave −8.9 LUFS, **+0.3 dBTP, 18 901 clipped
  samples, "the drop at 0:57.8 is 3.4 dB quieter than the drop at 1:15.7", "lands only +1.7 dB over the breakdown"**.
  Every planted fault was caught.
- No-map path on a 25 s excerpt: 29 s total, found the drop at 0:09.1 (= 0:29.1 in the song).
- Two false alarms were found and fixed before commit. 16-beat tempo windows on a gridded track jittered 130–138 BPM
  (a constant 134.095 by the kick grid), so tempo is now measured per section. The vocal compare across drop vs breakdown
  was just arrangement, so it now compares same-label sections only.

## 3. Cut to music (`scripts/video_edit/beat_cut.py`)

```bash
~/venvs/iris-v100/bin/python scripts/video_edit/beat_cut.py MUSIC.wav CLIP1 CLIP2 … --out out.mp4 \
    [--map song_map.json] [--bars 1] [--from 29] [--dur 30] [--size 1920x1080] [--fps 30]
~/venvs/iris-v100/bin/python scripts/video_edit/beat_cut.py MUSIC.wav --shots shots.json --out out.mp4 …   # chosen in-points (#9)
```
Downbeats come from `--map` (analyze_song, or a hand-fitted grid) or from beat_this run through the musicai venv. Cut
points are put on the **integer frame grid** (no drift), one shot per `--bars` bars, starting at the first downbeat ≥
`--from`. Shots are PySceneDetect scene starts taken round-robin across clips, each the first that's long enough for its
slot. The output is a single ffmpeg trim/scale/crop/concat with the music from that downbeat, plus `out.mp4.cuts.json`.
`make_clip.py` (captions, hook, loudnorm) is untouched and can run on the result.

**Smoke: PASS.**
- (a) Mechanics: two synthetic colour videos (3 scenes each) + a 120 BPM click with true downbeats via `--map`. Output
  colour changes at **frames 60/120/180/240/300** exactly, the 1200 Hz downbeat pings in the output audio sit at
  **0.0/2.0/4.0/6.0/8.0/10.0 s**, and shots started at scene starts 0/7/14 s alternating A/B.
- (b) Auto path on real music (Be My One, `--from 29 --bars 2`): 4 cuts, **all on the same bar phase every 2 bars**, a
  constant **−42 ms (~1.3 frames) early** against the hand-fitted kick grid (134.095 BPM). For frame-exact work, pass a
  `--map` from the Song/kick-grid fit (`lib/song.py`).
- Found while testing: **beat_this gets the beats right but the downbeat phase wrong on a synthetic click** (irregular
  for 3 bars, then locked 2 beats off). A ping on beat 1 isn't a downbeat cue to a model trained on real music. Real
  music was fine. For synthetic or odd material, hand it downbeats.

## 4. Bot-vs-bot balance (design note; no LUMEN suite was run)

**Tools:** openskill (installed) to rank many loadouts, and `scipy.stats.binomtest(...).proportion_ci("wilson")` to
judge a 2-way matchup. Smoke (60 simulated duels at a true 62/38): openskill had pistol μ 26.8 vs rifle 23.2,
P(win) 0.68; scipy gave 38/60 = 0.63, Wilson 95 % CI 0.51–0.74, **p = 0.052, so 60 matches is not enough to call it.**

**What exists, and what that means for the runner:**
- The mp bots (`mp/mplib.py`: `goto`, `grab_until`, …; `mp/spleefmp.py`) are **puppets with no play policy**. A balance
  run needs a small randomised policy per bot (e.g. spleef: walk to a random reachable tile next to the opponent, dig,
  repeat). The result then measures *that policy*, not human skill, so **report it as a bot-policy number**.
- **NPCs already have a skill-parameterised aim model** (`project/scripts/npc.gd`: `aim_sigma(t_on, sigma_min(skill))`,
  `aim_error`, `MOVE_SIGMA`, `stats.skill` 0..1, modelled on BONELAB's `accuracy`). **Weapon balance = NPC-vs-NPC duels
  at equal skill**, which is a real policy we already maintain.

**The plan, cheapest layer first** (vrgame-testing: tests are mostly math):
1. **Pure-math Monte-Carlo (no Godot world, seconds):** `aim_sigma`/`aim_error` are `static`, so a headless unit can draw
   N = 10 000 shot sequences per gun × distance (5/15/30/60 m) × skill (0.3/0.6/0.9). Inputs are fire rate, damage,
   mag/reload and target size; outputs are a **time-to-kill distribution (p50/p90)** and hits-to-kill. This finds most
   imbalance before any match runs.
2. **NPC duels in one world** (one mp world kept up, matches run back to back, no re-boot): equal-skill NPC A (gun X)
   vs NPC B (gun Y), start sides swapped every match. Log per match: winner, TTK, shots fired/hit, distance at first
   hit, spawn side, HP left, duration (game clock, not wall).
3. **Spleef with policy bots** (spleefmp world, 3–4 bots): log winner, spawn tile/floor, round length, digs, outs.
   Fairness question: **does the spawn spot predict the winner?** (χ² on spawn → win).

**How many matches** (2-sided α 0.05, 80 % power, vs 50/50): **55/45 → 783 · 60/40 → 194 · 65/35 → 85 · 70/30 → 47.**
So: run 100 per matchup, and only flag a matchup whose Wilson CI excludes 0.5. Chase a suspected 55/45 with the
Monte-Carlo, not 800 live matches.

**Where it runs:** ★ a `bgjob.sh --serial` job (memory: an mp world is ~7 G + bots; never in a helper), one world, the
lane pause respected, results to a TSV per matchup. A summariser prints win rate + Wilson CI + p, plus openskill μ/σ when
there are more than 2 loadouts. **Not built here**: the match runner touches the harness (a new mp suite + a bot policy)
and has to be written and gated like any suite (lumen-change-impact: blast radius = NPC combat, damage.gd, spleef rules;
read-only use of the game, so the risk is in the harness, not the game).

## 5. Auto highlights from game logs (`scripts/video_edit/highlights.py`)

```bash
# on the temple box (CT 110): journalctl -u vr-temple -o short-iso-precise --since "…" --until "…" > session.log
python3 scripts/video_edit/highlights.py session.log --video rec.mp4 --video-start 2026-12-19T20:01:00-05:00 \
    [--top 6] [--pre 4] [--post 3] [--gap 6] [--who p2] --out shots.json
~/venvs/iris-v100/bin/python scripts/video_edit/beat_cut.py SONG.wav --shots shots.json --bars 4 --out highlights.mp4
```
**Log format (found, not invented):** LUMEN has no structured event file. Moments are tagged `print` lines that land in
the server's systemd journal with timestamps: `[damage] pN is DOWN`, `[damage] I am DOWN (kind by N)`, `[damage] FALL N: X m`,
`[earth] HIT rock … → player N by M … tier/damage T`, `[earth] CRACK`, `[spleef] out N (name)`, `[spleef] play → winner`,
`[spleef] hit {json}`, `[water]/[ice] hit: N by M`, `[range] target N down (pM)`. The scores (DOWN 10, spleef out 6,
rock hit 3 + tier, fall = drop/2 up to 8, winner 4, …) sit in one `RULES` table. Events less than `--gap` s apart merge
into one moment with a ×(1 + 0.25·(n−1)) multi-event bonus. `--who` keeps moments naming that peer as victim or
attacker. The output `shots.json` feeds `beat_cut.py --shots`.

**Smoke: PASS** (synthetic journal built from the real format strings in `damage.gd`, `earth_casts.gd`, `spleef.gd`,
`spleef_rules.gd`, `water/ice`, `range`):
- Top moment = 2 rock hits + a DOWN (score 31.5) at video 26.0 s (event 20:01:30, minus 4 s pre-roll, minus the 20:01:00
  start). Then spleef out + winner (12.5), a 14 m fall (7.0), a spleef out (6.0).
- `--who p3` gives rock hit + DOWN, water hit, spleef out (victim). `--who 2` gives the two rock hits (attacker), the
  dig, the target.
- **End-to-end** highlights → beat_cut on a 200 s time-coded video (red = 1.2·t): the 4 shots start at source
  **25.8/70.8/156.7/168.3 s** (asked 26/71/156/168, one red step = 0.83 s), and cuts fall at frames 60/120/180 = downbeats.

**Gaps (game-side; not touched, LUMEN is out of scope here):**
- ★ **Gun and melee hits are never printed.** `damage._log()` keeps them in a 30-entry in-memory ring. A one-line
  server-side `print("[hit] …")` there (rate-limited, like `[netsafe]`) would make every shot scorable. It needs a LUMEN
  change + gate, so it's Zeke's/Iris's call.
- Client logs (`godot.log`) have no timestamps, so use the server journal.
- `--video-start` must be the recording's wall-clock start. Mapping it from OBS file metadata is not automated yet.
- `beat_cut` gives every moment the same slot length (`--bars`). Use `--bars 4` (~7 s at 134 BPM) for highlights.

## Files (branch `astratools-1219`, +~420 lines, 4 scripts + this doc)
`scripts/music/hum_to_score.py` (82) · `scripts/music/mix_notes.py` (~145) · `scripts/video_edit/beat_cut.py` (~91) ·
`scripts/video_edit/highlights.py` (~100). Test media: `/data/scratch_astratools/` (synthetic only, safe to delete).
