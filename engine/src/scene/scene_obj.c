// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Objects (render.md section 2, ADR-0043): OBJ_SET with its outgoing layer and in-place cross-fade, OBJ_TWEEN,
// OBJ_XFADE, OBJ_REMOVE, OBJ_TRACK, OBJ_SCROLL, OBJ_MASK; the per-property forced ends of render.md section
// 3.2; the motions an op's `stop` ends; the end of effects, the free; and an object's view at a time.
// Behaviour: the bytecode spec's object op docs and analysis note A-8 (observed, no code).

#include <stddef.h>

#include "base/base.h"
#include "gen/us_formats.h"
#include "scene/scene_int.h"

// The size of a track asset's header and of one keyframe (formats.toml [asset.track], its item).
#define TRACK_HEAD 8u
#define TRACK_ITEM 28u

// The effect kinds that are motions an op's `stop` ends (OBJ_SET's doc: a fade, tween, track or removal fade).
static bool is_motion(uint32_t kind) {
    return kind == US_SCENE_FX_SET || kind == US_SCENE_FX_TWEEN || kind == US_SCENE_FX_TRACK ||
           kind == US_SCENE_FX_REMOVE;
}

void us_scene_obj_reset(us_scene_obj_t *o) {
    *o = (us_scene_obj_t){0};
    o->v[US_SCENE_SCALE] = (int32_t)US_SCENE_ONE;
    o->v[US_SCENE_OPACITY] = (int32_t)US_SCENE_LEVEL_FULL;
}

static void track_head(const us_scene_fx_t *fx, us_asset_track_t *h) {
    us_asset_track_read(fx->track, h);
}

// Keyframe `i` of a track, the last one for an index beyond it (OBJ_TRACK checked that the keyframes fit).
static void track_item(const us_scene_fx_t *fx, uint32_t i, us_asset_track_item_t *it) {
    us_asset_track_t h;
    track_head(fx, &h);
    if (h.count == 0) {
        *it = (us_asset_track_item_t){0};
        return;
    }
    uint32_t k = i < h.count ? i : (uint32_t)h.count - 1u;
    us_asset_track_item_read(fx->track + TRACK_HEAD + (size_t)k * TRACK_ITEM, it);
}

static int32_t item_value(const us_asset_track_item_t *it, uint32_t p) {
    switch (p) {
    case US_SCENE_X:
        return it->x;
    case US_SCENE_Y:
        return it->y;
    case US_SCENE_SCALE:
        return (int32_t)it->scale;
    case US_SCENE_ANGLE:
        return it->angle;
    default:
        return (int32_t)it->opacity;
    }
}

// A track's elapsed time at `t`, a looping one folded into its loop (OBJ_TRACK's doc: after the last keyframe it
// continues at the loop keyframe, the period being the interval from the loop keyframe's time to the last's).
static uint64_t track_time(const us_scene_fx_t *fx, const us_asset_track_t *h, uint64_t t) {
    uint64_t e = t > fx->start_us ? t - fx->start_us : 0;
    us_asset_track_item_t last;
    us_asset_track_item_t first;
    track_item(fx, UINT32_MAX, &last);
    uint64_t end = (uint64_t)last.time_ms * 1000u;
    if ((h->style & US_SCENE_TRACK_LOOP) != 0 && e > end) {
        track_item(fx, h->loop, &first);
        uint64_t from = (uint64_t)first.time_ms * 1000u;
        if (end > from) {
            e = from + (e - from) % (end - from);
        }
    }
    return e;
}

