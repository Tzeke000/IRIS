# NPC balance catch-step (VR-431, npcbalance-1219) — 2026-12-19

Zeke 12-19, from UNCUT's TikTok: "nobody animated this — he feels himself falling, throws a foot under his weight… step too short,
shoot him again, he falls a different way." This is learn-and-rewrite: mechanisms and numbers in our own words, no copied code or assets.

## 1. What the references do

**Overgrowth** (Wolfire, Apache-2.0, [github.com/WolfireGames/overgrowth](https://github.com/WolfireGames/overgrowth); local sparse clone at
`/data/re_work/overgrowth_1219/src`, nothing run). It has **no balance model and no recovery step.**
- An unblocked hit always calls `GoLimp()`: an active ragdoll in "fall" mode, pushed by force × (1 − 0.5·temp_health) along the hit
  ([aschar.as#L5926](https://github.com/WolfireGames/overgrowth/blob/main/Data/Scripts/aschar.as#L5926), [#L6137](https://github.com/WolfireGames/overgrowth/blob/main/Data/Scripts/aschar.as#L6137)).
- Only a *blocked* hit staggers. It plays a reaction animation, forced to end at 0.6 s, blended by 1 − block_health (#L9765, #L9784).
- Its foot "stance" (#L11746) is a velocity-following stepper: steps/s = max(2, 1.5·v + 1), lift ≤ 0.1 m.
- Fall-mode motor strength is 0.1 × speed (cap 0.8), less a 0.9 "limp stun" that decays 1/s.
- Get-up: no earlier than 1 s after ragdolling, and only below 4.47 m/s (#L5084, #L294). The front or back stand-up is picked from the torso's orientation.
- Worth copying later: that get-up gate, and its "arms out to catch the fall" layer while ragdolled (#L4927).

**BONELAB / B&S** (already studied, `research/bonelab_bas_physics_internals_2026-11-13.md`): PuppetMaster-style pinned ragdolls with
flinch/stun ladders (our `melee.gd` REACTION_FX, `damage.gd` Stun). Neither game is known to do protective *stepping*; they stagger by
animation and fall by unpinning. Not re-decompiled for this item. REA/ReversePort weren't needed: the reference is open source.

**Literature** (the actual method):
- **Capture point**: Pratt, Carff, Drakunov & Goswami, "Capture Point: A Step toward Humanoid Push Recovery", Humanoids 2006
  ([pdf](https://www.ihmc.us/wp-content/uploads/2015/03/CapturePoint_Humanoids2006.pdf)). In a linear inverted pendulum (LIP), the
  point ξ = x + v·√(h/g) is where the centre of pressure must be for the body to stop.
- **XcoM**: Hof, Gazendam & Sinke 2005 (J. Biomech. 38) is the same quantity under another name, the "extrapolated centre of mass"; margin of stability = support edge − XcoM.
- **N-step capturability**: Koolen et al., IJRR 2012. One step about doubles the capturable region; a second step adds less.
- **Step timing**: reactive steps lift off ~0.15–0.25 s after the perturbation and swing ~0.25–0.35 s. Reach is about 0.8–1.0 × leg (a lunge, 1.0–1.2).
  Thelen 1997: young adults recover a release from ~30° of lean with one step.

## 2. The numbers LUMEN uses (`scripts/balance.gd`)

| Quantity | Value | Source |
|---|---|---|
| COM height | 0.55 × stature (0.96 m at 1.75) | Winter [lit] |
| ω0 = √(g/h) | 3.19 /s at 1.75 m (√(h/g) = 0.31 s) | LIP |
| Support (CoP reach from the support centre) | disc r = 0.15 m | foot geometry [inf] |
| Swing time | 0.25 s | reactive-step band [lit] |
| Max step | 0.9 × leg (0.83 m at 1.75) | 0.8–1.0 band [lit] |
| Steps per stagger | ≤ 2; a 3rd ⇒ fall | brief + Koolen |
| ξ growth during a swing | ξ(T) = p + (ξ0 − p)·e^(ω0·T) = ×2.2 | LIP |
| Push ladder (1.75 m NPC, from standing) | ≤ 0.48 m/s sway · ≤ 1.68 one step · ≤ 2.24 two steps · above: down | `npc_balance_unit` B3 sweep |
| Shot push | 0.06 m/s per HP, cap 1.2: 9 mm sways (5 cm), 7.62×54 = 1 step | [ours] |
| Kick push | melee REACTION_FX: light 0.6 / medium 1.2 = 1 step, full 2.0 = 2 steps, destabilize = the old knockdown | existing table |
| Arms | free hands out to (±0.45, 1.05, −0.1) × stature/1.75 in 0.15 s | [ours] |
| Trunk lean | 15° toward the step, eased over 0.25 s | [ours] |
| Trailing foot | comes in under the body over 0.3 s once the step lands | [ours] |
| A pinned foot out of the leg's reach | the hips sink into a lunge (≤ HIP_DROP 0.45 × leg); the rest drags along its floor (≤ 0.10–0.14 m at a full step) | [ours] |

**When to give up to the ragdoll:**
- A push whose capture point can't be reached even with one *extra* step falls at once.
- One that is a single step short takes the step, then falls as it lands ("step too short").
- A new push that needs a step after 2 steps falls ("shoot him again, he falls a different way").
- The fall hands the COM velocity to the ragdoll, scaled by each part's height over the COM (0.2–1.8×), so the body tips about its feet the way it was going.

## 3. How it's built (least code)

- `balance.gd` (pure, ~30 lines): capture, CoP clamp, step_to, steps_needed.
- `npc.gd` (server/offline only, `_sim()`):
  - `balance_push(dv)` replaces the shot and kick `_shove`; `walk()` takes the pendulum velocity while `_bal` is set.
  - `_bal_step` integrates the LIP (COM accel = ω0²(x − CoP)), plans each step (the foot nearer the target first, then alternating), and falls through `rag.knock_by_damage()`.
  - The car push-out and the soft web yank stay on the old `_shove` (not balance events).
- Every peer: one reliable RPC `_step_down(side, at)` per step (side −1 = caught). Clients pin both feet (world), swing one along a
  0.07 m arc, bring the trailing foot in after the landing, and blend both back to the mocap clip after the catch. `npc_mocap.gd` gets
  `catch` (per-foot pin/swing), `ankle_w` and `tilt` (a directional trunk lean). The arms ride the existing hand stream.
- **Protocol: YES, it changes.** One new `@rpc` on npc.gd, so the proto hash changes and the server and clients must deploy together. The pose stream
  carries no foot data, and no existing RPC could carry a world foot target without a hack.

## 4. Later / not done

- A physics (PD) active-ragdoll version: only if the kinematic one looks fake in the headset.
- A get-up by torso orientation, from Overgrowth.
- Steps on slopes and stairs: the target keeps the foot's own height, with no floor ray at the step target yet.
- Lateral steps aren't limited more than forward ones; real crossover steps are shorter.
