// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The scene's entry points: init, the op dispatcher, the staged batch and the commit protocol of render.md
// section 3.1 (frame k: the old state and the snapshot; frame k + 1: the batch, the camera included), the
// background changes and the conflicts between them, transitions and destination-alpha owners (render.md
// section 3.2, ADR-0086), the per-frame advance and the queries WAIT_FX needs.
// Behaviour: the bytecode spec's op docs, render.md sections 2-3 (observed, no code).

#include <stddef.h>

#include "gen/us_budget.h"
#include "scene/scene_int.h"

// An empty background (the clear colour shows): no picture, change, shake or rule mask; its layer at rest.
static void bg_clear(us_scene_t *s) {
    s->bg = (us_scene_bg_t){0};
    us_scene_layer_reset(&s->bg.cur.layer, 0, 0);
    s->bg.cur.seq_end_us = UINT64_MAX;
}

us_err_t us_scene_init(us_scene_t *s, const uint16_t *const *curves, uint32_t count) {
    // the scene lives in its arena (spec/modules.toml runtime.scene ram_bytes)
    _Static_assert(sizeof(us_scene_t) <= US_BUDGET_SCENE_BYTES, "the scene exceeds its arena");
    if (count > US_LIMIT_CURVES) {
        return US_E_VM_BAD_HEADER;
    }
    for (uint32_t i = 0; i < US_LIMIT_OBJECTS; i++) {
        us_scene_obj_reset(&s->obj[i]);
    }
    s->batch_count = 0;
    bg_clear(s);
    s->camera[0] = (us_scene_tween_t){0};
    s->camera[1] = (us_scene_tween_t){0};
    for (uint32_t i = 0; i < US_SCENE_EFFECTS; i++) {
        s->effect[i] = (us_scene_layer_fx_t){0};
    }
    s->quake = (us_scene_quake_t){0};
    s->window = (us_scene_window_t){0};
    s->tr = (us_scene_transition_t){0};
    for (uint32_t i = 0; i < US_LIMIT_CURVES; i++) {
        s->curves[i] = NULL;
    }
    s->now_us = 0;
    s->pass_us = 0;
    for (uint32_t i = 0; i < count; i++) {
        s->curves[i] = curves[i];
    }
    s->curve_count = count;
    s->pairs = NULL;
    s->variants = NULL;
    s->pair_count = 0;
    s->variant_count = 0;
    us_scene_layer_reset(&s->band, US_SCENE_CANVAS_W_PX / 2, US_SCENE_CANVAS_H_PX / 2);
    s->camera[1].to = (int32_t)US_SCENE_ONE;
    s->window.bar = 1; // set when a session starts (WINDOW_BAR's doc)
    return US_OK;
}

// ---- the staged batch --------------------------------------------------------------------------------------

// The staged flag of an op that has one (0x1 in every flag set that stages), or `always` for BG_SET.
static bool staged(const us_op_t *op) {
    switch ((uint32_t)op->code) {
    case US_OP_BG_SET:
        return true;
    case US_OP_OBJ_SET:
        return (op->u.obj_set.flags & (uint32_t)US_OBJ_FLAGS_STAGED) != 0;
    case US_OP_OBJ_TWEEN:
        return (op->u.obj_tween.flags & (uint32_t)US_OBJ_FLAGS_STAGED) != 0;
    case US_OP_OBJ_XFADE:
        return (op->u.obj_xfade.flags & (uint32_t)US_OBJ_FLAGS_STAGED) != 0;
    case US_OP_OBJ_REMOVE:
        return (op->u.obj_remove.flags & (uint32_t)US_OBJ_FLAGS_STAGED) != 0;
    case US_OP_OBJ_TRACK:
        return (op->u.obj_track.flags & (uint32_t)US_OBJ_FLAGS_STAGED) != 0;
    case US_OP_OBJ_MASK:
        return (op->u.obj_mask.flags & (uint32_t)US_MASK_FLAGS_STAGED) != 0;
    case US_OP_CAMERA:
        return (op->u.camera.flags & (uint32_t)US_CAMERA_FLAGS_STAGED) != 0;
    case US_OP_PARTICLES_OFF:
        return (op->u.particles_off.flags & (uint32_t)US_OBJ_FLAGS_STAGED) != 0;
    case US_OP_RAIN:
        return (op->u.rain.flags & (uint32_t)US_OBJ_FLAGS_STAGED) != 0;
    default:
        return false;
    }
}

