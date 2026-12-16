// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The scene model (docs/design/subsystems/render.md sections 2 and 3.1-3.2): the background, the 63 objects,
// the camera, the effects, the window band's state, the tweens of every property in its own domain through the
// curve tables, the staged batch and the commit protocol, and the conflicts between effects (ADR-0043, ADR-0044,
// ADR-0019, ADR-0078, ADR-0086). Pure: no platform, no clock of its own. `play` applies ops to it at their
// virtual starts and advances it once per frame (phase 4); `render` reads it through the view functions.
// Behaviour: the bytecode spec's op docs and analysis note A-8 (observed, no code).

#ifndef US_SCENE_H
#define US_SCENE_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "base/us_serial.h"
#include "gen/us_formats.h"
#include "gen/us_ops.h"

// Full opacity or strength, the top of the bytecode's `level` type (spec/modules.toml
// runtime.scene.params.opacity_full).
#define US_SCENE_LEVEL_FULL 256u
// The largest rule softness, the top of the bytecode's `soft` type (ruling LR-19 item 1: analysis note A-17 section
// 5.3's ramp parameter, 0 the game's ramp .. 15 the most banded): the decoder refuses above it, and a save's reader.
#define US_SCENE_SOFT_MAX 15u
// A factor or a progress of 1.0 in the scene's fixed point (curve values, transition progress).
#define US_SCENE_ONE 65536u
// The canvas width in the bytecode's `px` units (spec/bytecode.toml [canvas] width x subpixels).
#define US_SCENE_CANVAS_W_PX ((int32_t)(US_CANVAS_WIDTH * US_CANVAS_SUBPIXELS))
// The canvas height in `px` units (spec/bytecode.toml [canvas] height x subpixels).
#define US_SCENE_CANVAS_H_PX ((int32_t)(US_CANVAS_HEIGHT * US_CANVAS_SUBPIXELS))
// Running effects of one object: one per tween property and one on its picture (render.md section 3.2:
// running effects drive disjoint properties, so this many always suffice).
#define US_SCENE_OBJ_FX 6u
// The picture "property" of an object beside the bytecode's tween_props (render.md section 3.2).
#define US_SCENE_PROP_PICTURE 0x20u
// Every property an object effect can drive: tween_props and the picture.
#define US_SCENE_PROPS_ALL 0x3fu
// The full-screen effect layers, US_TARGET_FILTER ... US_TARGET_RAIN (consecutive target values).
#define US_SCENE_EFFECTS 6u
// "Ends at no fixed time" (a shake, a looping track): returned by us_scene_busy_until.
#define US_SCENE_END_OPEN UINT64_MAX

// The properties of an object or an outgoing layer, indexed like tween_props' bits (x 0x1 ... opacity 0x10).
typedef enum us_scene_prop_t {
    US_SCENE_X = 0,
    US_SCENE_Y = 1,
    US_SCENE_SCALE = 2,
    US_SCENE_ANGLE = 3,
    US_SCENE_OPACITY = 4,
    US_SCENE_PROPS = 5,
} us_scene_prop_t;

// One running change of a value: from `from` to `to` over `dur_us` from `start_us` through curve `curve`
// (0 linear); `on` is zero when nothing runs. The value before the start is `from`, from the end `to`.
typedef struct us_scene_tween_t {
    uint64_t start_us;
    uint32_t dur_us;
    int32_t from;
    int32_t to;
    uint8_t curve;
    uint8_t on;
    uint8_t pad[2];
} us_scene_tween_t;

