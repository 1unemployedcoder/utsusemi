// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The staged batch and its commits on the virtual clock (script.md section 9, render.md section 3.1, ADR-0044; the
// converter's `ir.effects` states the same rules): the committed scene the staged object ops change; a full-screen
// transition's sweep (the motions and shakes of the objects it clears end, the frees of their animations go to the
// queue, ruling W3-R34), its clear and its tweens, each ending no sooner than the vblank that presents its end state
// (rulings W3-R33, W3-R34), the batch starting at the vblank after the op's step; COMMIT_NOW's wait for the running
// changes, its changes busy `tail` frame yields past their end (ruling W3-R30), a batch that draws nothing waiting one
// hand-off yield (ruling W3-R44).

#include "base/us_assert.h"
#include "play/play_int.h"

static bool keyed_below(const us_play_ledger_t *s, uint32_t obj, uint32_t below) {
    return s->keys[obj] < below;
}

// The committed scene before an object op runs (timeline.stub): an immediate OBJ_SET, OBJ_XFADE or OBJ_REMOVE changes
// whether its object shows a picture (and OBJ_SET its sort key); a staged one waits in the pending list for its commit.
void us_play_committed(us_play_t *p, const us_op_t *op, bool staged) {
    us_play_ledger_t *s = p->led;
    uint32_t obj = 0;
    bool shows = false;
    switch ((uint32_t)op->code) {
    case US_OP_OBJ_SET:
        obj = op->u.obj_set.obj;
        shows = true;
        break;
    case US_OP_OBJ_XFADE:
        obj = op->u.obj_xfade.obj;
        if ((op->u.obj_xfade.flags & (uint32_t)US_OBJ_FLAGS_ONLY_SHOWN) != 0u && (s->committed & (1ull << obj)) == 0u) {
            return; // nothing on an object that shows nothing
        }
        shows = true;
        break;
    case US_OP_OBJ_REMOVE:
        obj = op->u.obj_remove.obj;
        break;
    default:
        return;
    }
    const bool set = op->code == US_OP_OBJ_SET;
    const uint32_t key = set ? op->u.obj_set.key : 0u;
    if (staged) {
        US_ASSERT(s->pending_count < US_LIMIT_STAGED_BATCH);
        s->pending[s->pending_count++] = (us_play_pending_t){
            .key = key, .asset = set ? op->u.obj_set.asset : 0u, .obj = (uint8_t)obj, .shows = shows, .set = set};
        return;
    }
    s->committed = shows ? s->committed | (1ull << obj) : s->committed & ~(1ull << obj);
    if (set) {
        s->keys[obj] = key;
    }
}

static uint32_t clear_below(const us_op_t *op) {
    switch ((uint32_t)op->code) {
    case US_OP_COMMIT_FADE:
        return op->u.commit_fade.clear_below;
    case US_OP_COMMIT_RULE:
        return op->u.commit_rule.clear_below;
    case US_OP_COMMIT_MOVE:
        return op->u.commit_move.clear_below;
    default:
        return 0;
    }
}

static uint32_t frees_of(const us_op_t *op) {
    switch ((uint32_t)op->code) {
    case US_OP_COMMIT_FADE:
        return op->u.commit_fade.frees;
    case US_OP_COMMIT_RULE:
        return op->u.commit_rule.frees;
    default:
        return op->u.commit_move.frees;
    }
}

// Whether the ledger has any running change on object `obj`.
static bool has_effect(const us_play_ledger_t *s, uint32_t obj) {
    for (uint32_t q = 0; q < US_PLAY_OBJ_PROPS; q++) {
        if (s->fx[us_play_key(obj, q)].on) {
            return true;
        }
    }
    return false;
}