// The op as its commit applies it: immediate, no `stop` (a staged op holds none).
static void unstage(us_op_t *op) {
    switch ((uint32_t)op->code) {
    case US_OP_OBJ_SET:
        op->u.obj_set.flags &= ~(uint32_t)US_OBJ_FLAGS_STAGED;
        op->u.obj_set.stop = 0;
        break;
    case US_OP_OBJ_TWEEN:
        op->u.obj_tween.flags &= ~(uint32_t)US_OBJ_FLAGS_STAGED;
        op->u.obj_tween.stop = 0;
        break;
    case US_OP_OBJ_XFADE:
        op->u.obj_xfade.flags &= ~(uint32_t)US_OBJ_FLAGS_STAGED;
        break;
    case US_OP_OBJ_REMOVE:
        op->u.obj_remove.flags &= ~(uint32_t)US_OBJ_FLAGS_STAGED;
        op->u.obj_remove.stop = 0;
        break;
    case US_OP_OBJ_TRACK:
        op->u.obj_track.flags &= ~(uint32_t)US_OBJ_FLAGS_STAGED;
        op->u.obj_track.stop = 0;
        break;
    case US_OP_OBJ_MASK:
        op->u.obj_mask.flags &= ~(uint32_t)US_MASK_FLAGS_STAGED;
        break;
    case US_OP_CAMERA:
        op->u.camera.flags &= ~(uint32_t)US_CAMERA_FLAGS_STAGED;
        break;
    case US_OP_PARTICLES_OFF:
        op->u.particles_off.flags &= ~(uint32_t)US_OBJ_FLAGS_STAGED;
        break;
    case US_OP_RAIN:
        op->u.rain.flags &= ~(uint32_t)US_OBJ_FLAGS_STAGED;
        break;
    default:
        break;
    }
}

// Whether a staged op changes an object, and which (*idx).
static bool batch_object(const us_op_t *op, uint32_t *idx) {
    switch ((uint32_t)op->code) {
    case US_OP_OBJ_SET:
    case US_OP_OBJ_TWEEN:
    case US_OP_OBJ_XFADE:
    case US_OP_OBJ_REMOVE:
    case US_OP_OBJ_TRACK:
    case US_OP_OBJ_MASK:
        *idx = op->u.obj_set.obj; // every object op's first operand is its object
        return *idx < US_LIMIT_OBJECTS;
    default:
        return false;
    }
}

// Joins the batch: the op without its staged flag, with its facts (OBJ_TWEEN's time resolved now).
static us_err_t stage(us_scene_t *s, const us_op_t *op, const us_scene_facts_t *f) {
    uint32_t idx = 0;
    bool object = op->code != US_OP_BG_SET && op->code != US_OP_CAMERA && op->code != US_OP_PARTICLES_OFF &&
                  op->code != US_OP_RAIN;
    if (s->batch_count >= US_LIMIT_STAGED_BATCH || (object && !batch_object(op, &idx))) {
        return US_E_VM_BAD_OP; // beyond the runtime's table, or no object
    }
    us_scene_staged_t *e = &s->batch[s->batch_count];
    e->op = *op;
    unstage(&e->op);
    e->facts = f != NULL ? *f : (us_scene_facts_t){0};
    if (f == NULL && op->code == US_OP_OBJ_TWEEN) {
        bool ok = false;
        e->facts.val = us_scene_val(op->u.obj_tween.time, NULL, &ok);
        if (!ok) {
            return US_E_VM_BAD_OP;
        }
    }
    s->batch_count++;
    return US_OK;
}

uint64_t us_scene_batch_objects(const us_scene_t *s) {
    uint64_t bits = 0;
    for (uint32_t i = 0; i < s->batch_count; i++) {
        uint32_t idx = 0;
        if (batch_object(&s->batch[i].op, &idx)) {
            bits |= (uint64_t)1 << idx;
        }
    }
    return bits;
}

static void bg_change(us_scene_t *s, uint32_t kind, uint32_t asset, const us_scene_facts_t *f, uint64_t now_us,
                      uint32_t dur, uint32_t curve);