// One running effect of an object (render.md section 3.2): the properties it drives (`props`), its timing and
// per property its start and end values; a cross-fade keeps the picture it fades from, a track its keyframes.
typedef struct us_scene_fx_t {
    uint64_t start_us;
    uint32_t dur_us;
    int32_t from[US_SCENE_PROPS];
    int32_t to[US_SCENE_PROPS];
    const uint8_t *track; // OBJ_TRACK: the track asset's bytes (header and items), resident while it runs
    uint32_t old_asset;   // a cross-fade: the picture faded from (0: the object showed nothing); a removal: 1
                          // when its object is held for its record after the fade
    int32_t old_origin_x; // a cross-fade: the old picture's origin
    int32_t old_origin_y;
    uint8_t kind; // the effect kind (scene's internal enum); 0 = free slot
    uint8_t props;
    uint8_t curve_move;
    uint8_t curve_rot;
} us_scene_fx_t;

// A shake of one target (SHAKE's doc): its waveform state on the motion manager's tick grid and its settle.
typedef struct us_scene_shake_t {
    int32_t amp;        // 16.16 amplitude
    int32_t dir;        // direction in whole degrees, 0 ... 359
    int32_t spread;     // whole degrees
    int32_t unit;       // px per unit
    uint32_t seg_ticks; // ticks per segment
    uint32_t tick_us;
    uint32_t decay; // per cent per segment
    uint32_t count; // segments; 0 = endless
    uint32_t segs;  // segments started
    uint32_t k;     // ticks applied in the current segment
    uint32_t distance;
    uint32_t rng;
    uint32_t settle_n; // SHAKE_STOP: ticks to rest
    uint32_t settle_k; // ticks applied since the stop
    int32_t p[3];      // the segment's start point (x, y, depth), units
    int32_t q[3];      // its end point
    int32_t off[3];    // the offset drawn, units (after the settle)
    uint8_t on;
    uint8_t depth;
    uint8_t settling;
    uint8_t pad;
} us_scene_shake_t;

// A sway of one object (SWAY's doc): the travelling wave's phase, amplitude and speed and their ramp.
typedef struct us_scene_sway_t {
    uint32_t period; // rows per wave
    uint32_t phase;  // 16.16 rows
    int32_t amp;     // 16.16
    int32_t speed;   // 16.16 rows per tick
    int32_t amp0;    // the ramp's start values
    int32_t speed0;
    int32_t amp1; // its end values
    int32_t speed1;
    uint32_t n; // ramp ticks
    uint32_t k; // ramp ticks applied
    uint32_t tick_us;
    int32_t unit; // px per row
    uint8_t on;
    uint8_t pad[3];
} us_scene_sway_t;

// The outgoing layer of an object (ADR-0043): the picture an OBJ_SET with fade_out_shown replaced, at its
// transform, opacity and sort key, fading out linearly and freed at its end; with the shake and sway it had.
typedef struct us_scene_out_t {
    uint64_t start_us;
    uint32_t dur_us;
    uint32_t asset; // 0 = no outgoing layer
    int32_t v[US_SCENE_PROPS];
    int32_t origin_x;
    int32_t origin_y;
    uint32_t key;
    uint32_t sway_phase; // its last skew once the object's sway drives the new picture
    int32_t sway_amp;
    uint8_t blend;
    uint8_t pad[3];
} us_scene_out_t;

// One object (a bust-shot slot or a sprite, ADR-0043): its committed base values, the effects that drive
// some of them, its outgoing layer, shake, sway, scroll, flipbook and mask.
typedef struct us_scene_obj_t {
    us_scene_fx_t fx[US_SCENE_OBJ_FX];
    us_scene_out_t out;
    us_scene_shake_t shake;
    us_scene_sway_t sway;
    uint64_t scroll_start_us;
    uint64_t flip_start_us;
    uint32_t flip_interval_us;
    uint32_t asset; // the picture shown; 0 = none
    int32_t v[US_SCENE_PROPS];
    int32_t origin_x;
    int32_t origin_y;
    uint32_t key;
    uint32_t mask;        // OBJ_MASK's picture; 0 = none
    int32_t scroll_speed; // px per second
    int32_t scroll_base;  // px, the offset reached when the current scroll started
    uint16_t flip_frames; // 0 = no flipbook running
    uint8_t blend;
    uint8_t scrolling;
    uint8_t hold;      // a removal with `free` has faded out and waits for its record (us_scene_obj_free)
    uint8_t shake_out; // the shake drives the outgoing layer
    uint8_t sway_out;  // the sway drives the outgoing layer
    uint8_t pad;
} us_scene_obj_t;