// A track's value of property `p` at `t`: the keyframes' segment through the curve of the keyframe it reaches
// (each keyframe a tween to its values), held before the first and after the last.
static int32_t track_value(const us_scene_t *s, const us_scene_fx_t *fx, uint32_t p, uint64_t t) {
    us_asset_track_t h;
    track_head(fx, &h);
    uint64_t e = track_time(fx, &h, t);
    us_asset_track_item_t a;
    us_asset_track_item_t b;
    track_item(fx, 0, &a);
    if (e <= (uint64_t)a.time_ms * 1000u || h.count == 1) {
        return item_value(&a, p);
    }
    for (uint32_t i = 1; i < h.count; i++) {
        track_item(fx, i, &b);
        uint64_t tb = (uint64_t)b.time_ms * 1000u;
        if (e < tb) {
            uint64_t ta = (uint64_t)a.time_ms * 1000u;
            uint32_t f = us_scene_eased(s, b.curve, ta, (uint32_t)(tb - ta), e);
            return us_base_lerp(item_value(&a, p), item_value(&b, p), f);
        }
        a = b;
    }
    return item_value(&a, p);
}

// Whether a track loops (it then never ends by itself).
static bool track_loops(const us_scene_fx_t *fx) {
    us_asset_track_t h;
    track_head(fx, &h);
    return (h.style & US_SCENE_TRACK_LOOP) != 0;
}

// The end time of an effect, US_SCENE_END_OPEN for a looping track.
static uint64_t fx_until(const us_scene_fx_t *fx) {
    if (fx->kind == US_SCENE_FX_TRACK) {
        if (track_loops(fx)) {
            return US_SCENE_END_OPEN;
        }
        us_asset_track_t h;
        us_asset_track_item_t last;
        track_head(fx, &h);
        track_item(fx, UINT32_MAX, &last);
        return fx->start_us + (uint64_t)last.time_ms * 1000u;
    }
    return fx->start_us + fx->dur_us;
}

static int32_t fx_value(const us_scene_t *s, const us_scene_fx_t *fx, uint32_t p, uint64_t t) {
    if (fx->kind == US_SCENE_FX_TRACK) {
        return track_value(s, fx, p, t);
    }
    uint32_t curve = p == US_SCENE_ANGLE ? fx->curve_rot : fx->curve_move;
    return us_base_lerp(fx->from[p], fx->to[p], us_scene_eased(s, curve, fx->start_us, fx->dur_us, t));
}

int32_t us_scene_obj_value(const us_scene_t *s, const us_scene_obj_t *o, uint32_t p, uint64_t t) {
    for (uint32_t i = 0; i < US_SCENE_OBJ_FX; i++) {
        const us_scene_fx_t *fx = &o->fx[i];
        if (fx->kind != US_SCENE_FX_NONE && (fx->props & (1u << p)) != 0) {
            return fx_value(s, fx, p, t);
        }
    }
    return o->v[p];
}

// The scroll offset at `t`, px.
static int32_t scroll_at(const us_scene_obj_t *o, uint64_t t) {
    if (!o->scrolling || t <= o->scroll_start_us) {
        return o->scroll_base;
    }
    int64_t d = (int64_t)o->scroll_speed * (int64_t)(t - o->scroll_start_us) / 1000000;
    return (int32_t)((int64_t)o->scroll_base + d);
}

// Frees the outgoing layer; the object's shake and sway end with it (the game's procedure stops the slot's
// controllers as it deletes the old sprite, render.md section 2).
static void out_free(us_scene_obj_t *o) {
    if (o->out.asset == 0) {
        return;
    }
    o->out = (us_scene_out_t){0};
    o->shake = (us_scene_shake_t){0};
    o->sway.on = 0;
    o->shake_out = 0;
    o->sway_out = 0;
}

// Closes one effect at its end state: its values become the base (a looping track's at `now_us`); a removal
// holds its object for its record. True when it was a removal that frees its object.
static bool fx_close(us_scene_t *s, uint32_t idx, us_scene_fx_t *fx, uint64_t now_us) {
    us_scene_obj_t *o = &s->obj[idx];
    for (uint32_t p = 0; p < US_SCENE_PROPS; p++) {
        if ((fx->props & (1u << p)) == 0) {
            continue;
        }
        bool at_end = fx->kind != US_SCENE_FX_TRACK || !track_loops(fx);
        o->v[p] = fx_value(s, fx, p, at_end ? fx_until(fx) : now_us);
    }
    bool removal = fx->kind == US_SCENE_FX_REMOVE;
    bool hold = fx->old_asset != 0;
    *fx = (us_scene_fx_t){0};
    if (removal && hold) {
        o->hold = 1;
    }
    return removal && !hold;
}