// CAMERA applied: the port camera's y and scale tween from their current values (ADR-0004).
static us_err_t camera_op(us_scene_t *s, const us_op_camera_t *o, uint64_t now_us, bool gated) {
    if (!us_scene_curve_ok(s, o->curve)) {
        return US_E_VM_BAD_OP;
    }
    us_scene_tween_start(s, &s->camera[0], o->y, now_us, us_scene_dur(o->time, gated), o->curve);
    us_scene_tween_start(s, &s->camera[1], (int32_t)o->scale, now_us, us_scene_dur(o->time, gated), o->curve);
    return US_OK;
}

// A staged op as its commit applies it: only the ops that stage (no commit among them, so applying a batch
// never applies another).
static us_err_t staged_apply(us_scene_t *s, const us_op_t *op, uint64_t now_us, bool gated, const us_scene_facts_t *f) {
    switch ((uint32_t)op->code) {
    case US_OP_BG_SET:
        bg_change(s, 0, op->u.bg_set.asset, f, now_us, 0, 0);
        return US_OK;
    case US_OP_CAMERA:
        return camera_op(s, &op->u.camera, now_us, gated);
    case US_OP_PARTICLES_OFF:
    case US_OP_RAIN:
        return us_scene_effect_op(s, op, now_us, gated);
    default:
        return us_scene_obj_op(s, op, now_us, gated, f);
    }
}

// Applies the batch's entries [first, first + count) at `now_us` (each change's own tween from then), skipping
// the object changes but OBJ_SET of the objects in `dropped` (a transition's clear), and removes them.
static us_err_t batch_apply(us_scene_t *s, uint32_t first, uint32_t count, uint64_t now_us, bool gated,
                            uint64_t dropped) {
    us_err_t err = US_OK;
    for (uint32_t i = first; i < first + count && err == US_OK; i++) {
        const us_scene_staged_t *e = &s->batch[i];
        uint32_t idx = 0;
        if (batch_object(&e->op, &idx) && (dropped >> idx & 1u) != 0 && e->op.code != US_OP_OBJ_SET) {
            continue;
        }
        err = staged_apply(s, &e->op, now_us, gated, &e->facts);
    }
    for (uint32_t i = first; i + count < s->batch_count; i++) {
        s->batch[i] = s->batch[i + count];
    }
    s->batch_count -= count;
    return err;
}

// ---- the background ----------------------------------------------------------------------------------------

// Ends a running background change: the new picture alone, the old one gone.
static void bg_change_end(us_scene_t *s) {
    s->bg.kind = 0;
    s->bg.change = (us_scene_tween_t){0};
    s->bg.prev = (us_scene_pic_t){0};
}

// A background change (BG_FADE, BG_RULE, BG_SEQ, a commit's BG_SET): a running one ends first; the new picture
// starts at its centre, scale one, no tint (XFORM's doc), and the old one fades out over `dur`.
static void bg_change(us_scene_t *s, uint32_t kind, uint32_t asset, const us_scene_facts_t *f, uint64_t now_us,
                      uint32_t dur, uint32_t curve) {
    bg_change_end(s);
    s->bg.prev = s->bg.cur;
    s->bg.cur = (us_scene_pic_t){0};
    s->bg.cur.asset = asset;
    s->bg.cur.seq_end_us = UINT64_MAX;
    int32_t w = f != NULL ? f->w_px : 0;
    int32_t h = f != NULL ? f->h_px : 0;
    us_scene_layer_reset(&s->bg.cur.layer, w / 2, h / 2);
    s->bg.kind = (uint8_t)kind;
    s->bg.change.from = 0;
    s->bg.change.to = (int32_t)US_SCENE_ONE;
    s->bg.change.start_us = now_us;
    s->bg.change.dur_us = dur;
    s->bg.change.curve = (uint8_t)curve;
    s->bg.change.on = dur > 0;
    if (dur == 0) {
        bg_change_end(s);
    }
}

// ---- transitions -------------------------------------------------------------------------------------------

// The transition's end time (its tween's halves and the turn's hold).
static uint64_t tr_until(const us_scene_transition_t *t) {
    bool halves = t->kind == US_OP_COMMIT_MOVE && t->mode != US_MOVE_SLIDE_H;
    return t->start_us + (uint64_t)t->half_us * (halves ? 2u : 1u) + t->hold_us;
}