// A layer transform and darkness (XFORM, TINT; ADR-0078): the picture point at the canvas centre, the two
// scales (16.16) and the tint level, each tweened (the scales in their reciprocal with scale_reciprocal).
typedef struct us_scene_layer_t {
    us_scene_tween_t v[5]; // x, y, scale x, scale y, tint
    uint8_t recip;         // the running scale tween lerps the reciprocal
    uint8_t pad[3];
} us_scene_layer_t;

// A background picture: its asset, its frame sequence (BG_SEQ) and its layer transform.
typedef struct us_scene_pic_t {
    uint64_t seq_anchor_us; // frame k falls due at the anchor plus floor(k * 1000 / fps) ms
    uint64_t seq_end_us;    // the frames stop at this time (a transition's snapshot); UINT64_MAX: running
    uint32_t asset;         // 0 = none
    uint32_t seq_frames;    // 0 = a still picture
    uint32_t seq_fps;
    us_scene_layer_t layer;
} us_scene_pic_t;

// The background layer (render.md section 2): the current picture, the one a running change fades from, and the
// change (BG_FADE, BG_RULE, BG_SEQ) with its shake.
typedef struct us_scene_bg_t {
    us_scene_pic_t cur;
    us_scene_pic_t prev;
    us_scene_shake_t shake;
    us_scene_tween_t change; // progress 0 -> US_SCENE_ONE while prev fades to cur
    uint32_t mask;           // BG_RULE's rule mask
    uint32_t soft;
    uint8_t kind; // the change's opcode (BG_FADE, BG_RULE, BG_SEQ), 0 = none
    uint8_t pad[3];
} us_scene_bg_t;

// The parameter of the particle and rain layers that holds the layer's creation stamp: the scene time's low 32 bits
// (us) when the op created it (fx's simulations restart for a new stamp).
#define US_SCENE_P_STAMP 7u
// The parameter of the particle layer that holds its system picture (PARTICLES' `picture` operand, an asset id; 0
// none: analysis note A-18 section 3.5, ruling LR-45): a save stores it by its asset key.
#define US_SCENE_P_PICTURE 4u

// The parameter of the blur layer that holds BLUR's `factor_shift` (an i32 as the op gave it, render.md section 7):
// held through BLUR_OFF's fade, replaced by the next BLUR.
#define US_SCENE_BLUR_SHIFT 0u

// Where DIFFUSE's operands sit in its effect layer's parameters (render.md section 8.1).
typedef enum us_scene_diffuse_param_t {
    US_SCENE_DIFFUSE_STEP = 0,     // the unit's variant table's step
    US_SCENE_DIFFUSE_STRENGTH = 1, // the displacement map's amplitude a warp draws with (0 .. US_SCENE_LEVEL_FULL)
    US_SCENE_DIFFUSE_FLAGS = 2,    // diffuse_flags: warp (option B, no variants)
} us_scene_diffuse_param_t;

// A full-screen effect's level and its parameters (filter, blur, magnify, diffusion, particles, rain): shown or
// not, deleted at the end of a fade out.
typedef struct us_scene_layer_fx_t {
    us_scene_tween_t level;
    uint32_t p[8]; // the op's parameters (FILTER kind, colour; BLUR its factor shift, US_SCENE_BLUR_SHIFT; MAGNIFY x,
                   // y, w, h; DIFFUSE step, strength, flags: us_scene_diffuse_param_t; PARTICLES and RAIN their
                   // operands), as the op gave them; the particle and rain layers' creation stamp in
                   // p[US_SCENE_P_STAMP]
    uint8_t shown;
    uint8_t off; // the running fade deletes the layer at its end
    uint8_t pad[2];
} us_scene_layer_fx_t;