// Frees an object: its picture, mask and outgoing layer go; its effects stop where they are, every value keeping
// its last one (OBJ_REMOVE's doc); its shake, sway, scroll and flipbook end.
static void obj_free(us_scene_t *s, uint32_t idx, uint64_t now_us) {
    us_scene_obj_t *o = &s->obj[idx];
    o->asset = 0;
    for (uint32_t i = 0; i < US_SCENE_OBJ_FX; i++) {
        us_scene_fx_t *fx = &o->fx[i];
        for (uint32_t p = 0; p < US_SCENE_PROPS && fx->kind != US_SCENE_FX_NONE; p++) {
            o->v[p] = (fx->props & (1u << p)) != 0 ? fx_value(s, fx, p, now_us) : o->v[p];
        }
        *fx = (us_scene_fx_t){0};
    }
    out_free(o);
    o->mask = 0;
    o->hold = 0;
    o->shake = (us_scene_shake_t){0};
    o->sway.on = 0;
    o->scroll_base = scroll_at(o, now_us);
    o->scrolling = 0;
    o->flip_frames = 0;
}

// Ends one effect at its end state; a removal's end frees its object (or holds it for its record).
static void fx_end(us_scene_t *s, uint32_t idx, us_scene_fx_t *fx, uint64_t now_us) {
    if (fx_close(s, idx, fx, now_us)) {
        obj_free(s, idx, now_us);
    }
}

void us_scene_obj_end(us_scene_t *s, uint32_t idx, uint32_t props, uint64_t now_us) {
    us_scene_obj_t *o = &s->obj[idx];
    for (uint32_t i = 0; i < US_SCENE_OBJ_FX; i++) {
        if (o->fx[i].kind != US_SCENE_FX_NONE && (o->fx[i].props & props) != 0) {
            fx_end(s, idx, &o->fx[i], now_us);
        }
    }
    if ((props & US_SCENE_PROP_PICTURE) != 0) {
        out_free(o);
    }
}

void us_scene_obj_free(us_scene_t *s, uint32_t idx, uint64_t now_us) {
    if (idx < US_LIMIT_OBJECTS) {
        obj_free(s, idx, now_us);
    }
}

// A free effect slot of object `o`; running effects drive disjoint properties, so one is always free once the
// new effect's conflicts have ended (US_SCENE_OBJ_FX).
static us_scene_fx_t *fx_slot(us_scene_obj_t *o) {
    for (uint32_t i = 0; i < US_SCENE_OBJ_FX; i++) {
        if (o->fx[i].kind == US_SCENE_FX_NONE) {
            return &o->fx[i];
        }
    }
    return &o->fx[0];
}

// Starts an effect of `kind` on object `o` driving `props` over `dur_us` from `now_us`, from the object's base
// values to themselves (the caller sets what changes).
static us_scene_fx_t *fx_start(us_scene_obj_t *o, uint32_t kind, uint32_t props, uint64_t now_us, uint32_t dur_us) {
    us_scene_fx_t *fx = fx_slot(o);
    *fx = (us_scene_fx_t){0};
    fx->kind = (uint8_t)kind;
    fx->props = (uint8_t)props;
    fx->start_us = now_us;
    fx->dur_us = dur_us;
    for (uint32_t p = 0; p < US_SCENE_PROPS; p++) {
        fx->from[p] = o->v[p];
        fx->to[p] = o->v[p];
    }
    return fx;
}

// The motions an immediate op's `stop` ends before the op applies (OBJ_SET's doc, render.md section 3.2).
static void obj_stop(us_scene_t *s, uint32_t idx, uint64_t now_us) {
    us_scene_obj_t *o = &s->obj[idx];
    for (uint32_t i = 0; i < US_SCENE_OBJ_FX; i++) {
        if (is_motion(o->fx[i].kind)) {
            fx_end(s, idx, &o->fx[i], now_us);
        }
    }
    if (o->scrolling) {
        o->scroll_base = scroll_at(o, now_us);
        o->scrolling = 0;
    }
}

