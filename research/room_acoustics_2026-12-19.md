# Room-aware echo for LUMEN: size + materials decide the echo (VR-428, 2026-12-19)

Zeke 12-19: *"In the game we gotta make how echoes are supposed to work — what sized room, what the room is made up of —
an empty stone church would sound different than a furnished house."*

This doc covers the research (Part A), what Godot's reverb really does (Part B, read from the 4.7.2 source), the LUMEN design
(Part C) and the prototype with its numbers (Part D). Code: project branch `acoustics-1219` (`scripts/room_acoustics.gd`,
`data/material_behaviour.json` "alpha"), harness branch `acoustics-1219` (`unit/room_acoustics_unit.gd`). Audition:
`/data/projects/vr_iris/scratch_acoustics/rooms_audition.mp3`. Raw citation notes (≈250 lines, a URL per fact):
`/data/projects/vr_iris/scratch_acoustics/research_notes.md`.

## A. Research

### A1. Reverberation time
- **Sabine (metric):** RT60 = 0.161·V / A, where A = Σ αᵢSᵢ in m² (sabins) and V is in m³. Source: Montana State EELE217 lecture 12a,
  https://www.montana.edu/rmaher/eele217_fl19/lectures/lecture_12a.html
- **Eyring:** RT60 = 0.161·V / (−S·ln(1−ᾱ) + 4mV), where ᾱ = A/S. Sabine overestimates the time in absorbing rooms, and Eyring
  tends to Sabine as ᾱ → 0. Use Eyring above ᾱ ≈ 0.15–0.2. Sources: Univ. Trieste room-acoustics notes,
  https://moodle2.units.it/pluginfile.php/850603/mod_resource/content/3/Room%20Acoustics.html; Aalto review (snippet),
  https://acris.aalto.fi/ws/portalfiles/portal/52515211/Evaluation_of_reverberation_time_models.pdf.
  **We use Eyring everywhere:** it is Sabine for hard rooms and stays right for furnished ones. The unit checks this (A4: 6.73 s
  Eyring vs 6.85 s Sabine for the church at 500 Hz).
- **Air absorption, 4m in 1/m, at 20 °C and 50 % RH:** computed from the ISO 9613-1 equations and cross-checked against Trieste.

  | band (Hz) | 125 | 250 | 500 | 1k | 2k | 4k |
  |---|---|---|---|---|---|---|
  | 4m (1/m) | 0.0004 | 0.0012 | 0.0025 | 0.0043 | 0.0091 | 0.0273 |

  It only matters in big halls at 2–4 kHz. That is why a cathedral's tail is dark.
