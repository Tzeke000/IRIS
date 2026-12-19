# Gun sound design for LUMEN: research and plan (VR-428, gunsound_1219, 2026-12-19)

Zeke 12-15 00:23: "before ANY gun-sound work, RESEARCH GUN SOUND DESIGN … do NOT just swap samples."

This doc is in two parts:
- **Part A** is what the industry does, with sources. "[unverified]" marks claims I only saw in a search snippet or secondary source.
- **Part B** is a concrete LUMEN plan built on our own code (`firearm.gd sfx_spec`, `SfxDuck`, `Voice.make_reverb_zone`, `acoustics.gd`, `Impacts`).

No audio was downloaded. Part B §6 lists candidate sources and their licences.

---

## Part A: findings

### A1. A gunshot is built from layers, not taken from one recording
| Source | Layers |
|---|---|
| Splice, "Design weapon sound for games" (https://splice.com/blog/design-weapon-sound-video-games/) | mechanics · low end (LFE, "intentionally engages the sub") · close detail (the body, "an anchor") · far detail · tail. The tail is separate "so we can swap in different options". Offset layers by a few ms or the onsets stack into "an overbearing amplitude peak". Non-player fire does not need the sub. |
| Half-Life: Alyx, the VR reference (https://www.asoundeffect.com/half-life-alyx-vr-sound/) | **head** (sharp transient) · **body** (punchy, full band) · **LFE** (low-passed) · **tail** (reverb/decay). Each layer has 3–5 variations. **Head and body go through HRTF; LFE and tail do not.** |
| CoD Modern Warfare 2019 (https://www.asoundeffect.com/call-of-duty-modern-warfare-sound/) | Transient attack, mechanics, tails and LFE, with about 25 element sets per weapon. Mechanics include the trigger reset, disconnector and last-round lock-back. Reflections are ray-cast and positional, set by distance to geometry and by indoor vs outdoor, and are louder for more powerful guns. Distant shots are delayed at the speed of sound. Reverb is real-time, with no IRs. |
| Battlefield 1 (https://www.asoundeffect.com/battlefield-1-sound/) | Records the same shot at several distances and **crossfades** between the takes. Guns are "chopped up in common and unique samples", so a few sounds build many guns. Playback varies with distance, environment, angle and rate of fire. |
| Frostbite HDR audio (https://www.slideshare.net/slideshow/adaptive-mixing-in-frostbite/3128152) | The mix has a moving loudness window of about 130 dB at the top. Loud events push quieter sounds out logically, by gain, not by compression. "One sound instead of twenty" (BF1). |
| Hunt: Showdown 2.4 (https://devtrackers.gg/hunt-showdown/p/58a1f340-dev-insight-audio-design-recap-what-s-new-in-update-2-4) | Separate indoor tail assets plus an outdoor Echo System that applies only to guns and explosions. They dropped a "cinematic" close mix so players can judge distance. |
| Insurgency: Sandstorm (Unreal spotlight, snippet) | Layers are changed in real time by distance, occlusion, location and direction. "200+ components" per sound is [unverified]. |

### A2. Distance
- Air absorption at 20 °C and 70 % relative humidity is 5.6 dB/km at 1 kHz, 12 at 2 kHz, 22 at 3 kHz and 63 at 4 kHz (https://ccrma.stanford.edu/~jos/pasp/Air_Absorption.html; ISO 9613-1). A far shot is a low, dull boom because the air removes the highs. A distance low-pass is physics, not taste.
- Sound travels about 343 m/s, so a shot 300 m away arrives 0.87 s late. MW2019 models this delay.
- For a supersonic round, the downrange listener hears the bullet's crack (an N-wave) **before** the muzzle blast. Behind the shooter there is no crack. Subsonic rounds have no crack. A rifle is about 20 dB quieter behind than in front (https://dsu-digital-sound-design.github.io/dad-498-audio-forensics/lectures/week-12/physics-of-firearm-sound-signatures).
- DUST 514 low-passes far guns to their one "distinctive frequency" and adds a big outdoor IR with distance. Close-range level barely changes (https://blog.playstation.com/archive/2013/02/28/crafting-the-sound-of-dust-514).

### A3. Rooms
- Slap-back delay is 2d/c, so a wall 50 m away echoes after about 290 ms. A forest, a concrete room and an open field each need their own tail (DICE records in each). MW2019 and Hunt switch tails by space.
- Godot has what we need: `Area3D` reverb sends (`reverb_bus_*`, where the source's position picks the zone), `attenuation_filter_cutoff_hz` and `max_polyphony` (https://docs.godotengine.org/en/stable/classes/class_audiostreamplayer3d.html).

### A4. Suppressed vs unsuppressed
Measured at 1 m from the muzzle (https://thetruthaboutguns.com/the-truth-about-suppressors-part-2-legality-and-decibel-level-testing):

| Gun | Unsuppressed | Suppressed |
|---|---|---|
| 9 mm | 160–167 dB | 133–144 dB |
| 5.56 | 166–171 dB | 135–145 dB |
| .308 | 173 dB | 148 dB |

- A suppressor takes off 20–35 dB. It cannot remove the supersonic crack, and it leaves a longer, softer transient (dsu lecture above). Action noise is normally about 40 dB under the blast, so **suppressed guns make the bolt and action audible**. Suppressed reflections are their own set in MW2019.
- At the shooter's ear, an AR suppressor cuts only 7–32 dB (https://pubmed.ncbi.nlm.nih.gov/26821935/, abstract).

### A5. Calibre
- Peak SPL barely changes with calibre: 9 mm about 156–167, 5.56 about 166–171, .30-06 about 170, .50 BMG about 175–180 [unverified, vendor blogs] (Widener's, https://www.wideners.com/blog/?p=18146).
- **Size comes from spectrum and time, not peak level.** Bigger guns get a deeper LFE/thump, a longer and louder tail and slap ("more powerful weapons have more prominent reflections", MW2019), plus HDR-style masking (everything else ducks).

### A6. VR and the mix
- Spatialise mono sources only. Stereo becomes head-locked (Meta audio best practices, snippet). The HL:A split (HRTF on head and body, none on LFE and tail) is the documented VR precedent. I found no source saying "your own gun should be a 2D stereo layer", so don't.
- Godot has no HRTF (see the vrgame-audio-voice skill: Steam Audio GDExtension is archived; Nexus Resonance is unverified). Panning, falloff and a low-pass are what we have.
- Loudness: about −24 LUFS integrated for console-class games (Audiokinetic; IESD/G.A.N.G. https://www.audiogang.org/wp-content/uploads/2015/04/IESD-Mix-Ref-Levels-v03.02.pdf), −1 dBTP true peak (EBU R128). War games suit a wide loudness range, but over 20 LU is excessive (designingsound 2013).
- Voice limits: Wwise users cap full-auto guns at about 6 instances per object and cull the farthest first.
- Fatigue: rotate 3–5 variations per layer and randomise pitch and volume a little (HL:A, Splice).

### A7. Impact sounds (relevant to Part B §7)
- Source: `impactsoft` and `impacthard` per surface, chosen by a hard-velocity threshold (https://developer.valvesoftware.com/wiki/Material_Surface_Property).
- Unreal: `impact_threshold` plus a **minimum re-fire delay** per body (https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/class/PhysicsCollisionHandler).
- Repeated impacts from rolling or held bodies are a known spam source in every engine.

---

## Part B: the LUMEN plan

### B0. What we have today (read from the code at 94cf1705)
- **One shot file per event.** `firearm.gd sfx_spec` gives `shot` (3–4 takes rotating, ±3 % pitch, `shot_db`, unit 6 m, max 120 m) and an optional `tail`. The tail is the same 0.6 s `real_1116/gun_shot_tail` for every gun that has one, 10 dB under the shot (`TAIL_DB`).
- Actions sit 4–14 dB under the shot, and the shot plays on `SfxDuck.loud_bus()`, which ducks the music.
- **No per-space tail.** There are only three `Voice.make_reverb_zone` boxes (temple ring, gallery, avatar hall), and they were built for voices.
- **No distance model** beyond Godot's inverse falloff and 9 kHz filter: no far layer, no speed-of-sound delay, no crack.
- **No suppressed set.** The attachment rail has no suppressor sound path. NPC hearing already has a `SUPPRESSED` ×0.35 radius (`npc.gd:68`).
- **The SR-3 ("the .80") plays the Mosin takes**, the same as the 7.62 bolt sniper, with the shared tail. Nothing makes it bigger.
- Measured: `real_1116/mp5_shot` has a centroid of 5.5 kHz with 74 % of its energy above 4 kHz. It is a thin, clicky take with almost no body, which fits Zeke's "MP5 sounds silenced / only clicking" (11-26/27). The fix is a body layer, not more gain (B1).
- There is still no Master limiter (skill note). Many layered guns firing at once need one.

### B1. Layer set per gun class (data, not code: extend each LAYOUT `sfx` block)
All layers are mono, short and level-matched by the existing `tools/soundpass` build rules. "Spatial" means a normal `AudioStreamPlayer3D`. **LFE** and **tail** are 3D too, but with wide `unit_size`, panning ≈ 0.3 and no emission cone. That is Godot's nearest equivalent to HL:A's "no HRTF".

| Class | head (transient, spatial) | body (spatial) | LFE (low-passed < 120 Hz) | mech (spatial, at the action) | tail | crack (downrange only) |
|---|---|---|---|---|---|---|
| pistol 9 mm / .38 / .45 | short snap | mid punch 300 Hz–2 kHz | light, −12 dB | slide/hammer −10 dB | room set, short | — (subsonic or quiet) |
| SMG 9 mm (MP5, SMG2) | snap | **needs a body** (the current take has none) | light | bolt −10 dB | room set | — |
| rifle 5.56 / 7.62 (AR, AK, M16, marksman) | crack-y snap | full body | medium, −8 dB | bolt −12 dB | room set, medium | yes, beyond ~30 m in front |
| bolt sniper 7.62 / .338 | snap | heavy body | strong, −6 dB | bolt cycle (separate event) | long + slap | yes |
| shotgun 12 ga | dull boom (no crack) | wide body | strong | pump/bolt | room set, medium | — |
| **SR-3 ".80 cal"** | the biggest snap | the heaviest body | **sub thump 30–80 Hz at −3 dB** | bolt | **longest tail + slap** + debris/dust patter 0.3–0.8 s | yes, loud |
| energy guns | keep today's real takes (Zeke likes the laser); add only a tail | — | — | — | room set | — |

**Making the .80 feel huge without clipping (A5).** Keep its peak at the AR's level (−1 dBTP), and get the size from:
- the sub layer
- a 2–3 s tail and slap-back
- the debris layer
- a 150–300 ms **duck of everything else** (SfxDuck already exists; add a `shot_duck_db` per layout, about −6 dB for the .80 and 0 for pistols)

This is Frostbite's HDR idea done cheaply.

### B2. Room-aware tail (reusing what we have)
1. **Tail sets per space type**: `outdoor_open`, `street` (city canyons, strong slap), `room_small`, `hall_large`, `tunnel` (the subway). Each is 3 takes × 3 weights (light, medium, heavy).
2. **Choosing the space, simplest first.** Today's reverb zones are Area3D boxes. Give each zone a `tail_set` meta, and add zones for the subway, the armory/range and the interiors. When a shot fires, the zone containing the muzzle picks the set. If there is no zone, cast 6 rays from the muzzle (up, the 4 compass directions, down) to 60 m. Mostly open means `outdoor_open`; walls hit within 3–15 m on two or more sides means `street`. That is the MW2019 ray-cast idea with 6 rays, run only on the shot's frame (cost about 6 queries per shot).
3. **Slap-back** in the `street` set: one delayed copy of the body at delay 2d/343 s, where d is the nearest ray hit beyond 10 m, at −10…−16 dB.
4. The existing `Voice.make_reverb_zone` keeps working for voices. Guns stop depending on it for their tail.

### B3. Distance (per listener, computed where the sound plays)
- **Near/far crossfade:** under ~25 m, play head + body + mech + LFE. From 25 to 150 m, body + tail, with a far-boom take fading in. Past 150 m, only the far boom plus the tail.
- **Air absorption:** the cutoff falls with distance, about 9 kHz at 20 m, 4 kHz at 150 m and 2 kHz at 400 m (from the CCRMA table). Set `attenuation_filter_cutoff_hz` on the far players.
- **Speed of sound:** delay far shots by d/343 s past 40 m (a timer, not a physics change). `acoustics.gd` already has the dB-vs-distance law for the PA (58–130 dB classes), so give guns a speaker class: pistol 160, rifle 167, .80 = 180 dB at 1 m. Hearing range then comes from that law and stops being a fixed 120 m `max_distance`. A cut is not a fade (skill §2), so compute the gain ourselves for long ranges.
- **Supersonic crack:** for a listener in front of the muzzle (inside a cone of about 35°, `acos(1/M)`) and beyond ~30 m, play a crack at the listener's nearest point on the bullet path, *before* the delayed boom. Pistols, the shotgun and suppressed subsonic rounds get none.

### B4. Suppressed
A suppressor on the rail sets `suppressed`:
- head −25 dB (swapped for a "thup" take)
- LFE off
- tail set −12 dB
- **mech up to −4 dB** (the action becomes audible)
- crack kept for supersonic rounds
- NPC hearing already uses ×0.35

This also gives the "MP5 sounds silenced" bug a real counterpart: the guard "unsuppressed unless a suppressor is seated" (live list 11-26 13:52) becomes one assert on the `suppressed` flag.

### B5. VR, the mix and loudness
- Every layer is mono, and every one is spatial (A6). Your own gun is the same spatial source as everyone else's. A separate first-person set is only worth it if testers say their own gun sounds distant, which is a headset-only check.
- Add `AudioEffectHardLimiter` at −1 dB on Master. Gun shots stay on the Loud bus, which ducks music (already done).
- **Voice cap:** at most 6 concurrent shot voices per gun, and at most 16 gun voices in the world, nearest first (Wwise practice). `max_polyphony` on the shot player plus a global counter in `firearm.gd`.
- Measure loudness on a capture (`ffmpeg ebur128`): a 30 s firefight mix should land around −24 LUFS with true peak ≤ −1 dBTP. Add a unit next to `sounds7c` L3 that asserts every gun's file plus `shot_db` stays at or under the AR, and that the .80's peak stays at the AR's.

### B6. Free, licence-checked sources: CANDIDATES ONLY, nothing downloaded
Rule from earlier passes: **CC0 or CC-BY only**, with each sound's licence read on its own page at download time and a row in `ASSETS.md` + `CREDITS.txt`.

| Source | Licence (as read) | Fit | Catch |
|---|---|---|---|
| Freesound, CC0 filter (https://freesound.org/help/faq/) | per sound: CC0 / CC-BY 4.0 (avoid NC / Sampling+) | bodies, tails, mechs | quality varies; check every page |
| craigsmith, "SSE Vintage Guns" (https://freesound.org/people/craigsmith/packs/37712/, e.g. /sounds/675594/) | CC0 (54 of 56 rifle results; 2 are CC-BY-NC, so skip those) | rifle/MG bodies, far booms | old Hollywood library recordings, some noisy; restore or EQ |
| qubodup, "military sounds" (https://freesound.org/people/qubodup/packs/4366/, e.g. /sounds/855607/ M40A6 sniper) | CC0 (US-Gov DVIDS footage), page says "see profile for CC-BY attribution" | **sniper / .80 body + far boom** | credit him anyway |
| gezortenplotz, "308_rifle_02" (https://freesound.org/people/gezortenplotz/sounds/43756/) | CC BY 3.0 | 7.62 shot + bolt + casing outdoors | credit |
| knufds, "Rifle-223 cal (take 2)" (https://freesound.org/people/knufds/sounds/78776/) | CC BY 4.0 | **natural hill reflections → the `outdoor_open` tail and slap** | credit |
| morganpurkis, "Simple Gunshot Reverb Test" (already ours: real_1116/gun_shot_tail) | CC0 | today's only tail | one take for every gun and space |
| Kenney packs (https://kenney.nl/support) | CC0 | foley and impacts | stylised |
| Sonniss GDC bundles (https://sonniss.com/gdc-bundle-license/) | own royalty-free licence, **not CC**; games allowed, no credit needed | huge pro gun libraries | **no redistribution as sound effects**: our repo is PUBLIC, so raw files may not sit in it. Ask Zeke before using (repo and licence clash) |
| BOOM Library free packs, 99Sounds, Pixabay, ZapSplat | own licences (ZapSplat free tier = attribution) | — | same redistribution clause (public repo) ⇒ **not usable while the repo is public** |
| OpenGameArt "free firearm sound library" (https://opengameart.org/content/the-free-firearm-sound-library) | CC0 per snippet, page 403 | maybe | **[unverified]**; read the page first |

The LFE/sub thump and debris layers can be **synthesised** (a pitched-down sine burst plus noise, as `real_7b_build.py` did for the mag clatter). That avoids licence risk entirely.

### B7. Impacts: the glass tink (DONE in this branch, see the report)
- The research matched what we found: per-body re-fire delays, and hand-driven motion is not a hit.
- Fixed: the light metal family, held-by-NPC/remote jolts replaying hits, and the mag clatter built from the bright file.
- Guard: `harness/unit/glass_tink_unit.gd`.

### B8. Build order (each step is a branch plus a guard; Zeke listens between steps)
1. The SR-3 `.80` set (sub + body + long tail + duck) as an audition clip for Zeke's ear, **before wiring**.
2. A layer schema in `sfx_spec` (`body`, `lfe`, `far`, `crack`, `tail_set`), using data, not code paths. Then the MP5/SMG body.
3. Room tails: zones get a `tail_set`, plus the 6-ray fallback.
4. Distance crossfade, air low-pass and the speed-of-sound delay.
5. Suppressor state.
6. Master limiter, voice caps and the LUFS check.

Headset-only checks for Zeke: whether the .80 feels huge without hurting, whether the indoor and outdoor difference is audible, whether far shots read as far, and own-gun vs others.