// The screen quake (QUAKE's doc): the triangle wave or corner path, its cycle and the offset drawn.
typedef struct us_scene_quake_t {
    uint64_t start_us;
    uint32_t step_us;
    uint32_t steps; // steps applied
    int32_t amp;    // 1/4096 units
    int32_t f;
    int32_t stride;
    int32_t corner_s[2];
    int32_t corner_e[2];
    int32_t off[2]; // 1/4096 units
    uint32_t frames;
    uint32_t cycles;
    uint32_t cycle;
    uint32_t decay;
    uint32_t rng;
    int32_t unit;
    uint8_t pattern;
    uint8_t on;
    uint8_t pad[2];
} us_scene_quake_t;

// The message window's band state the scene keeps (render.md section 2): shown, style, its opacity, the mark a
// choice's fade leaves, the button-bar bit and its shake. The page and its revealed glyphs are `text`'s.
typedef struct us_scene_window_t {
    us_scene_tween_t level;
    us_scene_shake_t shake;
    uint8_t shown;
    uint8_t style;
    uint8_t faded;
    uint8_t bar;
} us_scene_window_t;

// Asset facts an op needs beside its operands, which `play` reads from the asset's header: a background
// picture's size at canvas scale in px (its centre is the reset transform), a frame sequence's rate and frame
// count, a track's bytes; and the values of the op's `val` operands the VM resolved (OBJ_TWEEN's time,
// SHAKE's segment).
typedef struct us_scene_facts_t {
    const uint8_t *track; // OBJ_TRACK: the track asset (formats.toml [asset.track]), resident while it runs
    uint32_t track_bytes;
    int32_t w_px; // a background picture's width at canvas scale, px
    int32_t h_px;
    uint32_t seq_frames;
    uint32_t seq_fps;
    int32_t val; // the resolved `val` operand
} us_scene_facts_t;

// One staged op and its facts.
typedef struct us_scene_staged_t {
    us_op_t op;
    us_scene_facts_t facts;
} us_scene_staged_t;

// A full-screen transition (COMMIT_FADE, COMMIT_RULE, COMMIT_MOVE) and the commit protocol's state
// (render.md section 3.1): pending from its op until the next frame applies its batch, then running.
typedef struct us_scene_transition_t {
    uint64_t snap_us;  // frame k's scene time (the old state drawn, the snapshot taken); UINT64_MAX before it
    uint64_t start_us; // the tween's start (after the frees' hand-off yields and the lead)
    uint32_t half_us;  // a two-half move: each half; else the whole time
    uint32_t hold_us;  // a two-half move: the turn's hold
    uint32_t mask;
    uint32_t soft;
    uint32_t scale; // zoom-through: the scale at the turn, 16.16
    uint32_t clear_below;
    uint32_t owned; // the batch's first `owned` entries belong to this transition
    uint8_t kind;   // the opcode, 0 = none
    uint8_t mode;   // COMMIT_MOVE's mode
    uint8_t curve;
    uint8_t state; // 0 none, 1 pending (snapshot due), 2 running
    uint8_t gated; // the effect gate at its op: its batch's changes take no time either
    uint8_t pad[3];
} us_scene_transition_t;

