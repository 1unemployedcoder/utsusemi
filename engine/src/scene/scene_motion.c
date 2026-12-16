// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The motion manager's shakes and sways and the screen quake (ADR-0079): SHAKE's segments on the manager's
// tick grid of the session clock, SHAKE_STOP's settle, SWAY's travelling wave and its ramp, QUAKE's triangle
// wave and corner path, with the shared random generator.
// Behaviour: the bytecode spec's SHAKE, SHAKE_STOP, SWAY and QUAKE docs and script.md section 5 (observed, no
// code).

#include "base/base.h"
#include "scene/scene_int.h"

// The most ticks one pass applies: a pass follows the previous by a frame or a held stretch, so this bounds only
// a stretch nothing ticks in anyway (a shake that long has ended or runs endless at rest-free steps).
#define TICKS_MAX 100000u

// The shared random generator (SHAKE's doc): the next output, 0 ... 32767.
static uint32_t rng_next(uint32_t *state) {
    *state = *state * 214013u + 2531011u;
    return (*state >> 16u) & 0x7fffu;
}

// A random number below n (n >= 1) from three outputs (SHAKE's doc).
static uint32_t rng_below(uint32_t *state, uint32_t n) {
    uint32_t r1 = rng_next(state);
    uint32_t r2 = rng_next(state);
    uint32_t r3 = rng_next(state);
    return (((r1 * 256u) ^ r2) * 256u ^ r3) % n;
}

// The cosine (sine with `sine`) of a whole number of degrees in 16.16, truncated toward zero: base's binary-angle
// sine and cosine, within one unit of the reference's double-precision value (analysis note A-9 section 3.5).
static int32_t trig16(int32_t deg, bool sine) {
    uint32_t turn = us_base_turn_of_centideg(deg * 100);
    return sine ? us_base_sin(turn) : us_base_cos(turn);
}

void us_scene_shake_start(us_scene_shake_t *k, const us_op_shake_t *o, int32_t segment, uint32_t seed_add) {
    *k = (us_scene_shake_t){0};
    k->amp = (int32_t)(o->amplitude * 65536u);
    k->dir = (o->angle / 100) % 360;
    k->spread = o->spread / 100;
    k->unit = o->unit;
    k->seg_ticks = segment < 1 ? 1u : (uint32_t)segment;
    k->tick_us = o->tick == 0 ? 1000u : o->tick * 1000u;
    k->decay = o->decay;
    k->count = o->count;
    k->distance = o->distance;
    k->rng = o->seed + seed_add;
    k->depth = (o->flags & (uint32_t)US_SHAKE_FLAGS_DEPTH) != 0;
    k->on = 1;
}

void us_scene_shake_apply(const us_scene_shake_t *k, int32_t *x, int32_t *y, uint32_t *scale) {
    int64_t ox = (int64_t)k->off[0] * k->unit;
    int64_t oy = (int64_t)k->off[1] * k->unit;
    if (!k->depth || k->distance == 0 || *scale == 0) {
        *x = (int32_t)(*x + ox);
        *y = (int32_t)(*y + oy);
        return;
    }
    const int64_t one = US_SCENE_ONE;
    int64_t d = (int64_t)k->distance * one;
    int64_t s0 = *scale;
    int64_t z0 = s0 >= one ? (int64_t)k->distance * (one - s0) : (int64_t)k->distance * (one * one / s0 - one);
    int64_t z = z0 + (int64_t)k->off[2] * one;
    int64_t s1 = z < 0 ? (d - z) * one / d : d * one / (d + z);
    s1 = s1 < 1 ? 1 : s1;
    const int64_t cx = US_SCENE_CANVAS_W_PX / 2;
    const int64_t cy = US_SCENE_CANVAS_H_PX / 2;
    *x = (int32_t)(cx + ((int64_t)*x - cx) * s1 / s0 + ox * s1 / one);
    *y = (int32_t)(cy + ((int64_t)*y - cy) * s1 / s0 + oy * s1 / one);
    *scale = (uint32_t)s1;
}

void us_scene_shake_settle(us_scene_shake_t *k, uint32_t settle_ms, bool gated) {
    if (!k->on) {
        return;
    }
    uint32_t tick_ms = k->tick_us / 1000u;
    k->settle_n = gated || tick_ms == 0 ? 0 : settle_ms / tick_ms;
    k->settle_k = 0;
    k->settling = 1;
    if (gated) {
        *k = (us_scene_shake_t){0}; // skip mode and the effect gate settle at once
    }
}

