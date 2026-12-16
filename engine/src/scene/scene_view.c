// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// What `render` reads: every element of the scene evaluated at the scene time (render.md section 2): objects
// with their shake (a depth shake projected about the canvas centre, ADR-0019's exception), sway, cross-fade,
// outgoing layer, scroll and flipbook frame; the background pictures with their frame sequence; the scene band;
// the camera; the effect layers; the quake; the window band; the transition's progress (render.md section 3.1).
// Behaviour: the bytecode spec's op docs (observed, no code).

#include <stddef.h>

#include "base/base.h"
#include "scene/scene_int.h"

// The cross-fade effect on the object's picture, NULL when none runs.
static const us_scene_fx_t *picture_fx(const us_scene_obj_t *o) {
    for (uint32_t i = 0; i < US_SCENE_OBJ_FX; i++) {
        if (o->fx[i].kind == US_SCENE_FX_XFADE) {
            return &o->fx[i];
        }
    }
    return NULL;
}

// The outgoing layer's part of an object's view.
static void out_view(const us_scene_t *s, const us_scene_obj_t *o, uint64_t t, us_scene_obj_view_t *v) {
    const us_scene_out_t *w = &o->out;
    v->out_asset = w->asset;
    v->out_x = w->v[US_SCENE_X];
    v->out_y = w->v[US_SCENE_Y];
    v->out_scale = (uint32_t)w->v[US_SCENE_SCALE];
    v->out_angle = w->v[US_SCENE_ANGLE];
    v->out_opacity = (uint32_t)us_base_lerp(w->v[US_SCENE_OPACITY], 0, us_scene_eased(s, 0, w->start_us, w->dur_us, t));
    v->out_origin_x = w->origin_x;
    v->out_origin_y = w->origin_y;
    v->out_key = w->key;
    v->out_blend = w->blend;
    if (o->shake_out && o->shake.on) {
        us_scene_shake_apply(&o->shake, &v->out_x, &v->out_y, &v->out_scale);
    }
    v->out_sway_phase = o->sway_out ? o->sway.phase : w->sway_phase;
    v->out_sway_amp = o->sway_out ? o->sway.amp : w->sway_amp;
}

void us_scene_obj_view(const us_scene_t *s, uint32_t idx, us_scene_obj_view_t *v) {
    *v = (us_scene_obj_view_t){0};
    if (idx >= US_LIMIT_OBJECTS) {
        return;
    }
    const us_scene_obj_t *o = &s->obj[idx];
    uint64_t t = s->now_us;
    v->asset = o->asset;
    v->x = us_scene_obj_value(s, o, US_SCENE_X, t);
    v->y = us_scene_obj_value(s, o, US_SCENE_Y, t);
    v->scale = (uint32_t)us_scene_obj_value(s, o, US_SCENE_SCALE, t);
    v->angle = us_scene_obj_value(s, o, US_SCENE_ANGLE, t);
    v->opacity = (uint32_t)us_scene_obj_value(s, o, US_SCENE_OPACITY, t);
    v->origin_x = o->origin_x;
    v->origin_y = o->origin_y;
    v->key = o->key;
    v->blend = o->blend;
    v->mask = o->mask;
    const us_scene_fx_t *x = picture_fx(o);
    v->xfade_progress = US_SCENE_ONE;
    if (x != NULL && x->old_asset != 0) {
        v->xfade_asset = x->old_asset;
        v->xfade_origin_x = x->old_origin_x;
        v->xfade_origin_y = x->old_origin_y;
        v->xfade_progress = us_scene_eased(s, 0, x->start_us, x->dur_us, t);
    }
    v->scroll = o->scrolling && t > o->scroll_start_us
                    ? (int32_t)(o->scroll_base + (int64_t)o->scroll_speed * (int64_t)(t - o->scroll_start_us) / 1000000)
                    : o->scroll_base;
    if (o->flip_frames != 0 && o->flip_interval_us != 0 && t > o->flip_start_us) {
        v->frame = (uint32_t)(((t - o->flip_start_us) / o->flip_interval_us) % o->flip_frames);
    }
    if (o->sway.on && !o->sway_out) {
        v->sway_phase = o->sway.phase;
        v->sway_amp = o->sway.amp;
    }
    v->sway_period = o->sway.period;
    v->sway_unit = o->sway.unit;
    if (o->shake.on && !o->shake_out) {
        us_scene_shake_apply(&o->shake, &v->x, &v->y, &v->scale);
    }
    if (o->out.asset != 0) {
        out_view(s, o, t, v);
    }
}

// The frame of a frame sequence at `t`: frame k falls due at its anchor plus floor(k * 1000 / fps) ms (BG_SEQ's
// doc), looping; frozen where its snapshot stopped it.
static uint32_t seq_frame(const us_scene_pic_t *p, uint64_t t) {
    if (p->seq_frames == 0 || p->seq_fps == 0) {
        return 0;
    }
    uint64_t at = t < p->seq_end_us ? t : p->seq_end_us;
    if (at <= p->seq_anchor_us) {
        return 0;
    }
    uint64_t ms = (at - p->seq_anchor_us) / 1000u;
    uint64_t k = ((ms + 1) * p->seq_fps + 999u) / 1000u - 1u; // the last k with floor(k * 1000 / fps) <= ms
    return (uint32_t)(k % p->seq_frames);
}