// The whole scene. Callers allocate it (the scene arena, spec/modules.toml runtime.scene ram_bytes) and
// read it through the view functions; its fields are this module's.
typedef struct us_scene_t {
    us_scene_obj_t obj[US_LIMIT_OBJECTS];
    us_scene_staged_t batch[US_LIMIT_STAGED_BATCH];
    us_scene_bg_t bg;
    us_scene_layer_t band;                        // the scene band's transform (XFORM, TINT on the scene target)
    us_scene_tween_t camera[2];                   // y, scale
    us_scene_layer_fx_t effect[US_SCENE_EFFECTS]; // by target: effect[target - US_TARGET_FILTER]
    us_scene_quake_t quake;
    us_scene_window_t window;
    us_scene_transition_t tr;
    const uint16_t *curves[US_LIMIT_CURVES]; // the header's curve tables: 257 samples each
    const uint8_t *pairs;                    // the running unit's cross-fade pair table ([unit.pair]), NULL: none
    const uint8_t *variants;                 // its diffusion variant table ([unit.variant]), NULL: none
    uint32_t pair_count;
    uint32_t variant_count;
    uint64_t now_us;  // the scene time: the last time advanced to
    uint64_t pass_us; // the previous pass of the motion manager
    uint32_t curve_count;
    uint32_t batch_count;
} us_scene_t;

// An object as `render` draws it at the scene time: its picture, evaluated transform (shake applied), opacity,
// origin, sort key, blend, mask, the cross-fade's old picture and its progress, scroll offset, flipbook frame and
// skew. `out_*` describe the outgoing layer (out_asset 0: none).
typedef struct us_scene_obj_view_t {
    uint32_t asset;
    int32_t x;
    int32_t y;
    uint32_t scale;
    int32_t angle;
    uint32_t opacity;
    int32_t origin_x;
    int32_t origin_y;
    uint32_t key;
    uint32_t blend;
    uint32_t mask;
    uint32_t xfade_asset; // the picture cross-faded from, 0 = none
    int32_t xfade_origin_x;
    int32_t xfade_origin_y;
    uint32_t xfade_progress; // 0 ... US_SCENE_ONE: the new picture's share
    int32_t scroll;          // px, before wrapping by the picture's width
    uint32_t frame;          // flipbook frame
    uint32_t sway_phase;
    int32_t sway_amp;
    uint32_t sway_period;
    int32_t sway_unit;
    uint32_t out_asset;
    int32_t out_x;
    int32_t out_y;
    uint32_t out_scale;
    int32_t out_angle;
    uint32_t out_opacity;
    int32_t out_origin_x;
    int32_t out_origin_y;
    uint32_t out_key;
    uint32_t out_blend;
    uint32_t out_sway_phase;
    int32_t out_sway_amp;
} us_scene_obj_view_t;

// A layer (a background picture or the scene band) at the scene time: its transform, darkness, shake offset (px)
// and a frame sequence's frame.
typedef struct us_scene_layer_view_t {
    uint32_t asset;
    int32_t x;
    int32_t y;
    uint32_t scale_x;
    uint32_t scale_y;
    uint32_t tint;
    int32_t shake_x;
    int32_t shake_y;
    uint32_t frame;
} us_scene_layer_view_t;

// The transition at the scene time: kind (its opcode, 0 none), whether its snapshot is due this frame (frame k)
// or in use (k + 1 on), the progress of its tween (0 ... US_SCENE_ONE, through its curve), for a two-half move
// its half (1, the turn 2, then 3) and the zoom-through's scale (16.16), and its rule mask and softness.
typedef struct us_scene_transition_view_t {
    uint32_t kind;
    uint32_t mode;
    uint32_t snapshot_due;
    uint32_t snapshot_used;
    uint32_t progress;
    uint32_t half;
    uint32_t scale;
    uint32_t mask;
    uint32_t soft;
} us_scene_transition_view_t;

// Sets a scene to its session start: no picture, every object at its defaults (render.md section 2: canvas
// origin, canvas size, unrotated, opaque, the lowest key, blend alpha, nothing running), the scene band and the
// camera at rest, no effect, the window hidden (ADV, unfaded, bar bit set), no batch; `curves` holds the
// header's `count` curve tables (257 u16 samples each, host order), which must outlive the scene. Errors:
// US_E_VM_BAD_HEADER when count exceeds US_LIMIT_CURVES.
US_THREADS(main)
US_MUST_CHECK us_err_t us_scene_init(us_scene_t *s, const uint16_t *const *curves, uint32_t count);