// OBJ_SET's picture change on an object that shows one, with fade_out_shown: the shown picture becomes the
// outgoing layer, fading out over `dur`; the running shake and sway stay on it.
static void obj_set_outgoing(us_scene_obj_t *o, uint64_t now_us, uint32_t dur) {
    o->out = (us_scene_out_t){0};
    o->out.asset = o->asset;
    for (uint32_t p = 0; p < US_SCENE_PROPS; p++) {
        o->out.v[p] = o->v[p];
    }
    o->out.origin_x = o->origin_x;
    o->out.origin_y = o->origin_y;
    o->out.key = o->key;
    o->out.blend = o->blend;
    o->out.start_us = now_us;
    o->out.dur_us = dur;
    o->shake_out = o->shake.on;
    o->sway_out = o->sway.on;
    if (dur == 0) {
        out_free(o); // with no time it is gone at once
    }
}

static void obj_set(us_scene_t *s, uint32_t idx, const us_op_obj_set_t *op, uint64_t now_us, bool gated) {
    us_scene_obj_t *o = &s->obj[idx];
    uint32_t dur = us_scene_dur(op->fade, gated);
    us_scene_obj_end(s, idx, US_SCENE_PROPS_ALL, now_us); // OBJ_SET drives every property and the picture
    bool shows = o->asset != 0;
    bool xfade = shows && (op->flags & (uint32_t)US_OBJ_FLAGS_XFADE_SHOWN) != 0 && dur > 0;
    if (shows && (op->flags & (uint32_t)US_OBJ_FLAGS_FADE_OUT_SHOWN) != 0) {
        obj_set_outgoing(o, now_us, dur);
    }
    uint32_t old_asset = o->asset;
    int32_t old_ox = o->origin_x;
    int32_t old_oy = o->origin_y;
    int32_t old_opacity = o->v[US_SCENE_OPACITY];
    const int32_t v[US_SCENE_PROPS] = {op->x, op->y, (int32_t)op->scale, op->angle, (int32_t)op->opacity};
    for (uint32_t p = 0; p < US_SCENE_PROPS; p++) {
        o->v[p] = v[p];
    }
    o->asset = op->asset;
    o->origin_x = op->origin_x;
    o->origin_y = op->origin_y;
    o->key = op->key;
    o->blend = (uint8_t)op->blend;
    o->mask = 0;
    o->flip_frames = 0;
    o->hold = 0;
    if (dur == 0) {
        return;
    }
    // the effect drives what changes over time, the opacity (and the picture of a cross-fade); the other
    // properties took the op's values at once, so a tween of them in the same batch leaves it running (render.md
    // section 3.2; analysis note A-19 section 3.7)
    uint32_t props = (uint32_t)US_TWEEN_PROPS_OPACITY | (xfade ? US_SCENE_PROP_PICTURE : 0u);
    us_scene_fx_t *fx = fx_start(o, xfade ? US_SCENE_FX_XFADE : US_SCENE_FX_SET, props, now_us, dur);
    fx->from[US_SCENE_OPACITY] = xfade ? old_opacity : 0;
    if (xfade) {
        fx->old_asset = old_asset;
        fx->old_origin_x = old_ox;
        fx->old_origin_y = old_oy;
    }
}