// Applies a pending transition's batch at `now_us` (render.md section 3.1, frame k + 1): the background's
// shake stops, a frame sequence its snapshot ended goes, the objects below clear_below are freed with their
// staged changes but OBJ_SET, a full-screen clear takes the background (below every sort key: the clear colour
// shows unless the batch's BG_SET sets a new one) and deletes the particle, rain, magnify and diffusion layers, and
// the batch applies.
static us_err_t tr_apply(us_scene_t *s, uint64_t now_us) {
    us_scene_transition_t *t = &s->tr;
    uint64_t dropped = 0;
    s->bg.shake = (us_scene_shake_t){0};
    if (s->bg.cur.seq_frames != 0 && s->bg.cur.seq_end_us != UINT64_MAX) {
        s->bg.cur.asset = 0; // the snapshot freed the sequence (BG_SEQ's doc)
        s->bg.cur.seq_frames = 0;
    }
    for (uint32_t i = 0; i < US_LIMIT_OBJECTS && t->clear_below != 0; i++) {
        if (s->obj[i].key < t->clear_below) {
            us_scene_obj_free(s, i, now_us);
            dropped |= (uint64_t)1 << i;
        }
    }
    if (t->clear_below != 0) {
        bg_clear(s);
        const uint32_t gone[4] = {US_SCENE_E_PARTICLES, US_SCENE_E_RAIN, US_SCENE_E_MAGNIFY, US_SCENE_E_DIFFUSION};
        for (uint32_t i = 0; i < 4; i++) {
            s->effect[gone[i]] = (us_scene_layer_fx_t){0};
        }
    }
    t->state = US_SCENE_TR_RUNNING;
    return batch_apply(s, 0, t->owned, now_us, t->gated, dropped);
}

// Forces a pending or running transition to its end (a commit during a transition, a BG_RULE).
static us_err_t tr_end(us_scene_t *s, uint64_t now_us) {
    us_err_t err = US_OK;
    if (s->tr.state == US_SCENE_TR_PENDING) {
        err = tr_apply(s, now_us);
    }
    s->tr.state = US_SCENE_TR_NONE;
    s->tr.kind = 0;
    return err;
}

// COMMIT_FADE, COMMIT_RULE, COMMIT_MOVE at their virtual start (frame k): a running transition ends first, a
// rule ends a running BG_RULE (one destination-alpha owner, INV-GPU-1), the snapshot is due, a running frame
// sequence stops there, and the batch staged so far waits for the next frame.
static us_err_t tr_start(us_scene_t *s, const us_op_t *op, uint64_t now_us, bool gated) {
    us_err_t err = tr_end(s, now_us);
    us_scene_transition_t *t = &s->tr;
    *t = (us_scene_transition_t){0};
    uint32_t ms = 0;
    uint32_t lead = 0;
    if (op->code == US_OP_COMMIT_FADE) {
        ms = op->u.commit_fade.time;
        lead = op->u.commit_fade.lead;
        t->curve = (uint8_t)op->u.commit_fade.curve;
        t->clear_below = op->u.commit_fade.clear_below;
    } else if (op->code == US_OP_COMMIT_RULE) {
        ms = op->u.commit_rule.time;
        lead = op->u.commit_rule.lead;
        t->curve = (uint8_t)op->u.commit_rule.curve;
        t->clear_below = op->u.commit_rule.clear_below;
        t->mask = op->u.commit_rule.mask;
        t->soft = op->u.commit_rule.soft;
        if (s->bg.kind == US_OP_BG_RULE) {
            bg_change_end(s);
        }
    } else {
        const us_op_commit_move_t *m = &op->u.commit_move;
        bool halves = m->mode != US_MOVE_SLIDE_H;
        ms = halves ? m->time / 2u : m->time; // each half takes half the time, rounded down to the ms
        lead = m->lead;
        t->curve = (uint8_t)m->curve;
        t->clear_below = m->clear_below;
        t->mode = (uint8_t)m->mode;
        t->scale = m->scale;
        t->hold_us = halves ? us_scene_dur(m->hold, gated) : 0;
    }
    if (!us_scene_curve_ok(s, t->curve)) {
        return US_E_VM_BAD_OP;
    }
    t->kind = (uint8_t)op->code;
    t->snap_us = UINT64_MAX; // frame k: the scene's next advance
    t->start_us = now_us + us_scene_dur(lead, gated);
    t->half_us = us_scene_dur(ms, gated);
    t->owned = s->batch_count;
    t->gated = gated;
    t->state = US_SCENE_TR_PENDING;
    if (s->bg.cur.seq_frames != 0) {
        s->bg.cur.seq_end_us = now_us; // the original's snapshot frees a running frame sequence
    }
    return err;
}