// Applies one scene op at its virtual start `now_us` (a staged one joins the batch; COMMIT_* starts the commit
// protocol): BG_*, OBJ_*, SHAKE, SHAKE_STOP, XFORM, TINT, CAMERA, COMMIT_*, FILTER ... SWAY. `gated` is the
// effect gate (INV-SCR-7, computed by play): the op's times are zero. `facts` carries what the op needs beside
// its operands (NULL when it needs none). An immediate object op with `stop` first ends its object's motions.
// The op's waits are play's. Errors: US_E_VM_BAD_OP for a target the op does not take, a curve index beyond
// the header's tables, a track that does not fit its bytes or names a bad curve, a batch beyond
// US_LIMIT_STAGED_BATCH, or an op that is no scene op.
US_THREADS(main)
US_MUST_CHECK us_err_t us_scene_apply(us_scene_t *s, const us_op_t *op, uint64_t now_us, bool gated,
                                      const us_scene_facts_t *facts);

// Advances the scene to `now_us` (phase 4, once per frame; time never goes back): the first advance after a commit
// is its frame k's (the transition stays pending: the old state drawn, the snapshot taken), and the first one past
// that time applies its batch at it, the vblank after the op's step (render.md section 3.1, frame k + 1); runs the
// motion manager's pass (the shake and sway ticks due since the previous pass, the quake's steps) and ends
// every effect whose time is over (end values applied, objects freed, faded-out layers deleted). Errors:
// US_E_VM_BAD_OP from a staged op (as us_scene_apply).
US_THREADS(main)
US_MUST_CHECK us_err_t us_scene_advance(us_scene_t *s, uint64_t now_us);

// Ends a pending or running transition at its end state now, at the scene time (a pending one's batch applies first):
// for a resume whose snapshot did not survive the suspend (system.md section 3, branch 6B). Errors: a staged op's, as
// us_scene_advance's (US_E_VM_BAD_OP).
US_THREADS(main)
US_MUST_CHECK us_err_t us_scene_transition_finish(us_scene_t *s);

// Moves the start of a pending or running transition's tween to `start_us`, for play when the frees' hand-off
// yields made it start later than its op's virtual start plus its lead.
US_THREADS(main)
void us_scene_transition_start(us_scene_t *s, uint64_t start_us);

// Whether `target` (an object, a layer or an effect target, as WAIT_FX names it) has an effect WAIT_FX waits
// for running at `t`: tweens, a track, fades, a cross-fade, the outgoing layer, a removal waiting for its record,
// a shake, the quake or a layer fade.
US_THREADS(main)
bool us_scene_busy(const us_scene_t *s, uint32_t target, uint64_t t);

// Whether the scene is drawn the same at `t` and at every later time until an op changes it (system.md section 1: the
// still frame a background save's utility starts on, ruling LR-296): nothing of it runs at or after `t` (an object's
// effect, outgoing layer, shake, sway, scroll or flipbook; a background change, frame sequence or shake; a tween of the
// background's, the scene band's or the camera's; a full-screen effect's fade, or a particle, rain or diffusion layer
// shown, which move every frame; the quake; the window band's fade or shake), no transition and no staged batch.
US_THREADS(main)
bool us_scene_still(const us_scene_t *s, uint64_t t);

// The virtual time the target's awaited timed effects end at: 0 when none runs, US_SCENE_END_OPEN when one
// ends at no fixed time (a shake, a looping track, a removal waiting for its record).
US_THREADS(main)
uint64_t us_scene_busy_until(const us_scene_t *s, uint32_t target);

// Ends the target's awaited effects at their end state now (a click or skip ends a WAIT_FX, ADR-0086): tweens,
// tracks, fades, cross-fades, the outgoing layer, layer fades; a shake and a looping track run on.
US_THREADS(main)
void us_scene_finish(us_scene_t *s, uint32_t target, uint64_t now_us);

