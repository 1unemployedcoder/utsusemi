// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Values over time (render.md section 2, ADR-0019): the progress of a change, the curve tables, the lerp of
// each value in its own domain (the reciprocal for a layer's scale), single-value tweens, layer transforms and
// darkness (XFORM, TINT; ADR-0078) and the full-screen effect layers' levels (FILTER ... RAIN).
// Behaviour: analysis note A-8 sections 3.2-3.5 (observed, no code), the bytecode spec's op docs.

#include <stddef.h>

#include "base/base.h"
#include "scene/scene_int.h"

// The smallest scale the reciprocal lerp takes (base.h us_base_lerp_recip): 1/256 in 16.16.
#define RECIP_SCALE_MIN 0x100

bool us_scene_curve_ok(const us_scene_t *s, uint32_t curve) {
    return curve == 0 || (curve < s->curve_count && s->curves[curve] != NULL);
}

uint32_t us_scene_eased(const us_scene_t *s, uint32_t curve, uint64_t start_us, uint32_t dur_us, uint64_t t) {
    uint64_t e = t > start_us ? t - start_us : 0;
    // index 0 is the line; an index beyond the tables never gets here (checked at the op)
    const uint16_t *table = curve != 0 && us_scene_curve_ok(s, curve) ? s->curves[curve] : NULL;
    return us_base_curve_at(table, e >= dur_us ? dur_us : (uint32_t)e, dur_us);
}

uint32_t us_scene_scale_lerp(int32_t from, int32_t to, uint32_t f, bool recip) {
    if (recip && from >= RECIP_SCALE_MIN && to >= RECIP_SCALE_MIN) {
        return us_base_lerp_recip((uint32_t)from, (uint32_t)to, f);
    }
    return (uint32_t)us_base_lerp(from, to, f);
}

int32_t us_scene_tween_at(const us_scene_t *s, const us_scene_tween_t *w, uint64_t t) {
    if (!w->on) {
        return w->to;
    }
    return us_base_lerp(w->from, w->to, us_scene_eased(s, w->curve, w->start_us, w->dur_us, t));
}

void us_scene_tween_end(us_scene_tween_t *w) {
    w->on = 0;
}

void us_scene_tween_start(us_scene_t *s, us_scene_tween_t *w, int32_t to, uint64_t now_us, uint32_t dur_us,
                          uint32_t curve) {
    (void)s;
    us_scene_tween_end(w); // a running change ends at its end value first (render.md section 3.2)
    w->from = w->to;
    w->to = to;
    w->start_us = now_us;
    w->dur_us = dur_us;
    w->curve = (uint8_t)curve;
    w->on = dur_us > 0;
}

bool us_scene_tween_runs(const us_scene_tween_t *w, uint64_t t) {
    return w->on && t < w->start_us + w->dur_us;
}

uint64_t us_scene_tween_until(const us_scene_tween_t *w) {
    return w->on ? w->start_us + w->dur_us : 0;
}

void us_scene_layer_reset(us_scene_layer_t *l, int32_t x, int32_t y) {
    static const us_scene_tween_t rest = {0};
    for (uint32_t i = 0; i < 5; i++) {
        l->v[i] = rest;
    }
    l->v[0].to = x;
    l->v[1].to = y;
    l->v[2].to = (int32_t)US_SCENE_ONE;
    l->v[3].to = (int32_t)US_SCENE_ONE;
    l->recip = 0;
}

us_err_t us_scene_layer_xform(us_scene_t *s, us_scene_layer_t *l, const us_op_xform_t *o, uint64_t now_us, bool gated) {
    if (!us_scene_curve_ok(s, o->curve_move) || !us_scene_curve_ok(s, o->curve_scale)) {
        return US_E_VM_BAD_OP;
    }
    uint32_t dur = us_scene_dur(o->time, gated);
    for (uint32_t i = 0; i < 4; i++) {
        us_scene_tween_end(&l->v[i]);
    }
    l->recip = (o->flags & (uint32_t)US_XFORM_FLAGS_SCALE_RECIPROCAL) != 0;
    us_scene_tween_start(s, &l->v[0], o->x, now_us, dur, o->curve_move);
    us_scene_tween_start(s, &l->v[1], o->y, now_us, dur, o->curve_move);
    us_scene_tween_start(s, &l->v[2], (int32_t)o->scale, now_us, dur, o->curve_scale);
    us_scene_tween_start(s, &l->v[3], (int32_t)o->scale_y, now_us, dur, o->curve_scale);
    return US_OK;
}