us_err_t us_scene_transition_finish(us_scene_t *s) {
    return tr_end(s, s->now_us);
}

void us_scene_transition_start(us_scene_t *s, uint64_t start_us) {
    if (s->tr.state != US_SCENE_TR_NONE) {
        s->tr.start_us = start_us;
    }
}

// ---- the dispatcher ----------------------------------------------------------------------------------------

// One shake of a SHAKE or SHAKE_STOP: a stop settles it; a start on an object whose shake drives its outgoing
// layer leaves that layer at its last offset and drives the new picture.
static void shake_one(us_scene_obj_t *o, us_scene_shake_t *k, const us_op_t *op, int32_t segment, uint32_t seed_add,
                      bool gated) {
    if (op->code == US_OP_SHAKE_STOP) {
        us_scene_shake_settle(k, op->u.shake_stop.settle, gated);
        return;
    }
    if (o != NULL && o->shake_out) {
        uint32_t scale = (uint32_t)o->out.v[US_SCENE_SCALE]; // the outgoing layer stays where the shake left it
        us_scene_shake_apply(&o->shake, &o->out.v[US_SCENE_X], &o->out.v[US_SCENE_Y], &scale);
        o->out.v[US_SCENE_SCALE] = (int32_t)scale;
        o->shake_out = 0;
    }
    us_scene_shake_start(k, &op->u.shake, segment, seed_add);
}

// SHAKE and SHAKE_STOP on an object, the window, the background, or the scene (each object that shows a
// picture, seeded with its index added, and the background); an object that shows nothing is not shaken.
static us_err_t shake_op(us_scene_t *s, const us_op_t *op, const us_scene_facts_t *f, bool gated) {
    bool stop = op->code == US_OP_SHAKE_STOP;
    uint32_t target = stop ? op->u.shake_stop.target : op->u.shake.target;
    bool scene = target == US_TARGET_SCENE;
    if (target >= US_LIMIT_OBJECTS && !scene && target != US_TARGET_BACKGROUND && target != US_TARGET_WINDOW) {
        return US_E_VM_BAD_OP;
    }
    bool ok = true;
    int32_t segment = stop ? 0 : us_scene_val(op->u.shake.segment, f, &ok);
    if (!ok) {
        return US_E_VM_BAD_OP;
    }
    for (uint32_t i = 0; i < US_LIMIT_OBJECTS; i++) {
        if ((scene || target == i) && s->obj[i].asset != 0) {
            shake_one(&s->obj[i], &s->obj[i].shake, op, segment, scene ? i : 0, gated);
        }
    }
    if (scene || target == US_TARGET_BACKGROUND) {
        shake_one(NULL, &s->bg.shake, op, segment, 0, gated);
    }
    if (target == US_TARGET_WINDOW) {
        shake_one(NULL, &s->window.shake, op, segment, 0, gated);
    }
    return US_OK;
}

static us_err_t sway_op(us_scene_t *s, const us_op_sway_t *op, bool gated) {
    if (op->obj >= US_LIMIT_OBJECTS) {
        return US_E_VM_BAD_OP;
    }
    us_scene_obj_t *o = &s->obj[op->obj];
    if (o->sway_out) {
        o->out.sway_phase = o->sway.phase; // the outgoing layer keeps its last skew
        o->out.sway_amp = o->sway.amp;
        o->sway_out = 0;
    }
    us_scene_sway_start(&o->sway, op, gated);
    return US_OK;
}

// A layer an XFORM or TINT names: the background's current picture or the scene band; NULL for another.
static us_scene_layer_t *layer_of(us_scene_t *s, uint32_t target) {
    if (target == US_TARGET_BACKGROUND) {
        return &s->bg.cur.layer;
    }
    return target == US_TARGET_SCENE ? &s->band : NULL;
}