uint32_t us_scene_bg_view(const us_scene_t *s, bool prev, us_scene_layer_view_t *v) {
    *v = (us_scene_layer_view_t){0};
    const us_scene_pic_t *p = prev ? &s->bg.prev : &s->bg.cur;
    uint64_t t = s->now_us;
    v->asset = p->asset;
    us_scene_layer_eval(s, &p->layer, t, v);
    v->frame = seq_frame(p, t);
    if (!prev && s->bg.shake.on) {
        v->shake_x = s->bg.shake.off[0] * s->bg.shake.unit;
        v->shake_y = s->bg.shake.off[1] * s->bg.shake.unit;
    }
    if (s->bg.kind == 0) {
        return US_SCENE_ONE;
    }
    return us_scene_eased(s, s->bg.change.curve, s->bg.change.start_us, s->bg.change.dur_us, t);
}

void us_scene_band_view(const us_scene_t *s, us_scene_layer_view_t *v) {
    *v = (us_scene_layer_view_t){0};
    us_scene_layer_eval(s, &s->band, s->now_us, v);
}

void us_scene_camera_view(const us_scene_t *s, int32_t *y, uint32_t *scale) {
    *y = us_scene_tween_at(s, &s->camera[0], s->now_us);
    *scale = (uint32_t)us_scene_tween_at(s, &s->camera[1], s->now_us);
}

uint32_t us_scene_effect_view(const us_scene_t *s, uint32_t target, bool *shown, const uint32_t **params) {
    const us_scene_layer_fx_t *e = us_scene_effect_c(s, target);
    *shown = e != NULL && e->shown;
    if (params != NULL) {
        *params = e != NULL ? e->p : NULL;
    }
    return *shown ? (uint32_t)us_scene_tween_at(s, &e->level, s->now_us) : 0;
}

void us_scene_quake_view(const us_scene_t *s, int32_t *x, int32_t *y) {
    const us_scene_quake_t *q = &s->quake;
    *x = q->on ? (int32_t)us_scene_floor_div(q->off[0], 4096) * q->unit : 0; // whole units, rounded down
    *y = q->on ? (int32_t)us_scene_floor_div(q->off[1], 4096) * q->unit : 0;
}

uint32_t us_scene_window_view(const us_scene_t *s, int32_t *shake_x, int32_t *shake_y) {
    const us_scene_window_t *w = &s->window;
    *shake_x = w->shake.on ? w->shake.off[0] * w->shake.unit : 0;
    *shake_y = w->shake.on ? w->shake.off[1] * w->shake.unit : 0;
    return w->shown ? (uint32_t)us_scene_tween_at(s, &w->level, s->now_us) : 0;
}

void us_scene_transition_view(const us_scene_t *s, us_scene_transition_view_t *v) {
    *v = (us_scene_transition_view_t){0};
    const us_scene_transition_t *tr = &s->tr;
    if (tr->state == US_SCENE_TR_NONE) {
        return;
    }
    uint64_t t = s->now_us;
    v->kind = tr->kind;
    v->mode = tr->mode;
    v->mask = tr->mask;
    v->soft = tr->soft;
    v->snapshot_due = tr->state == US_SCENE_TR_PENDING;
    v->snapshot_used = tr->state == US_SCENE_TR_RUNNING;
    v->half = 1;
    bool halves = tr->kind == US_OP_COMMIT_MOVE && tr->mode != US_MOVE_SLIDE_H;
    uint64_t second = tr->start_us + tr->half_us + tr->hold_us;
    if (!halves || t < tr->start_us + tr->half_us) {
        v->progress = us_scene_eased(s, tr->curve, tr->start_us, tr->half_us, t);
        v->scale = us_scene_scale_lerp((int32_t)US_SCENE_ONE, (int32_t)tr->scale, v->progress, true);
    } else if (t < second) {
        v->half = 2; // the turn's frame holds
        v->progress = US_SCENE_ONE;
        v->scale = tr->scale;
    } else {
        v->half = 3; // the progress runs backward: the new scene's scale comes back from the turn's
        v->progress = us_scene_eased(s, tr->curve, second, tr->half_us, t);
        // the scale runs the curve backward: at elapsed e it is the first half's at half_us - e, 1 from the end
        uint64_t back = t > second ? t - second : 0;
        uint32_t f = back >= tr->half_us ? 0 : us_scene_eased(s, tr->curve, 0, tr->half_us, tr->half_us - back);
        v->scale = us_scene_scale_lerp((int32_t)US_SCENE_ONE, (int32_t)tr->scale, f, true);
    }
    if (tr->mode != US_MOVE_ZOOM_THROUGH || tr->kind != US_OP_COMMIT_MOVE) {
        v->scale = US_SCENE_ONE;
    }
}
