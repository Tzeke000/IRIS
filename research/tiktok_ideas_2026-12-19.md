# Zeke's 9 TikToks (12-19): what's real, what's worth doing

Helper tiktokcheck_1219, research only (nothing installed or downloaded).
Inputs: `/data/re_work/tiktok_1219/` (videos, metadata, frame sheets, transcripts).
Tags: [web] = read on a page (linked) · [video] = seen in the clip · [code] = our repo · [inf] = my inference.

## Do these first (ranked)

1. **NPCs hear your real voice (A-a)** · worth 5/5 · ~1 day.
   The NPC hearing system already exists. We just add "voice" as one more noise.
2. **Catch-step when an NPC is shot (A-b)** · worth 4/5 · ~2–3 days.
   Uses the "capture point": where the body has to step to stop falling. Fits between our stagger and our full ragdoll.
3. **Math-to-sound (F)** · worth 2/5 · ~half a day.
   Fun for an Iris music trick or an in-game toy. A short Python script is enough.
4. **The SFX skill (B)** · worth 2/5.
   Don't install the TikTok one (we can't find it). We already have the same pipeline. Borrow one idea: a JSON "recipe" per sound.
5. **Skip:** MetaWrap (C), OpenIOV (D), the CMP mining-card unlock (E) and the Astra claims (G).
   The reasons are in each section below.

---

## A. UNCUT (v1–v3, @uncut.game)