// The scene ops of 0x30 ... 0x41 but the object ops.
static us_err_t scene_op(us_scene_t *s, const us_op_t *op, uint64_t now_us, bool gated, const us_scene_facts_t *f) {
    us_scene_layer_t *l = NULL;
    switch ((uint32_t)op->code) {
    case US_OP_BG_SET:
        bg_change(s, 0, op->u.bg_set.asset, f, now_us, 0, 0);
        return US_OK;
    case US_OP_BG_FADE:
        if (!us_scene_curve_ok(s, op->u.bg_fade.curve)) {
            return US_E_VM_BAD_OP;
        }
        bg_change(s, US_OP_BG_FADE, op->u.bg_fade.asset, f, now_us, us_scene_dur(op->u.bg_fade.time, gated),
                  op->u.bg_fade.curve);
        return US_OK;
    case US_OP_BG_RULE: {
        const us_op_bg_rule_t *o = &op->u.bg_rule;
        us_err_t err = tr_end(s, now_us); // a running full-screen transition ends when it starts (INV-GPU-1)
        if (err != US_OK || !us_scene_curve_ok(s, o->curve)) {
            return err != US_OK ? err : US_E_VM_BAD_OP;
        }
        bg_change(s, US_OP_BG_RULE, o->asset, f, now_us, us_scene_dur(o->time, gated), o->curve);
        s->bg.mask = o->mask;
        s->bg.soft = o->soft;
        return US_OK;
    }
    case US_OP_BG_SEQ: {
        const us_op_bg_seq_t *o = &op->u.bg_seq;
        bg_change(s, US_OP_BG_SEQ, o->asset, f, now_us, us_scene_dur(o->time, gated), 0);
        uint64_t lead = us_scene_dur(o->lead, gated);
        s->bg.cur.seq_anchor_us = now_us > lead ? now_us - lead : 0;
        s->bg.cur.seq_frames = f != NULL ? f->seq_frames : 0;
        s->bg.cur.seq_fps = f != NULL ? f->seq_fps : 0;
        return US_OK;
    }
    case US_OP_XFORM:
        l = layer_of(s, op->u.xform.target);
        return l == NULL ? US_E_VM_BAD_OP : us_scene_layer_xform(s, l, &op->u.xform, now_us, gated);
    case US_OP_TINT:
        l = layer_of(s, op->u.tint.target);
        if (l == NULL || !us_scene_curve_ok(s, op->u.tint.curve)) {
            return US_E_VM_BAD_OP;
        }
        us_scene_tween_start(s, &l->v[4], (int32_t)op->u.tint.level, now_us, us_scene_dur(op->u.tint.time, gated),
                             op->u.tint.curve);
        return US_OK;
    case US_OP_CAMERA:
        return camera_op(s, &op->u.camera, now_us, gated);
    case US_OP_SHAKE:
    case US_OP_SHAKE_STOP:
        return shake_op(s, op, f, gated);
    case US_OP_SWAY:
        return sway_op(s, &op->u.sway, gated);
    case US_OP_QUAKE:
        us_scene_quake_start(&s->quake, &op->u.quake, now_us, gated);
        return US_OK;
    case US_OP_COMMIT_NOW: {
        // a pending transition's entries stay staged for its frame k + 1 (INV-SCR-1)
        uint32_t first = s->tr.state == US_SCENE_TR_PENDING ? s->tr.owned : 0;
        return batch_apply(s, first, s->batch_count - first, now_us, gated, 0);
    }
    case US_OP_COMMIT_FADE:
    case US_OP_COMMIT_RULE:
    case US_OP_COMMIT_MOVE:
        return tr_start(s, op, now_us, gated);
    default:
        return us_scene_effect_op(s, op, now_us, gated);
    }
}