// The first tick of a segment: the shake ends when its segments have run; else the new direction and end
// point, and the amplitude's decay (the shake ends when its whole part is zero). False when it ended.
static bool shake_segment(us_scene_shake_t *k) {
    if (k->count != 0 && k->segs == k->count) {
        return false;
    }
    int32_t n = 2 * k->spread + 1;
    int32_t r = (int32_t)rng_below(&k->rng, n < 1 ? 1u : (uint32_t)n);
    k->dir = ((k->dir + 180 + r - k->spread) % 360 + 360) % 360;
    int32_t whole = k->amp / 65536; // the amplitude's whole part (never negative)
    bool last = k->count != 0 && k->segs + 1 == k->count;
    for (uint32_t i = 0; i < 3; i++) {
        k->p[i] = k->q[i];
        k->q[i] = 0;
    }
    if (!last) {
        k->q[0] = (int32_t)us_scene_floor_div((int64_t)whole * trig16(k->dir, false), 65536);
        k->q[1] = (int32_t)us_scene_floor_div((int64_t)whole * trig16(k->dir, true), 65536);
        if (k->depth) {
            k->q[2] = (k->segs % 2 == 0) ? (int32_t)us_scene_floor_div(-(int64_t)k->amp, 65536) : whole;
        }
    }
    k->amp = (int32_t)us_scene_floor_div((int64_t)k->amp * (100 - (int64_t)k->decay), 100);
    k->segs++;
    k->k = 0;
    return k->amp / 65536 != 0;
}

// One tick: a segment starts when the last one's ticks are done; each axis moves to its share of the segment;
// a settling shake scales the offset down and ends at rest.
static void shake_tick(us_scene_shake_t *k) {
    if ((k->segs == 0 || k->k >= k->seg_ticks) && !shake_segment(k)) {
        *k = (us_scene_shake_t){0};
        return;
    }
    k->k++;
    int32_t e = 256;
    if (k->settling) {
        k->settle_k++;
        e = k->settle_n == 0 ? 0 : 256 - (int32_t)(256u * k->settle_k / k->settle_n);
        if (e <= 0) {
            *k = (us_scene_shake_t){0};
            return;
        }
    }
    for (uint32_t i = 0; i < 3; i++) {
        int64_t d = (int64_t)k->q[i] - k->p[i];
        int32_t v = k->p[i] + (int32_t)(d * k->k / (int64_t)k->seg_ticks);
        k->off[i] = (int32_t)us_scene_floor_div((int64_t)v * e, 256);
    }
}

void us_scene_shake_ticks(us_scene_shake_t *k, uint64_t ticks) {
    for (uint64_t i = 0; i < ticks && i < TICKS_MAX && k->on; i++) {
        shake_tick(k);
    }
}

uint64_t us_scene_ticks_due(uint32_t tick_us, uint64_t prev, uint64_t now) {
    if (tick_us == 0 || now <= prev) {
        return 0;
    }
    return now / tick_us - prev / tick_us;
}

void us_scene_sway_start(us_scene_sway_t *w, const us_op_sway_t *o, bool gated) {
    if (!w->on) {
        w->amp = 0; // from rest: amplitude and speed zero, the phase kept
        w->speed = 0;
    }
    w->amp0 = w->amp;
    w->speed0 = w->speed;
    w->amp1 = (int32_t)o->amplitude;
    w->speed1 = (int32_t)o->speed;
    w->period = o->period < 1 ? 1u : o->period;
    w->tick_us = o->tick == 0 ? 1000u : o->tick * 1000u;
    w->unit = o->unit;
    uint32_t ramp = gated ? 0 : o->ramp;
    uint32_t tick_ms = w->tick_us / 1000u;
    w->n = tick_ms == 0 || ramp / tick_ms < 1 ? 1u : ramp / tick_ms;
    w->k = 0;
    w->on = 1;
}

// One tick of a sway: the ramp's step, then the phase advances by the speed; a finished ramp to a zero
// amplitude or speed ends the sway.
static void sway_tick(us_scene_sway_t *w) {
    if (w->k < w->n) {
        w->k++;
        w->amp = w->amp0 + (int32_t)(((int64_t)w->amp1 - w->amp0) * w->k / (int64_t)w->n);
        w->speed = w->speed0 + (int32_t)(((int64_t)w->speed1 - w->speed0) * w->k / (int64_t)w->n);
    }
    uint64_t period = (uint64_t)w->period * 65536u;
    int64_t ph = ((int64_t)w->phase + w->speed) % (int64_t)period;
    w->phase = (uint32_t)(ph < 0 ? ph + (int64_t)period : ph);
    if (w->k >= w->n && (w->amp == 0 || w->speed == 0)) {
        w->on = 0;
    }
}

void us_scene_sway_ticks(us_scene_sway_t *w, uint64_t ticks) {
    for (uint64_t i = 0; i < ticks && i < TICKS_MAX && w->on; i++) {
        sway_tick(w);
    }
}

void us_scene_quake_start(us_scene_quake_t *q, const us_op_quake_t *o, uint64_t now_us, bool gated) {
    *q = (us_scene_quake_t){0};
    if (gated || o->cycles == 0) {
        return; // skip mode and the effect gate: no quake
    }
    q->start_us = now_us;
    q->step_us = o->step * 1000u;
    q->amp = (int32_t)o->amplitude;
    q->frames = o->frames < 1 ? 1u : o->frames;
    q->cycles = o->cycles;
    q->decay = o->decay;
    q->rng = o->seed;
    q->unit = o->unit;
    q->pattern = (uint8_t)o->pattern;
    q->on = 1;
}