int64_t us_play_sweep(us_play_t *p, const us_op_t *op, int64_t now) {
    us_play_ledger_t *s = p->led;
    const uint32_t below = clear_below(op);
    uint64_t cleared = 0;
    for (uint32_t k = 0; k < US_LIMIT_OBJECTS; k++) {
        const bool any = (s->shown & (1ull << k)) != 0u || (s->scrolls & (1ull << k)) != 0u || has_effect(s, k);
        if (any && keyed_below(s, k, below)) {
            cleared |= 1ull << k;
        }
    }
    s->scrolls &= ~cleared;
    for (uint32_t key = 0; key < US_PLAY_KEYS; key++) {
        us_play_fx_t *f = &s->fx[key];
        const uint32_t t = us_play_key_target(key);
        const bool hit = (us_play_is_object(t) && (cleared & (1ull << t)) != 0u) ||
                         ((t == US_TARGET_SCENE || t == US_TARGET_BACKGROUND) && us_play_is_shake_key(key));
        if (f->on && hit && (f->end == US_PLAY_ENDLESS || f->end > now)) {
            f->end = now;
            f->effect = now;
        }
    }
    uint8_t frees[US_LIMIT_OBJECTS];
    uint32_t n = 0;
    const uint32_t upto = frees_of(op) < US_LIMIT_OBJECTS ? frees_of(op) : US_LIMIT_OBJECTS;
    for (uint32_t k = 0; k < upto; k++) {
        const bool keep = (s->shown & (1ull << k)) != 0u && !keyed_below(s, k, below);
        if (!keep) {
            frees[n++] = (uint8_t)k;
        }
    }
    return n > 0u ? us_play_free_animations(p, frees, n, 1u, now) : now;
}

// A transition's clear: every object below `below` is freed at once and its staged changes but OBJ_SET's dropped.
static void clear(us_play_t *p, uint32_t below) {
    us_play_ledger_t *s = p->led;
    uint64_t gone = 0;
    for (uint32_t k = 0; k < US_LIMIT_OBJECTS; k++) {
        bool any = ((s->committed | s->shown) & (1ull << k)) != 0u || has_effect(s, k);
        for (uint32_t i = 0; i < s->pending_count && !any; i++) {
            any = s->pending[i].obj == k;
        }
        if (any && keyed_below(s, k, below)) {
            gone |= 1ull << k;
        }
    }
    s->committed &= ~gone;
    s->scrolls &= ~gone;
    s->shown &= ~gone;
    for (uint32_t k = 0; k < US_LIMIT_OBJECTS; k++) {
        for (uint32_t q = 0; (gone & (1ull << k)) != 0u && q < US_PLAY_OBJ_PROPS; q++) {
            s->fx[us_play_key(k, q)].on = 0;
            s->fx[us_play_key(k, q)].has_rq = 0;
        }
    }
    uint32_t w = 0;
    for (uint32_t i = 0; i < s->pending_count; i++) {
        const us_play_pending_t *e = &s->pending[i];
        if ((gone & (1ull << e->obj)) == 0u || e->set) {
            s->pending[w++] = *e;
        }
    }
    s->pending_count = w;
    w = 0;
    for (uint32_t i = 0; i < s->staged_count; i++) {
        const uint32_t t = us_play_key_target(s->staged[i].key);
        if (!us_play_is_object(t) || (gone & (1ull << t)) == 0u || s->staged[i].set) {
            s->staged[w++] = s->staged[i];
        }
    }
    s->staged_count = w;
    for (uint32_t i = 0; i < s->pending_count; i++) { // a staged OBJ_SET of a cleared object shows its picture
        if ((gone & (1ull << s->pending[i].obj)) != 0u && s->pending[i].asset != 0u) {
            s->shown |= 1ull << s->pending[i].obj;
        }
    }
}

