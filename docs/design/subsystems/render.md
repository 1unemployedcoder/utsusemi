<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# Renderer: scene drawing, camera, transitions, filters, blur, cross-fades, VRAM

Modules: `scene` (model, pure), `render` (pass orchestration), `fx` (full-frame passes,
particles and rain), `gpu` (platform), `vram` (map). ADRs: 0004, 0005, 0011, 0012, 0013, 0016,
0019, 0020, 0029, 0030, 0041, 0042, 0043, 0044, 0065, 0066, 0078, 0079, 0080, 0081, 0083,
0084, 0086.
Invariants: INV-GPU-1..8, INV-MEM-2, INV-TIME-3, INV-SCR-1, INV-SCR-10 (`invariants.md`).

All costs are at 333/333/166 MHz [r:bench:clock.333.cpu_mhz=333] [r:bench:clock.333.bus_mhz=166] with SAS running unless stated (ADR-0006). Citations
`[r:bench:<key>=<value>]` refer to `bench/results/2026-11-28/bench_20261128_022825.txt`.
BGI behaviour that has to be learned from the GPL reference is never cited to its source here:
it is a numbered analysis note (`../analysis/README.md`, rule L-CR-5).

## 1. Coordinate spaces

<!-- gen:coordinate-spaces -->
| Space | Size | Unit in the bytecode | Notes |
|---|---|---|---|
| Source | 1280×960 | — | the original screen; exists only in the converter |
| Canvas | 480×360 (= source × 3/8) | `px` = 1/16 canvas pixel, i32 | every scene layer is positioned here; backgrounds may be larger (panoramas: up to 11 766 source px [s1:facts.json#jp.widest_picture_px=11766] = 4 412 canvas px [s1:facts.json#jp.widest_picture_canvas_px=4412] wide) |
| Camera | 480×272 window into the canvas | — | chosen per shot by the converter (ADR-0004); applies to the scene band only |
| Screen | 480×272 | — | the window band (message window, name plate, choice, UI) is drawn in screen space |
<!-- /gen:coordinate-spaces -->

The camera is a port adaptation (16:9 frame of a 4:3 canvas), not a game effect. Game motion
(background pans 0x248, zooms 0x24c, shakes, quakes, sways) is expressed as transforms of layers and
objects (`XFORM`, `SHAKE`, `QUAKE`, `SWAY` ops) inside the canvas; the converter keeps the two apart so that the camera's choice
never changes what the game animates.

Camera modes (H4, H4-text): `fixed` (y offset 0..88 [s:modules:runtime.render.params.camera_fixed_y_max=88] canvas px, the default, one value per
shot), `pan` (y tween inside a shot, only where the framing review approved it), `fit` (scale
272/360 [s:vram:meta.screen[1]=272] [s:bytecode:canvas.height=360], bars left and right — only for frames the owner chooses at the framing review).
At a shot boundary the `CAMERA` op is staged and applied with the commit's batch (§3.1). A session's first shot has no
batch: it starts with an unstaged `CAMERA` of no time, the first op of its root unit, before the session's first present
(nothing has been presented in that session, so there is no jump to hide; a call of that unit runs it too: where a
picture shows then, the caller's shot has the same camera), and a load restores the camera with the scene. Pixel
rule: at unit scale and integer offsets a layer stored at canvas scale samples 1:1; sub-pixel pans
use bilinear filtering (tile gutters keep it seamless, §10).

## 2. The scene model (`scene`)

<!-- gen:scene-elements -->
| Element | Count | State |
|---|---|---|
| background | one (two during `BG_FADE`/`BG_RULE`/`BG_SEQ`) | asset, offset (`XFORM`: the picture point at the canvas centre), two scales, tint level, shake |
| objects | 63 = 31 bust-shot slots + 32 sprites (ADR-0083) | asset, x, y, scale (canvas units), angle, origin, opacity (`level`), sort key, blend, flags, tweens, shake, sway, flipbook frame, scroll, mask (`OBJ_MASK`: a grey picture fixed to the canvas, ADR-0012); at most one outgoing layer (the picture an `OBJ_SET` with `fade_out_shown` replaced: its asset, transform, opacity and sort key, fading out, with the shake and sway it had, ADR-0043) |
| window | one | style ADV/NVL, opacity, faded by a choice (shown but transparent until the next show of the message procedure fades it back; not saved: every session starts unfaded, a loaded one too, ADR-0068), shake, page, revealed glyph count |
| effects | filter, blur, magnify, diffusion, particles, rain, quake | parameters + level tweens |
| camera | one | mode, y offset, scale, tween |
| staged batch | one | pending property sets for objects, background, camera, particle/rain removal (ADR-0044) |
<!-- /gen:scene-elements -->

Bust-shots and sprites are one object type (ADR-0043). The converter maps BGI's perspective z
to a canvas scale with the projection distance d = 640 [s:modules:converter.ir.params.projection_distance=640] (traced; shipped only to the converter):
`scale = (d − z)/d` for z < 0 (nearer, larger) and `scale = d/(d + z)` for z ≥ 0 (farther,
smaller), confirmed for both branches by analysis note A-1 (§3.2, §3.7). The projected position
is the vanishing point plus the object's position times that scale (A-1 §3.4), so the runtime
never sees a depth: the converter resolves it to canvas position and scale. The one exception is a
shake in depth (`SHAKE` with its depth flag, ruling W3-R11, ADR-0019): its turns are random and it may
run until stopped, so the converter cannot sample it, and a track would force-end a move running
meanwhile; the runtime recovers the object's depth from its current scale `S0` and the op's distance
`d` (`z0 = d·(1 − S0)` for `S0 ≥ 1`, else `d·(1/S0 − 1)`), draws it at the factor of `z0 + z` and moves
its anchor about the canvas centre accordingly (the op's doc). BGI priorities map to one 16-bit [s:modules:runtime.render.params.sort_key_bits=16]
sort key (band ≪ 8 [s:modules:runtime.render.params.sort_band_shift=8] | priority); the scene band is everything BGI's transitions snapshot, i.e.
BGI priority below the snapshot priority its transition handlers use (130 [s:modules:converter.bgi.params.snapshot_priority=130], census 0x280
primitives `snapshot_prio`). The priority is the engine's (analysis note A-13 §3.1): `16 + p` for a
bust-shot of priority `p`, the same after the game's remapping for a sprite, the particle layer's and
the rain's their own (A-14); the particle and rain layers draw above the objects of an equal key.

**Outgoing layer** (ADR-0043, ruling W3-R1). When BGI sets a bust-shot up (`0x2c0`, or `0x2c4`
on a shown slot) it compares the change, at its commit, with the slot's committed state: if the slot
shows a picture whose position equals both the new end and start positions and whose angle, draw
style and priority are unchanged, the picture cross-fades in place (the procedure of `0x2c2`);
otherwise the new picture comes in as a new sprite at the start position, transparent, moving to the
end position while it fades in, and the shown old picture stays where it is and fades to transparent
(the judgements of `0x2c0` and `0x2c4`, from the game's own procedures). A slot keeps its picture
across scenario files and full-screen transitions; only a take-off (`0x2c8`) or a new session
empties it, and `0x2c4` on an empty slot does nothing. The runtime has no slot state to compare:
the converter classifies each site by replaying the slot (the timeline authoritative; a site
reachable in both forms fails the conversion) and lowers the new-placement form to `OBJ_SET` with
`fade_out_shown`. The object's shown picture then becomes its outgoing layer: it keeps its
transform, opacity and sort key, fades out linearly (A-8 §2.2) over the op's `fade`, which is the
command's duration, the same as the incoming picture's, and is freed at its end; with a zero
duration it is gone at once. The outgoing picture is drawn directly beneath the incoming one and
beneath any other object of its sort key (analysis note A-13 §3.3: the procedure biases the old
sprite's key one below the new one's), and it keeps the shake and sway it had until it is freed, when
the object's shake and sway end (the game's procedure stops the slot's controllers as it deletes the
old sprite; `SHAKE`'s and `SWAY`'s docs).
Draw style `7` of four bust-shot set-ups is hard light (`blend.hard_light`, A-13 §3.5–§3.6: the
picture's channel chooses multiply or screen). The runtime draws it in **two GE passes from two
textures the converter derives** from the picture: where the picture's channel is dark, hard light scales
the screen's channel by twice the picture's, and where it is light, it screens by twice its excess over
half, both weighted by the picture's alpha and the object's opacity (A-13 §3.6). So pass (a) draws the
multiply term `T_m` (alpha times how far twice the picture's channel falls short of full, zero where it is light) with `ZERO` × src + `ONE_MINUS_SRC_COLOR` × dst
(dst × (1 − T_m)), and pass (b) the screen term `T_s` (alpha times how far twice the channel exceeds full, zero where it is dark) with
`ONE_MINUS_DST_COLOR` × src + `ONE` × dst; the opacity modulates both through the vertex colour. Each
term is zero where the other acts, so the two passes give the game's per-channel choice exactly up to
blend rounding and the bilinear sampling of the derived terms near the midpoint (Check 3's frame
comparisons at the four sites). No CPU, no read of the frame, any background; the cost is the
picture's draw twice (`ir.cost`). The converter derives the pair at the picture's stored scale and
variants as one asset of two frames, the multiply term then the screen term (`psp.derived`, ruling W4-R14), under one
derived key that the object's `OBJ_SET` names (`blend = hard_light` tells the runtime the asset is the pair; ruling
LR-2), counts them in the working set, and fails the conversion if a
hard-light object takes part in a cross-fade, a mask or a diffusion (`ir.prerender` checks every path).
Freeing an object (the end of `OBJ_REMOVE`) releases its picture and its outgoing layer; its other
properties keep their last values until an op sets them, and an object never set has the defaults
`OBJ_REMOVE`'s doc lists (ruling W3-R3); the converter's replay tracks both.
The cross-fade form is `OBJ_TWEEN` of position, scale, angle and opacity on curve `1` staged before
`OBJ_XFADE`, which carries the new picture's origin (its bottom-centre plus the slot's origin
offsets, analysis note A-2 §3.2; ruling W3-R14): the two pictures are aligned at their own origins on
the object's anchor, so a new picture of another size is drawn where BGI draws it, and the object's
origin becomes the new one's at the fade's end (§9). The original's controller ends every bust-shot change with one
path tween whose four trailing operands (update rate, frame-skip limit, skip, input priority; analysis note A-19
§3.1) change nothing in an uninterrupted change; skip, on at every waiting commit, lets a click end the change at
its end state (`COMMIT_NOW`'s doc). A site the replay sees with the slot empty on
some path and at the same placement on another (`0x2c0` only) is lowered to `OBJ_SET` with
`xfade_shown` (ruling W3-R13): where the object shows a picture it cross-fades in place by the same
rule, where it shows nothing the new picture fades in with the op's own properties, which is what
BGI does there (the new sprite created at the start position, which the class makes equal to the end
position) — exact on both paths, whatever an empty slot kept. A site whose slot origin offsets differ
by path fails the conversion. A picture change met with the slot empty on some path is `OBJ_XFADE` with
`only_shown`, which does nothing on an object that shows nothing, as BGI's picture-change procedure does.
A full-screen transition clears the scene (ruling W3-R20): BGI's transition procedure deletes every sprite
and bust-shot below a fixed priority after its snapshot (census `20248512667d12f9:49-78`; every
bust-shot the game shows), and one with a new background then creates the
staged bust-shot set-ups at once at their end placement and drops every other staged change; so
`COMMIT_FADE`, `COMMIT_RULE` and `COMMIT_MOVE` carry `clear_below`, a sort key: at the frame the batch
applies (§3.1), first every object below it is freed at once, outgoing layer included, and its staged
changes other than `OBJ_SET` are dropped; the background, below every sort key, goes with them, so a batch without
`BG_SET` leaves the clear colour (the reference goes to black there, ruling LR-67). The converter lowers a set-up such a transition creates as an
`OBJ_SET` at its end placement and level with no fade, and fails the conversion where a transition without
a new background meets a staged set-up (BGI keeps it staged past the clear).

Tweens: `value(t) = a + (b − a) · curve[c](t/T)`, curve tables of 257 u16 samples [s:formats:key.curve.samples=257] in the script
header (ADR-0019), each with a stable content key for saves, sampled from the closed forms of
analysis note A-8 (only the indices the game uses; any other is a conversion error); keyframe
tracks (`OBJ_TRACK`) are piecewise tweens. Each property is lerped in its own domain (A-8 §3.4):
- **Layer scale** (`XFORM` with `scale_reciprocal`; the zoom-through of `COMMIT_MOVE`): the
  runtime lerps the reciprocal, `1/s(t) = 1/a + (1/b − 1/a) · curve[c](t/T)`, which is exactly
  how BGI eases a background layer's scale; the zoom-through's curve and scales are op operands.
- **Objects**: `OBJ_TWEEN` eases x, y, scale and opacity with `curve_move` and the angle with
  `curve_rot`. Where BGI's motion is not that (a depth change, whose projection makes position
  and scale neither linear nor eased in canvas units, A-1 §3.6; an eased path with a linearly
  fading level, A-8 §2.2), the converter samples the reference formulas (A-8 §3.5, A-1 §3.2–§3.4)
  at every vblank into a track asset and emits `OBJ_TRACK` (linear keyframes). It emits a plain
  `OBJ_TWEEN` only after checking it against those formulas at every frame of the tween, within
  half a canvas pixel [s:modules:converter.ir.params.tween_tolerance_subpx=8] of position and of the
  picture's extent. Different properties of one object run as separate effects (§3.2), so a
  path tween, a fade, a cross-fade and a track that drive different properties run together. **Time rule (one rule everywhere):** scene time advances by the vblanks that
actually elapsed since the previous frame (`sceDisplayGetVcount` difference; 16.68 ms each [s:modules:runtime.gpu.params.vblank_ms=16.68],
accumulated in µs). It is one per frame on a healthy PSP, in PPSSPP and in the host build
(virtual vblanks), more after an overrun (INV-TIME-3), and zero while the clocks are held
(residency stall, system dialog, suspend). An effect's elapsed time is the scene time less its op's virtual start
(script.md §5; a staged batch's effects from the vblank it applies at), never below zero.

## 3. A frame

### 3.1 Commit protocol (INV-SCR-10)

<!-- gen:commit-frames -->
| Frame | What happens |
|---|---|
| k (the VM executes `COMMIT_*`) | if a transition is still running, it is forced to its end first (§3.2); the scene keeps drawing the **old** live state; after pass 4 the scene band is copied into SNAP (with `TEXSYNC`); effects and the window band are drawn as usual |
| k + 1 | at the start of phase 4 the staged batch is applied to the live state — objects, background, camera, particle/rain removal and the magnify/diffusion layer's deletion together (the original's transition deletes the effector those two share, census `20248512667d12f9:80-84`, `:300`); the transition starts at t = one frame; passes 1/6 use SNAP |
| k + n | the transition reaches its end; SNAP is released |
<!-- /gen:commit-frames -->

Frame k is the VM step that runs the `COMMIT_*` (the frame its virtual start falls in, script.md §5); the batch
applies at the vblank after it, and the transition's time counts from the op's virtual start.

- The rule mask maps to the camera rectangle of the **new** shot (the wipe is a screen-space
  pattern of the shot that appears); the old camera view is in SNAP already.
- A `COMMIT_*` wait ends only by time, by skip mode or by the effect gate, and never before the vblank that presents its
  end state, the first after its start (one per half of a two-half move; rulings W3-R33, W3-R34). A click during it is
  discarded (not queued), so a fast reader cannot skip half a transition into the next line.
- Skip mode and the effect gate give the transition a zero duration: frame k still draws the old
  state and copies SNAP (one frame), frame k + 1 shows the new state, where the op's wait ends (rulings W3-R33, W3-R34).

### 3.2 Effect lifetimes and conflicts — op-ordered, never fatal (ADR-0086)

Every timed effect has a **target** (an object, the background layer, the scene transform, the
window, the camera, the filter, the blur, the magnify, the diffusion, particles, rain) and lives
from the op that starts it to the first of: its duration elapsing, a `WAIT_FX` ending (by time,
click or skip — the effect is at its end state when the wait returns), or a **forced end**.
A forced end applies the effect's end state at once. It happens when an op starts:
- an effect on a target that still runs one (a new tween/fade/transition on the same target; for an
  object, only the running effects that drive a property the new one drives — each property
  `tween_props` names and the picture is separate; `OBJ_SET` drives them all, `OBJ_REMOVE` the
  opacity and frees the object at its end; the object's outgoing layer is an effect on its picture,
  ended by the object's next picture change or its free). `OBJ_SET` sets every property at once, so the effect it
  leaves running is its fade alone, on the opacity (with `xfade_shown`, the opacity and the picture): a tween of the
  object's position and scale in the same batch, the lowering of a set-up at a new placement, leaves the fade in
  running to its own end (analysis note A-19 §3.7);
- an immediate object op with `stop` on an object that runs a motion (a timed change of its
  properties, a looping track, a scroll): every such motion of the object ends where the op's
  hand-off yields end, before the op applies (the original stops the slot's motion record first,
  ruling W3-R26);
- a destination-alpha owner (`COMMIT_RULE`, `BG_RULE`) while the other kind or another
  instance runs (one owner per frame, §5);
- a snapshot user (`COMMIT_*`) while a transition runs (§3.1);
- a background change (`BG_FADE`, `BG_RULE`, `BG_SEQ`, a commit with `BG_SET`) while another
  background change runs.

So the set of running effects, their VRAM and their dst-alpha use are a function of op order,
never of click timing, and every combination fits the static VRAM map (§4). The lowering
restores BGI's blocking by appending `WAIT_FX` wherever the BGI command blocks
(`bgi-coverage.toml` `blocks`), so on the reference timeline forced ends are rare; they are
counted in `diag` and listed by the converter for the auto timeline.
A wait on a shake (`WAIT_FX` on its target) is clickable, and when a click or skip ends it the shake
runs on: the one exception to the end state above, as the game's shake wait does (ruling W3-R11).

### 3.3 Pass order

The order is fixed; each step is skipped when unused.

| # | Pass | Writes | Cost p99 (source) |
|---|---|---|---|
| 1 | rule alpha: mask (T8 from RAM) through the ramp CLUT into the alpha byte via the 16-bit [s:modules:runtime.render.params.alpha_alias_bits=16] alias (only with `COMMIT_RULE` or `BG_RULE`) | alpha (clobbers RGB) | 0.812 ms [s:cost-model:pass.rule_alpha_ms=0.812] (the alias pass, Stage 0's median, and a palette load, Check 3 item 12) |
| 2 | clear — only when no opaque full-camera background is drawn | RGB | 0.405 ms [s:cost-model:pass.clear_ms=0.405] (Check 3 item 12's clear) |
| 3 | background (8888 swizzled from RAM; `BG_RULE`: new bg opaque, then old bg with `ONE_MINUS_DST_ALPHA`/`DST_ALPHA`) | RGB | 2.036 ms per full layer [s:cost-model:layer.full_ms=2.036] |
| 4 | objects of the scene band by sort key, 32-px [s:modules:runtime.render.params.strip_px=32] strips per tile, opaque-cell culling (§6); a rotated object is drawn as one rotated quad per tile (no strips; rare: spins and angled sprites); a moving masked sprite and a class-C cross-fade's difference box composed through the coverage band in R2 (§5, §9); the lights' glow through R2's bands (§8) | RGB, R2 | 15.597 ns per covered px at unit scale [s:cost-model:layer.object_ns_px=15.597] (the runtime's own draw of its tiles, a bind each: Check 3 item 12); below its chain level's scale + 10.735 ns per texel read beyond its pixels [s:cost-model:layer.minify_ns_texel=10.735]; a moving masked sprite + 53.994 ns per covered px [s:cost-model:coverage.masked_p50_ns_px=53.994], a class-C box + 34.421 ns per px [s:cost-model:coverage.class_c_p50_ns_px=34.421] (medians; Check 3 item 2); minification and rotation costs unmeasured (§6) |
| 5 | commit frame only: copy back buffer → SNAP | SNAP | 1.421 ms [s:cost-model:pass.copy_ms=1.421] (Check 3 item 12's copy), `TEXSYNC` mandatory [r:bench:b7.333.no_texsync.bad_pixels=2172] |
| 6 | transition composite: fade (SNAP at 1−t), rule (SNAP with `ONE_MINUS_DST_ALPHA`), move (SNAP and scene transformed) | RGB | 1.267 ms [r:bench:b4.333.composite.us.p99=1267] |
| 7 | colour filter: kind 0 [s:bytecode:enums.filter.blend=0] / 1 [s:bytecode:enums.filter.add=1] one blended quad; kind 2 [s:bytecode:enums.filter.luma=2] (luminance tint) in place in tiles (branch A) or band by band through R3 (branch B, §8); kind 3 [s:bytecode:enums.filter.negative=3] (negative) one blend/logic pass | RGB | quad 0.464 ms [r:bench:b11.333.sprite_blend.us.p99=464]; A 1.852 ms [r:bench:b9.333.grey.tiled_inplace.us.p99=1852]; B ≈ 5.2 ms [s:cost-model:pass.filter_b_ms=5.2]; negative 0.461 ms [r:bench:b9.333.negative_logicop.us.p99=461] |
| 8 | blur (0x340), band by band, §7 | RGB, R2 | per width, as Check 3 item 1 measured it: from 3.392 ms [s:cost-model:blur.cost_t1_us[7]=3392] at the widest box to 8.581 ms [s:cost-model:blur.cost_t1_us[4]=8581] at the widest box of the smallest wide factor, both with a rule transition; every width priced by §7's table |
| 9 | magnify (0x350): copy the sub-rect to R3, draw scaled with level | RGB | ≈ 1.3 ms [s:cost-model:pass.magnify_ms=1.3] |
| 10 | window band: panel, name plate, glyphs (T4 atlas), choice overlay, UI | RGB | ADV ≈ 0.53 ms [s:cost-model:window_pass.adv_ms=0.53], NVL ≈ 1.81 ms [s:cost-model:window_pass.nvl_ms=1.81] (derivations: `docs/generated/cost-model.md`) |
| 11 | debug overlay (debug builds only) | RGB | — |

Diffusion (0x351) has no pass of its own: while it is on at full level, passes 3–4 draw the diffused variants
of the pictures; at the option-B sites, and while its level fades or stands below full, the scene band is warped
instead (§8.1).

Why this order:
- Pass 1 first: the alias write clobbers RGB, so it precedes every colour draw; normal and
  blended draws, colour-only clears and logic ops leave the alpha byte intact on 100 % of
  pixels [r:bench:b2.333.verdict=pass] (ADR-0011).
- The ramp CLUT is analysis note A-17 §5.3's. At the softness the game passes at every rule site (`soft = 0`) a
  pixel mixes once, over half the transition, its weight rising with the progress and never falling: a rule wipe
  never shows the old picture again where the new one has begun (`test_fx.c` `test_wipe_monotone`, the fx smoke's
  `rule.wipe` at every progress step, Check 3 item 7 (d)'s `.monotone`). The banded softnesses `soft = 9` … `15`
  rise and fall before their last rise, so the old picture comes back by the reference's design; the fifth PSP run's
  soft-edge question passed `soft = 15`, and its flicker was that, not the game's ramp.
- The snapshot (pass 5) holds the scene band before effects and the window band: transitions mix
  scenes, effects apply to the mix — exact for the colour filters (per-pixel affine maps
  commute with a mix) and required for the blur, which does not commute with a spatial mask
  (adjudication H9). It matches BGI, which deletes a filter before its snapshot when a
  `FILTER_OFF` precedes a commit (critic ledger SB-03). The window is above effects because
  the game reads NVL text under an active blur (site `226d7b6de7cbed85:0x906c`).
- Dither is disabled at GE init: it changes 8888 output on the PSP
  [r:bench:b12.333.dither_changes_8888=yes] and breaks PSP = PPSSPP parity (ADR-0016).

## 4. VRAM: one static allocation (`spec/vram.toml`; ADR-0042, ADR-0084)

Total 2 097 152 B [s:vram:meta.total_bytes=2097152] (2 MiB [s:vram:meta.total_bytes=2097152] of eDRAM: the size PPSSPP models and every Stage 0 measurement used;
the PSP-3000 may accept 4 MiB [s:vram:meta.edram_max_bytes=4194304] — ADR-0084, Check 3 item 9). Two frame buffers at stride 512 [s:vram:meta.stride_px=512]
take 1 114 112 B [s:vram:meta.frame_buffers_bytes=1114112]; 983 040 B are free [r:bench:ge.vram_free_after_two_fbs=983040].

<!-- gen:vram -->
| Region | Offset | Bytes | Holds | Lives |
|---|---|---|---|---|
| FB0 | 0x000000 | 557 056 | frame buffer | always |
| FB1 | 0x088000 | 557 056 | frame buffer | always |
| R1 | 0x110000 | 557 056 | SNAP (8888) (557 056) | from the commit frame to the end of the transition |
| R2 | 0x198000 | 278 528 | blur band A, or the coverage band's first half, or the lights' colour sum (139 264) + blur band B, or the coverage band's second half, or the lights' alpha sum (139 264) | within one pass: pass 4's coverage composites and the lights' glow, or pass 8's blur, which time-share R2 |
| R3 | 0x1dc000 | 147 456 | magnify sub-rect (72 960) + branch-B filter band (69 632) | within one frame |
<!-- /gen:vram -->

Every effect has its own space, so any combination — transition + blur + magnify + filter in
either branch — fits at once; there are no configurations to choose, nothing to check per frame
and nothing that depends on timing (INV-MEM-2 by construction). The one shared region is R2: pass 4's coverage
composites (§5, §9) and the lights' glow (§8) and pass 8's blur time-share it, each using it only within its own pass, and a frame's passes run
one after the other (ruling W4-R23). Only SNAP survives across
frames; every other region is rebuilt in the frame that uses it (INV-GPU-8). Hence:
- **system dialogs** (savedata, message): saves happen only at resumable waits, where no
  transition runs (commit waits are not click-ended, §3.1), so R1 is free; during the dialog the
  scene is redrawn from RAM each frame with clocks held and the dialog drawn over it; nothing
  needs any VRAM region to survive the dialog;
- **sleep**: a transition running at suspend jumps to its end on resume unless Check 3 item 6
  shows VRAM preserved (system.md §3).

Nothing else lives in VRAM: backgrounds, objects, masks, glyphs and CLUTs are read from RAM
(swizzled 8888 from RAM: the full transition with the background from RAM ran at p99 8.763 ms [r:bench:b5.333.sas.ge_us.p99=8763]
with 0 dropped vblanks [r:bench:b5.333.sas.dropped_vblanks=0];
the rule mask as T8 from RAM costs 4.81 ns/px [r:bench:b1.333.sas.t8.ram.swz.w32.x1.bl1.ns_px=4.810]).

## 5. Destination alpha (ADR-0012)

One owner per frame: `COMMIT_RULE` or `BG_RULE`, enforced by the forced-end rule of §3.2 —
the newer owner forces the older to its end, so two owners never share a frame and the result
is deterministic. Everything else that used dst-alpha in BGI is removed by construction:
static masked sprites (31 [s1:ir/timeline.json#masks.still=31] of the
35 [s1:ir/timeline.json#masks.sites=35] masked set-ups the whole-game replay meets; `ir.masks`) are baked by the
converter; moving masked sprites (the other 4 [s1:ir/timeline.json#masks.moving=4], which a tween or track moves under
their mask) are composed on the GE each frame through the coverage band (below; `OBJ_MASK`, ruling W4-R10; ruling
W4-R23), which uses no destination alpha; the rain mask culls streaks on the CPU against a T8 mask in RAM.

A sprite mask (analysis note A-5) is a grey picture fixed to the canvas, not to the sprite: mask pixel
(X, Y) applies to canvas pixel (X, Y) whatever the sprite's position, scale, angle, depth or shake, so a
sprite that moves under a still mask shows a different part every frame (composed on the GE), and a still
sprite under a still mask is a fixed image (baked). The sprite is drawn as usual and its alpha is scaled by
the mask value as a fraction of the mask's range, rounded down (A-5 §3.3), colour unchanged (straight alpha), before it is composited with its own style and opacity;
the converter bakes, and the runtime composes, with that rule in premultiplied form. **Pictures without an alpha channel
are masked too** (18 [s1:ir/timeline.json#masks.sites_without_alpha=18] of the set-ups), with α taken as opaque: the owner's decision of 2026-11-30 («Применять маску
(Рекомендую)»), because a full-screen mask on an opaque picture is otherwise meaningless. The reference
player draws such sprites unmasked (A-5 §3.3), and whether the original engine does cannot be measured,
so this is a conscious difference: T-PIX excludes those frames by name, and the owner's eye decides at
the Stage 3/4 frame review.

**The coverage band** (ruling W4-R23, the owner's decision of 2026-12-04). The GE cannot write a computed alpha
(ADR-0030's premise), but it can write a computed coverage as colour. PSPSDK's `pspgu.h` (BSD; the texture function and
blend sections) gives what that needs: `GU_TFX_ADD` gives the colour Cf + Ct and the alpha At·Af; a blend factor of the
source may be the destination's colour or one less it, of the destination the source's colour or one less it; the
equations add, subtract and reverse subtract; fixed factors. A grey **coverage band** K in R2, 136 rows
[s:vram:meta.coverage_band_rows=136] at the stride, holds per screen pixel the factor the frame is multiplied by; the
frame is multiplied by it and the premultiplied colour added. A moving masked sprite (straight alpha a, premultiplied
colour P, opacity o, mask m fixed to the canvas) gives B(1 − a·m·o) + P·m·o in six passes over its screen footprint, band
by band (two bands per screen), at the object's place in the sort order: (1) K = white·a·o (the sprite through
`TFX_ADD` with vertex colour white and vertex alpha o, blend `SRC_ALPHA` / `FIX(0)`); (2) K ·= m (the mask's T8
through a grey CLUT at canvas coordinates, blend `FIX(0)` / `SRC_COLOR`); (3) frame ·= (1 − K) (K drawn, `FIX(0)` /
`ONE_MINUS_SRC_COLOR`); (4) K = P·o (the sprite, `TFX_MODULATE` with vertex grey o, no blend); (5) K ·= m; (6) frame += K
(`FIX(1)` / `FIX(1)`). It is exact up to six roundings to a byte (≤ 3 LSB [s:tests:check3.item2.coverage_error_lsb_max=3]
expected; Check 3 item 2 measured 2 LSB [r:check3_20261207_212453:c3.item2.masked.lsb=2] on the PSP), and it adds per covered screen
pixel one more sprite draw, two T8 mask draws and two blends of the band: 71.375 ns [s:cost-model:coverage.masked_ns_px=71.375]
as Check 3 item 2 measured it on the PSP beside the real load (branch 2B, ruling LR-148; what the six passes add to the
plain sprite), at a full-screen footprint about two thirds of the frame budget (`ir.cost` prices it). No
destination alpha is used, so ADR-0012's one owner per frame stands. The PSP and PPSSPP may differ on reverse subtract,
colour factors and `TFX_ADD`'s clamp: a T-GE-PARITY probe, and Check 3 item 2's error above on the PSP. Where a frame
stays over the GE budget with it, the build fails naming the site; the named restriction then (the six passes only over the mask's soft
region, the sprite drawn as usual where the mask is full and skipped where it is zero) needs a ruling before it is built.

## 6. Frame budget (GE, p99)

Target ≤ 14.0 ms [s:cost-model:budget.ge_frame_p99_ms=14.0] (PLAN.md «Бюджеты»). RAM-bound passes slow by +2.1 % [s:cost-model:sas_contention.min_pct=2.1] (`b5.333`) to +6.0 % [s:cost-model:sas_contention.max_pct=6.0]
(`b1.333`) when SAS runs (skeptic report H7; the costs above are already the `sas` variants).

**The rates** (Check 3 item 12 on the PSP, rulings LR-191 and LR-198; `spec/cost-model.toml` `[rates]`), each a median
beside the real load, timed by the GE's own interrupts, with its confidence interval. The runtime's own draw of a picture, from
its tiles (a bind each, 32-px [s:modules:runtime.render.params.strip_px=32] strips from the tile's edge, 1:1), costs
15.597 ns a covered pixel [s:cost-model:rates.tile_ns_px=15.597], two fifths above Stage 0's B1 configuration (one large
texture, measured again at 11.172 ns [s:cost-model:rates.big_ns_px=11.172]): `ir.cost` prices every drawn pixel at the
first. A picture drawn below the scale of the chain level it draws from reads more texels than it fills: each beyond
costs 10.652 ns [s:cost-model:rates.minify_ns=10.652], with its tiles' binds 10.735 ns
[s:cost-model:layer.minify_ns_texel=10.735] (`ir.cost` prices the texels a drawn pixel reads, the level's scale over the
draw scale squared). A bind costs 1.324 µs [s:cost-model:rates.bind_us=1.324], a sprite more over the same pixels 158.365 ns
[s:cost-model:rates.sprite_ns=158.365], a palette load 1.558 µs [s:cost-model:rates.clut_us=1.558], a clear's pixel 3.103 ns
[s:cost-model:rates.clear_ns_px=3.103], a copy's 10.886 ns [s:cost-model:rates.copy_ns_px=10.886], a pixel from a
picture in VRAM 8.137 ns [s:cost-model:rates.vram_ns_px=8.137], from T8 tiles 7.007 ns
[s:cost-model:rates.t8_ns_px=7.007]; the list's own time is 12 µs [s:cost-model:rates.frame_us=12]. Blending, class G's
first pass and bilinear sampling at unit scale cost nothing measurable while the GE waits on texels from RAM.
**The model is a screen** (ruling LR-200): per class of frame (a transition's, a blur, a cross-fade, a moving masked
sprite, plain) its error against the PSP's two full runs of the opening bands its verdicts. A price that, discounted by
its class's 95th-percentile over-pricing, still exceeds the budget is certain over; one that, raised by its
5th-percentile under-pricing, stays within is certain within; the rest are to measure (`ir/to_measure.json`, the
session windows the PSP runs). A remedy changes the look only at a certain-over site or one the PSP measured over:
its GE p99 there over the budget, or more of its frames than the tolerance, none
[s:cost-model:measured.ge_misses_max=0] (PLAN.md's Stage 3 criterion «60 fps без просадок на всём отрезке»), missed their vblank on the GE with its time over the
budget (lane COSTLOOP: a site's p99 runs over every frame drawn there, a cross-fade's few costliest among the many
reading frames after it, and hides them; a miss whose GE stayed within the budget was handed over late, another
thread's time, and counts against no site's GE). A site measured over is over whatever the model prices it at (ruling
LR-273: the hardware is the authority): its remedies target the measured overshoot, its frame's culled price scaled by
the budget over the time the run measured (the model's own error at that site taken as it stands), the fewest moves in
the order below that reach it; where none within the owner's error share does, it is accepted as listed
(`accepted_by_owner`, «measured over, no remedy within the error bound»), and `ir/cost.json` lists every such site with
its outcome (`measured_over`; one left without fails the pass). One the lights tip over waits on the owner's open
decision on the lights (PLAN.md's particles line; ruling LR-297): accepted provisionally under his «Принять краткие 30
кадров, уточнить замерами» and listed apart (`owner_pending`), neither failed nor hidden; a frame the lights tip over
that no run measured still fails. The misses that were not the GE's take no GE remedy: they are listed per site and
run for the engine (`engine_misses`).
**The owner's decision** (2026-12-11, ruling LR-207: «Упрощать только где отличие мало, остальные — оригинал с 30
кадрами», «Принять краткие 30 кадров, уточнить замерами»): a class-C pair moves to class X only where its
approximation's error area is at most 0.05 [s:cost-model:remedy.x_error_share_max=0.05] of the pair's frame; a pair above
it keeps its exact mix, and its frames over the budget are accepted, as are the frames no remedy brings within it (the
masked composite, the pictures and passes, the blur): each is listed in `ir/cost.json` (`accepted_by_owner`), counted,
and refined by the PSP's measurements; a frame over the budget for another cause still fails.
**The load's term**: beside the load a frame's GE time spreads from its median to its p99 by 0.864 ms
[s:cost-model:load.ge_p99_ms=0.864] (the reader's and the mixer's memory traffic against the GE's reads from RAM; a pass
on VRAM alone does not move), and `ir.cost` adds it once to every frame but one whose blur it prices: the blur's price
is a p99 beside the load over the median frame without it (§7). The coverage composites enter at their medians for the
same reason (§5, §9); their p99 rates are what Check 3 item 2 checks.

<!-- gen:frame-estimates -->
| Frame | Passes | Estimate | Measured anchor |
|---|---|---|---|
| ADV reading (bg + 3 bust-shots + window) | 3, 4, 10 | 5.3 ms (`round(full + n * bust + window, 1)`) | — |
| NVL reading (bg + full page) | 3, 10 | 3.8 ms (`round(full + window, 1)`) | — |
| full rule transition (bg + 3 sprites + window + mask + snapshot) | 1, 3, 4, 6, 10 | — | **8.763 ms** [r:bench:b5.333.sas.ge_us.p99=8763] |
| commit frame (reading + snapshot copy) | 3, 4, 5, 10 | 6.7 ms (`round(reading + copy, 1)`) | — |
| synthetic worst (6 bust-shots + 8 sprites + rule + blur + filter A + ADV window) | 1, 3, 4, 6, 7, 8, 10 | **18.0 ms** (`round(rule + full + n_bust * bust + n_sprite * sprite_px * ns / 1000000 + composite + filter + blur / 1000 + window, 1)`) | Check 3 item 3 |
<!-- /gen:frame-estimates -->

The synthetic worst case exceeds the target, and minification (objects drawn below their stored
scale) has no measured cost yet. The design therefore has remedies that apply **in both Check 3
branches** (the branch only changes the constants):
1. **Opaque-cell culling** (always on): the converter marks fully opaque tiles; `render`
   builds a 16×16-px [s:modules:runtime.render.params.culling_cell_px=16] coverage grid front to back (≤ 510 cells [s:modules:runtime.render.params.culling_cells_max=510], CPU ≤ 0.2 ms [s:modules:meta.frame_phase[5].culling_ms=0.2]) and skips lower
   tiles fully covered by opaque tiles above. `ir.cost` prices every frame after it (§12).
2. **Per-site remedies chosen by the converter** for any frame its cost model puts over
   14.0 ms [s:cost-model:budget.ge_frame_p99_ms=14.0]: a larger blur factor (§7), the cross-fade approximation for that frame (§9), and,
   where none suffices, a conversion error naming the site and frame — resolved before the
   package ships, never discovered on the PSP. As built (`ir.cost`), in that order: the `BLUR` op whose blur a frame
   draws gets, in its `factor_shift` operand, twice its widths' own factor (a narrow width then takes the wide path at
   2 [s:cost-model:blur.f_min=2]) when that alone brings the frame under the budget, the width's own otherwise (ruling
   W4-R22); the approximation moves the frame's class-C pairs to class X in the unit's pair table, each in
   the order its pictures give it (§9), the largest saving first (ruling W4-R23: class X only by this GE remedy; a class-G pair draws
   what class X draws, two passes, so it keeps its exact mix: lane HITCHGE); and the factor is given with those moves when
   it is what still brings the frame under.
3. **The real worst frames**: `ir.cost` lists the 20 [s:modules:converter.ir.params.cost_top_frames=20] most expensive frames of the game over the
   op-ordered active-effect sets (§12). Check 3 item 3 replays the layer stacks of the five
   worst real frames, not only the synthetic one, so the constants come from the frames that
   matter (each picture's placement and the passes' parameters with them, ruling LR-50). Computing that list needs the
   IR timeline (converter rework), which therefore precedes Check 3. The same frames are priced in display-list bytes
   (`psp.framelist`: every frame's render bytes with the text it may draw, against one display list, ruling LR-54).

**Check 3's answer** (its fourth run on the PSP, beside the real load; branches 2B and 3B, ruling LR-148). Item 2
measured the coverage composites above what their passes' Stage 0 rates gave; they are the cost model's rates now (§5,
§9). Item 3's real frames did not draw what `ir.cost` priced, so no rate comes from them: the program sets each picture
at the scale that spreads its whole frame over its pixels as priced, at most eight times, at a slot of its own across
the screen (`engine/hwtest/item3.c` `place_of`, `build`), not where and at what scale the frame draws it. The three
hard-light stacks drew at about a third of their prices (the worst 6.583 ms [r:check3_20261207_212453:c3.item3.f0.ge_p99_us=6583] against
18.623 ms [r:check3_20261207_212453:c3.item3.f0.priced_us=18623]): each holds four hard-light pictures of a full-screen frame and a
stored crop of a few dozen texels, which the replay does not place and so priced at the screen, twice each, while the
program drew their crops. `ir.cost` now prices a picture whose placement the replay does not follow at most at its alpha
crop at its draw scale (a hard-light asset at its picture's; §12), the runtime's own draw. The zoom unit's stack drew
above its price, 16.052 ms [r:check3_20261207_212453:c3.item3.f4.ge_p99_us=16052] against 14.072 ms [r:check3_20261207_212453:c3.item3.f4.priced_us=14072],
without its clear and its window, its layers minified two to three times and its masked sprite three times where the
game draws the layers at their stored scale and magnifies the sprite: at item 2's masked rate `ir.cost` prices that
frame at 18.82 ms [s1:ir/site_prices.json#sites[21913].model_ms=18.82], close to its measured time with the clear (0.405 ms [s:cost-model:pass.clear_ms=0.405]) and the
window (1.81 ms [s:cost-model:window_pass.nvl_ms=1.81]) it did not draw. Item 3 measures the real frames again at their
placements (`ir/cost.json` carries each picture's draw scale); the layer rate is item 12's now (above), and minification
keeps no measured cost until item 12's `minify` pair measures it. Frames the masked composite alone puts over the budget have no remedy (§5): they
are accepted as listed under the owner's decision of 2026-12-11 (ruling LR-207, §6: `accepted_by_owner` in
`ir/cost.json`, counted and measured again), not failed.

The overrun policy (a frame that misses vblank shows the previous frame once more, time
advances by the vblanks elapsed, the miss is counted) is a safety net, not a plan: 30 fps [s:modules:runtime.app.params.half_rate_fps=30] is
excluded by PLAN.md (60 fps [s:modules:runtime.app.params.frame_rate_fps=60] always, including transitions).

## 7. Blur (0x340, real time; ADR-0013)

Operator (BGI, analysis note A-3): horizontal box of width 2L+1 at 1280 px [s:bytecode:canvas.source_width=1280], L ≤ 255 [s:modules:converter.bgi.params.blur_strength_max=255]; at canvas
scale W = 2·round(L × 3/8 [s:bytecode:canvas.scale_num=3] [s:bytecode:canvas.scale_den=8])+1, so W is odd and ≤ 193 [s:modules:converter.bgi.params.blur_width_max=193] (L = 255 [s:modules:converter.bgi.params.blur_strength_max=255]). Observed strengths 2..250 [s1:jp/census/commands.json#0x340.args_observed[0].min=2,#0x340.args_observed[0].max=250] (W 3..189 [s1:facts.json#census.blur_width_min=3,#census.blur_width_max=189]);
transitions run under blurs of every size, including small strengths at several sites: 7 [s1:ir/timeline.json#prerender.blur.narrow_sites=7]
sites take the narrow path, at strengths 2 to 8 [s1:ir/timeline.json#prerender.blur.narrow_strengths[0]=2,#prerender.blur.narrow_strengths[4]=8] (`ir.prerender` lists them: `prerender.json`). The blur fades by its **kernel width**, not by a mix (analysis note A-3 §3.2): `BLUR` tweens the
half-width L in source pixels linearly from its current value (zero when no blur is on, the previous `BLUR`'s
level when one is) to the op's level, floored to whole source pixels each frame, and every frame draws the box
of the L it reached, W(t) = 2·round(L(t) × canvas scale)+1; `BLUR_OFF` tweens L to zero the same way and then deletes the
effect. A frame whose half-width rounds to zero at canvas scale is a copy and skips the pass. The fade therefore passes through every
smaller width, the narrow path's included (`ir.cost` prices each frame at its own W).

All blur work runs **band by band**: four horizontal bands of 68 rows [s:modules:runtime.render.params.blur_band_rows=68], two band buffers in R2.
A horizontal blur never needs a neighbouring row, so bands are exact, and R2 is free for pass 8 (it is never shared
with SNAP; pass 4's coverage band uses it only within its own pass, §4). The factor f depends on W and the op's
`factor_shift` only (the table's f times two to the shift, between none and f_max: the converter gives a site plus one
only where its frame is over the budget, §6; the operand can halve it too, as Check 3 item 1's branch may, ruling LR-31),
never on whether a transition runs, so the blur cannot change look at a commit. The runtime draws a factor of none
up to the narrow path's margin (the band's columns beyond the screen) and the smallest wide factor past it; the
converter's shift of one and Check 3 item 1's halving never reach that limit. A factor of
2 [s:cost-model:blur.f_min=2] on a narrow width takes the wide path at that width, with the wide path's error bound
full scale·f/(2W): a look difference confined to the frames of the sites `ir.cost` lists (`blur_factor_sites`).

Every pass draws in strips, for two rules of the GE that Check 3 item 1's first PSP runs showed. The texture cache
keeps the rows of a narrow strip only (§10): Stage 0 drew VRAM strips at 9.601 ns/px
[r:bench:b1.333.sas.8888.vram.lin.w64.x1.bl1.ns_px=9.601] and one sprite the screen's width at 49.872 ns/px
[r:bench:b1.333.sas.8888.vram.lin.w480.x1.bl1.ns_px=49.872], and the wide path's unstriped halvings and box taps were
the part of its cost no factor reduces (`fx_blur.c` takes Stage 0's strip width, the narrowest strips' pieces
overfilling the display list's room beside render's heaviest frame). And on the PSP a bilinear sample of a sprite
whose width times height is not a power of two lands a hair below its coordinate, so a sample meant on a texel centre
or half-way between two takes the sixteenth below it: the row above mixed in by a sixteenth, a pair weighted nine to
seven. That alone reproduces the item's measured error on every test image at every width (PPSSPP samples exactly,
and the half-texel probe's sprite was of power-of-two size). Samples on texel centres (the narrow path's single tap,
the wide path's box taps, the margins) are therefore nearest, exact on any GE; the half-texel taps, the halvings and
the interpolation back stay bilinear, in pieces whose width and rows are powers of two, the band's rows drawn as two
such pieces (the regression probe `reg.ge.half_texel_band`).

**Check 3's answer** (its fifth run on the PSP, beside the real load; ruling LR-179). Item 1 measured the striped blur's
own GE time at every width it tries, with and without a rule transition in the frame (`spec/cost-model.toml`
`blur.cost_*`); the probe passed, so the strips and pieces hold on the PSP. The narrow widths take their measured costs.
The wide path's cost follows the pixels its passes draw (`fx_blur.c`: the halvings, the margins, the reduced box's taps,
the interpolation back): with every pass in strips the GE fills at one rate, and the least-squares line through the
measured wide widths takes 10.022 ns [s:cost-model:blur.wide_t0_ns_px=10.022] a pixel plus
0.637 ms [s:cost-model:blur.wide_t0_fixed_ms=0.637]; the most a measured width lies above it,
0.13 ms [s:cost-model:blur.wide_t0_margin_ms=0.13], is added, so the price is at or above every measurement (with a
transition 10.324 ns [s:cost-model:blur.wide_t1_ns_px=10.324], 0.434 ms [s:cost-model:blur.wide_t1_fixed_ms=0.434] and
0.06 ms [s:cost-model:blur.wide_t1_margin_ms=0.06]). A width between the measured ones, the factors no width of the item
has among them, and a factor shifted by the remedy are priced by the same line from their own pixels. `ir.cost` prices
each frame at the costliest width its blur passes, at its own factor, with the transition's figures where the frame has
a composite or a rule's pass; a site given the factor takes its new path's price in every frame of that blur (§6), and a
frame its blur alone tips over the budget fails naming the site, the width and the price (the owner's look fork with
the masked composites'). On the game none fails so, and 0 [s1:ir/timeline.json#cost.blur_factor_sites=0] sites take
the factor (a site that takes it is listed in `ir/cost.json`, `blur_factors`, with its width and its frame's price at the
width's own factor and with it). The width is rounded half up, as the runtime rounds it.

The error is the algorithm's own: every error value the item wrote on the PSP equals the one the same program writes on
PPSSPP's software renderer, the exact-GE stand-in (the gate's hwtest smoke). The narrow path stays within its
3 LSB [s:cost-model:blur.narrow_error_lsb_max=3]; its mean at the widest narrow box,
1 169 thousandths of an LSB [r:check3_20261209_222153:c3.item1.w7.err_mean_milli=1169], is the bias of its weights' rounded cumulative
sums. The wide path stays within full scale·f/(2W) plus the GE's rounding, 7 LSB [s:cost-model:blur.wide_rounding_lsb_max=7]
(at the worst width 18 000 [r:check3_20261209_222153:c3.item1.w15.err_max_milli=18000] thousandths of an LSB against
17 000 [r:check3_20261209_222153:c3.item1.w15.err_max_bound_milli=17000] plus that rounding); its means, the end taps' share
of the box and the interpolation back, have no bound of their own. Item 1 therefore checks each path's largest error
against its bound and each output against the model's (`spec/tests.toml` `check3.item1.model_crc`, a CRC of each blurred
frame's colour bytes that the smoke recomputes on every run), not a mean.

<!-- gen:blur-paths -->
| W | f | Path | Error | Cost estimate |
|---|---|---|---|---|
| odd, 3 to 7 | f = 1 (no reduction) | per band: copy the band of S into R2-A, draw ⌊W/2⌋ bilinear taps (each averages two pixels) and one nearest tap (one pixel, half weight's place at odd W) back into the band, the first replacing it (`src·FIX(w)`, `dst·FIX(0)`), the rest added | exact up to blend rounding: ≤ 3 LSB | measured at each width (Check 3 item 1, its fifth run), from the narrowest: 4.67 ms, 6.155 ms, 7.773 ms; with a rule transition 4.691 ms, 6.235 ms, 7.72 ms |
| 9..193 | largest power of two ≤ W/4 (2..32) | per band, the row's edge pixels drawn as margins: halve the band log2(f) times, each halving one bilinear sample of every two pixels, alternating R2-A and R2-B (never reading and writing one buffer), the last into R2-A; the reduced box of n = W/f direct taps (the end ones fractional) into R2-B; R2-B interpolated back horizontally into the band. Few products on purpose: the GE rounds each down, and a chain of small-weight sums darkens dark areas | from the W mod f pixels that the reduced box represents by fractional end-tap weights, and from linear interpolation at upsampling: bounded on a full-contrast edge by full scale·f/(2W) ≤ 32 LSB; plus the GE's rounding down of every product and sample: up to 7 LSB on smooth content, near-black values of 7 or less crushed to black (the fx smoke on PPSSPP); measured on the PSP in Check 3 item 1 | the pixels its passes draw at W and f (fx_blur.c) at 10.022 ns each plus 0.637 ms and 0.13 ms, the least-squares line through the measured wide widths and the most one lies above it; with a rule transition 10.324 ns, 0.434 ms and 0.06 ms (a factor shift draws fewer pixels) |
<!-- /gen:blur-paths -->

Re-levelling: `BLUR` on an active blur tweens the half-width from the strength on to the new one over its
time, as the game's effector does (A-3 §3.2), so a re-issue never jumps. Our box differs from the reference's
arithmetic (A-3 §3.3: its per-band pre-shift rounds always down, by at most a few LSB) within the error of the
paths above.

## 8. Other effects

<!-- gen:effects -->
| Effect (BGI) | Technique | Cost | ADR |
|---|---|---|---|
| fade to colour 0x390/0x391, add 0x392 (kind `blend` / `add`) | one untextured quad, alpha or additive blend | 0.464 ms | 0029 |
| luminance tint 0x380 k2, 0x393 | CLUT passes = any colour matrix (RGB to RGB); strength fades rebuild the CLUTs (exact to 1 LSB [r:bench:b9.333.grey.tiled_inplace.worst_lsb_vs_exact=1]). Branch A: in place in 32×64 tiles (exact on the PSP alone [r:bench:b9.333.grey.tiled_inplace.bitexact=yes], not in PPSSPP). Branch B: copy a 34-row band of the back buffer into R3, run the CLUT passes from it back into the band (no in-place cache dependency) | A 1.852 ms, B ≈ 5.2 ms | 0029 |
| negative 0x394, 0x380 k3 | s = 1: logic XOR with white, the colour bytes inverted (B9 measured the inverse exact through the logic op INVERTED [r:bench:b9.333.negative_logicop.exact=130560], not XOR: T-HW-REG checks XOR on the PSP); 0 < s ≤ ½: `ADD` with `FIX(1−2s)`; s > ½: `SUBTRACT` | 0.461 ms | 0029 |
| magnify 0x350 (observed rectangle 400×300 [s1:jp/census/commands.json#0x350.args_observed[2].max=400,#0x350.args_observed[3].max=300] source px at (280, 300) [s1:jp/census/commands.json#0x350.args_observed[0].max=280,#0x350.args_observed[1].max=300], 16 executions [s1:jp/census/commands.json#0x350.executions=16]) | copy the camera-space sub-rect (the rectangle at canvas scale, VRAM allocation `magnify` of 72 960 B) to R3, draw scaled to the camera with level | ≈ 1.3 ms | 0081 |
| diffusion 0x351 (its sites: `ir.prerender`, R-30; with magnify, deleted by every full-screen transition with its batch) | §8.1 | variants as pictures | 0013 |
| shakes 0x230 0x232 0x236 0x238 (stops 0x233 0x237), quakes 0x3f0 0x3f1 | `SHAKE`: the game's segment waveform per tick, an offset after the target's scale, or before an object's projection for a depth shake (the runtime projects it, ADR-0019's exception); `QUAKE`: the whole screen displaced by a triangle wave or a random corner path (presets expanded by the converter); per-op seeded generator | CPU only (a depth shake: one division per object and frame) | 0079 |
| sways 0x23c 0x23d | `SWAY`: a travelling sine skew of the picture's rows, drawn as row strips (a distortion, not an offset) | one strip per row band of the picture (wave 4's `ir.cost`) | 0079 |
| background pan 0x248, zoom 0x24c | `XFORM` tween of the background (or scene) transform + `TINT` | CPU only | 0078 |
| moving transitions 0x284: observed modes `slide_h`, `zoom_through`, `page_flip` (enums.move) | SNAP and the new scene drawn transformed (`page_flip`: strip mesh); unobserved modes are conversion errors | ≈ composite + a layer | 0080 |
| particles 0x3c0/0x3c7, rain 0x3d0–0x3d8 | CPU update (≤ 16384 particles, the game's own group maximum, ruling W4-R17; ≤ 512 streaks); the lights' glow on the GE through R2's two bands (ruling LR-40): their colour sum into blur band A and their alpha sum (the picture's alpha read through a grey palette) into band B, band by band, then the frame times band B through band A as the destination factor and band A added, which squares the alpha and the fade and brightens where lights overlap (no destination alpha, W4-R23's principle; analysis note A-18 §3.5); thin quads for the rain, its mask culled on the CPU; removed by every full-screen transition after its snapshot (census interactions of 0x280–0x289) | GE per drawn light ≈ 493.0 ns (its mean cover of 30.0 px in both sums; 18 % of the live lights drawn, analysis note A-18) plus the glow's band passes ≈ 3.508 ms; GE per drawn rain streak ≈ 145.3 ns (its 12.5 px; 37 % of the live streaks drawn, analysis note A-18 §3.9); CPU per live light ≈ 298.0 ns and per drawn light's draw ≈ 653.4 ns (the fx smoke on PPSSPP's clock), per live streak ≈ 585.9 ns (estimates: `ir.cost` prices each site at its live bound, Check 3 item 3 measures) | 0065 |
| panorama scroll 0x30c (up to 4 412 canvas px [s1:facts.json#jp.widest_picture_canvas_px=4412]) | tiles, only visible tiles drawn | as a layer | 0066 |
| animated background 0x242 (BF_Movie sequences) | frames as tiled 8888 assets resident during use, flipped at the sequence rate | 2.036 ms | 0067 |
| flipbook sprite 0x302 | patterns cut by the converter into frames of one asset | as an object | 0043 |
<!-- /gen:effects -->

Shakes, quakes and sways reproduce the game's waveforms (ruling W3-R11), the shakes and sways on its
motion manager's tick grid, each pass applying the ticks due since the previous one (script.md §5,
ruling W3-R45), with conscious differences listed for T-TRACE and T-PIX: random turns and quake corners come from a generator with the
original's rule seeded per op from its site key (the original seeds once from the boot clock, so no
run of it is reproducible); and window and background shakes are drawn although the reference player draws
nothing for them (A-9 §3.3: its groups and backgrounds ignore draw offsets), because the game issues
them with parameters on purpose: the owner's eye against the PC original confirms it at the Stage 3/4
review (ruling W3-R9).

A sway costs the CPU a strip per screen row and tile column, thousands a frame where full-screen sways overlap, so a
strip is made at a small constant cost (INV-TIME-6, lane CPUFRAME): each picture's rows' skew is worked out once a
frame (`render_sway.c`) and kept split into whole sixteenths and the rest, as each tile's edges are, so a row's edges
in a tile column are single-word sums with a carry, exactly the rounding of their double-word sum; a row the screen's edge cuts takes its texture coordinate by the
reciprocal of its width, worked out once while that width stays, not by a division a row; a tile's strips go straight
into the runs the GE takes, and the culling grid is read once a tile, a strip's cells only where a layer above covers
some of the tile's rows.

### 8.1 Diffusion (0x351) over a changing scene (ADR-0013)

The scene under 0x351 is not static at most of its sites: of its 3 [s1:ir/timeline.json#prerender.diffusion.sites=3] sites, with
21 [s1:ir/timeline.json#prerender.diffusion.steps=21] strength steps between them, 34 [s1:ir/timeline.json#prerender.diffusion.cross_fades=34] cross-fade sites run
under it and 11 [s1:ir/timeline.json#prerender.diffusion.pictures=11] pictures show (`ir.prerender`); at `2269f56de7c8d3fc:0x4716c` the strength steps
through several values while the background cross-fades many times among several pictures (fade times
of a few ms) and one 0x281 runs at the end; at `226d7b6de7cbed85:0x906c` the strength is constant and two
bust-shots are placed and one taken off during NVL reading (trace scan of `trace-auto`, this
session).

Displacement D by a fixed vector map is a per-pixel resampling at x + d(x), so it commutes with
compositing (D(A over B) = D(A) over D(B)), with cross-fades (D(mix(A, B, t)) = mix(D(A), D(B), t))
and with pointwise mask ramps (D(ramp(m)) = ramp(D(m))). The game samples the displaced image
bilinearly, which still commutes with cross-fades and mask ramps (both linear, up to their floors) but
**not exactly with alpha compositing**: where a layer's alpha changes inside the bilinear sampling footprint,
displacing the composite differs from compositing the displaced layers (analysis note A-4 §3.5). The
difference is confined to the soft and hard alpha edges of the layers shown under the effect and is zero on
opaque or fully transparent regions; Check 3 item 1's frame comparison at the diffusion sites measures it.
Hence — option **A (recommended, exact away from alpha edges)**:
- the converter renders, with its own implementation of the operator (analysis note A-4; our
  seeded random map, not BGI's RNG), a **diffused variant of every picture** the
  scene band shows while the effect is on, per strength step and at its on-screen placement (a rule mask running
  under the effect would need a diffused mask: the conversion fails there, `ir.prerender`; none occurs); each
  variant samples past the frame's border as transparent black, as the reference does, wherever the
  picture's own edge lies (A-4 §3.5); a variant is stored at canvas scale in the canvas's own frame (its placement
  and the scene transform are in its pixels, `psp.derived`) and drawn fixed to the canvas in its picture's place,
  with the object's opacity and sort key;
- `DIFFUSE step` makes passes 3–4 draw those variants (unit variant table keyed (asset,
  step)) **at full level only**: the effect's level λ scales the displacement (A-4 §3.2), not an image mix, so a
  variant, the displacement at full level, is exact only there. While the level fades in from the effect's start or
  out at its end, or stands below full, the site draws option B's warp (below) with its displacement scaled by λ: a
  conscious difference confined to the level's fades at the option-A site, listed for T-PIX (testing.md §4) and
  compared on mid-fade frames at Check 3 item 1 (ruling W4-R21); `ir.cost` prices the warp on those frames;
- a layer that moves on screen under diffusion has no variant (its displaced image changes
  with position): conversion error; none occurs at the three sites (placements and removals
  are fades, which commute);
- costs at a site whose strength steps (a flicker site): one 480×360 [s:bytecode:canvas.width=480] [s:bytecode:canvas.height=360] 8888 variant per picture and strength step on the
  card; in RAM the variants of the current and the next step; IO the next step's variants while the current one shows.
  At each of the two flicker sites, of
10 [s1:ir/timeline.json#prerender.diffusion.flicker_steps=10] steps, 8 [s1:ir/timeline.json#prerender.diffusion.flicker_variants_per_step=8] variants per step take
11059200 B [s1:ir/timeline.json#prerender.diffusion.flicker_ram_bytes=11059200] in RAM and 5529600 B [s1:ir/timeline.json#prerender.diffusion.flicker_io_bytes_per_step=5529600]
of IO per step, and that does not fit: a step lasts as little as
278 ms [s1:ir/timeline.json#prerender.diffusion.warp_step_min_ms=278] at the minimum reading time, while the preload plan's rule (resources.md §6) needs
1650 ms [s1:ir/timeline.json#prerender.diffusion.warp_step_read_ms=1650] to read the next step's variants, and holding a site's
80 [s1:ir/timeline.json#prerender.diffusion.flicker_site_variants=80] variants instead takes
960 [s1:ir/timeline.json#prerender.diffusion.flicker_site_blocks=960] blocks, more than the pool. So `ir.prerender` measures every run of a diffusion at the
  minimum reading time (from each state the replay enters its unit with) and gives option B to every site of a run
  whose next step's variants cannot be read in the time a step lasts: the
2 [s1:ir/timeline.json#prerender.diffusion.warp_sites=2] flicker sites (the owner's decision of 2026-11-29, PLAN.md: option A, option B only where A does
  not fit in memory; ruling W4-R18); the third site, at a constant strength, keeps A, and the converter's working-set
  check includes its variants.

Option **B (approximate)**: a real-time GE warp of the scene band through a jittered strip mesh
(≈ 2 ms [s:cost-model:diffusion.warp_estimate_ms=2], no data). It cannot reproduce per-pixel random displacement: the noise becomes
mesh-cell-sized and looks different. As built (`fx`), the drawn scene band is cut into cells of
[s:modules:runtime.render.params.warp_cell_px=8] screen pixels, their grid fixed to the canvas, and each cell is
moved by its own displacement in whole pixels (each component uniform in ± the strength, A-4 §3.1's distribution from
our own generator, scaled by the level as A-4 §3.3, kept inside the screen), read from copies of the band's rows in
the blur bands before the warp draws over them. It is the fallback where option A's working set does not
fit: the two flicker sites (above), and every site's level fades, where A is not exact (above); both are listed for the owner (README.ru Q7) because the visible difference is
a matter of taste. The converter sets each flicker site's `DIFFUSE` `warp` flag, the strength beside it (ruling
W4-R19): the runtime learns there that the site has no variants and warps at that strength.

## 9. Bust-shot cross-fade (0x2c6, 7 911 calls [s1:jp/census/commands.json#0x2c6.calls_in_game=7911]; ADR-0030)

BGI mixes the two pictures colour and alpha with an alpha-weighted mix, which equals a
premultiplied lerp, over the union of the two pictures' rectangles aligned at their origins
(analysis note A-2 §3.2; critic report C-12): the old picture keeps the object's origin, the new one
has the origin `OBJ_XFADE` (or `OBJ_SET` with `xfade_shown`) gives, both at the object's anchor, scale
and angle, and at the fade's end the object's origin becomes the new picture's (ruling W3-R14). The GE
cannot write an alpha texture with normal draws, and "new over old at opacity t" errs at soft
edges even for identical silhouettes; it can write a computed coverage as colour (§5's coverage band, ruling W4-R23).
The converter classifies each cross-fading pair (O, N) into the unit's pair table:

| Class | Condition | Method | Exactness | Cost |
|---|---|---|---|---|
| G | O and N have identical alpha everywhere (expression changes) | **GE two-pass composite** over the picture's tiles: (1) `dst × (1 − α) + (1 − t)·O_p` (O drawn with `FIX(1−t), ONE_MINUS_SRC_ALPHA`, its alpha through the vertex alpha), (2) `+ t·N_p` (`FIX(t), ONE`) = (1 − α)B + (1 − t)O_p + tN_p; the first pass is the two products the design's first two passes formed (`ZERO, ONE_MINUS_SRC_ALPHA` then `FIX(1−t), ONE`), each rounded alone and summed as they summed them, so the frame is theirs to the bit, a pass of the old picture less (lane HITCHGE: the PSP's frames of two bust-shot fades ran over the frame on the GE) | exact up to three roundings, each the GE's blend product rounded down (provenance.md PF-13): within 2 LSB [s:tests:check3.item2.class_g_error_lsb_max=2] of the exact mix on every input, the worst case, reached: the two colour terms take their weights as fixed factors on the weight's own scale, which sum to a whole at full level, so their two products carry half an LSB between them that centres their round-downs (as modulations by vertex bytes, which round down with no such lift, they measured one LSB more: ruling LR-70); `test_render_cover.c` enumerates every input of the passes render records; Check 3 item 2 measured 2 LSB [r:check3_20261207_212453:c3.item2.g.lsb=2] on the PSP (as three passes) | the picture's draw cost once per pass while it fades: two draws, as class X's |
| C | alpha differs | **GE coverage composite of the difference box** (§5's coverage band, ruling W4-R23): outside the box class G's first pass; inside it K = white, K −= white·(1−t)·α_O and K −= white·t·α_N (`TFX_ADD`, vertex alpha 1−t or t, reverse subtract), frame ·= K, then +(1−t)·O_p within the box; +t·N_p over the union | exact up to roundings (≤ 3 LSB [s:tests:check3.item2.coverage_error_lsb_max=3] expected; Check 3 item 2 measured 2 LSB [r:check3_20261207_212453:c3.item2.c.lsb=2] on the PSP) | class G's, plus 49.492 ns [s:cost-model:coverage.class_c_ns_px=49.492] per screen pixel of the box (a clear of the band, two picture draws, one blend; as Check 3 item 2 measured it on the PSP against class G's three passes, branch 2B) and a draw's per box pixel (the old picture drawn in the box after the band, which those three passes' first left out) |
| X | a class-C pair in a frame over the GE budget after the remedies before it (§6, `ir.cost`'s GE remedy), or a pair the converter did not foresee | "old over new at 1 − t", or "new over old at t" for a pair whose new picture covers more beyond the old one than the old does beyond it (the pair table's fourth method, chosen by the converter from the pictures), for the sites over budget in that frame | error (1−t)·α_N·(1−α_O)·\|N−B\| old over new, t·α_O·(1−α_N)·\|O−B\| new over old: wherever the picture beneath covers what the one on top does not, zero at the end of the fade (old over new) or at its start (new over old): for identical alphas a(1−a)·\|N−B\| or a(1−a)·\|O−B\| times the weight beneath at soft edges only; where the alphas differ, whole regions show the picture beneath at full strength, the new one from the first frame or the old one to the last (analysis note A-19 §3.7 measures it at `f08056…:0x32cc`, a pair whose new picture is opaque over about twice the old one's area: in the changing pixels the error starts near a fifth of full scale and falls about linearly to a few LSB at the end, where the reference is an exact mix; Check 3 item 2 measured a differing-alpha pair halfway through its fade on the PSP at up to 148 LSB [r:check3_20261207_212453:c3.item2.x.lsb=148]); `ir/cost.json` lists every pair the GE remedy moves with the site of the frame that moved it, its order and its error area (the source pixels where the picture beneath shows at the wrong weight) | old and new drawn |

Rules:
- **Pair normalisation** (ruling W4-R11). The pictures of every cross-fading pair, class G or C, are partners, and a
  partner group's pictures are stored on one scale lattice: each at the smallest halving of the group's scale (its
  largest stored scale, capped at native resolution) at or above its own stored scale, its variant chain halving on
  (§10), so at any fade both pictures draw from variants of one scale (two pictures of identical alpha stored off one
  lattice differ as stored: class G is exact only on it; `ir.xfade` checks every pair's variants at the scales both
  pictures are drawn at). Measured over the 85 [s1:ir/timeline.json#scale.partner_groups=85] groups: pictures stored at
  native 23 [s1:ir/timeline.json#scale.stored.native=23], variants 39 [s1:ir/timeline.json#scale.variants=39], variants
  no draw selects 0 [s1:ir/timeline.json#scale.variants_no_draw_selects=0]. The box is taken within the pair's common
  frame (the union of both pictures' alpha crops as the texture encoder stores them at the pair scale, which the
  resampler's spill or faint alpha rounded to zero make differ from the source crops; ruling LR-39) on the pair's
  lattice, N's, at the larger scale both pictures have (the smaller of their stored scales), counted from that
  lattice's own column at N's anchor (§10), so the runtime needs no level of a chain above the one it draws (ruling
  LR-83); it halves the box outward to the variant the fade draws (the lattices of a chain's levels nest from the
  anchor) and widens it by the resampler's reach per halving. The pictures lie on one lattice when their anchors, each
  from the origin it is drawn with, are a whole number of stored pixels apart at every level the pair draws (pictures
  anchored at their own origins always are; `ir.xfade` gives a pair that is not class X in the order with the smaller error area, as a moved pair
  takes it (below), counted, and the runtime draws one it meets off its lattice as class X, logged). The variant (§10) is chosen per frame for both pictures, as for every other draw:
  both sit on one scale lattice and `ir.xfade` checks that they select variants of one scale at every scale both are
  drawn at, so class G stays exact, and a zooming fade never draws from a stale variant (ruling LR-39).
- **Chaining.** A fade that starts while the previous fade on the same object runs forces that
  one to its end (§3.2); the new pair is (N_previous, N).
- **Branch-dependent O.** `OBJ_XFADE` names only N; the runtime looks up (current asset, N) in
  the pair table of the unit it runs, so `ir.xfade` lists a pair in every unit its fade can still be running in (a call
  or a jump before a wait ends it, ruling LR-39). A pair the converter did not foresee uses class X and is logged — never
  a wrong box.
- **Budget, per frame, in both Check 3 branches:** the GE's (§6). `ir.cost` prices each fade by its class (two draws of
  its larger picture; class C's box per screen pixel at the coverage rate, as Check 3 item 2 measured it: branch 2B, so
  more pairs take class X than by the passes' Stage 0 rates, and a draw's) and moves the class-C pairs of a frame over
  the budget after culling to class X, the largest saving first (ruling W4-R23). The branches change only the constants. Class X cannot
  make the area the picture beneath covers beyond the one on top follow t: two blended draws scale the scene by a
  product, (1 − w_O·α_O)(1 − w_N·α_N), never by the exact mix's 1 − (1 − t)·α_O − t·α_N, so that area needs a weight
  per pixel by the other picture's coverage, which only class C's coverage band computes (its box per screen pixel at
  the coverage rate and one pass of the pair more than class X), and that price is what put the frame over the budget.
  So the converter (pass 8, `ir.xfade`) gives each pair the order with the smaller error area, at no GE cost: the new
  picture over the old one where the old covers less beyond the new one (Σ α_O·(1 − α_N) over the pair's common frame)
  than the new does beyond the old (Σ α_N·(1 − α_O)), the old over the new otherwise; the GE remedy moves a pair to class
  X in that order (the table's third or fourth method; ruling LR-96), and a pair the table lacks is drawn old over new.
- **The reference's own rounding.** A bust-shot drawn unscaled, unrotated and at whole pixels (every bust-shot change
  the game makes) is composited by the reference directly over the scene as the premultiplied lerp that classes G and C
  implement, with its own floors, a few LSB from the exact lerp and biased low (analysis note A-19 §3.5 gives the
  bounds); only a scaled, rotated, sub-pixel or skewed sprite takes its straight-colour mix cache (A-2 §3.3, §3.5: alpha
  always rounded down, the composite over black or white within the bounds A-2 §3.5 gives). A frame comparison against
  the reference at a cross-fade (T-PIX, Check 3 frame comparisons) allows the reference's rounding on top of our own
  (class G's 2 LSB [s:tests:check3.item2.class_g_error_lsb_max=2] of the exact mix): for an unscaled bust-shot the two
  add, biased low; Check 3 item 2 compares our GE composites with our exact model.
- **Box coordinates** are in swizzle blocks (4 × 8 px [s:modules:runtime.render.params.crossfade_box_w_px=4] [s:modules:runtime.render.params.crossfade_box_h_px=8] for 8888), x1 and y1 exclusive.
  The converter (`ir.xfade`) takes a box at that scale, widened on each side by the stored-scale
  resampler's reach (3 [s:modules:converter.psp.params.resample_lobes=3] stored pixels: a source pixel changes no
  stored pixel farther away), and fails a box the pair table's fields cannot hold.

## 10. Textures (ADR-0005, ADR-0020, ADR-0057)

- 8888 by default, **premultiplied alpha** (objects blend with `ONE, ONE_MINUS_SRC_ALPHA`;
  opacity is a vertex-colour modulation of all four channels). T8 only when lossless (an exact
  count of ≤ 256 RGBA colours [s:formats:asset.picture.t8_palette_colours=256] at the stored scale; rule masks as I8). Never DXT.
- **Tiles with gutters.** One 8888 tile per 64 KiB [s:formats:meta.block=65536] block: 128×128 [s:formats:meta.tile_8888.block_px=128] texels holding a 126×126 [s:formats:meta.tile_8888.payload_px=126]
  payload plus a 1-px [s:formats:meta.tile_8888.gutter_px=1] gutter that duplicates the neighbour's edge pixels (the picture's own edge
  at its border), so bilinear sampling at any scale or sub-pixel offset never sees a seam
  (T8: 256×256 [s:formats:meta.tile_t8.block_px=256] blocks, 254×254 payload [s:formats:meta.tile_t8.payload_px=254]). Drawn as 32-px strips [s:modules:runtime.render.params.strip_px=32] (w32 is the fastest strip width
  measured: 11.622 [r:bench:b1.333.sas.8888.ram.swz.w32.x1.bl1.ns_px=11.622] against 12.304 ns/px at w64 [r:bench:b1.333.sas.8888.ram.swz.w64.x1.bl1.ns_px=12.304]).
  A 480×360 [s:bytecode:canvas.width=480] [s:bytecode:canvas.height=360] background takes 4 × 3 blocks [s:formats:meta.bg_tiles_x=4] [s:formats:meta.bg_tiles_y=3].
- **Stored scale = min(largest on-screen scale, native).** Native = the source's own pixels
  (8/3 of canvas scale [s:bytecode:canvas.scale_num=3] [s:bytecode:canvas.scale_den=8]). Draws beyond native are magnified by the GE (bilinear), as the
  original engine magnifies its 1280×960 [s:bytecode:canvas.source_width=1280] [s:bytecode:canvas.source_height=960] pictures: trace sites draw sprites far beyond native
  canvas scale (critic report C-06; `ir.scale`: objects up to 26.0 [s1:ir/timeline.json#scale.largest_by_kind.object=26.0]
  times canvas scale, backgrounds up to 10.0 [s1:ir/timeline.json#scale.largest_by_kind.background=10.0], the new scene at
  a zoom-through's turn 641.0 [s1:ir/timeline.json#scale.largest_by_kind.zoom_through=641.0]; beyond native
  23 [s1:ir/timeline.json#scale.beyond_native.pictures=23] pictures at
  45 [s1:ir/timeline.json#scale.beyond_native.sites=45] sites), e.g. `21876f9818f94fac:0x12c88`,
  `74cd51365fba9dd2:0x6b00`.
- **Variant chain.** A picture whose shown scales span more than 2× [s:modules:runtime.render.params.variant_span_max=2] gets halvings S, S/2, S/4, …
  down to the smallest whose scale is at or above its smallest shown scale (ruling W4-R7); the runtime draws from the
  smallest variant whose scale is ≥ the drawn scale, so every draw minifies by a factor in
  `[½, 1]` or magnifies beyond native. The working set counts every variant a frame draws (two
  during a zoom across a variant boundary). Each variant is resampled from the source picture (`psp.texture`). A
  chain's levels are assets at consecutive ids, and the first level's index entry says its stored scale and how many
  smaller levels follow (formats.toml `[pack.index_entry]` meta), so the runtime reaches the level a draw takes
  directly, a level's scale taken as the first's halved as many times as its place, rounded up, and reads only that level: no level above it is
  read for a draw, a cross-fade's box or an op's picture facts (play takes them from whichever level the cache holds:
  every level carries the picture's frame in source pixels, `src_w`), so what the runtime loads is what pass 9's
  working set counts (INV-MEM-3; ruling LR-83). The runtime's level can lie one level below the converter's only where
  the drawn scale lies within the fixed-point rounding of a variant's scale.
- **Grid** (§9's origin-anchored grid, ruling W4-R11; `psp.resample`). A stored picture's pixels lie on a lattice
  anchored at a point of the picture, its anchor (`anchor_x`, `anchor_y` in its header): column k covers the source
  interval from `o + k / f` to `o + (k + 1) / f` (`o` the anchor in source pixels, `f` stored pixels per source pixel),
  kept when its centre lies in the picture. The asset's frame starts at lattice column `-c`, `c` the ceiling of the
  anchor in canvas pixels times the stored scale, computed in integers from the header's anchor (px) and fixed-point
  `stored_scale` by the converter and the runtime alike, so the runtime draws stored column `x` at the picture point
  `anchor + (x - c) / scale` canvas pixels, exactly whatever origin a draw gives the picture (ruling LR-84: a picture
  drawn with another origin than its anchor no longer lands up to a stored pixel off, which nearest-texel draws on whole
  pixels showed as a shift). A draw lands on the pixel grid, and samples its texels nearest, when its lattice does;
  each picture is anchored at the origin its draws give it most often (`ir.plan.anchors`: a background op draws its
  picture from its top-left corner; a picture of a cross-fade pair by its object ops alone, §9), and a picture no op
  names at its top-left corner.

## 11. Coherence and block lifetime (INV-GPU-4, ADR-0039)

- **CPU → device.** Any buffer the GE, ME or SAS reads after the CPU wrote it is a
  `us_dma_buf_t` (64-byte [s:modules:runtime.mem.params.dma_align_bytes=64] aligned, size multiple of 64 [s:modules:runtime.mem.params.dma_align_bytes=64]) and is written back
  (`us_sys_dma_to_device`) before submission.
- **Device → CPU.** Before the CPU reads memory written by DMA — codec PCM written by the ME,
  tile blocks just read from the card that `fx` composes from, decoded movie frames — it
  invalidates the range (`us_sys_dma_from_device`); the Stage 0 decoders did the same. The CPU
  reads VRAM (the ICON0 screenshot) only through the uncached mirror.
- **Texture binding** goes through `us_gpu_tex_bind(tex, origin)`: origin RAM (a `us_dma_buf_t`
  its writer wrote back, or read from the card; `TEXFLUSH`), VRAM copy (`TEXSYNC`, then `TEXFLUSH`, the
  sequence Stage 0's B7 measured), VRAM render target (`TEXFLUSH`).
- **The display fence.** List N draws the frame buffer list N − 2 drew, which the display scanned out until the
  vblank `gpu` waits for, after asking at the fence for list N − 1's from that vblank on, before it hands list N over;
  so the GE never draws the frame on screen as long as the display takes the frame buffer asked for at that very
  vblank (the documented behaviour; PPSSPP follows it; the PSP is not measured). The frame-counter build's frame
  recorder (`app`, `gpu`'s facts) reads what the display itself reports at each hand-over, so a PSP display that took
  it a vblank late shows up as raced frames and, at the second frame of a new page, as the earlier page shown again.
- **Block release after the GE fence.** A cache block holds the number of the last display list
  that samples it; the cache hands a block to the loader only after the GE has completed that
  list (the completion fence of `gpu`). An asset dropped in frame N is therefore never
  overwritten while list N − 1 still draws it (critic SB-07).

## 12. Converter-side checks (`ir.cost`)

Over the **op-ordered active sets** (§3.2: every effect counts as running from its start op to
its WAIT_FX, end op or forced end — whatever the click timing; a frame over the budget priced again on the session
clock ends a fade, an object's cross-fade too, at its own end, ruling LR-193), for every frame of every
path of the whole-game replay (pass 10, converter.md §3): (1) GE cost ≤ 14.0 ms [s:cost-model:budget.ge_frame_p99_ms=14.0] from the cost-model constants (Check 3 item 12's
rates at their medians and the load's term once a frame, §6; Stage 0's other passes; the coverage composites' medians
from item 2; the blur's per-width p99s from item 1), after opaque-cell culling (§6's first remedy; a picture whose placement
the replay does not follow at most its alpha crop at its draw scale), with a moving masked sprite's coverage composite (§5) and
class C's boxes (§9) priced per covered screen pixel, a frame over the budget priced again frame by frame on the
session clock (a track-driven object where its track puts it at each vblank, ruling LR-51), and the remedies of §6 —
none at a site the hardware runs measured within the budget as they drew it (their p99 and their GE's misses rule over
the model, rulings LR-193 and LR-198, §6), none for a frame whose class's error band reaches within it (to measure, §6);
(2) each site's live lights and rain streaks within the runtime's caps (§8); (3) forced ends on the auto timeline listed (informational; not built
yet). Diffusion variants for every layer shown under it are pass 8's check (`ir.prerender`, §8.1). VRAM and dst-alpha
need no per-frame check:
the static map and the forced-end rule make them correct by construction. The report (`ir/cost.json`) lists the
20 [s:modules:converter.ir.params.cost_top_frames=20] most expensive frames with their site keys and stacks, and every
pair the GE remedy moved to class X with its error area (§9).