// A corner of the corner path for cycle `c`: each coordinate the mean of eight draws below A + 1, signed by
// the cycle's quadrant (QUAKE's doc).
static void quake_corner(us_scene_quake_t *q, uint32_t c, int32_t out[2]) {
    for (uint32_t axis = 0; axis < 2; axis++) {
        int64_t sum = 0;
        for (uint32_t i = 0; i < 8; i++) {
            uint32_t hi = rng_next(&q->rng);
            uint32_t v = (hi << 15u) | rng_next(&q->rng);
            sum += q->amp <= 0 ? 0 : (int64_t)(v % ((uint32_t)q->amp + 1u));
        }
        int32_t m = (int32_t)(sum / 8);
        bool neg = axis == 0 ? (c % 4 == 1 || c % 4 == 3) : (c % 4 >= 2);
        out[axis] = neg ? -m : m;
    }
}

// One quake step: a cycle's first step sets the stride and the corner; the phase moves and reflects; the
// corner path advances; a cycle's last step decays the amplitude, and the last cycle ends the quake.
static void quake_step(us_scene_quake_t *q) {
    uint32_t i = q->steps % q->frames;
    if (i == 0) {
        q->stride = (int32_t)us_scene_floor_div(4 * (int64_t)q->amp, (int64_t)q->frames);
        q->f = 0;
        if (q->pattern == US_QUAKE_CORNER) {
            q->corner_s[0] = q->corner_e[0];
            q->corner_s[1] = q->corner_e[1];
            quake_corner(q, q->cycle, q->corner_e);
        }
    }
    q->f += q->stride;
    if (q->f > q->amp || q->f < -q->amp) {
        q->stride = -q->stride;
    }
    if (q->f > q->amp) {
        q->f = 2 * q->amp - q->f;
    }
    if (q->f < -q->amp) {
        q->f = -q->f - 2 * q->amp;
    }
    int64_t n = (int64_t)i + 1;
    switch (q->pattern) {
    case US_QUAKE_HORIZONTAL:
        q->off[0] = q->f;
        q->off[1] = 0;
        break;
    case US_QUAKE_VERTICAL:
        q->off[0] = 0;
        q->off[1] = q->f;
        break;
    case US_QUAKE_DIAGONAL:
        q->off[0] = q->f;
        q->off[1] = q->f;
        break;
    default:
        for (uint32_t a = 0; a < 2; a++) {
            int64_t d = (int64_t)q->corner_e[a] - q->corner_s[a];
            q->off[a] = q->corner_s[a] + (int32_t)(d * n / (int64_t)q->frames);
        }
        break;
    }
    q->steps++;
    if (i + 1 == q->frames) {
        q->amp = (int32_t)us_scene_floor_div((100 - (int64_t)q->decay) * q->amp, 100);
        q->cycle++;
    }
}

void us_scene_quake_steps(us_scene_quake_t *q, uint64_t t) {
    if (!q->on || t < q->start_us) {
        return;
    }
    uint64_t total = (uint64_t)q->frames * q->cycles;
    uint64_t due = q->step_us == 0 ? total + 1 : (t - q->start_us) / q->step_us + 1;
    while (q->on && q->steps < due) {
        if (q->steps == total) {
            *q = (us_scene_quake_t){0}; // after its cycles the screen is undisplaced, at the step after the last
            return;
        }
        quake_step(q);
    }
}

uint64_t us_scene_quake_until(const us_scene_quake_t *q) {
    if (!q->on) {
        return 0;
    }
    return q->start_us + (uint64_t)q->frames * q->cycles * q->step_us;
}

void us_scene_motion_pass(us_scene_t *s, uint64_t now_us) {
    uint64_t prev = s->pass_us;
    for (uint32_t i = 0; i < US_LIMIT_OBJECTS; i++) {
        us_scene_obj_t *o = &s->obj[i];
        if (o->shake.on) {
            us_scene_shake_ticks(&o->shake, us_scene_ticks_due(o->shake.tick_us, prev, now_us));
        }
        if (o->sway.on) {
            us_scene_sway_ticks(&o->sway, us_scene_ticks_due(o->sway.tick_us, prev, now_us));
        }
    }
    us_scene_shake_t *const layers[2] = {&s->bg.shake, &s->window.shake};
    for (uint32_t i = 0; i < 2; i++) {
        if (layers[i]->on) {
            us_scene_shake_ticks(layers[i], us_scene_ticks_due(layers[i]->tick_us, prev, now_us));
        }
    }
    us_scene_quake_steps(&s->quake, now_us);
    s->pass_us = now_us > prev ? now_us : prev;
}