// Whether object `idx` runs a motion (OBJ_SET's doc: a fade, tween, track or removal fade not yet ended at `t`,
// or a scroll), and in *started_us the latest start among them (play holds `stop_new` instead of `stop` when it
// falls in the op's frame).
US_THREADS(main)
bool us_scene_obj_moving(const us_scene_t *s, uint32_t idx, uint64_t t, uint64_t *started_us);

// Frees object `idx` at `now_us` (the end of a removal's record, OBJ_REMOVE with `free`): its picture, mask and
// outgoing layer go, its effects, shake, sway, scroll and flipbook end; its other values stay.
US_THREADS(main)
void us_scene_obj_free(us_scene_t *s, uint32_t idx, uint64_t now_us);

// Starts object `idx`'s flipbook at `start_us` (the pass the animation queue takes its start): pattern k of
// `frames` shows from start + k x interval, looping.
US_THREADS(main)
void us_scene_obj_flipbook(us_scene_t *s, uint32_t idx, uint64_t start_us, uint32_t frames, uint32_t interval_ms);

// A bit per object the batch changes (bit i: object i), for COMMIT_NOW's wait for their running changes.
US_THREADS(main)
uint64_t us_scene_batch_objects(const us_scene_t *s);

// Shows or hides the window band and sets its style (the window ops' change, applied by play when the op's
// procedure makes it).
US_THREADS(main)
void us_scene_window_set(us_scene_t *s, bool shown, uint32_t style);

// Fades the window band's opacity from its current value to `level` over `dur_us` from `start_us` (linear;
// a running fade is ended first).
US_THREADS(main)
void us_scene_window_fade(us_scene_t *s, uint32_t level, uint64_t start_us, uint32_t dur_us);

// Sets the mark a choice's fade leaves on the window (shown but transparent until a show fades it back) and the
// button-bar bit (WINDOW_BAR).
US_THREADS(main)
void us_scene_window_marks(us_scene_t *s, bool faded, bool bar);

// Fills *v with object `idx` as drawn at the scene time.
US_THREADS(main)
void us_scene_obj_view(const us_scene_t *s, uint32_t idx, us_scene_obj_view_t *v);

// Fills *v with the background's current picture (`prev` false) or the picture a running change fades from
// (`prev` true; asset 0 when none), and returns the change's progress (0 ... US_SCENE_ONE; US_SCENE_ONE when no
// change runs).
US_THREADS(main)
uint32_t us_scene_bg_view(const us_scene_t *s, bool prev, us_scene_layer_view_t *v);

// Fills *v with the scene band's transform and darkness at the scene time.
US_THREADS(main)
void us_scene_band_view(const us_scene_t *s, us_scene_layer_view_t *v);

// The camera at the scene time: *y in px, *scale in 16.16.
US_THREADS(main)
void us_scene_camera_view(const us_scene_t *s, int32_t *y, uint32_t *scale);

// The level of a full-screen effect (US_TARGET_FILTER ... US_TARGET_RAIN) at the scene time, 0 when it is not
// shown; *params, when not NULL, points at its eight parameters. `shown` tells a shown layer at level 0 from
// none.
US_THREADS(main)
uint32_t us_scene_effect_view(const us_scene_t *s, uint32_t target, bool *shown, const uint32_t **params);

// The screen quake's offset in px at the scene time (0, 0 when none runs).
US_THREADS(main)
void us_scene_quake_view(const us_scene_t *s, int32_t *x, int32_t *y);

// The window band at the scene time: its opacity (0 when hidden or faded), and its shake offset in px.
US_THREADS(main)
uint32_t us_scene_window_view(const us_scene_t *s, int32_t *shake_x, int32_t *shake_y);

// Fills *v with the transition at the scene time.
US_THREADS(main)
void us_scene_transition_view(const us_scene_t *s, us_scene_transition_view_t *v);