- **Early vs late:**
  - Reflections within ~35–50 ms fuse with the direct sound and are heard as loudness or "intimacy", not as echo. That is the
    D50 window for speech; music uses C80 (80 ms) (Trieste).
  - The late tail is diffuse after the mixing time, t_mix ≈ √V ms (Polack): about 7 ms for 50 m³ and 158 ms for a 25 000 m³ nave.
  - **Critical distance** r_c ≈ 0.057·√(V/RT60). Beyond it the reverberant field is louder than the direct sound
    (https://en.wikipedia.org/wiki/Critical_distance). Examples: an empty concrete garage, 0.30 m; a furnished bedroom, 0.61 m;
    a stone church, 0.92 m.
  - **Schroeder frequency** f_S ≈ 2000·√(T/V). Below it, room modes dominate and statistics don't hold. It is about 190 Hz for
    a bedroom, so the 125 Hz figures for small rooms are rough.

### A2. Absorption coefficients (the rows we put in the registry)
Bands 125/250/500/1k/2k/4k Hz. Sources:
- [M] Montana State Table 12.5.1
- [S] sengpielaudio, https://www.sengpielaudio.com/calculator-RT60Coeff.htm
- [H] HyperPhysics / Hall, *Musical Acoustics*, Table 15.1, http://hyperphysics.gsu.edu/hbase/Acoustic/revmod.html
- [V] Vorländer, *Auralization*, appendix, as packaged in pyroomacoustics `materials.json`

| registry class / material | α | source row |
|---|---|---|
| stone | .02 .02 .03 .04 .05 .05 | [V] limestone walls |
| marble, porcelain, ceramic, ice | .01 .01 .01 .01 .02 .02 | [S] marble/tile |
| concrete | .02 .03 .03 .03 .04 .07 | [V] rough concrete (game concrete is raw; smooth poured = .01…02) |
| brick | .03 .03 .03 .04 .05 .07 | [M] brick, unglazed |
| wood | .15 .11 .10 .07 .06 .07 | [M] wooden floor |
| glass | .35 .25 .18 .12 .07 .04 | [M] windowpane |
| carpet | .02 .06 .14 .35 .60 .65 | [M] heavy carpet on concrete |
| cloth | .14 .35 .55 .72 .70 .65 | [S] curtain, molleton |
| foam | .08 .25 .60 .90 .95 .90 | open-cell foam, typical ✗ (not a cited row) |
| liquid (water) | .008 .008 .013 .015 .020 .025 | [S] water surface (stored rounded) |
| metal | .20 .15 .07 .07 .06 .06 | Steam Audio "Metal" preset (3 bands → 6) ✗: no octave table found |
| flesh (a person, per m²) | .25 .35 .42 .46 .50 .50 | [S] people (adults), unit unconfirmed ✗ |
| asphalt, plastic, composite, wax | .02 .03 .03 .03 .03 .02 | [V] linoleum/asphalt tile on concrete |
| grass, soil, sand, snow, rubber, leather, paper, food, bone | estimates ✗ | outdoor ground is not in any octave table (snow: single 0.75). Outdoors has no tail anyway (A5) |
| **furnishing** (per m² of floor at furnish = 1) | .25 .45 .65 .75 .75 .75 | calibrated so a furnished bedroom reads ISO 140-4's "furnished dwellings ≈ 0.5 s" or a little under. Spectrum shaped like [M] upholstered seating |

**Measured reference rooms:**
- **Churches:** 2–10 s (NTi table, https://www.nti-audio.com/en/applications/room-building-acoustics/reverberation-time).
  St Paul's, 152 000 m³: 10.9 s at 500 Hz (https://www.mdpi.com/2624-599X/7/3/49). Notre-Dame: about 6 s.
- **Furnished dwellings:** about 0.5 s, nearly independent of volume (ISO 140-4). Díaz & Pedrero 2005 measured 11 687 rooms;
  RT falls with frequency.
- **Empty vs furnished, same room:** a 223 m³ painted-block basement measured 3.3 s empty and 1.6 s carpeted at 1 kHz
  (https://www.acs.psu.edu/drussell/Demos/RT60/RT60.html).
- **Parking basement:** about 3 s (NTi). An all-concrete garage: about 2.6 s (Pomona sound map, informal ✗).
- **Gym:** 1.5–2.0 s. **Tunnel:** no measurement found ✗. Long enclosures aren't diffuse (Li & Lam, JASA 2005).

### A3. How games do it
- **Steam Audio.** Real-time ray-traced or baked reflections, with effect types convolution, parametric, hybrid and GPU (TAN).
  "Parametric" is an FDN driven by a 3-band RT60, and it "cannot render individual echoes, especially in outdoor spaces".
  Materials have 3-band absorption, scattering and 3-band transmission
  (https://valvesoftware.github.io/steam-audio/doc/unity/material.html; presets in research_notes §5). There is no Godot plugin
  we can rely on (the godot-steam-audio plugin was archived 2026-10).
- **Wwise.** Reflect does image-source early reflections from game geometry. Rooms & Portals gives each room a late-reverb aux
  bus, and a sound reaches the listener through portals, which also handle diffraction
  (https://audiokinetic.com/en/blog/rooms-and-portals-with-wwise-spatial-audio).
- **Unreal.** Audio Volumes with a Reverb Effect asset (decay_time, decay_hf_ratio, reflections and late gain/delay), priority
  and fade time. Being replaced by Audio Gameplay Volumes.
- **CoD MW2019 / Hunt.** Tails are swapped per space; MW ray-casts reflections. See `research/gun_sound_design_2026-12-19.md` A3.
- **Godot.**
  - `Area3D.reverb_bus_enabled/name/amount/uniformity`: the **source's** position picks the zone.
  - `AudioEffectReverb` properties: room_size, damping, spread, hipass, dry, wet, predelay_msec, predelay_feedback. None of
    them is in seconds, and there is no official mapping from RT60, so Part B derives one.

### A4. What LUMEN takes from this
The Wwise/Unreal model (one late-reverb bus per space, picked by where the sound is) is what Godot already gives us. What is
missing is **numbers that come from the room**. Steam Audio's parametric idea (a 3-band RT60 drives the reverb) is exactly what
our function computes, and Godot's Freeverb has two degrees of freedom (decay and HF damping) to take it.

### A5. Outdoors
- Open air has no diffuse tail: the sky is α = 1, so A → ∞ and T → 0.
- What you hear are **discrete echoes** off big surfaces, at a delay of 2d/c. A wall 17 m away gives a 100 ms echo, which is
  where a repeat starts to be heard as an echo (SFU Handbook for Acoustic Ecology, "Echo").
- Echo level relative to the direct sound at 1 m ≈ −20·log(2d) + 10·log(1−α). This is my derivation from spherical spreading:
  about −26 dB at 10 m and −40 dB at 50 m.
- The exception is street canyons and courtyards. Korean courtyards enclosed by apartment blocks measured RT > 4 s, in a
  non-diffuse field.

## B. What Godot's reverb actually is (read from 4.7.2 `servers/audio/effects/reverb_filter.cpp`, verified by simulation)

`AudioEffectReverb` is **Freeverb**: 8 parallel combs (25–37 ms, mean 31.25 ms) followed by 4 series "allpasses".
- **Comb feedback** g = 0.7 + 0.28·room_size, so 0.70…0.98. Each loop has a one-pole low-pass with pole
  d = exp(−2π·(damping/2 + 0.5)²·10 kHz / mix_rate).
- **Decay per band:** RT60(f) = −3·L / log10(g·|H_d(f)|). The mid-band RT sets room_size, and the 4 kHz/mid ratio sets d,
  then damping. This is solved exactly in `reverb_params()`.
- **Range:** about **0.6 s** (room_size 0) up to **10.7 s** (room_size 1). Godot cannot make a tail shorter than about 0.6 s.
  Rooms shorter than that clamp, and their level is matched on late energy instead.

Quirks we found (all verified with a numpy twin of the C++, `scratch_acoustics/fv.py`, and M3 on the real engine):
1. **damping 1 = the BRIGHTEST tail** (pole 0.24 at 44.1 kHz). damping 0 is the darkest (pole 0.70, about a 2 kHz loop
   low-pass). Measured at room_size 0.9: the 4 kHz T is 0.44 s at damping 0 and 2.22 s at damping 1. The name suggests the
   opposite; the docs' "reflective walls" reading is the right one.
2. **predelay_msec is not a predelay.** The combs get the undelayed input; predelay_msec only spaces the predelay **feedback**
   echoes (`in = src + fb·in[n − predelay]`). The default fb is 0.4, so our TempleReverb (40 ms) and HallReverb (90 ms) buses
   add a 0.4-decay **flutter** at 40/90 ms on top of the tail. Rooms want fb = 0. Street canyons could *use* it: predelay =
   2·width/c, fb about 0.3 gives a flutter between parallel walls.
3. **The 4 allpasses are LOSSLESS** (corrected 12-19 by acousticsab_1219): `buf[n] = 0.7·buf[n−L] + x; y = buf[n−L] − 0.7·buf[n]`
   is (z⁻ᴸ − 0.7)/(1 − 0.7z⁻ᴸ), a true allpass. The first version read buf[n−L] as a delayed input ("lossy, 0.058 after four",
   "wet 1 is 5–25 dB quieter than a room") — wrong by 12.4 dB; the fixed numpy twin matches a real-engine capture to 5e-5. Freeverb's
   late energy is still set by the comb loop gain r in the band you care about (mid, 707 Hz): the bus fader (`volume_db`) carries
   the rest, now within ~2 dB of the room in the engine (room_acoustics_unit M4).
4. **The Area3D send** (`audio_stream_player_3d.cpp _calc_reverb_vol`): with uniformity 1 and the listener inside the zone, the
   send is the source's *unattenuated* level × amount. That is physically right, because a diffuse field is the same level
   everywhere in the room. At uniformity 0 the send falls off with distance like the direct sound.

## C. Design for LUMEN

1. **An acoustic zone is today's reverb Area3D plus data**, and it stays one box:
   `{size (the box), faces: floor/ceiling/walls material, glass fraction, openings, furnish 0..1}`.
   - **Volume** comes from the box.
   - **Materials** come from the registry key the builder already passes to `Surfaces.tag`, so no new taxonomy. For rooms
     we don't author, **measure once at build**: 6 rays from the zone centre (±X, ±Y, ±Z). The hit distances give the
     dimensions, and `Surfaces.infer(collider)` on each hit gives that face's material. A miss within the box counts as
     `"open"` (α = 1: a doorway, an open side, the sky). That is 6 queries per zone, once.
   - **Furnish** is set by the builder: empty church 0, house/apartment 1, armory 0.3. Later it could come from the soft
     props inside (cloth/foam/leather area).
2. **From RT60 to a bus:**
   - `RoomAcoustics.rt60(...)` gives 6 bands, then `reverb_params(...)` gives {room_size, damping, wet 1, volume_db,
     predelay_feedback 0}.
   - Buses are **shared through a palette**: quantise to mid-RT bins (0.6 / 1 / 1.5 / 2.5 / 4 / 6.5 s) × 2 brightness, so
     the game creates at most about 8 reverb buses on demand, keyed by the rounded params. Each Freeverb bus costs 12 delay
     lines per channel, nothing beside the mixer, and Godot skips silent buses.
3. **Level policy:**
   - volume_db is physical (late diffuse energy relative to the direct sound at 1 m).
   - `reverb_bus_amount` is the **taste** knob per sound class: guns 1.0, impacts 0.7, **voices ≤ 0.5** ("being understood
     wins", vrgame-audio-voice §1).
   - Use uniformity 1 for rooms (a diffuse field) and 0.4 in big open halls where you want distance cues.
4. **Guns inside a zone** drop the baked `real_1116/gun_shot_tail` (otherwise the tail is doubled) and let the room bus make
   the tail. The `firearm.gd` `"tail"` slot (TAIL_DB −10) keeps playing outdoors only. This is a data switch in `sfx_spec`,
   decided by the zone lookup.
5. **Outdoors:**
   - No tail. Only the gun's **6-ray check** (gunsound B2), cast **only on the shot's frame and only when the muzzle is in
     no zone**.
   - Every ray that hits a solid surface between 17 and 150 m becomes an echo: a second AudioStreamPlayer3D carrying the
     shot's body, **placed at the mirror-image point** (spatially right: the echo comes *from* the wall). It starts after
     (path − direct)/c, at −20·log(2d) + 10·log(1 − α) dB, low-passed by 4m·2d.
   - Keep the 2 strongest echoes.
   - Street canyons are hits on both sides within 3–15 m. They get the `street` bus: Freeverb with
     predelay = 2·width/c and fb 0.3 (quirk 2 used on purpose).
6. **Doorways:**
   - Godot already does the physically right thing for a source in room A heard from room B: the **source's** zone excites
     its own tail.
   - The blend for a source *standing in* a doorway is a thin portal Area3D (priority above both rooms) whose params are
     the mean of the two rooms' RT60 bands. That costs one extra palette bus at most.
   - No per-frame crossfades.
7. **Cost budget:**
   - 6 rays per zone at build.
   - 6 rays per gunshot outdoors (none indoors: the zone lookup answers).
   - No per-frame work, at most about 8 buses.
   - No per-shot ray casts beyond the 6-ray check.
8. **Blast radius when wired:**
   - Every sound inside a zone: voices (mp/comm, mp/hear), the PA, the stage, guns and impacts.
   - Zones are layer-1 Areas with `monitoring = false`, so nothing physical changes.
   - New zones (subway, armory, interiors) can't be picked by any "nearest X" logic, since they are Area3D, not bodies.

## D. Prototype (branch acoustics-1219)

- **`scripts/room_acoustics.gd`:** `rt60(volume, faces, floor_m2, furnish)`, `box_rt60(size, floor, ceil, walls, furnish,
  glass)`, `reverb_params(rt, volume)`, `alpha(mat)`.
- **`material_behaviour.json`:** an `alpha` field on all 25 classes, plus carpet/marble/porcelain overrides. The diff is
  +29/−28 lines, all one-line inserts; no reader other than room_acoustics.
- **Unit `room_acoustics_unit.gd`: 9/9 PASS.**
  - Textbook rooms A1–A3, Eyring vs Sabine A4, monotonic A5, an open doorway A6.
  - Mapper vs Freeverb M1/M2.
  - **M3 is the real engine:** an impulse through the mapped AudioEffectReverb, captured, gives T20 = 3.29 s against the
    3.48 s target (0.94). The numpy twin predicts 0.88–0.94 broadband.

| zone | V m³ | RT60 125/250/500/1k/2k/4k s | mid | room_size | damping | bus dB |
|---|---|---|---|---|---|---|
| **existing** gallery 6×3.4×5 (wood floor, sandstone, 1.6×2.3 m open doorway, furnish 0.05) | 102 | 1.49 / 1.62 / 1.44 / 1.39 / 1.25 / 1.07 | 1.41 | 0.57 | 1.00 | +15.6 |
| **existing** avatar hall 9.2×5.5×16 (marble floor, stone, doorway; 12 m of rows) | 799 | 6.44 / 5.82 / 4.44 / 3.62 / 2.84 / 2.15 | 4.03 | 0.89 | 1.00 | +7.5 |
| **existing** avatar hall 9.2×5.5×28 (24 m of rows) | 1407 | 8.20 / 7.22 / 5.31 / 4.24 / 3.25 / 2.37 | 4.78 | 0.92 | 1.00 | +5.3 |
| **existing** temple ring (open colonnade, r 28 m) | — | open air: no diffuse tail | — | — | — | slap only (C5) |
| test: empty stone church 20×10×8, 10 % windows | 1600 | 7.42 / 8.30 / 6.73 / 5.50 / 4.24 / 2.92 | 6.12 | 0.95 | 1.00 | +5.0 |
| test: furnished bedroom 4×4×2.5 (carpet, plaster-on-masonry walls = the concrete row) | 40 | 1.14 / 0.61 / 0.41 / 0.29 / 0.23 / 0.20 | 0.35 | 0.00 (floor) | 0.10 | +19.9 |
| test: same bedroom EMPTY | 40 | 4.38 / 2.35 / 1.56 / 0.82 / 0.48 / 0.38 | 1.19 | — | — | — |
| test: empty concrete garage 6×6×2.7 | 97 | 5.58 / 3.65 / 3.55 / 3.41 / 2.42 / 1.24 | 3.48 | 0.87 | 0.72 | +18.0 |

**Today's hand-tuned buses vs the physics:**
- HallReverb has room_size 0.92; the computed value is 0.89–0.92. TempleReverb (used by the gallery) has 0.55; the computed
  value is 0.57. **The sizes were already right by ear.**
- What differs:
  - **damping** is 0.25/0.35, a dark tail, where the physics says stone and marble are bright (1.0).
  - **predelay_feedback** is Godot's default 0.4, which adds a 40/90 ms flutter (quirk 2).
  - **The temple ring shares the gallery's bus** although it is open air.
- **Not wired in, on purpose:**
  - Wiring changes how voices sound in those spaces, which Zeke said "sound pretty good".
  - The open ring and the closed gallery would need separate buses.
  - So the seam is clean in code (`Voice.ensure_reverb_buses` + `make_reverb_zone`), but a change you can hear should be an
    A/B for Zeke's ear first.

**Audition:** `scratch_acoustics/rooms_audition.mp3` (28 s).
- **What it plays:** the CC0 AR shot (`scratch_gunsound2/ar_dry.ogg`, FFSL AR-15) four times: dry, empty stone church,
  furnished bedroom, empty concrete garage.
- **How it was rendered:** with the exact params above, through a numpy twin of Godot's Freeverb (`render.py`, `fv.py`).
  The listener is 3 m away. All four share **one** gain, so the level differences are physical.
- **What it shows:**
  - The small hard garage is the loudest and harshest (r_c 0.3 m).
  - The bedroom is loud but short. Godot's 0.6 s floor makes it a little longer than the real 0.35 s.
  - The church has a long, dark 6 s tail.
- It has no early reflections. Freeverb has none, so this is what the game *would* render.

**Headset checks for Zeke:**
- Does the church tail feel big without drowning voices?
- Is the bedroom's 0.6 s floor acceptable, or do small rooms want a dedicated "small room" effect (AudioEffectDelay early taps
  instead of Freeverb)?
- Is the garage's physical loudness (+18 dB bus) fun or painful? `amount` is the cap.

## E. Next steps (ordered, smallest first)
1. A/B for Zeke: the hall and gallery with computed buses (damping, fb 0) vs today's.
2. Split the temple ring off the gallery bus. The ring becomes outdoor-with-slap.
3. A palette bus manager plus `make_reverb_zone(..., faces, furnish)`. The 3 existing zones migrate.
4. Gun outdoor echoes from the 6-ray check (C5), and indoor tail suppression (C4).
5. Zones for the subway, armory/range and interiors (apartment = furnish 1), plus the doorway portals.
6. Registry gaps:
   - drywall/gypsum: no material yet; it absorbs strongly at 125 Hz, 0.29.
   - octave rows for metal and outdoor ground.

## F. Game LEVEL vs physics, and open air (acoustics2_1219, after Zeke 12-19 22:1x: "too echoy and wet … as well as normal open-air sounds")

### F1. How wet games make rooms, and why it is less than physics
- **Physics makes nearly every room "wet" at game distances.** The critical distance r_c ≈ 0.057·√(V/T) is under 1 m for the gallery,
  the garage and a church (A1). So a physically correct late level puts the reverb *louder than the voice* at any normal talking
  distance. The physical model gave late +11 dB (hall) and +15 dB (gallery) over the direct sound at 3 m (ab_table.md). That is
  the wash Zeke heard.
- **Speech clarity targets (the bar voices must clear).** C50 (early ≤ 50 ms vs late energy, ISO 3382-1) above **+2…+3 dB** is "good".
  A University of Illinois PHYS406 slide puts 2 dB as the minimum for > 80 % syllable intelligibility; the Wikipedia intelligibility
  table says > 3 dB. STI > 0.6 is "good" (IEC 60268-16), and > 0.75 is the classroom target (Ecophon). In measured rooms, RT 0.49 s
  gave C50 ≈ +14 dB / STI 0.93, while RT 2.38 s gave C50 ≈ −0.8 dB / STI 0.60 (PMC5966308 table 2).
  Sources: https://en.wikipedia.org/wiki/Intelligibility_(communication) ·
  https://www.ecophon.com/en/about-us/acoustic-knowledge/room-acoustic-descriptors/speech-clarity/ ·
  https://pmc.ncbi.nlm.nih.gov/articles/PMC5966308/table/t2
  **Freeverb has no early reflections, so in our engine direct/late IS C50.**
- **Headphone reverb sounds wetter than the same room heard with two ears.** A monaural sound needs a **2–6 dB higher direct-to-reverberant
  ratio** to be judged as reverberant as a binaural one. The effect is largest for impulsive sounds (gunshots).
  Source: Microsoft Research, "Reverberation Perception with One and Two Ears", https://www.microsoft.com/en-us/research/?p=166127
  Our reverb bus is not binaural or head-tracked (the Godot Area3D send goes to a plain stereo Freeverb), so a physical level reads up
  to ~6 dB too wet.
- **Engines ship a wetness trim on top of the simulation.** Project Acoustics has "Wetness Adjustment (dB) … added to the
  pre-computed reverb level" and a "Decay Time Multiplier" on the simulated RT60, per source or global. Its Unity version has a
  "Wetness" dB-vs-distance curve.
  Sources: https://learn.microsoft.com/en-us/gaming/acoustics/unreal-wwise-design ·
  https://learn.microsoft.com/en-us/gaming/acoustics/unity-design (now archived to docs.xbox.com)
  Other engines have the equivalent:
  - Steam Audio: a per-source "Reflections Mix Level", https://valvesoftware.github.io/steam-audio/doc/unreal/reverb-settings.html
  - Meta XR Audio: a "Reverb Send Level" (direct untouched), https://developers.meta.com/horizon/documentation/unreal/meta-xr-audio-sdk-wwise-parameter-reference/
  - Wwise Rooms: the designer sets the room bus effect and the send levels, and acoustics only *modulates* them,
    https://audiokinetic.com/a-wwise-approach-to-spatial-audio-part-3-beyond-early-reflections
  ⇒ **Shipped practice: the simulation picks the LENGTH and colour; a designer owns the LEVEL.**
- **When interiors are too wet, readability suffers.** Hunt: Showdown had a bug that "upped the reverb for all interiors. Suddenly, when
  approaching a compound, it felt like an audio zoo". Update 2.4 reworked indoor gun elements for "smoother attenuation" so players
  can read distance.
  Sources: https://www.cryengine.com/news/view/cryengine-forge-making-hunt-showdown ·
  https://devtrackers.gg/hunt-showdown/p/58a1f340-dev-insight-audio-design-recap-what-s-new-in-update-2-4
- **VR speech in game rooms.** Popp & Murphy (Univ. of York, *Virtual Worlds* 3:3, 2024) found listeners disliked both too-dry and
  too-reverberant speech. Sound-designed reverbs won only where the real room had weak clarity (low D50) or ringing. Their conclusion:
  designers "can intervene and prioritise speech intelligibility over audio-visual congruency in acoustically challenging game spaces".
  Source: https://eprints.whiterose.ac.uk/208046 (read from the abstract; pypdf/poppler are not on the server, so the body is unread ✗)
- **Meta (VR).** Meta asks for "a natural balance between the direct path and reflections", which matters for distance cues. It also
  says to keep the reverb and early-reflection sliders "at reasonable values". It gives no numbers ✗.
  Sources: https://developers.meta.com/horizon/design/audio-intro-env-modeling/ ·
  https://developers.meta.com/vr/documentation/unreal/meta-xr-audio-sdk-fmod-troubleshooting/
- **Mix practice ("reverb is a seasoning").** Keep reverb on a 100 %-wet return so the dry sound cuts through. Duck the reverb under
  the dry sound and high-pass the return, because "sloppy reverb … smeared over the mix, reducing clarity".
  Source: iZotope, https://www.izotope.com/en/learn/essential-tips-for-mixing-reverb.html
- **Not found ✗:** a published Wwise or FMOD default send dB, and any numbers from GDC talks by The Last of Us Part II or
  Half-Life: Alyx. TLOU2 interviews say reverb "played a big role" in contrasting dense/open and active/dead spaces, with no levels
  given (https://www.asoundeffect.com/?p=487608). Alyx used Steam Audio for HRTF and occlusion, and no reverb levels are published
  (https://roadtovr.com/?p=93286).

### F2. Open air
- **No tail.** The sky absorbs (α = 1), so there is no diffuse field. Real outdoor sound is the direct sound plus:
  - **Ground reflection.** It interferes with the direct sound and gives the "ground effect", noticed "over distances of several meters
    and more" at 200–600 Hz. A broad dip at ~500–1000 Hz shows over soft ground, and pressure doubles (+6 dB) at very low frequency.
    Over thick grass, up to ~10 dB/100 m extra at 2 kHz. Wind and temperature gradients can shift levels by up to 20 dB.
    Source: SFU Handbook for Acoustic Ecology, https://www.sfu.ca/sonic-studio-webdav/handbook/Sound_Propagation.html
    At our 3–30 m the ground reflection arrives < 5 ms late and fuses with the direct sound, so it is a colour, not an echo
    (skipped in code).
  - **Air absorption,** ISO 9613-1 at 20 °C / 50 % RH, computed from the standard's formula (https://sengpielaudio.com/AirdampingFormula.htm),
    in dB/km:

    | band (Hz) | 63 | 125 | 250 | 500 | 1k | 2k | 4k | 8k |
    |---|---|---|---|---|---|---|---|---|
    | dB/km | 0.12 | 0.44 | 1.3 | 2.7 | 4.7 | 9.9 | 30 | 105 |

    This is negligible for slaps under 100 m. It is what makes a shot 500 m away dull (−15 dB at 4 kHz, −50 dB at 8 kHz).
  - **Echo threshold.** For impulses, echoes are heard above ~50 ms; for speech, fusion ends at ~50 ms; for music it can reach ~100 ms.
    Haas: a reflection 10–30 ms late can be 10 dB louder than the direct sound and still not be heard separately.
    Sources: https://en.wikipedia.org/wiki/Precedence_effect · https://www.sfu.ca/sonic-studio-webdav/cmns/Handbook5/handbook/Precedence_Effect.html
    50 ms = a wall at 8.6 m, 100 ms = 17 m. A building wall nearer than ~9 m thickens the shot; beyond that it is heard as a slap.
  - **Ambient masking.** A quiet rural night is 25 dB(A), a quiet urban day 50, a busy city 60–70 (https://noisequest.psu.edu/noisebasics-basics.html).
    Wind in leaves adds ~1.5 dB(A) per m/s [unverified]. Faint far echoes drown in it, which is why there is a cut-off distance.
  - **Forests** do have a short diffuse reverb, ~1.3–1.7 s at 1 kHz (Forum Acusticum 2025, https://dael.euracoustics.org/confs/fa2025/data/articles/000147.pdf,
    snippet [unverified]). Not modelled; a future "forest" zone.
- **How games do outdoor gunshot tails without a wash:**
  - **CoD MW (2019):** "ray-casts are drawn to find collisions with geometry where positional sound reflections are played in 3D space",
    delayed by the speed of sound. Reflections depend on the distance to buildings, indoor vs outdoor, and the weapon; "more powerful
    weapons have more prominent reflections". It also has a separate reverb + slap-delay DSP system. Convolution was too expensive.
    Sources: https://www.asoundeffect.com/call-of-duty-modern-warfare-sound/ · https://blog.activision.com/call-of-duty/2019-07/Modern-Warfare-Initial-Intel-Creating-an-Orchestra-of-Incredible-Audio-Effects-Weapon-Sounds-in-Call-of-Duty-Modern-Warfare
  - **Hunt: Showdown 2.4:** an Echo System "only used on gunshots and explosions" (distant terrain) (devtrackers link above).
  - **Battlefield 4:** an "Area Type (used for selecting gun tails)" parameter (https://www.mcvuk.com/heard-about-battlefield-4/).
  - **Arma 3 1.42:** "tails, interior tails added" (https://dev.arma3.com/post/spotrep-00040).
  - **PUBG:** sound at 340 m/s, so a shot 340 m away lands ~1 s after the flash (https://www.pcgamer.com/how-gunshot-sounds-work-in-playerunknowns-battlegrounds/).
  - **Pattern:** discrete, positioned, delayed reflections + a per-area baked tail on LOUD sources only. Never a reverb bus on open air.
    Voices outdoors stay dry.

### F3. What LUMEN does now (`scripts/room_acoustics.gd`, commits d6450f38 + 9e73d978; unit 12/12)
- **LENGTH = physics** (RT60 → room_size/damping, unchanged).
- **LEVEL** `game_db = min(physical late + WET_DB, clear_cap(V))` re the direct sound at 1 m:
  - `WET_DB −6`: the binaural gap (F1), as a Project-Acoustics-style global trim.
  - `clear_cap`: the late level stays **CLEAR_DB 6 dB under the direct sound at TALK_M 3 m**, i.e. −15.5 dB re 1 m. That is C50 ≥ +3 "good"
    plus 3 dB, which covers the mapper's ±2 dB short-tail error (M4) and several talkers' tails summing.
  - Huge rooms get + up to HUGE_DB 6, rising with log V from 2 000 to 20 000 m³.
- **Which rule wins:** the cap binds in every room we have (gallery, avatar hall, bedroom, garage, a 1 600 m³ church). Physics + WET_DB
  only wins in cathedral-size spaces (25 000 m³: −13.5 vs a cap of −9.5).
- **The +6 dB HIGH cap (acousticsab_1219) is retired.** The clarity cap is always below it.
- **Open air:** no late reverb; `open_slap(wall_m, mat)` gives one reflection off a wall ≤ SLAP_MAX_M 40 m (2d/c, −20·log 2d + 10·log(1−α)),
  e.g. 10 m concrete = 58 ms / −26 dB re 1 m (16.6 dB under the direct at 3 m). Far terrain stays the gun's baked tail.
- **A/B:** `scratch_acoustics/ab2_rooms.mp3` + `ab2_table.md`.

  | | hall AR | hall speech | gallery AR | gallery speech |
  |---|---|---|---|---|
  | today | +3.6 | +6.2 | −6.1 | −2.6 |
  | new (dB late re direct @3 m) | −5.6 | −5.4 | −4.6 | −3.6 |

  The physical model (ab 1) was +11…+16.
- **Not wired live yet.** When wired: voice.gd's 3 zones should use these params, and the temple ring zone should go
  (it is open air ⇒ no bus).