static us_err_t obj_tween(us_scene_t *s, uint32_t idx, const us_op_obj_tween_t *op, uint64_t now_us, bool gated,
                          const us_scene_facts_t *facts) {
    bool ok = false;
    int32_t ms = us_scene_val(op->time, facts, &ok);
    if (!ok || !us_scene_curve_ok(s, op->curve_move) || !us_scene_curve_ok(s, op->curve_rot)) {
        return US_E_VM_BAD_OP;
    }
    us_scene_obj_t *o = &s->obj[idx];
    uint32_t props = op->props & US_SCENE_TWEEN_PROPS;
    uint32_t dur = ms <= 0 ? 0 : us_scene_dur((uint32_t)ms, gated);
    const int32_t v[US_SCENE_PROPS] = {op->x, op->y, (int32_t)op->scale, op->angle, (int32_t)op->opacity};
    us_scene_obj_end(s, idx, props, now_us);
    if (dur == 0 || o->asset == 0) { // no time, or nothing shown: the end state at once
        for (uint32_t p = 0; p < US_SCENE_PROPS; p++) {
            o->v[p] = (props & (1u << p)) != 0 ? v[p] : o->v[p];
        }
        return US_OK;
    }
    us_scene_fx_t *fx = fx_start(o, US_SCENE_FX_TWEEN, props, now_us, dur);
    for (uint32_t p = 0; p < US_SCENE_PROPS; p++) {
        fx->to[p] = (props & (1u << p)) != 0 ? v[p] : fx->to[p];
    }
    fx->curve_move = (uint8_t)op->curve_move;
    fx->curve_rot = (uint8_t)op->curve_rot;
    return US_OK;
}

static void obj_xfade(us_scene_t *s, uint32_t idx, const us_op_obj_xfade_t *op, uint64_t now_us, bool gated) {
    us_scene_obj_t *o = &s->obj[idx];
    uint32_t dur = us_scene_dur(op->time, gated);
    bool shows = o->asset != 0;
    if (!shows && (op->flags & (uint32_t)US_OBJ_FLAGS_ONLY_SHOWN) != 0) {
        return; // the original's picture change leaves an empty slot empty
    }
    uint32_t props = shows ? US_SCENE_PROP_PICTURE : (US_SCENE_PROP_PICTURE | (uint32_t)US_TWEEN_PROPS_OPACITY);
    us_scene_obj_end(s, idx, props, now_us);
    uint32_t old_asset = o->asset;
    int32_t old_ox = o->origin_x;
    int32_t old_oy = o->origin_y;
    o->asset = op->asset;
    o->origin_x = op->origin_x;
    o->origin_y = op->origin_y;
    if (dur == 0) {
        return;
    }
    us_scene_fx_t *fx = fx_start(o, US_SCENE_FX_XFADE, props, now_us, dur);
    if (shows) {
        fx->old_asset = old_asset;
        fx->old_origin_x = old_ox;
        fx->old_origin_y = old_oy;
    } else {
        fx->from[US_SCENE_OPACITY] = 0; // N fades in from transparent to the object's opacity
    }
}

static void obj_remove(us_scene_t *s, uint32_t idx, const us_op_obj_remove_t *op, uint64_t now_us, bool gated) {
    us_scene_obj_t *o = &s->obj[idx];
    if (o->asset == 0) {
        return; // it draws nothing
    }
    us_scene_obj_end(s, idx, (uint32_t)US_TWEEN_PROPS_OPACITY, now_us);
    if (o->asset == 0) {
        return;
    }
    us_scene_fx_t *fx =
        fx_start(o, US_SCENE_FX_REMOVE, (uint32_t)US_TWEEN_PROPS_OPACITY, now_us, us_scene_dur(op->fade, gated));
    fx->to[US_SCENE_OPACITY] = 0;
    fx->old_asset = op->free != 0; // held for its record after the fade (OBJ_REMOVE's doc)
    if (fx->dur_us == 0) {
        fx_end(s, idx, fx, now_us);
    }
}

// Checks a track asset: it fits its bytes, has a keyframe, its loop keyframe exists, and its curves do.
static bool track_ok(const us_scene_t *s, const us_scene_facts_t *f) {
    if (f == NULL || f->track == NULL || f->track_bytes < TRACK_HEAD) {
        return false;
    }
    us_asset_track_t h;
    us_asset_track_read(f->track, &h);
    if (h.count == 0 || TRACK_HEAD + (uint64_t)h.count * TRACK_ITEM > f->track_bytes ||
        ((h.style & US_SCENE_TRACK_LOOP) != 0 && h.loop >= h.count)) {
        return false;
    }
    for (uint32_t i = 0; i < h.count; i++) {
        us_asset_track_item_t it;
        us_asset_track_item_read(f->track + TRACK_HEAD + (size_t)i * TRACK_ITEM, &it);
        if (!us_scene_curve_ok(s, it.curve)) {
            return false;
        }
    }
    return true;
}