// ---- saves (spec/formats.toml [save.game] scene; ADR-0050, ADR-0017) ---------------------------------------------

// How a save names what the scene holds by this build's ids (play's mapping, spec/modules.toml [meta.callbacks]
// scene_keys): an asset id's key and back (formats.toml [key.asset]), a curve index's key and back ([key.curve]; the
// linear curve, index 0, is key 0), a keyframe track's asset from its resident bytes and back. A mapping that fails
// returns false.
typedef struct us_scene_keys_t {
    bool (*asset_key)(void *ctx, uint32_t asset, uint64_t *key);
    bool (*asset_id)(void *ctx, uint64_t key, uint32_t *asset);
    bool (*curve_key)(void *ctx, uint32_t curve, uint64_t *key);
    bool (*curve_index)(void *ctx, uint64_t key, uint32_t *curve);
    bool (*track_asset)(void *ctx, const uint8_t *track, uint32_t *asset);
    // the track's resident bytes, *track NULL while it is not resident yet (a load's residency stall)
    bool (*track_bytes)(void *ctx, uint32_t asset, const uint8_t **track, uint32_t *bytes);
    void *ctx;
} us_scene_keys_t;

// Writes the scene's state through `w` (formats.toml [save.game] scene, the scene's part; scene_save.c's layout):
// the scene clock and the motion manager's last pass, the background with its change, transforms and shake, the scene
// band, the camera, the effect layers, the quake, the window band (its faded mark too, which a load clears), the
// transition, every object that differs from an object never set (its running effects, outgoing layer, shake and
// sway), the staged batch with its facts: assets, masks and tracks by asset key, curves by curve key, positions and
// scales in canvas units, times on the session clock. Errors: US_E_SAVE_FAILED for an id `keys` cannot name, or the
// writer's room.
US_THREADS(main)
US_MUST_CHECK us_err_t us_scene_save(const us_scene_t *s, us_serial_t *w, const us_scene_keys_t *keys);

// Reads a scene us_scene_save wrote. With `keys` NULL it checks the bytes alone (no key looked up); with `keys` it
// also looks every key up (US_E_SAVE_REVISION for one this package lacks); with `apply` (keys given, every track
// resident) it restores the scene, the window's faded mark cleared (script.md section 10). Errors: US_E_SAVE_CORRUPT
// for bytes that are not a scene (a kind, state, count or index out of range), US_E_SAVE_REVISION.
US_THREADS(main)
US_MUST_CHECK us_err_t us_scene_load(us_scene_t *s, us_serial_t *r, const us_scene_keys_t *keys, bool apply);

// ---- the running unit's tables (render.md sections 8.1 and 9) ----------------------------------------------------

// Takes the cross-fade pair table and the diffusion variant table of the unit block the VM runs (its header first,
// formats.toml [unit.block]; `bytes` long), which must outlive their use: `play` hands it whenever the VM runs another
// block, and after us_scene_init, which forgets them. NULL forgets them. Errors: US_E_VM_BAD_HEADER when the block
// is too short for the sections its header names (the tables are forgotten then).
US_THREADS(main)
US_MUST_CHECK us_err_t us_scene_unit(us_scene_t *s, const uint8_t *block, uint32_t bytes);

// The running unit's pair-table entry of the cross-fade from picture `from` to picture `to` (render.md section 9: the
// runtime looks up (current asset, N)) into *out; false when the table has none (the converter did not foresee it).
US_THREADS(main)
bool us_scene_pair(const us_scene_t *s, uint32_t from, uint32_t to, us_unit_pair_t *out);

// The running unit's diffused variant of picture `asset` at diffusion step `step` (render.md section 8.1: the variant
// table keyed (asset, step)) into *variant; false when the table has none.
US_THREADS(main)
bool us_scene_variant(const us_scene_t *s, uint32_t asset, uint32_t step, uint32_t *variant);

#endif // US_SCENE_H