**What it is.** A real game.
- Steam: [UNCUT](https://store.steampowered.com/app/4959400/UNCUT/), by OneDevEmergency Games ("a one-person project").
- A bodycam police-raid shooter. Solo with 2 NPC partners, or co-op for up to 4.
- Early Access Q1 2027, price not set yet. The engine isn't stated (DX12, Win10).

### A-a. NPCs hear your real mic: whisper vs shout

**Verdict: REAL in the video, but only half of it is on the store page.**
- The Steam page promises **spoken commands**: "Shout real orders into your mic… more than 40 orders in 15 languages, recognized offline on your PC". You can also give every order from a wheel or keys. [web]
- **Loudness/distance hearing** ("whisper and he has no idea… talk and he turns around") is shown only in the TikTok. The video draws ring bands spreading from the talker, and a ring at the NPC's feet when your voice reaches him. [video] The store page doesn't mention it. [web]
- No devlog explains how it works; I searched and found none. The likely method [inf]:
  - Voice-activity detection plus the RMS level of the speech.
  - Convert that to a sound level in the room, with a falloff of 20·log10(distance).
  - The NPC "hears" the voice if it's still louder than a threshold at his position.
- I can't verify UNCUT's actual numbers.

**What LUMEN already has** [code]:
- `npc.gd:65-67`: a `HEAR` table of `{kind: [loudness, radius]}` for gunshot, blast, fireball, impact and land.
- `npc.gd:881` `hear_gain()`, with a wall factor and a suppressor factor.
- `npc.gd:1194` `noise()` / `:1197` `hear()`: the nearest player gets the suspicion meter, and the NPC turns to the sound.
- `npc.gd` `shout_heard(d, walled)`: callouts already have a range.
- `voice.gd:249` `level()`: my own speech level (Opus peak, 0 when not talking).
- `acoustics.gd`: the SPL-vs-distance formula and the speech-masking model.
- **So the only missing pieces are "voice" as a noise kind with a loudness that changes, plus a way to get that loudness to the server.**

**How we'd build it** (small: one new message plus a new row in hear_gain):
1. **Client.** While the VAD gate is open, send `voice_db` about 5 times a second: the 90th-percentile 20 ms RMS in dBFS. Piggyback it on the pose stream, so no new channel is needed.
2. **Calibration.** Each headset's mic gain is different. Add one calibration step ("say something at a normal volume") and store `ref_dbfs`.
   - Then `spl_1m = 60 + (voice_db − ref_dbfs)`.
   - 60 dB is a normal voice at 1 m. The `acoustics.gd` header uses 58, so pick one value.
   - Rough levels at 1 m: whisper ≈ 30–40 dB, shout ≈ 75–85 dB [inf, textbook].
3. **Server.** `hear("voice", head, …)` with loudness from `spl_1m − 20·log10(d)`, compared against the local noise level (`acoustics.speech_mask_db`). A wall subtracts about 15–20 dB. Then it feeds the same meter that gunshots use.
4. **Bonus, the UNCUT feature itself:** spoken commands ("hands up", "get down").
   - Iris already runs faster-whisper on the server, but a player's speech would need recognising on each client.
   - The cheap offline route is a small grammar recogniser (Vosk-style) with about 10 phrases. [inf]
   - Hook it to the surrender logic that GTA-alert NPCs already have.
   - That's a bigger item (~3 days) and needs its own research pass.

**Risks:**
- (1) **Whispers may never open our gate.** `voice_mic.gd` opens on peak or RNNoise probability, and a whisper has little voiced energy. Test with real whispers.
- (2) A client can lie and always send "silent". That's acceptable in a friends game; the server could decode Opus itself later. [inf]
- (3) Iris's radio intercom and the PA must not count as noise at the speaker's position, or must use the PA's own position.

**Blast radius:** `npc.gd` hearing (every NPC), the pose stream (net, so **the protocol hash changes**), and `voice.gd`. Suites: `mp/hear`, `mp/comm`, the NPC suites, `proto_hash_unit`, plus a new unit for hear_gain("voice").

**Worth it: 5/5.** It makes the stealth game physical, and most of the code is already built.

### A-b. Active ragdoll that catches its balance ("nobody animated this")

**Verdict: REAL technique, standard in research. How UNCUT built it is not public.**
- The video [video] shows a skeleton overlay with **a yellow line dropped from the centre of mass to the ground, ending in a ring**.
- That's the classic picture of **projecting the centre of mass outside the feet**: the character steps to put a foot under it.
- The "too short" shot shows a step that lands short of the ring, so he falls. Then "shoot him again, and he falls a different way".
- Known names for this method:
  - **Capture point** (Pratt et al. 2006): step to `x_com + v_com·√(h/g)`.
  - **SIMBICON** foot placement (Yin, Loken, van de Panne 2007): `step = d0 + cd·d + cv·v`.
  - Protective stepping in van de Panne's group, e.g. [Faloutsos et al. 2001 "composable controllers"](https://www.cs.ubc.ca/~van/papers/2001-siggraph-composable.pdf).
  - Kenwright ["Watch Your Step" (arXiv 2210.14730)](https://arxiv.org/abs/2210.14730): ankle torque + stepping.
- Commercial versions:
  - NaturalMotion **Euphoria** (GTA IV / RDR) [[wiki](https://Www.wikipedia.org/wiki/Ragdoll_physics)].
  - RootMotion **PuppetMaster** (Unity; BONELAB uses it). Our NPC spec already lists its `BehaviourPuppet` numbers: knockout distance 1 m, get-up delay 5 s.
  - I did not re-verify Overgrowth's method [unverified].
- **Godot/Jolt:** there's no ready plugin. Forum threads say per-joint gains have to be tuned by hand ([Godot forum](https://forum.godotengine.org/t/active-ragdolls-in-godot-jolt-is-it-even-possible/117047)). The old [Godot-Active-Ragdolls](https://github.com/R3X-G1L6AME5H/Godot-Active-Ragdolls) targets Bullet, not Jolt.

**What LUMEN NPCs do now** [code]:
- Body: a kinematic capsule, mocap-driven legs and foot IK (`npc_mocap.gd`).
- Hits:
  - A **stagger** is a capsule shove that decays at 6 m/s² (`npc.gd:1049-1056`; a 9 mm round moves it about 3 cm).
  - A big hit **knocks it down** into the 10-part `ragdoll.gd` (`knock_by_damage`).
- Nothing in between: no "almost fell, caught it".
- The spec plans a PD-driven active ragdoll as "step 2" (`specs/npc_research_2026-11-26.md` §3.1 item 2: 1000 N/m position drive, 800 rotation drive).

**How we'd build it (cheap first):**
1. **Inverted-pendulum balance on the kinematic NPC (~2 days).**
   - Give each NPC a tilt state (θ, ω). A hit adds ω (impulse ÷ mass ÷ COM height). Gravity grows the tilt; a planted foot under the COM stops it.
   - Each tick, compute the capture point. If it's outside the support area (the feet ± about 10 cm), pick the foot that's closer to it and step there.
   - Reuse the npc_mocap foot IK lift: lift ~0.08 × leg, 0.25–0.35 s, raycast for the landing.
   - Max step ≈ 0.8 × leg length. Beyond that, or a third step in a row, `knock_by_damage()` and fall in the direction of travel. That gives "falls a different way" for free.
   - The body leans while tilted (spine bend). The arms can flail via the existing arm IK targets.
   - All server-side. Clients already get the pose stream, so **no protocol change** if the steps ride the existing foot pose.
2. **Later, the full physics version (~1–2 weeks):** the spec's PD active ragdoll, plus a swing-leg PD to the capture point. It's harder because of the Jolt 10:1 mass rule and per-joint gains. Do it only if the pendulum version looks fake in the headset.

**Tests:** a headless unit for the capture-point maths (an impulse ladder: small → no step, medium → 1 step, big → 2 steps, huge → knockdown). An NPC suite: shoot an NPC with each calibre and assert the step count and stance.

**Blast radius:** every NPC's legs and knockdown; sparring partners and temple statues if they share `npc_mocap`.

**Worth it: 4/5.** It's highly visible ("they react like people") and the pendulum version fits our server-side NPC model.

---

## B. v9 "/sfx-designer" Claude skill (@lokio289, "link in bio")

**Verdict: the skill can't be found. The idea is real and common.**
- **I could not find the actual "/sfx-designer" skill.**
  - Searched: GitHub, skill directories, Gumroad.
  - The uploader's bio link isn't in the metadata, and I couldn't fetch it.
  - A Gumroad ["Game Dev Bundle: SFX + VFX + 3D Claude Skills"](https://quanthebear.gumroad.com/l/game-dev-bundle) has an "SFX Designer" skill ($9.99 for the bundle per search snippet). Its page only renders with JavaScript, so I **can't tie it to lokio289**.
- What the video shows [video]:
  - The workflow: "Check setup and get the video → Study the picture frame by frame → Interview and write brief → Write concept and beat sheet → Pick and measure sources → Build recipe, render, measure, fix → Put sound on video".
  - A JSON recipe, for example a source `"freesound/fs784163.mp3"` with `pitch_st -1`, then `normalize`, `highpass 50`, `distort tanh drive 9 dB`.
  - It's for **video** SFX (a VFX reel), not game assets.
- Open skills that do the same thing (licences read):
  - [owoevan-dev/sfx-skill](https://github.com/owoevan-dev/sfx-skill): MIT, synthesis + CC0 FSD50K recordings, 48 kHz/24-bit, loudness + true-peak, **Godot export**, nothing sent online.
  - [subhamde25/sound-designer-skill](https://github.com/subhamde25/sound-designer-skill): frame-by-frame for video.
  - [GhazaGG/Game-Sound-Effect-for-Claude](https://github.com/GhazaGG/Game-Sound-Effect-for-Claude): uses the Freesound API.
- **Overlap with ours:** near-total. `scratch_gunsound2/tools/build.py` already layers CC0 sources through ffmpeg filter chains (cut → normalize → filter). `gsa.py` measures loudness, true peak, spectrum, tail and onsets.

**Safe to use?**
- Not the unknown one: a skill can ship scripts that run in our shell, and "link in bio" sellers are unaudited.
- Freesound sources are mixed licences (CC-BY, and CC-BY-NC is **not** OK for LUMEN), so any skill pulling Freesound needs a CC0 filter.
- owoevan's MIT skill is the one worth a security read **if** we ever want more.

**Adopt:** the **declarative recipe** idea. Move build.py's per-gun Python into one JSON/TSV per sound (source, cut, pitch, chain). Adding a gun sound then means adding a data row, not code (lean-code "data over code").

**Worth it: 2/5.**

---

## C. v8 MetaWrap (Blender add-on)

**Verdict: REAL, paid, Windows-only, and aimed at MetaHuman.**
- [CGChannel 10-29](https://www.cgchannel.com/2026/10/metawrap-turns-your-3d-characters-into-metahumans-in-blender/) and [Digital Production 11-10](https://digitalproduction.com/2026/11/10/metawrap-from-blender-mesh-to-metahuman/):
  - **$158** Founder Edition (1 user / 2 devices, indie commercial).
  - **Blender 5.0+ / UE 5.6+, Windows only.**
  - Needs **internet activation** and licence renewal.
- What it does:
  - Fits MetaHuman head/body topology onto an AI mesh, scan or sculpt.
  - Transfers textures to MetaHuman UVs, with Smart Paint to fill gaps.
  - **The facial rig is finished in Unreal**, not Blender.
- **For us it fails three ways:**
  - It costs money (zero-spend rule).
  - It won't run on the Linux server or headless (Windows plus online activation).
  - The output is MetaHuman topology. LUMEN NPCs use Godot's humanoid profile through our own autorig (skill `npc-avatar-prep`), so we'd still have to retarget.
- Epic's MetaHuman licence now allows other engines ([metahuman.com/license](https://www.metahuman.com/license)), but that doesn't fix the above.
- **Alternatives:**
  - [Wrap for Blender](https://superhivemarket.com/products/wrap4blender): about $49, an R3DS-Wrap alternative; still paid.
  - [QRemeshify](https://superhivemarket.com/products/qremeshify): GPL, QuadWild-based quad remesh. Gumroad says Windows is the only fully supported platform; Linux is "under testing".
  - Blender's own Shrinkwrap/Surface Deform onto a clean base mesh we own. Free, headless. That's MetaWrap's core idea, done by hand. [inf]
  - Our current Meshy → decimate → bake → autorig chain already gives game-ready NPCs.

**Worth it: 1/5.** Only revisit if Zeke wants faces that talk (blendshapes).

---

## D. v6 "OpenIOVRS" (GPU split for GeForce cards)

**Verdict: REAL but alpha. It does NOT help the V100, and probably not the tower.**
- [luke/open-iov-rs](https://github.com/luke/open-iov-rs) (Rust, MIT / GPL kmod), built on Arthur Rasmusson's Open-IOV vGSP ([vgpu.io v1.0.5, 12-17](https://vgpu.io/blog/open-iov-vgsp/)). Coverage: [Tom's Hardware](https://www.tomshardware.com/pc-components/gpus/open-source-project-splits-one-geforce-rtx-3090-between-four-virtual-machines-without-nvidias-vgpu-license-developers-tests-show-near-passthrough-cuda-speed-but-a-third-less-opengl-performance), [VideoCardz](https://videocardz.com/newz/nvidia-geforce-rtx-3090-and-rtx-5090-gain-unofficial-vgpu-support).
- **It isn't SR-IOV.** It's a VFIO-mdev mediated device that emulates NVIDIA's GSP per VM, with fixed VRAM slices.
  - A 3090 makes 4 VMs × 4 GB.
  - CUDA runs at about 99–101 % of passthrough; OpenGL tiny-draw at 65.8 %.
- **Drivers:** host and guest drivers stay unmodified, but the versions are pinned (570.144 Linux / 572.83 Windows).
- **Host:** Linux ≥ 6.13 with Secure Boot off. **The host can't use the card while the module owns it.**
- **Cards:**
  - Tested: TU104 (RTX 2080 family), GA102 (3090), GB202 (5090), GB10.
  - **Pascal/Volta "not supported (fail-closed)", so the V100 is out.**
  - The RTX 3060 is on the *untested* admission list.
  - A100/H100 are excluded.
- **Risks:**
  - The README itself says it "can crash the host or lose data" and that its security review was AI-assisted with no human audit.
  - Windows guests: D3D11/12 only on Turing per the blog; on the 3090 README, Windows got D3D11 + CUDA with no display output.
  - Anti-cheat isn't mentioned. Kernel-level anti-cheats often refuse VMs anyway. [inf]
  - The tower is Windows, so it can't be the host.
- The video's "they stole this" story: NVIDIA's own docs do say GeForce supports passthrough to only 1 VM and that SR-IOV needs enterprise cards [video still, NVIDIA FAQ].

**Worth it: 1/5.** Nothing to do on our hardware. Revisit only if a Turing/Ampere card goes into the R740.

---

## E. v5 "$5 chip turns 8 GB mining GPUs into 80 GB A100s / 160 GB"

**Verdict: MOSTLY REAL, OVERSOLD.** It applies to **one card model only**, the NVIDIA **CMP 170HX**.
- **Why it's physically plausible:**
  - The 8 GB CMP 170HX is a **GA100 die (the A100's chip) with its HBM2e stacks already on the package**, fused down to 8 GB, 70 SMs and PCIe Gen1 x4 ([cmp.wiki 8 GB card](https://cmp.wiki/wiki/8_GB_card)).
  - It **doesn't add memory**, it re-enables memory that's already there.
  - So "any 8 GB mining GPU" is false: GDDR cards have nothing hidden to unlock.
- **How:** a voltage-glitch (fault injection) opens the fuse-write gate for one boot, then permanent "fuseless-fuse" records are burned ([GA100VFI wiki](https://cmp.wiki/wiki/Voltage-glitch_unlock_(GA100VFI))).
  - Method published by Kate Land, 2026-11-10. Reproduced on a Raspberry Pi Pico 2 since 11-13.
  - Toolkit: [darkmaniac7/cmp170hx-8gb-vfi-tools](https://github.com/darkmaniac7/cmp170hx-8gb-vfi-tools) (MIT).
  - It **does** have an LLM coding agent run the glitch loop, with a human making every burn decision, as the video says.
- **Numbers:**
  - 80 GiB on "nine of ten" cards. Some stay at 64 GB.
  - 106–126 SMs vs a retail A100's 108, so "faster than an A100" is possible on some cards.
  - About 1.9 TB/s peak (calculated, not benchmarked).
  - PCIe up to Gen4 x16 after burns.
  - After a full conversion to the "A100 80GB" device ID plus a signed VBIOS, it runs on **stock nvidia-open**.
- **"160 GB" = two separate 80 GB cards**, not pooled memory. Models are split across them (tensor parallel).
- **Not found:** "$8,000 eBay" prices, the "Dec 7" date, and "Nolma Portion".
- **Risks:**
  - Fuse burns are **one-way**. Several cards have been bricked: wrong rows, shorted parts, wrong reset voltage.
  - Some glitch runs needed 4,000+ attempts.
  - Hardware modding, so warranty is moot.
- **For us:** it would mean **buying** used CMP 170HX cards, which the zero-spend rule rules out, plus brick risk and R740 power/cooling for a 250 W+ card. [inf]

**Worth it: 1/5.** Interesting, and Zeke can decide if he ever wants cheap 80 GB of compute. I'd only flag it.

---

## F. v7 "Math functions you can hear" (@soundfactoryx8t)

**Verdict: REAL.** It's a web tool, [soundcanvas.net/factory](https://soundcanvas.net/factory/).
- **Technique:**
  - x from −8 to 8 is time, played left to right; **y is pitch**. y = 0 ≈ F3, and every 1/7.79 up is one semitone.
  - It plays one voice at a time; chords become fast arpeggios (24 per beat).
  - A note grid writes the formula for you.
  - Silence where the curve leaves the graph or goes below 50 Hz.
  - It's **not** audio-rate synthesis of the function: the function drives pitch over time. Drums come from separate shapes.
- **Licence:** exports (WAV/OGG/MP3/MP4, 48 kHz loops) are **CC BY 4.0, credit required**. No watermark costs tokens ($2 for 10).
- **DIY, free:**
  - ~30 lines of numpy: sample f(x) over the bar, convert to MIDI pitch, integrate frequency to phase, take a sine/saw, add an envelope, write a WAV.
  - Or SuperCollider/sclang.
  - Classic relatives: [bytebeat](https://github.com/johan--/html5bytebeat), [Math.Sound](https://github.com/JStadl/Math.Sound), [mathaudio](https://mathaudio.pages.dev/).
- **Uses:** a "graph synth" toy on the EDM stage (draw a curve with your hand and hear it); or Iris making short sonified-math clips for Zeke. Low value for LUMEN gameplay.

**Worth it: 2/5.**

---

## G. v4 "GPT-6.3 Astra" security demo (@barda4ook)

**Verdict: MOSTLY HYPE, with one or two real but limited results.** The model is real (OpenAI, Dec 2026). The viral capabilities are single-person demos.

| Claim (in the video) | Independent result |
|---|---|
| Lip reading | Alex Volkov's blind test on himself: **8.2 %** of words (15/184) with the model alone; 71.7 % only when it used dedicated lip-reading software ([Decrypt](https://decrypt.co/385260/reading-lips-guessing-pins-gpt-6-3-astra-getting-creepy?amp=1)) |
| PIN from finger motion, screen hidden | DesignArena/Intelligence: correct within 10 guesses in **4 of 5** videos. 5 videos, method unpublished, audio not ruled out ([Cybernews](https://cybernews.com/ai-news/astra-guess-phone-password/)) |
| Keystrokes / passwords from keyboard video | One Reddit self-test, no control, audio likely did the work ([explainx](https://explainx.ai/blog/gpt-6-3-astra-reads-typing-from-phone-video-reddit-test-audio-claimed-vs-verified-december-2026)). Acoustic keystroke attacks are old, real research |
| Text from pen micro-movements | One user anecdote ("Hello World") |
| Text reflected in your eyes | Mentioned as an "extravagant claim"; no test found |
| Rebuild shredded documents | One person, 4 documents in ~20 min, unreplicated, inputs not published ([Pasquale Pillitteri](https://pasqualepillitteri.it/en/news/43108/gpt-6-3-astra-shredded-documents-unverified-test)) |
| Card reading (seen on screen) | No source found |

- OpenAI's own system card: Astra followed personal-data policy in 79.2 % of graded hard video cases. Privacy was the only video safety category that got worse (via Decrypt).
- "#extrazip" in the caption: no source ties it to anything. It looks like a promo hashtag. [inf]

**For us:** nothing to adopt. One practical takeaway for Iris: **I already never screenshot Zeke's screens**. The same caution applies to any video of him typing. **Worth it: 1/5.**

---

## Sources not reachable
- Tom's Hardware article body (nav only). I used the open-iov-rs README numbers instead.
- The Gumroad bundle page (JavaScript-only).
- lokio289's bio link.