us_err_t us_scene_apply(us_scene_t *s, const us_op_t *op, uint64_t now_us, bool gated, const us_scene_facts_t *facts) {
    uint32_t code = (uint32_t)op->code;
    bool scene = (code >= US_OP_BG_SET && code <= US_OP_OBJ_MASK && code != US_OP_WAIT_FX) ||
                 (code >= US_OP_COMMIT_FADE && code <= US_OP_COMMIT_MOVE) ||
                 (code >= US_OP_FILTER && code <= US_OP_SWAY);
    if (!scene) {
        return US_E_VM_BAD_OP;
    }
    if (staged(op)) {
        return stage(s, op, facts);
    }
    if (code == US_OP_OBJ_SET || code == US_OP_OBJ_TWEEN || code == US_OP_OBJ_XFADE || code == US_OP_OBJ_REMOVE ||
        code == US_OP_OBJ_TRACK || code == US_OP_OBJ_SCROLL || code == US_OP_OBJ_MASK) {
        return us_scene_obj_op(s, op, now_us, gated, facts);
    }
    return scene_op(s, op, now_us, gated, facts);
}

// ---- the frame ---------------------------------------------------------------------------------------------

static void tween_retire(us_scene_tween_t *w, uint64_t t) {
    if (w->on && t >= us_scene_tween_until(w)) {
        us_scene_tween_end(w);
    }
}

static void layer_retire(us_scene_layer_t *l, uint64_t t) {
    for (uint32_t i = 0; i < 5; i++) {
        tween_retire(&l->v[i], t);
    }
}

us_err_t us_scene_advance(us_scene_t *s, uint64_t now_us) {
    uint64_t t = now_us > s->now_us ? now_us : s->now_us;
    us_err_t err = US_OK;
    if (s->tr.state == US_SCENE_TR_PENDING && s->tr.snap_us == UINT64_MAX) {
        s->tr.snap_us = t; // frame k: the step that ran the commit draws the old state and takes the snapshot
    } else if (s->tr.state == US_SCENE_TR_PENDING && t > s->tr.snap_us) {
        err = tr_apply(s, s->tr.snap_us); // frame k + 1: the batch at the vblank after the op's step
    }
    us_scene_motion_pass(s, t);
    us_scene_objs_retire(s, t);
    if (s->bg.kind != 0 && t >= us_scene_tween_until(&s->bg.change)) {
        bg_change_end(s);
    }
    layer_retire(&s->bg.cur.layer, t);
    layer_retire(&s->band, t);
    tween_retire(&s->camera[0], t);
    tween_retire(&s->camera[1], t);
    tween_retire(&s->window.level, t);
    us_scene_effects_retire(s, t);
    if (s->tr.state == US_SCENE_TR_RUNNING && t >= tr_until(&s->tr)) {
        s->tr.state = US_SCENE_TR_NONE; // SNAP is released
        s->tr.kind = 0;
    }
    s->now_us = t;
    return err;
}

// ---- WAIT_FX -----------------------------------------------------------------------------------------------

// The latest end of a layer's running tweens.
static uint64_t layer_until(const us_scene_layer_t *l) {
    uint64_t end = 0;
    for (uint32_t i = 0; i < 5; i++) {
        uint64_t u = us_scene_tween_until(&l->v[i]);
        end = u > end ? u : end;
    }
    return end;
}

static uint64_t max_until(uint64_t a, uint64_t b) {
    return a > b ? a : b;
}

// The background's awaited effects: its change, its transform and darkness, its shake.
static uint64_t bg_until(const us_scene_t *s) {
    uint64_t end = max_until(s->bg.kind != 0 ? us_scene_tween_until(&s->bg.change) : 0, layer_until(&s->bg.cur.layer));
    return s->bg.shake.on ? US_SCENE_END_OPEN : end;
}

uint64_t us_scene_busy_until(const us_scene_t *s, uint32_t target) {
    uint64_t end = 0;
    if (target < US_LIMIT_OBJECTS) {
        (void)us_scene_obj_busy(s, target, 0, &end);
        return end;
    }
    switch (target) {
    case US_TARGET_BACKGROUND:
        return bg_until(s);
    case US_TARGET_SCENE:
        end = max_until(bg_until(s), layer_until(&s->band));
        for (uint32_t i = 0; i < US_LIMIT_OBJECTS; i++) {
            uint64_t u = 0;
            (void)us_scene_obj_busy(s, i, 0, &u);
            end = max_until(end, u);
        }
        return end;
    case US_TARGET_WINDOW:
        return s->window.shake.on ? US_SCENE_END_OPEN : us_scene_tween_until(&s->window.level);
    case US_TARGET_SCREEN:
        return us_scene_quake_until(&s->quake);
    default: {
        const us_scene_layer_fx_t *e = us_scene_effect_c(s, target);
        return e != NULL ? us_scene_tween_until(&e->level) : 0;
    }
    }
}