// When a transition's wait ends: each tween of the original's procedure (a two-half move's halves with the hold
// between) at its start plus its time, and no sooner than the first vblank after its start.
static int64_t transition_end(us_play_t *p, const us_op_t *op, int64_t t) {
    uint32_t ms = 0;
    if (op->code == US_OP_COMMIT_FADE) {
        ms = op->u.commit_fade.time;
    } else if (op->code == US_OP_COMMIT_RULE) {
        ms = op->u.commit_rule.time;
    } else {
        ms = op->u.commit_move.time;
        const uint32_t mode = op->u.commit_move.mode;
        if (mode == US_MOVE_ZOOM_THROUGH || mode == US_MOVE_PAGE_FLIP) {
            t = us_play_max(t + us_play_gate(p, us_play_us(ms >> 1u)), us_play_yields(p, t, 1u)) +
                us_play_gate(p, us_play_us(op->u.commit_move.hold));
            return us_play_max(t + us_play_gate(p, us_play_us(ms >> 1u)), us_play_yields(p, t, 1u));
        }
    }
    return us_play_max(t + us_play_gate(p, us_play_us(ms)), us_play_yields(p, t, 1u));
}

// Whether `key` is a running change of one of the objects `objs` that COMMIT_NOW's after_running waits for (not a
// shake, a sway or an endless change).
static bool awaited(const us_play_ledger_t *s, uint32_t key, uint64_t objs) {
    const us_play_fx_t *f = &s->fx[key];
    const uint32_t t = us_play_key_target(key);
    return f->on && us_play_is_object(t) && (objs & (1ull << t)) != 0u && !us_play_is_shake_key(key) &&
           f->effect != US_PLAY_ENDLESS;
}

// The objects the staged changes change (a bit each).
static uint64_t staged_objects(const us_play_ledger_t *s) {
    uint64_t objs = 0;
    for (uint32_t i = 0; i < s->staged_count; i++) {
        const uint32_t t = us_play_key_target(s->staged[i].key);
        objs |= us_play_is_object(t) ? 1ull << t : 0u;
    }
    return objs;
}

// COMMIT_NOW's after_running: a yield loop until the running changes of the objects the batch changes (and the idle
// ones) have ended; the time the batch applies at.
static int64_t after_running(us_play_t *p, int64_t now, uint64_t idle) {
    us_play_ledger_t *s = p->led;
    const uint64_t objs = idle | staged_objects(s);
    int64_t last = now;
    for (uint32_t key = 0; key < US_PLAY_KEYS; key++) {
        last = awaited(s, key, objs) ? us_play_max(last, s->fx[key].effect) : last;
    }
    const int64_t until = last > now ? us_play_polled(p, now, last) : now; // a yield loop on the slots' records
    for (uint32_t key = 0; key < US_PLAY_KEYS; key++) {
        if (awaited(s, key, objs)) {
            us_play_consumed(p, key, until);
        }
    }
    return until;
}

// COMMIT_NOW's batch at `at`: each change busy `tail` frame yields past its end (ruling W3-R30), the bust-shot
// controller's requests; the last end.
static int64_t batch_start(us_play_t *p, int64_t at, uint32_t tail) {
    us_play_ledger_t *s = p->led;
    int64_t last_end = US_PLAY_NONE;
    for (uint32_t i = 0; i < s->staged_count; i++) {
        if (s->staged[i].dur == 0) { // a change without time: presented as the batch applies
            s->drawn = us_play_max(s->drawn, at);
        }
    }
    for (uint32_t i = 0; i < s->staged_count; i++) {
        const us_play_staged_t *e = &s->staged[i];
        const int64_t busy = e->dur == US_PLAY_ENDLESS ? US_PLAY_ENDLESS : us_play_yields(p, at + e->dur, tail) - at;
        us_play_rq_t r = e->rq;
        r.staged = 1;
        r.after = tail > 0u ? 1u : 0u;
        us_play_fx_start(p, e->key, at, busy, e->dur, e->has_rq ? &r : NULL);
        last_end = us_play_max(last_end, e->dur != US_PLAY_ENDLESS ? at + busy : at);
    }
    return last_end;
}

