// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The running effects' present requests (script.md section 5, analysis note A-16, ruling W3-R49): each running effect
// is its own requester, stepped at every pass of the original's threads after its start by the rule of the original's
// code that runs it: an integer level (STEPS: a fade, a filter's or effector's strength) requests at its first step and
// then where its level changes, a level a + floor((b - a) F / 65536) of the engine ms elapsed, F the curve's eased
// factor (analysis note A-8 section 3.5); a progress or a 16.16 path (EVERY: a move, a cross-fade, a track, a layer
// transform, a sway) every pass from its first step through its end step; a shake (TICKS) every pass in which one of
// its motion manager's ticks fell. The per-op table follows the converter's `ir.presents`.

#include "base/base.h"
#include "play/play_int.h"

static int64_t clamp64(int64_t v, int64_t lo, int64_t hi) {
    return v < lo ? lo : v > hi ? hi : v;
}

// The first virtual time (us) at which the engine's whole-ms clock reads `m`.
static int64_t at_ms(int64_t m) {
    return (m - 1) * 1000 + 1;
}

// The level a STEPS requester's step at `c` engine ms applies, less its start level: floor(delta x F / 65536) before
// its time, the whole delta from its time on; F the linear factor floor(c x 65536 / T) for curve 0, else the curve
// table's (us_base_curve_at).
static int64_t level(const us_play_t *p, const us_play_rq_t *r, int64_t c) {
    const int64_t total = (int64_t)r->total;
    if (c >= total) {
        return r->delta;
    }
    const int64_t cc = clamp64(c, 0, total);
    int64_t f = 0;
    if (r->curve == 0u || r->curve > p->dir.header->curves) {
        f = cc * US_PLAY_F_ONE / (total > 1 ? total : 1);
    } else {
        f = (int64_t)us_base_curve_at(p->dir.curves[r->curve], (uint32_t)cc, (uint32_t)total);
    }
    return us_play_floordiv((int64_t)r->delta * f, US_PLAY_F_ONE);
}

void us_play_rq_look(const us_play_rq_t *r, int64_t end, us_play_look_t *k) {
    if (r->kind == US_PLAY_RQ_TICKS) { // its manager's ticks, not the engine's ms
        k->start_ms = US_PLAY_NONE;
        k->stop = US_PLAY_NONE;
        return;
    }
    k->start_ms = us_play_engine_ms(r->start);
    // its last step: the engine ms after its start of its end (an op's end: the step before it), a level's at most its
    // time
    int64_t stop = US_PLAY_NONE;
    if (end != US_PLAY_ENDLESS) {
        stop = us_play_engine_ms(end == r->natural ? end : end - 1) - k->start_ms;
    }
    if (r->kind == US_PLAY_RQ_STEPS) {
        stop = stop == US_PLAY_NONE || stop > (int64_t)r->total ? (int64_t)r->total : stop;
    }
    k->stop = stop;
}

bool us_play_rq_over(const us_play_rq_t *r, const us_play_look_t *k, int64_t end) {
    if (r->kind == US_PLAY_RQ_TICKS) {
        return end != US_PLAY_ENDLESS && k->lo >= end;
    }
    return k->stop != US_PLAY_NONE && k->lo_ms - k->start_ms >= k->stop;
}

int64_t us_play_after_end_look(const us_play_t *p, const us_play_rq_t *r, const us_play_look_t *k, int64_t end) {
    if (!r->after || end != r->natural || k->stop == US_PLAY_NONE) {
        return US_PLAY_NONE;
    }
    return us_play_yields(p, us_play_at(p, at_ms(k->start_ms + k->stop)), 1u);
}

int64_t us_play_after_end(const us_play_t *p, const us_play_rq_t *r, int64_t end) {
    if (!r->after || end != r->natural) {
        return US_PLAY_NONE;
    }
    us_play_look_t k = {0};
    us_play_rq_look(r, end, &k);
    return us_play_after_end_look(p, r, &k, end);
}

bool us_play_rq_requested(const us_play_t *p, const us_play_rq_t *r, const us_play_look_t *k, int64_t end) {
    const int64_t lo = k->lo;
    const int64_t t = k->t;
    if (r->kind == US_PLAY_RQ_TICKS) { // its manager's tick is due at every pass after another
        return lo < t && (end == US_PLAY_ENDLESS || t < end);
    }
    if (end != US_PLAY_ENDLESS && end != r->natural && t >= end) { // an op ended it: no step from then on
        return false;
    }
    const int64_t c0 = k->lo_ms - k->start_ms;
    const int64_t stop = k->stop;
    int64_t c1 = k->t_ms - k->start_ms;
    c1 = stop != US_PLAY_NONE && stop < c1 ? stop : c1;
    if (c1 < 1 || c1 <= c0) {
        return false;
    }
    if (r->kind == US_PLAY_RQ_EVERY || c0 < 1) {
        return true;
    }
    return level(p, r, c1) != level(p, r, c0);
}

