// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The scene module's internal interface between its files: tween evaluation (scene_tween.c), objects
// (scene_obj.c), the motion manager's shakes, sways and quake (scene_motion.c), and the dispatcher, batch and
// commit protocol (scene.c). Not a public header: only scene's own files include it.

#ifndef US_SCENE_INT_H
#define US_SCENE_INT_H

#include <stddef.h>

#include "scene/scene.h"

// The kinds of an object's running effect (us_scene_fx_t.kind).
enum {
    US_SCENE_FX_NONE = 0,
    US_SCENE_FX_SET = 1,    // OBJ_SET's fade: the opacity in from transparent (the op set the rest at once)
    US_SCENE_FX_TWEEN = 2,  // OBJ_TWEEN: its properties through curve_move / curve_rot
    US_SCENE_FX_XFADE = 3,  // a cross-fade of the picture (OBJ_XFADE, OBJ_SET with xfade_shown)
    US_SCENE_FX_REMOVE = 4, // OBJ_REMOVE: the opacity to zero, then the object is freed (or held)
    US_SCENE_FX_TRACK = 5,  // OBJ_TRACK: the properties its header names, through its keyframes
};

// The transition's states (us_scene_transition_t.state).
enum { US_SCENE_TR_NONE = 0, US_SCENE_TR_PENDING = 1, US_SCENE_TR_RUNNING = 2 };

// The track header's style bit that makes it loop (formats.toml [asset.track] style bit 0).
#define US_SCENE_TRACK_LOOP 0x1u
// The tween_props bits.
#define US_SCENE_TWEEN_PROPS 0x1fu

// A duration operand in ms as us; no time when the effect gate is on. Saturates (a change over 71 minutes
// would not fit; none exists).
static inline uint32_t us_scene_dur(uint32_t ms, bool gated) {
    if (gated) {
        return 0;
    }
    return ms > UINT32_MAX / 1000u ? UINT32_MAX : ms * 1000u;
}

// The value of a `val` operand: the facts' resolved value when given, else the immediate's payload; *ok false
// for a variable without facts (play resolves those).
static inline int32_t us_scene_val(uint32_t word, const us_scene_facts_t *f, bool *ok) {
    *ok = true;
    if (f != NULL) {
        return f->val;
    }
    if ((word >> 28u) != (uint32_t)US_VAL_KIND_IMM) {
        *ok = false;
        return 0;
    }
    return (int32_t)(word & 0x0fffffffu);
}

// a / b rounded toward minus infinity, b > 0.
static inline int64_t us_scene_floor_div(int64_t a, int64_t b) {
    int64_t q = a / b;
    if (a % b != 0 && a < 0) {
        q--;
    }
    return q;
}

// ---- scene_tween.c: values over time --------------------------------------------------------------------

// The eased factor, 0 ... US_SCENE_ONE, of a change of `dur_us` from `start_us` through curve `curve` at `t`:
// base's curve evaluation (us_base_curve_at; index 0 the exact line, the others the header's tables) at the
// elapsed time, never below zero; US_SCENE_ONE from its end and for no time (render.md section 2).
uint32_t us_scene_eased(const us_scene_t *s, uint32_t curve, uint64_t start_us, uint32_t dur_us, uint64_t t);

// A layer scale (16.16) between `from` and `to` at the eased factor `f`: in the reciprocal with `recip`
// (ADR-0019, us_base_lerp_recip), else straight (us_base_lerp). A scale below 1/256 has no reciprocal the
// lerp can carry: that change is lerped straight.
uint32_t us_scene_scale_lerp(int32_t from, int32_t to, uint32_t f, bool recip);

// Whether curve index `curve` names one of the header's tables (0 always does).
bool us_scene_curve_ok(const us_scene_t *s, uint32_t curve);

// A tween's value at `t`.
int32_t us_scene_tween_at(const us_scene_t *s, const us_scene_tween_t *w, uint64_t t);

// Starts `w` from its current value at `now_us` to `to` over `dur_us` through `curve` (a running one is ended
// first; no time sets `to` at once).
void us_scene_tween_start(us_scene_t *s, us_scene_tween_t *w, int32_t to, uint64_t now_us, uint32_t dur_us,
                          uint32_t curve);

// Ends `w` at its end value.
void us_scene_tween_end(us_scene_tween_t *w);

// Whether `w` runs at `t` (started and not past its end).
bool us_scene_tween_runs(const us_scene_tween_t *w, uint64_t t);

// The end time of a running tween, 0 when none runs.
uint64_t us_scene_tween_until(const us_scene_tween_t *w);

// A layer transform at rest at the picture point (x, y), scale one, no tint.
void us_scene_layer_reset(us_scene_layer_t *l, int32_t x, int32_t y);

// Applies XFORM's or TINT's operands to a layer at `now_us`.
US_MUST_CHECK us_err_t us_scene_layer_xform(us_scene_t *s, us_scene_layer_t *l, const us_op_xform_t *o, uint64_t now_us,
                                            bool gated);

// Fills the transform and tint of *v from layer `l` at `t`.
void us_scene_layer_eval(const us_scene_t *s, const us_scene_layer_t *l, uint64_t t, us_scene_layer_view_t *v);

// The effect layers' indices in us_scene_t.effect.
enum {
    US_SCENE_E_FILTER = 0,
    US_SCENE_E_BLUR = 1,
    US_SCENE_E_MAGNIFY = 2,
    US_SCENE_E_DIFFUSION = 3,
    US_SCENE_E_PARTICLES = 4,
    US_SCENE_E_RAIN = 5,
};