// COMMIT_NOW (effects.commit_now): the wait for the running changes, the batch, the wait for its changes' records; a
// batch whose changes all draw nothing (`idle` objects) one hand-off yield (ruling W3-R44).
static int64_t commit_now(us_play_t *p, const us_op_t *op, int64_t now, uint64_t idle) {
    us_play_ledger_t *s = p->led;
    const us_op_commit_now_t *o = &op->u.commit_now;
    if ((o->flags & (uint32_t)US_COMMIT_FLAGS_AFTER_RUNNING) != 0u) {
        now = after_running(p, now, idle);
    }
    us_play_visual_op(p, now, op, us_play_gated(p), NULL); // the scene's batch applies then (COMMIT_NOW's doc)
    const int64_t last_end = batch_start(p, now, o->tail);
    const uint32_t count = s->staged_count;
    if ((o->flags & (uint32_t)US_COMMIT_FLAGS_WAIT) == 0u) {
        s->staged_count = 0;
        return now;
    }
    if (count > 0u) { // it waits for its changes' records; a click from the batch's start ends them (us_play_input)
        p->op.a = (int64_t)staged_objects(s);
        p->op.b = now;
        for (uint32_t i = 0; i < count; i++) {
            us_play_consumed(p, s->staged[i].key, last_end);
        }
        s->staged_count = 0;
        return last_end;
    }
    return idle != 0u ? us_play_pass_yield(p, now) : now;
}

// A click or skip mode during a waiting COMMIT_NOW's changes (op a: the batch's objects, b: its start; US_PLAY_NONE:
// no change to end): the bust-shot controller ends each change with a tween whose skip option is on at every waiting
// commit (analysis note A-19 section 3.1), so from the batch's start a click or skip mode ends every change of those
// objects at its end state, a looping track running on, in the scene and in the ledger (the controllers finish and the
// motion manager clears their records: a later commit or wait on the objects holds for nothing); false before the
// batch's start.
bool us_play_commit_click(us_play_t *p, int64_t t) {
    if (p->op.a == US_PLAY_NONE || t < p->op.b) {
        return false;
    }
    const uint64_t objs = (uint64_t)p->op.a;
    for (uint32_t obj = 0; obj < US_LIMIT_OBJECTS; obj++) {
        if ((objs >> obj & 1u) != 0u) {
            us_scene_finish(&p->scene, obj, (uint64_t)t);
            us_play_wait_end(p, obj, t);
        }
    }
    return true;
}

int64_t us_play_commit(us_play_t *p, const us_op_t *op, int64_t now) {
    us_play_ledger_t *s = p->led;
    const uint32_t below = clear_below(op);
    if (op->code != US_OP_COMMIT_NOW && below != 0u) {
        clear(p, below);
        // a full-screen transition deletes the particle and rain layers after its sweep, with its batch, and the
        // magnify or diffusion layer (ruling W3-R60)
        s->layers &= ~((1u << US_PLAY_L_PARTICLES) | (1u << US_PLAY_L_RAIN) | (1u << US_PLAY_L_MAGNIFY) |
                       (1u << US_PLAY_L_DIFFUSION));
        s->rain = false;
    }
    for (uint32_t i = 0; i < s->pending_count; i++) {
        const us_play_pending_t *e = &s->pending[i];
        s->committed = e->shows ? s->committed | (1ull << e->obj) : s->committed & ~(1ull << e->obj);
        if (e->set) {
            s->keys[e->obj] = e->key;
        }
    }
    s->pending_count = 0;
    const uint64_t idle = s->idle;
    s->idle = 0;
    if (op->code == US_OP_COMMIT_NOW) {
        return commit_now(p, op, now, idle);
    }
    const int64_t end = transition_end(p, op, now);
    us_play_consumed(p, us_play_key(US_TARGET_SCENE, US_PLAY_LP_OWN),
                     end);                         // it waits in the original's tween primitive
    const int64_t at = us_play_yields(p, now, 1u); // the batch applies at the vblank after the op's step
    for (uint32_t i = 0; i < s->staged_count; i++) {
        const us_play_staged_t *e = &s->staged[i];
        us_play_fx_start(p, e->key, at, e->dur, US_PLAY_NONE, e->has_rq ? &e->rq : NULL);
    }
    s->staged_count = 0;
    return end;
}