static us_err_t obj_track(us_scene_t *s, uint32_t idx, uint64_t now_us, bool gated, const us_scene_facts_t *f) {
    if (!track_ok(s, f)) {
        return US_E_VM_BAD_OP;
    }
    us_scene_obj_t *o = &s->obj[idx];
    us_asset_track_t h;
    us_asset_track_read(f->track, &h);
    uint32_t props = h.props & US_SCENE_TWEEN_PROPS;
    us_scene_obj_end(s, idx, props, now_us);
    us_scene_fx_t *fx = fx_start(o, US_SCENE_FX_TRACK, props, now_us, 0);
    fx->track = f->track;
    if (gated && (h.style & US_SCENE_TRACK_LOOP) == 0) {
        fx_end(s, idx, fx, now_us); // a duration gated to zero ends a track at its last keyframe (ADR-0019)
    }
    return US_OK;
}

us_err_t us_scene_obj_op(us_scene_t *s, const us_op_t *op, uint64_t now_us, bool gated, const us_scene_facts_t *f) {
    // every object op's first operand is its object; its `stop` (where it has one) ends the object's motions
    uint32_t idx = op->u.obj_set.obj;
    if (idx >= US_LIMIT_OBJECTS) {
        return US_E_VM_BAD_OP;
    }
    uint32_t stop = 0;
    switch ((uint32_t)op->code) {
    case US_OP_OBJ_SET:
        stop = (op->u.obj_set.flags & (uint32_t)US_OBJ_FLAGS_STAGED) == 0 ? op->u.obj_set.stop : 0;
        break;
    case US_OP_OBJ_TWEEN:
        stop = (op->u.obj_tween.flags & (uint32_t)US_OBJ_FLAGS_STAGED) == 0 ? op->u.obj_tween.stop : 0;
        break;
    case US_OP_OBJ_REMOVE:
        stop = (op->u.obj_remove.flags & (uint32_t)US_OBJ_FLAGS_STAGED) == 0 ? op->u.obj_remove.stop : 0;
        break;
    case US_OP_OBJ_TRACK:
        stop = (op->u.obj_track.flags & (uint32_t)US_OBJ_FLAGS_STAGED) == 0 ? op->u.obj_track.stop : 0;
        break;
    case US_OP_OBJ_SCROLL:
        stop = op->u.obj_scroll.stop;
        break;
    default:
        break;
    }
    if (stop != 0) {
        obj_stop(s, idx, now_us);
    }
    us_scene_obj_t *o = &s->obj[idx];
    switch ((uint32_t)op->code) {
    case US_OP_OBJ_SET:
        obj_set(s, idx, &op->u.obj_set, now_us, gated);
        return US_OK;
    case US_OP_OBJ_TWEEN:
        return obj_tween(s, idx, &op->u.obj_tween, now_us, gated, f);
    case US_OP_OBJ_XFADE:
        obj_xfade(s, idx, &op->u.obj_xfade, now_us, gated);
        return US_OK;
    case US_OP_OBJ_REMOVE:
        obj_remove(s, idx, &op->u.obj_remove, now_us, gated);
        return US_OK;
    case US_OP_OBJ_TRACK:
        return obj_track(s, idx, now_us, gated, f);
    case US_OP_OBJ_SCROLL:
        o->scroll_base = scroll_at(o, now_us);
        o->scroll_start_us = now_us;
        o->scroll_speed = op->u.obj_scroll.speed;
        o->scrolling = op->u.obj_scroll.speed != 0;
        return US_OK;
    case US_OP_OBJ_MASK:
        o->mask = op->u.obj_mask.mask;
        return US_OK;
    default:
        return US_E_VM_BAD_OP;
    }
}