// The virtual time of the first step after `c` engine ms that requests, up to `stop`, the requester started at engine
// ms `start_ms`; US_PLAY_NONE.
static int64_t next_step(const us_play_t *p, const us_play_rq_t *r, int64_t start_ms, int64_t c, int64_t stop) {
    if (c < 1 || r->kind == US_PLAY_RQ_EVERY) {
        return at_ms(start_ms + (c > 0 ? c : 0) + 1);
    }
    const int64_t now = level(p, r, c);
    int64_t lo = c + 1;
    int64_t hi = stop;
    if (level(p, r, hi) == now) {
        return US_PLAY_NONE;
    }
    while (lo < hi) { // the levels are monotone in c: the first that differs
        const int64_t mid = (lo + hi) / 2;
        if (level(p, r, mid) == now) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    return at_ms(start_ms + lo);
}

int64_t us_play_rq_next(const us_play_t *p, const us_play_rq_t *r, const us_play_look_t *k, uint32_t key, int64_t end) {
    const int64_t t = k->t;
    if (r->kind == US_PLAY_RQ_TICKS) {
        const us_play_ticks_t *tk = &p->led->shakes[us_play_target_index(us_play_key_target(key))];
        if (tk->step <= 0) {
            return US_PLAY_NONE;
        }
        const int64_t after = t < tk->first ? 1 : 1 + us_play_floordiv(t - tk->first, tk->step) + 1;
        const int64_t nxt = tk->first + (after - 1) * tk->step;
        return end == US_PLAY_ENDLESS || nxt < end ? nxt : US_PLAY_NONE;
    }
    const int64_t c = k->t_ms - k->start_ms;
    const int64_t stop = k->stop;
    if (stop != US_PLAY_NONE && c >= stop) {
        return US_PLAY_NONE;
    }
    const int64_t nxt = next_step(p, r, k->start_ms, c, stop);
    if (nxt == US_PLAY_NONE || (end != US_PLAY_ENDLESS && end != r->natural && nxt >= end)) {
        return US_PLAY_NONE;
    }
    return nxt;
}

int64_t us_play_rq_next_at(const us_play_t *p, const us_play_rq_t *r, uint32_t key, int64_t t, int64_t end) {
    us_play_look_t k = {.t = t};
    k.t_ms = r->kind == US_PLAY_RQ_TICKS ? US_PLAY_NONE : us_play_engine_ms(t);
    us_play_rq_look(r, end, &k);
    return us_play_rq_next(p, r, &k, key, end);
}

// ---- the requester of each op's effect (presents.request)
// ------------------------------------------------------------

static us_play_rq_t rq(uint8_t kind, int32_t delta, uint32_t curve) {
    return (us_play_rq_t){.kind = kind, .delta = delta, .curve = (uint8_t)curve, .natural = US_PLAY_ENDLESS};
}

static int32_t opacity_of(const us_play_t *p, uint32_t obj) {
    return (p->led->has_opacity & (1ull << obj)) != 0u ? p->led->opacity[obj] : US_PLAY_FULL;
}

// A filter's or effector's target strength: the filter's own, magnify's and diffusion's full level, the blur's level.
static int32_t target_level(const us_op_t *op) {
    switch ((uint32_t)op->code) {
    case US_OP_FILTER:
        return (int32_t)op->u.filter.strength;
    case US_OP_BLUR:
        return (int32_t)op->u.blur.level;
    default:
        return US_PLAY_FULL;
    }
}

// An object's change (presents._object): staged, a commit's bust-shot path (but a fade of its level alone);
// immediate, a set-up's level, a removal's level, a move's path, a fade's level.
static bool object_rq(const us_play_t *p, const us_op_t *op, uint32_t obj, uint32_t prop, us_play_rq_t *out) {
    const uint32_t code = (uint32_t)op->code;
    const uint32_t flags = code == US_OP_OBJ_SET      ? op->u.obj_set.flags
                           : code == US_OP_OBJ_TWEEN  ? op->u.obj_tween.flags
                           : code == US_OP_OBJ_REMOVE ? op->u.obj_remove.flags
                                                      : 0u;
    const bool opacity_only = code == US_OP_OBJ_TWEEN && op->u.obj_tween.props == (uint32_t)US_TWEEN_PROPS_OPACITY;
    if ((flags & (uint32_t)US_OBJ_FLAGS_STAGED) != 0u && !opacity_only) {
        *out = rq(US_PLAY_RQ_EVERY, 0, 0);
        return true;
    }
    if (code == US_OP_OBJ_SET) {
        *out = rq(US_PLAY_RQ_STEPS, -(int32_t)op->u.obj_set.opacity, 0);
        return prop == US_PLAY_P_OPACITY;
    }
    const int32_t opacity = opacity_of(p, obj);
    if (code == US_OP_OBJ_REMOVE) {
        *out = rq(US_PLAY_RQ_STEPS, opacity, 0);
        return true;
    }
    if (prop != US_PLAY_P_OPACITY) {
        *out = rq(US_PLAY_RQ_EVERY, 0, 0);
        return true;
    }
    *out = rq(US_PLAY_RQ_STEPS, opacity - (int32_t)op->u.obj_tween.opacity, op->u.obj_tween.curve_move);
    return true;
}

static bool layer_rq(const us_play_t *p, const us_op_t *op, uint32_t layer, us_play_rq_t *out) {
    const int32_t cur = p->led->level[layer];
    switch ((uint32_t)op->code) {
    case US_OP_BG_FADE:
        *out = rq(US_PLAY_RQ_STEPS, -US_PLAY_FULL, op->u.bg_fade.curve);
        return true;
    case US_OP_BG_RULE:
        *out = rq(US_PLAY_RQ_STEPS, -US_PLAY_FULL, op->u.bg_rule.curve);
        return true;
    case US_OP_BG_SEQ:
        *out = rq(US_PLAY_RQ_STEPS, -US_PLAY_FULL, 0);
        return true;
    case US_OP_FILTER:
        *out = rq(US_PLAY_RQ_STEPS, target_level(op) - cur, op->u.filter.curve);
        return true;
    case US_OP_MAGNIFY:
    case US_OP_DIFFUSE:
    case US_OP_BLUR:
        *out = rq(US_PLAY_RQ_STEPS, target_level(op) - cur, 0);
        return true;
    case US_OP_FILTER_OFF:
    case US_OP_MAGNIFY_OFF:
    case US_OP_DIFFUSE_OFF:
    case US_OP_BLUR_OFF:
        *out = rq(US_PLAY_RQ_STEPS, -cur, 0);
        return true;
    case US_OP_PARTICLES:
    case US_OP_PARTICLES_OFF:
    case US_OP_RAIN: {
        const bool off = op->code == US_OP_PARTICLES_OFF || (op->code == US_OP_RAIN && op->u.rain.on == 0u);
        *out = rq(US_PLAY_RQ_STEPS, off ? US_PLAY_FULL : -US_PLAY_FULL, 0);
        return true;
    }
    default:
        return false;
    }
}

static bool transition_rq(const us_op_t *op, us_play_rq_t *out) {
    if (op->code == US_OP_COMMIT_MOVE) {
        const uint32_t mode = op->u.commit_move.mode;
        *out = mode == US_MOVE_SLIDE_H || mode == US_MOVE_ZOOM_THROUGH
                   ? rq(US_PLAY_RQ_EVERY, 0, 0)
                   : rq(US_PLAY_RQ_STEPS, -US_PLAY_FULL, op->u.commit_move.curve);
        return true;
    }
    const uint32_t curve = op->code == US_OP_COMMIT_FADE ? op->u.commit_fade.curve : op->u.commit_rule.curve;
    *out = rq(US_PLAY_RQ_STEPS, -US_PLAY_FULL, curve);
    return true;
}

bool us_play_rq_of(const us_play_t *p, const us_op_t *op, uint32_t key, us_play_rq_t *out) {
    const uint32_t target = us_play_key_target(key);
    switch ((uint32_t)op->code) {
    case US_OP_SHAKE:
    case US_OP_SHAKE_STOP:
        *out = rq(US_PLAY_RQ_TICKS, 0, 0);
        return true;
    case US_OP_SWAY:
    case US_OP_XFORM:
    case US_OP_TINT:
    case US_OP_OBJ_TRACK:
    case US_OP_OBJ_XFADE:
        *out = rq(US_PLAY_RQ_EVERY, 0, 0);
        return true;
    case US_OP_OBJ_SET:
    case US_OP_OBJ_TWEEN:
    case US_OP_OBJ_REMOVE:
        return object_rq(p, op, target, key % US_PLAY_OBJ_PROPS, out);
    case US_OP_COMMIT_FADE:
    case US_OP_COMMIT_RULE:
    case US_OP_COMMIT_MOVE:
        return transition_rq(op, out);
    default:
        return us_play_is_object(target) ? false : layer_rq(p, op, us_play_layer(target), out);
    }
}

void us_play_rq_track(us_play_t *p, const us_op_t *op, uint32_t target) {
    us_play_ledger_t *s = p->led;
    switch ((uint32_t)op->code) {
    case US_OP_OBJ_SET:
        s->opacity[target] = (int32_t)op->u.obj_set.opacity;
        s->has_opacity |= 1ull << target;
        return;
    case US_OP_OBJ_TWEEN:
        if ((op->u.obj_tween.props & (uint32_t)US_TWEEN_PROPS_OPACITY) != 0u) {
            s->opacity[target] = (int32_t)op->u.obj_tween.opacity;
            s->has_opacity |= 1ull << target;
        }
        return;
    case US_OP_OBJ_REMOVE:
        s->has_opacity &= ~(1ull << target);
        return;
    case US_OP_FILTER:
    case US_OP_MAGNIFY:
    case US_OP_DIFFUSE:
    case US_OP_BLUR:
        s->level[us_play_layer(target)] = target_level(op);
        return;
    case US_OP_FILTER_OFF:
    case US_OP_MAGNIFY_OFF:
    case US_OP_DIFFUSE_OFF:
    case US_OP_BLUR_OFF:
        s->level[us_play_layer(target)] = 0;
        return;
    default:
        return;
    }
}