// The effect layer of a target (US_TARGET_FILTER ... US_TARGET_RAIN), NULL for another target.
us_scene_layer_fx_t *us_scene_effect(us_scene_t *s, uint32_t target);

// The same for reading.
const us_scene_layer_fx_t *us_scene_effect_c(const us_scene_t *s, uint32_t target);

// Applies an effect op (FILTER ... RAIN but PARTICLES_OFF's and RAIN's staging, which the caller handled).
US_MUST_CHECK us_err_t us_scene_effect_op(us_scene_t *s, const us_op_t *op, uint64_t now_us, bool gated);

// Ends every effect layer's fade whose time is over at `t` (a faded-out layer is deleted).
void us_scene_effects_retire(us_scene_t *s, uint64_t t);

// ---- scene_obj.c: objects --------------------------------------------------------------------------------

// Sets object `o` to the defaults of an object never set (OBJ_REMOVE's doc).
void us_scene_obj_reset(us_scene_obj_t *o);

// Applies an object op (OBJ_SET, OBJ_TWEEN, OBJ_XFADE, OBJ_REMOVE, OBJ_TRACK, OBJ_SCROLL, OBJ_MASK; immediate).
US_MUST_CHECK us_err_t us_scene_obj_op(us_scene_t *s, const us_op_t *op, uint64_t now_us, bool gated,
                                       const us_scene_facts_t *facts);

// The value of property `p` of object `o` at `t` (its effect's, else its base value).
int32_t us_scene_obj_value(const us_scene_t *s, const us_scene_obj_t *o, uint32_t p, uint64_t t);

// Ends object `idx`'s effects that drive any property of `props` (render.md section 3.2's forced end), at their
// end state; with US_SCENE_PROP_PICTURE also its outgoing layer.
void us_scene_obj_end(us_scene_t *s, uint32_t idx, uint32_t props, uint64_t now_us);

// Ends every effect of every object whose time is over at `t`.
void us_scene_objs_retire(us_scene_t *s, uint64_t t);

// Ends object `idx`'s effects a WAIT_FX that a click or skip ends leaves at their end (all but a looping track),
// and its outgoing layer.
void us_scene_obj_finish(us_scene_t *s, uint32_t idx, uint64_t now_us);

// Whether object `idx` has an awaited effect at `t`, and the latest end of its timed ones in *until
// (US_SCENE_END_OPEN for a looping track or a held removal).
bool us_scene_obj_busy(const us_scene_t *s, uint32_t idx, uint64_t t, uint64_t *until);

// Whether object `idx` is drawn the same at `t` and at every later time (us_scene_still): no effect of it runs at or
// after `t` (a track that loops always runs), no outgoing layer fades, no shake, sway, scroll or flipbook runs.
bool us_scene_obj_still(const us_scene_t *s, uint32_t idx, uint64_t t);

// ---- scene_motion.c: the motion manager's shakes and sways, the quake -----------------------------------

// Starts a shake on `k` from rest with SHAKE's operands, seeded with seed + `seed_add`; `segment` is the
// resolved segment operand.
void us_scene_shake_start(us_scene_shake_t *k, const us_op_shake_t *o, int32_t segment, uint32_t seed_add);

// A shake's offset applied to a drawn position (px) and scale: added after the scale, or with its depth flag
// added before the projection: the depth recovered from the current scale and the op's distance, the scale the
// projection factor there, the position moved about the canvas centre (SHAKE's doc, render.md section 2).
void us_scene_shake_apply(const us_scene_shake_t *k, int32_t *x, int32_t *y, uint32_t *scale);

// Starts SHAKE_STOP's settle on a running shake (`gated`: at once).
void us_scene_shake_settle(us_scene_shake_t *k, uint32_t settle_ms, bool gated);

// Applies `ticks` ticks of a shake.
void us_scene_shake_ticks(us_scene_shake_t *k, uint64_t ticks);

// The ticks of a `tick_us` grid due in (prev, now] of the session clock.
uint64_t us_scene_ticks_due(uint32_t tick_us, uint64_t prev, uint64_t now);

// Starts or re-ramps a sway with SWAY's operands (`gated`: the ramp takes one tick).
void us_scene_sway_start(us_scene_sway_t *w, const us_op_sway_t *o, bool gated);

// Applies `ticks` ticks of a sway.
void us_scene_sway_ticks(us_scene_sway_t *w, uint64_t ticks);

// Starts the quake at `now_us` (nothing when gated).
void us_scene_quake_start(us_scene_quake_t *q, const us_op_quake_t *o, uint64_t now_us, bool gated);

// Applies the quake's steps due at `t`.
void us_scene_quake_steps(us_scene_quake_t *q, uint64_t t);

// The quake's end time (0 when none runs).
uint64_t us_scene_quake_until(const us_scene_quake_t *q);

// The motion manager's pass at `now_us`: every running shake's and sway's ticks due since the previous pass,
// and the quake's steps.
void us_scene_motion_pass(us_scene_t *s, uint64_t now_us);

// The objects' records the save's writer has walked to tell an object never set since boot (test_scene_save.c: a
// save walks each object once; lane HWRUN3, a capture at every message's start). Main.
uint32_t us_scene_obj_walks(void);

#endif // US_SCENE_INT_H