// A layer scale at `t`: its tween through its curve, in the reciprocal when the layer's XFORM said so.
static uint32_t layer_scale(const us_scene_t *s, const us_scene_layer_t *l, uint32_t i, uint64_t t) {
    const us_scene_tween_t *w = &l->v[i];
    if (!w->on) {
        return (uint32_t)w->to;
    }
    return us_scene_scale_lerp(w->from, w->to, us_scene_eased(s, w->curve, w->start_us, w->dur_us, t), l->recip != 0);
}

void us_scene_layer_eval(const us_scene_t *s, const us_scene_layer_t *l, uint64_t t, us_scene_layer_view_t *v) {
    v->x = us_scene_tween_at(s, &l->v[0], t);
    v->y = us_scene_tween_at(s, &l->v[1], t);
    v->scale_x = layer_scale(s, l, 2, t);
    v->scale_y = layer_scale(s, l, 3, t);
    v->tint = (uint32_t)us_scene_tween_at(s, &l->v[4], t);
}

us_scene_layer_fx_t *us_scene_effect(us_scene_t *s, uint32_t target) {
    return target >= US_TARGET_FILTER && target <= US_TARGET_RAIN ? &s->effect[target - US_TARGET_FILTER] : NULL;
}

const us_scene_layer_fx_t *us_scene_effect_c(const us_scene_t *s, uint32_t target) {
    return target >= US_TARGET_FILTER && target <= US_TARGET_RAIN ? &s->effect[target - US_TARGET_FILTER] : NULL;
}

// Shows effect layer `e` with its parameters and fades its level from the current one (zero when it was not
// shown) to `level` over `ms` (linear unless `curve`).
static void effect_show(us_scene_t *s, us_scene_layer_fx_t *e, uint32_t level, uint32_t ms, uint32_t curve,
                        uint64_t now_us, bool gated) {
    if (!e->shown || e->off) {
        us_scene_tween_end(&e->level);
        if (!e->shown) {
            e->level.to = 0;
        }
    }
    e->shown = 1;
    e->off = 0;
    us_scene_tween_start(s, &e->level, (int32_t)level, now_us, us_scene_dur(ms, gated), curve);
}

// Fades effect layer `e` out over `ms` and deletes it at the end; nothing when it is not shown.
static void effect_hide(us_scene_t *s, us_scene_layer_fx_t *e, uint32_t ms, uint64_t now_us, bool gated) {
    if (!e->shown || e->off) {
        return;
    }
    e->off = 1;
    us_scene_tween_start(s, &e->level, 0, now_us, us_scene_dur(ms, gated), 0);
    if (!e->level.on) {
        e->shown = 0;
        e->off = 0;
    }
}

// PARTICLES and RAIN: start the layer, or while it runs reconfigure it at once (PARTICLES, its system picture in
// p[US_SCENE_P_PICTURE]: ruling LR-45) / do nothing when
// `on` matches (RAIN); RAIN off fades out and deletes. A layer created anew (not shown before) takes its creation
// stamp, the scene time's low 32 bits, in p[US_SCENE_P_STAMP]: fx starts a new simulation for a new stamp.
static void effect_emitter(us_scene_t *s, const us_op_t *op, uint64_t now_us, bool gated) {
    if (op->code == US_OP_PARTICLES) {
        const us_op_particles_t *o = &op->u.particles;
        us_scene_layer_fx_t *e = &s->effect[US_SCENE_E_PARTICLES];
        bool runs = e->shown && !e->off;
        e->p[0] = o->kind;
        e->p[1] = o->interval;
        e->p[2] = o->speed;
        e->p[3] = o->key;
        e->p[US_SCENE_P_PICTURE] = o->picture;
        if (!runs) {
            e->p[US_SCENE_P_STAMP] = e->shown ? e->p[US_SCENE_P_STAMP] : (uint32_t)now_us;
            effect_show(s, e, US_SCENE_LEVEL_FULL, o->time, 0, now_us, gated);
        }
        return;
    }
    const us_op_rain_t *o = &op->u.rain;
    bool runs = s->effect[US_SCENE_E_RAIN].shown && !s->effect[US_SCENE_E_RAIN].off;
    if ((o->on != 0) == runs) {
        return; // the original acts only on a change
    }
    if (o->on == 0) {
        effect_hide(s, &s->effect[US_SCENE_E_RAIN], o->time, now_us, gated);
        return;
    }
    const uint32_t p[6] = {o->mask, o->color, o->amount, o->stage, o->redraw, o->key};
    us_scene_layer_fx_t *e = &s->effect[US_SCENE_E_RAIN];
    for (uint32_t i = 0; i < 6; i++) {
        e->p[i] = p[i];
    }
    e->p[US_SCENE_P_STAMP] = e->shown ? e->p[US_SCENE_P_STAMP] : (uint32_t)now_us;
    effect_show(s, e, US_SCENE_LEVEL_FULL, o->time, 0, now_us, gated);
}