void us_scene_obj_finish(us_scene_t *s, uint32_t idx, uint64_t now_us) {
    us_scene_obj_t *o = &s->obj[idx];
    uint32_t props = US_SCENE_PROPS_ALL;
    for (uint32_t i = 0; i < US_SCENE_OBJ_FX; i++) {
        if (o->fx[i].kind == US_SCENE_FX_TRACK && track_loops(&o->fx[i])) {
            props &= ~(uint32_t)o->fx[i].props; // a looping track runs on
        }
    }
    us_scene_obj_end(s, idx, props, now_us);
    out_free(o);
}

void us_scene_objs_retire(us_scene_t *s, uint64_t t) {
    for (uint32_t idx = 0; idx < US_LIMIT_OBJECTS; idx++) {
        us_scene_obj_t *o = &s->obj[idx];
        for (uint32_t i = 0; i < US_SCENE_OBJ_FX; i++) {
            us_scene_fx_t *fx = &o->fx[i];
            if (fx->kind != US_SCENE_FX_NONE && fx_until(fx) != US_SCENE_END_OPEN && t >= fx_until(fx)) {
                fx_end(s, idx, fx, t);
            }
        }
        if (o->out.asset != 0 && t >= o->out.start_us + o->out.dur_us) {
            out_free(o);
        }
    }
}

bool us_scene_obj_still(const us_scene_t *s, uint32_t idx, uint64_t t) {
    const us_scene_obj_t *o = &s->obj[idx];
    for (uint32_t i = 0; i < US_SCENE_OBJ_FX; i++) {
        if (o->fx[i].kind != US_SCENE_FX_NONE && t < fx_until(&o->fx[i])) {
            return false;
        }
    }
    if (o->out.asset != 0 && t < o->out.start_us + o->out.dur_us) {
        return false;
    }
    return o->shake.on == 0u && o->sway.on == 0u && o->scrolling == 0u && o->flip_frames == 0u;
}

bool us_scene_obj_busy(const us_scene_t *s, uint32_t idx, uint64_t t, uint64_t *until) {
    const us_scene_obj_t *o = &s->obj[idx];
    uint64_t end = 0;
    for (uint32_t i = 0; i < US_SCENE_OBJ_FX; i++) {
        if (o->fx[i].kind != US_SCENE_FX_NONE) {
            uint64_t u = fx_until(&o->fx[i]);
            end = u > end ? u : end;
        }
    }
    if (o->out.asset != 0) {
        uint64_t u = o->out.start_us + o->out.dur_us;
        end = u > end ? u : end;
    }
    if (o->hold || o->shake.on) {
        end = US_SCENE_END_OPEN;
    }
    *until = end;
    return end != 0 && t < end;
}

bool us_scene_obj_moving(const us_scene_t *s, uint32_t idx, uint64_t t, uint64_t *started_us) {
    *started_us = 0;
    if (idx >= US_LIMIT_OBJECTS) {
        return false;
    }
    const us_scene_obj_t *o = &s->obj[idx];
    bool moving = false;
    for (uint32_t i = 0; i < US_SCENE_OBJ_FX; i++) {
        const us_scene_fx_t *fx = &o->fx[i];
        if (is_motion(fx->kind) && t < fx_until(fx)) {
            moving = true;
            *started_us = fx->start_us > *started_us ? fx->start_us : *started_us;
        }
    }
    if (o->scrolling) {
        moving = true;
        *started_us = o->scroll_start_us > *started_us ? o->scroll_start_us : *started_us;
    }
    return moving || o->hold; // a removal's record counts as its object's motion until it ends
}

void us_scene_obj_flipbook(us_scene_t *s, uint32_t idx, uint64_t start_us, uint32_t frames, uint32_t interval_ms) {
    if (idx >= US_LIMIT_OBJECTS) {
        return;
    }
    us_scene_obj_t *o = &s->obj[idx];
    o->flip_start_us = start_us;
    o->flip_frames = (uint16_t)(frames > UINT16_MAX ? UINT16_MAX : frames);
    o->flip_interval_us = us_scene_dur(interval_ms, false);
}