// Whether a tween of layer `l` runs at or after `t`.
static bool layer_runs(const us_scene_layer_t *l, uint64_t t) {
    for (uint32_t i = 0; i < 5; i++) {
        if (us_scene_tween_runs(&l->v[i], t)) {
            return true;
        }
    }
    return false;
}

// Whether picture `p`'s frame sequence runs at `t`.
static bool seq_runs(const us_scene_pic_t *p, uint64_t t) {
    return p->asset != 0u && p->seq_frames != 0u && t < p->seq_end_us;
}

bool us_scene_still(const us_scene_t *s, uint64_t t) {
    if (s->tr.state != US_SCENE_TR_NONE || s->batch_count != 0u || s->quake.on != 0u || s->window.shake.on != 0u ||
        s->bg.shake.on != 0u || us_scene_tween_runs(&s->window.level, t)) {
        return false;
    }
    for (uint32_t i = 0; i < US_LIMIT_OBJECTS; i++) {
        if (!us_scene_obj_still(s, i, t)) {
            return false;
        }
    }
    const bool change = s->bg.kind != 0u && us_scene_tween_runs(&s->bg.change, t);
    if (change || layer_runs(&s->band, t) || layer_runs(&s->bg.cur.layer, t) || seq_runs(&s->bg.cur, t) ||
        us_scene_tween_runs(&s->camera[0], t) || us_scene_tween_runs(&s->camera[1], t)) {
        return false;
    }
    for (uint32_t i = 0; i < US_SCENE_EFFECTS; i++) {
        const us_scene_layer_fx_t *e = &s->effect[i];
        const uint32_t target = US_TARGET_FILTER + i;
        const bool moves = target == US_TARGET_PARTICLES || target == US_TARGET_RAIN || target == US_TARGET_DIFFUSION;
        if (us_scene_tween_runs(&e->level, t) || (e->shown != 0u && moves)) {
            return false;
        }
    }
    return true;
}

bool us_scene_busy(const us_scene_t *s, uint32_t target, uint64_t t) {
    uint64_t end = us_scene_busy_until(s, target);
    return end != 0 && t < end;
}

static void bg_finish(us_scene_t *s) {
    bg_change_end(s);
    for (uint32_t i = 0; i < 5; i++) {
        us_scene_tween_end(&s->bg.cur.layer.v[i]);
    }
}

void us_scene_finish(us_scene_t *s, uint32_t target, uint64_t now_us) {
    if (target < US_LIMIT_OBJECTS) {
        us_scene_obj_finish(s, target, now_us);
        return;
    }
    us_scene_layer_fx_t *e = us_scene_effect(s, target);
    switch (target) {
    case US_TARGET_BACKGROUND:
        bg_finish(s);
        break;
    case US_TARGET_SCENE:
        bg_finish(s);
        for (uint32_t i = 0; i < 5; i++) {
            us_scene_tween_end(&s->band.v[i]);
        }
        for (uint32_t i = 0; i < US_LIMIT_OBJECTS; i++) {
            us_scene_obj_finish(s, i, now_us);
        }
        break;
    case US_TARGET_WINDOW:
        us_scene_tween_end(&s->window.level);
        break;
    case US_TARGET_SCREEN:
        s->quake = (us_scene_quake_t){0};
        break;
    default:
        if (e != NULL) {
            us_scene_tween_end(&e->level);
            us_scene_effects_retire(s, now_us);
        }
        break;
    }
}

// ---- the window band ---------------------------------------------------------------------------------------

void us_scene_window_set(us_scene_t *s, bool shown, uint32_t style) {
    s->window.shown = shown;
    s->window.style = (uint8_t)style;
}

void us_scene_window_fade(us_scene_t *s, uint32_t level, uint64_t start_us, uint32_t dur_us) {
    us_scene_tween_start(s, &s->window.level, (int32_t)level, start_us, dur_us, 0);
}

void us_scene_window_marks(us_scene_t *s, bool faded, bool bar) {
    s->window.faded = faded;
    s->window.bar = bar;
}