us_err_t us_scene_effect_op(us_scene_t *s, const us_op_t *op, uint64_t now_us, bool gated) {
    switch ((uint32_t)op->code) {
    case US_OP_FILTER:
        if (!us_scene_curve_ok(s, op->u.filter.curve)) {
            return US_E_VM_BAD_OP;
        }
        s->effect[US_SCENE_E_FILTER].p[0] = op->u.filter.kind;
        s->effect[US_SCENE_E_FILTER].p[1] = op->u.filter.color;
        effect_show(s, &s->effect[US_SCENE_E_FILTER], op->u.filter.strength, op->u.filter.time, op->u.filter.curve,
                    now_us, gated);
        return US_OK;
    case US_OP_BLUR:
        // the factor's shift holds until the blur is deleted or another BLUR replaces it: BLUR_OFF's fade keeps it
        s->effect[US_SCENE_E_BLUR].p[US_SCENE_BLUR_SHIFT] = (uint32_t)op->u.blur.factor_shift;
        effect_show(s, &s->effect[US_SCENE_E_BLUR], op->u.blur.level, op->u.blur.time, 0, now_us, gated);
        return US_OK;
    case US_OP_MAGNIFY: {
        const us_op_magnify_t *o = &op->u.magnify;
        const int32_t r[4] = {o->x, o->y, o->w, o->h};
        for (uint32_t i = 0; i < 4; i++) {
            s->effect[US_SCENE_E_MAGNIFY].p[i] = (uint32_t)r[i];
        }
        effect_show(s, &s->effect[US_SCENE_E_MAGNIFY], o->level, o->time, 0, now_us, gated);
        return US_OK;
    }
    case US_OP_DIFFUSE:
        // the step names the unit's variants; the strength and the warp flag are what option B's warp draws with
        // (render.md section 8.1, rulings W4-R19, W4-R21): a new strength replaces the old one at once
        s->effect[US_SCENE_E_DIFFUSION].p[US_SCENE_DIFFUSE_STEP] = op->u.diffuse.step;
        s->effect[US_SCENE_E_DIFFUSION].p[US_SCENE_DIFFUSE_STRENGTH] = op->u.diffuse.strength;
        s->effect[US_SCENE_E_DIFFUSION].p[US_SCENE_DIFFUSE_FLAGS] = op->u.diffuse.flags;
        effect_show(s, &s->effect[US_SCENE_E_DIFFUSION], op->u.diffuse.level, op->u.diffuse.time, 0, now_us, gated);
        return US_OK;
    case US_OP_FILTER_OFF:
        effect_hide(s, &s->effect[US_SCENE_E_FILTER], op->u.filter_off.time, now_us, gated);
        return US_OK;
    case US_OP_BLUR_OFF:
        effect_hide(s, &s->effect[US_SCENE_E_BLUR], op->u.blur_off.time, now_us, gated);
        return US_OK;
    case US_OP_MAGNIFY_OFF:
        effect_hide(s, &s->effect[US_SCENE_E_MAGNIFY], op->u.magnify_off.time, now_us, gated);
        return US_OK;
    case US_OP_DIFFUSE_OFF:
        effect_hide(s, &s->effect[US_SCENE_E_DIFFUSION], op->u.diffuse_off.time, now_us, gated);
        return US_OK;
    case US_OP_PARTICLES_OFF:
        effect_hide(s, &s->effect[US_SCENE_E_PARTICLES], op->u.particles_off.time, now_us, gated);
        return US_OK;
    case US_OP_PARTICLES:
    case US_OP_RAIN:
        effect_emitter(s, op, now_us, gated);
        return US_OK;
    default:
        return US_E_VM_BAD_OP;
    }
}

void us_scene_effects_retire(us_scene_t *s, uint64_t t) {
    for (uint32_t i = 0; i < US_SCENE_EFFECTS; i++) {
        us_scene_layer_fx_t *e = &s->effect[i];
        if (e->level.on && t >= us_scene_tween_until(&e->level)) {
            us_scene_tween_end(&e->level);
        }
        if (!e->level.on && e->off) {
            e->shown = 0;
            e->off = 0;
        }
    }
}
