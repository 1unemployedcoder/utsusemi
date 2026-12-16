// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// What each op starts on its target and when it ends (render.md sections 2-3, script.md section 5; the converter's
// `ir.effects` states the same rules): an op starts an effect per (target, property) from its virtual start, ending at
// its duration (a shake at the motion manager's pass that applies its last tick, its ticks on the manager's grid,
// ruling W3-R45); a new effect on a running one's (target, property) ends it. A layer fade or filter presents its end
// state at the first vblank after its op (ruling W3-R34). An immediate object op with `stop` ends its object's running
// motion and holds hand-off yields (rulings W3-R26, W3-R27); a layer's removal holds its lead, fade and tail on a shown
// layer (ruling W3-R61); WAIT_FX waits for its target's effects, a removal's record by hand-off yields (ruling W3-R36).

#include "base/us_assert.h"
#include "play/play_int.h"

// ---- the ledger's keys
// ------------------------------------------------------------------------------------------------

bool us_play_is_object(uint32_t target) {
    return target < US_LIMIT_OBJECTS;
}

uint32_t us_play_layer(uint32_t target) {
    if (target >= US_TARGET_FILTER) {
        US_ASSERT(target <= US_TARGET_RAIN);
        return US_PLAY_L_FILTER + (target - US_TARGET_FILTER);
    }
    US_ASSERT(target >= US_TARGET_BACKGROUND && target <= US_TARGET_SCREEN);
    return target - US_TARGET_BACKGROUND;
}

static uint32_t layer_target(uint32_t layer) {
    return layer >= US_PLAY_L_FILTER ? US_TARGET_FILTER + (layer - US_PLAY_L_FILTER) : US_TARGET_BACKGROUND + layer;
}

uint32_t us_play_key(uint32_t target, uint32_t prop) {
    if (us_play_is_object(target)) {
        US_ASSERT(prop < US_PLAY_OBJ_PROPS);
        return target * US_PLAY_OBJ_PROPS + prop;
    }
    US_ASSERT(prop < US_PLAY_LAYER_PROPS);
    return US_LIMIT_OBJECTS * US_PLAY_OBJ_PROPS + us_play_layer(target) * US_PLAY_LAYER_PROPS + prop;
}

uint32_t us_play_key_target(uint32_t key) {
    const uint32_t objs = US_LIMIT_OBJECTS * US_PLAY_OBJ_PROPS;
    return key < objs ? key / US_PLAY_OBJ_PROPS : layer_target((key - objs) / US_PLAY_LAYER_PROPS);
}

// The shake property of a target (an object's or a layer's).
static uint32_t shake_key(uint32_t target) {
    return us_play_key(target, us_play_is_object(target) ? (uint32_t)US_PLAY_P_SHAKE : (uint32_t)US_PLAY_LP_SHAKE);
}

static bool is_shake_key(uint32_t key) {
    const uint32_t objs = US_LIMIT_OBJECTS * US_PLAY_OBJ_PROPS;
    return key < objs ? key % US_PLAY_OBJ_PROPS == US_PLAY_P_SHAKE
                      : (key - objs) % US_PLAY_LAYER_PROPS == US_PLAY_LP_SHAKE;
}

uint32_t us_play_target_index(uint32_t target) {
    return us_play_is_object(target) ? target : US_LIMIT_OBJECTS + us_play_layer(target);
}

static bool shown(const us_play_t *p, uint32_t obj) {
    return us_play_is_object(obj) && (p->led->shown & (1ull << obj)) != 0u;
}

// ---- the effect gate (INV-SCR-7)
// ----------------------------------------------------------------------------------------

bool us_play_gated(const us_play_t *p) {
    const us_play_ledger_t *s = p->led;
    if (p->skipping) {
        return true;
    }
    return s->modes[US_MODE_PLAYER_CONTROL] != 0u && !p->config.effects && s->modes[US_MODE_FORCE_EFFECTS] == 0u;
}

int64_t us_play_gate(const us_play_t *p, int64_t t) {
    return us_play_gated(p) && t != US_PLAY_ENDLESS ? 0 : t;
}

int64_t us_play_value(const us_play_t *p, uint32_t val) {
    return us_vm_value(&p->vm, val);
}

// ---- starting an effect
// -------------------------------------------------------------------------------------------------

void us_play_fx_start(us_play_t *p, uint32_t key, int64_t at, int64_t dur, int64_t own, const us_play_rq_t *rq) {
    us_play_ledger_t *s = p->led;
    us_play_fx_t *f = &s->fx[key];
    const int64_t change = own == US_PLAY_NONE ? dur : own;
    f->taken = US_PLAY_NONE;
    f->on = 1;
    f->effect = dur == US_PLAY_ENDLESS ? US_PLAY_ENDLESS : at + dur;
    f->end = dur == US_PLAY_ENDLESS ? US_PLAY_ENDLESS : at + change;
    f->has_rq = 0;
    if (rq != NULL && change != 0) { // a level change's time T in whole ms
        f->rq = *rq;
        f->rq.start = at;
        f->rq.natural = f->end;
        f->rq.total = change == US_PLAY_ENDLESS ? 0u : (uint32_t)(-us_play_floordiv(-change, 1000));
        f->has_rq = 1;
        us_play_rq_mark(s, key);
    }
    const uint32_t target = us_play_key_target(key);
    if (dur != 0 && us_play_is_object(target) && !is_shake_key(key)) {
        s->moved[target] = at;
    }
}

// ---- shakes on the motion manager's grid
// --------------------------------------------------------------------------------

// When a SHAKE's last tick falls, in ms after the grid point before its first tick (US_PLAY_NONE: never by itself).
static int64_t shake_ms(const us_play_t *p, const us_op_shake_t *o) {
    const int64_t seg = us_play_value(p, o->segment);
    int64_t a = (int64_t)o->amplitude * 65536;
    int64_t j = 0;
    while (!(o->count != 0u && j == (int64_t)o->count)) {
        a = us_play_floordiv(a * (100 - (int64_t)o->decay), 100);
        if (us_play_floordiv(a, 65536) == 0) {
            break;
        }
        if (o->count == 0u && o->decay == 0u) {
            return US_PLAY_NONE;
        }
        j++;
    }
    return (j * seg + 1) * (int64_t)o->tick;
}

// A new shake's ticks: every `step` us of the session's clock from its start, the first after the previous vblank.
static us_play_ticks_t shake_grid(const us_play_t *p, int64_t now, int64_t step) {
    step = step > 0 ? step : 1;
    const int64_t since = us_play_time(p, us_play_frame(p, now) - 1);
    return (us_play_ticks_t){.first = us_play_max(step, (us_play_floordiv(since, step) + 1) * step), .step = step};
}

// The vblank whose step's pass applies the tick at `tick`: the first at or after it, not before the current step's.
static int64_t manager_end(const us_play_t *p, int64_t now, int64_t tick) {
    return us_play_max(us_play_time(p, us_play_frame(p, now)), us_play_at(p, tick));
}

static int64_t tick_at(const us_play_ticks_t *k, int64_t n) {
    return k->first + (n - 1) * k->step;
}

static int64_t tick_after(const us_play_ticks_t *k, int64_t t) {
    return t < k->first ? 1 : 1 + us_play_floordiv(t - k->first, k->step) + 1;
}

// The vblank whose pass ends a SHAKE_STOP's settling; US_PLAY_NONE when no shake runs.
static int64_t settle_end(const us_play_t *p, uint32_t target, int64_t now, int64_t settle_ms) {
    const us_play_fx_t *f = &p->led->fx[shake_key(target)];
    const us_play_ticks_t *k = &p->led->shakes[us_play_target_index(target)];
    if (!f->on || (f->effect != US_PLAY_ENDLESS && f->effect <= now) || k->step == 0) {
        return US_PLAY_NONE;
    }
    const int64_t first = tick_after(k, us_play_time(p, us_play_frame(p, now) - 1));
    const int64_t n = us_play_max(us_play_floordiv(settle_ms * 1000, k->step), 1);
    return manager_end(p, now, tick_at(k, first + n - 1));
}

// ---- what an op starts (effects.effects)
// ----------------------------------------------------------------------------------

// A change: a ledger key and a duration (US_PLAY_ENDLESS: endless).
typedef struct change_t {
    uint32_t key;
    int64_t dur;
} change_t;

static uint32_t props_changes(uint32_t obj, uint32_t props, int64_t dur, change_t *out, uint32_t n) {
    for (uint32_t b = 0; b < 5u; b++) {
        if ((props & (1u << b)) != 0u) {
            out[n++] = (change_t){us_play_key(obj, b), dur};
        }
    }
    return n;
}

static uint32_t object_changes(us_play_t *p, const us_op_t *op, int64_t track_ms, change_t *out) {
    switch ((uint32_t)op->code) {
    case US_OP_OBJ_SET: {
        const uint32_t obj = op->u.obj_set.obj;
        const uint32_t n = props_changes(obj, 0x1Fu, us_play_us(op->u.obj_set.fade), out, 0);
        out[n] = (change_t){us_play_key(obj, US_PLAY_P_PICTURE), us_play_us(op->u.obj_set.fade)};
        return n + 1u;
    }
    case US_OP_OBJ_TWEEN: { // an object that shows nothing takes its properties at once (render.md section 2)
        const uint32_t obj = op->u.obj_tween.obj;
        const int64_t dur = shown(p, obj) ? us_play_us(us_play_value(p, op->u.obj_tween.time)) : 0;
        return props_changes(obj, op->u.obj_tween.props, dur, out, 0);
    }
    case US_OP_OBJ_XFADE: {
        const us_op_obj_xfade_t *o = &op->u.obj_xfade;
        if (!shown(p, o->obj) && (o->flags & (uint32_t)US_OBJ_FLAGS_ONLY_SHOWN) != 0u) {
            return 0;
        }
        out[0] = (change_t){us_play_key(o->obj, US_PLAY_P_PICTURE), us_play_us(o->time)};
        return 1;
    }
    case US_OP_OBJ_REMOVE: { // nothing shown: nothing to fade
        const uint32_t obj = op->u.obj_remove.obj;
        out[0] = (change_t){us_play_key(obj, US_PLAY_P_OPACITY), shown(p, obj) ? us_play_us(op->u.obj_remove.fade) : 0};
        return 1;
    }
    case US_OP_OBJ_TRACK:
        return props_changes(op->u.obj_track.obj, 0x1Fu,
                             track_ms == US_PLAY_NONE ? US_PLAY_ENDLESS : us_play_us(track_ms), out, 0);
    case US_OP_SWAY:
        out[0] = (change_t){us_play_key(op->u.sway.obj, US_PLAY_P_SHAKE), US_PLAY_ENDLESS};
        return 1;
    default:
        return 0;
    }
}

// The layer a layer op works on (effects._LAYER_OF), or -1.
static int32_t layer_of(uint32_t code) {
    switch (code) {
    case US_OP_BG_FADE:
    case US_OP_BG_RULE:
    case US_OP_BG_SEQ:
        return US_PLAY_L_BACKGROUND;
    case US_OP_FILTER:
    case US_OP_FILTER_OFF:
        return US_PLAY_L_FILTER;
    case US_OP_BLUR:
    case US_OP_BLUR_OFF:
        return US_PLAY_L_BLUR;
    case US_OP_MAGNIFY:
    case US_OP_MAGNIFY_OFF:
        return US_PLAY_L_MAGNIFY;
    case US_OP_DIFFUSE:
    case US_OP_DIFFUSE_OFF:
        return US_PLAY_L_DIFFUSION;
    case US_OP_PARTICLES:
    case US_OP_PARTICLES_OFF:
        return US_PLAY_L_PARTICLES;
    case US_OP_RAIN:
        return US_PLAY_L_RAIN;
    default:
        return -1;
    }
}

// The ops whose original fades its layer with the engine's layer fade or shows its filter (effects.PRESENTS).
bool us_play_presents_op(uint32_t code) {
    return layer_of(code) >= 0;
}

static bool layer_off_op(uint32_t code) {
    return code == US_OP_BLUR_OFF || code == US_OP_MAGNIFY_OFF || code == US_OP_DIFFUSE_OFF ||
           code == US_OP_FILTER_OFF || code == US_OP_PARTICLES_OFF;
}

// The removals that hold their procedure's fixed waits around their fade on a shown layer (effects.HELD).
bool us_play_held_op(uint32_t code) {
    return code == US_OP_BLUR_OFF || code == US_OP_MAGNIFY_OFF || code == US_OP_DIFFUSE_OFF || code == US_OP_FILTER_OFF;
}

// Whether a layer op changes its layer (a start of one that runs or a stop of one not shown does not), and the
// layer's state after it.
static bool layer_changes(us_play_t *p, const us_op_t *op, uint32_t layer) {
    us_play_ledger_t *s = p->led;
    const uint32_t code = (uint32_t)op->code;
    const bool on = !layer_off_op(code) && (code != US_OP_RAIN || op->u.rain.on != 0u);
    const bool gated_kind = code == US_OP_PARTICLES || layer_off_op(code) || code == US_OP_RAIN;
    if (gated_kind && ((s->layers & (1u << layer)) != 0u) == on) {
        return false;
    }
    s->layers = on ? s->layers | (1u << layer) : s->layers & ~(1u << layer);
    return true;
}

// A RAIN that changes the rain layer: started, it redraws from now; stopped, until its fade-out's end.
static void rain_layer(us_play_t *p, const us_op_rain_t *o, int64_t now) {
    us_play_ledger_t *s = p->led;
    if (o->on != 0u) {
        s->rain = true;
        s->rain_start = now;
        s->rain_interval = us_play_us(o->redraw);
        s->rain_until = US_PLAY_ENDLESS;
    } else if (s->rain) {
        s->rain_until = now + us_play_gate(p, us_play_us(o->time));
    }
}

static uint32_t op_time_ms(const us_op_t *op) {
    switch ((uint32_t)op->code) {
    case US_OP_BG_FADE:
        return op->u.bg_fade.time;
    case US_OP_BG_RULE:
        return op->u.bg_rule.time;
    case US_OP_BG_SEQ:
        return op->u.bg_seq.time;
    case US_OP_FILTER:
        return op->u.filter.time;
    case US_OP_FILTER_OFF:
        return op->u.filter_off.time;
    case US_OP_BLUR:
        return op->u.blur.time;
    case US_OP_BLUR_OFF:
        return op->u.blur_off.time;
    case US_OP_MAGNIFY:
        return op->u.magnify.time;
    case US_OP_MAGNIFY_OFF:
        return op->u.magnify_off.time;
    case US_OP_DIFFUSE:
        return op->u.diffuse.time;
    case US_OP_DIFFUSE_OFF:
        return op->u.diffuse_off.time;
    case US_OP_PARTICLES:
        return op->u.particles.time;
    case US_OP_PARTICLES_OFF:
        return op->u.particles_off.time;
    case US_OP_RAIN:
        return op->u.rain.time;
    case US_OP_COMMIT_FADE:
        return op->u.commit_fade.time;
    case US_OP_COMMIT_RULE:
        return op->u.commit_rule.time;
    case US_OP_COMMIT_MOVE:
        return op->u.commit_move.time;
    default:
        return 0;
    }
}

static uint32_t shake_changes(us_play_t *p, const us_op_t *op, int64_t now, change_t *out) {
    if (op->code == US_OP_SHAKE) {
        const us_op_shake_t *o = &op->u.shake;
        if (us_play_is_object(o->target) && !shown(p, o->target)) {
            return 0; // an object that shows nothing is not shaken
        }
        const int64_t ms = shake_ms(p, o);
        us_play_ticks_t *k = &p->led->shakes[us_play_target_index(o->target)];
        *k = shake_grid(p, now, us_play_us(o->tick));
        int64_t dur = US_PLAY_ENDLESS;
        if (ms != US_PLAY_NONE) {
            const int64_t span = us_play_us(ms);
            const int64_t last = tick_at(k, us_play_floordiv(span, k->step)) + span % k->step;
            dur = us_play_max(0, manager_end(p, now, last) - now);
        }
        out[0] = (change_t){shake_key(o->target), dur};
        return 1;
    }
    const int64_t end = settle_end(p, op->u.shake_stop.target, now, (int64_t)op->u.shake_stop.settle);
    if (end == US_PLAY_NONE) {
        return 0; // nothing running: nothing to settle, no time
    }
    out[0] = (change_t){shake_key(op->u.shake_stop.target), us_play_max(0, end - now)};
    return 1;
}

// The changes op `op` starts at `now`, before the effect gate (effects.effects); `track_ms` an OBJ_TRACK's length
// (US_PLAY_NONE: looping).
static uint32_t changes_of(us_play_t *p, const us_op_t *op, int64_t now, int64_t track_ms, change_t *out) {
    const uint32_t code = (uint32_t)op->code;
    if (code == US_OP_SHAKE || code == US_OP_SHAKE_STOP) {
        return shake_changes(p, op, now, out);
    }
    if (code == US_OP_XFORM) {
        out[0] = (change_t){us_play_key(op->u.xform.target, US_PLAY_LP_XFORM), us_play_us(op->u.xform.time)};
        return us_play_is_object(op->u.xform.target) ? 0u : 1u;
    }
    if (code == US_OP_TINT) {
        out[0] = (change_t){us_play_key(op->u.tint.target, US_PLAY_LP_TINT), us_play_us(op->u.tint.time)};
        return us_play_is_object(op->u.tint.target) ? 0u : 1u;
    }
    if (code == US_OP_QUAKE) { // the last step is its end: (frames x cycles - 1) steps
        const int64_t steps = us_play_max(0, (int64_t)op->u.quake.frames * (int64_t)op->u.quake.cycles - 1);
        out[0] =
            (change_t){us_play_key(US_TARGET_SCREEN, US_PLAY_LP_OWN), us_play_us(steps * (int64_t)op->u.quake.step)};
        return 1;
    }
    const int32_t layer = layer_of(code);
    if (layer >= 0) {
        if (!layer_changes(p, op, (uint32_t)layer)) {
            return 0;
        }
        if (code == US_OP_RAIN) {
            rain_layer(p, &op->u.rain, now);
        }
        out[0] = (change_t){us_play_key(layer_target((uint32_t)layer), US_PLAY_LP_OWN), us_play_us(op_time_ms(op))};
        return 1;
    }
    if (code == US_OP_COMMIT_FADE || code == US_OP_COMMIT_RULE || code == US_OP_COMMIT_MOVE) {
        out[0] = (change_t){us_play_key(US_TARGET_SCENE, US_PLAY_LP_OWN), us_play_us(op_time_ms(op))};
        return 1;
    }
    return object_changes(p, op, track_ms, out);
}

// ---- the effects an op starts, at `now`
// -----------------------------------------------------------------------------------

static bool idle_change(const us_play_t *p, const us_op_t *op, const change_t *c, uint32_t n);
static uint32_t idle_object(const us_op_t *op);

// Starts (or stages) the effects of op `op` at `now` (the media procedure's middle, timeline.media): the changes
// through the effect gate, their requesters, the presented end states, the quake's hold, the levels; whether the op
// acted (an op of a layer that changes nothing presents nothing).
bool us_play_effects_start(us_play_t *p, const us_op_t *op, int64_t now, bool staged, int64_t track_ms) {
    us_play_ledger_t *s = p->led;
    change_t c[8];
    uint32_t n = changes_of(p, op, now, track_ms, c);
    bool acted = !us_play_presents_op((uint32_t)op->code);
    for (uint32_t i = 0; i < n; i++) {
        c[i].dur = us_play_gate(p, c[i].dur);
    }
    if (staged && idle_change(p, op, c, n)) { // its commit waits for its record only (ruling W3-R44)
        s->idle |= 1ull << idle_object(op);
        n = 0;
    }
    for (uint32_t i = 0; i < n; i++) {
        acted = true;
        us_play_rq_t r;
        const bool has = us_play_rq_of(p, op, c[i].key, &r);
        if (staged) {
            US_ASSERT(s->staged_count < US_PLAY_STAGED);
            s->staged[s->staged_count++] = (us_play_staged_t){.dur = c[i].dur,
                                                              .rq = r,
                                                              .key = (uint16_t)c[i].key,
                                                              .has_rq = has ? 1u : 0u,
                                                              .set = op->code == US_OP_OBJ_SET ? 1u : 0u};
            continue;
        }
        us_play_fx_start(p, c[i].key, now, c[i].dur, US_PLAY_NONE, has ? &r : NULL);
        const int32_t layer = layer_of((uint32_t)op->code);
        if (layer >= 0) { // its end state presented at the next vblank, whatever its time (W3-R34)
            s->presented[layer] = us_play_yields(p, now, 1u);
        }
        if (op->code == US_OP_QUAKE && c[i].dur != 0) { // it holds every present until it ends (A-16 2.5)
            s->quake = true;
            s->quake_start = now;
            s->quake_end = now + c[i].dur;
            s->quake_held = false;
        }
    }
    uint32_t last = UINT32_MAX;
    for (uint32_t i = 0; i < n; i++) {
        const uint32_t target = us_play_key_target(c[i].key);
        if (target != last) {
            us_play_rq_track(p, op, target);
            last = target;
        }
    }
    return acted;
}

// Whether a staged object op draws nothing when its batch applies: its object shows nothing, it gives it no picture
// and it starts no timed effect (ruling W3-R44).
static bool idle_change(const us_play_t *p, const us_op_t *op, const change_t *c, uint32_t n) {
    const uint32_t code = (uint32_t)op->code;
    uint32_t obj = 0;
    switch (code) {
    case US_OP_OBJ_XFADE:
        if ((op->u.obj_xfade.flags & (uint32_t)US_OBJ_FLAGS_ONLY_SHOWN) == 0u) {
            return false;
        }
        obj = op->u.obj_xfade.obj;
        break;
    case US_OP_OBJ_REMOVE:
        obj = op->u.obj_remove.obj;
        break;
    case US_OP_OBJ_TWEEN:
        obj = op->u.obj_tween.obj;
        break;
    case US_OP_OBJ_TRACK:
        obj = op->u.obj_track.obj;
        break;
    default:
        return false;
    }
    if (shown(p, obj)) {
        return false;
    }
    for (uint32_t i = 0; i < n; i++) {
        if (c[i].dur != 0) {
            return false;
        }
    }
    return true;
}

// The object a staged op that draws nothing names (idle_change's).
static uint32_t idle_object(const us_op_t *op) {
    switch ((uint32_t)op->code) {
    case US_OP_OBJ_XFADE:
        return op->u.obj_xfade.obj;
    case US_OP_OBJ_REMOVE:
        return op->u.obj_remove.obj;
    case US_OP_OBJ_TWEEN:
        return op->u.obj_tween.obj;
    default:
        return op->u.obj_track.obj;
    }
}

// ---- an object's stop
// -------------------------------------------------------------------------------------------------------

static bool stops(uint32_t code) {
    return code == US_OP_OBJ_SET || code == US_OP_OBJ_TWEEN || code == US_OP_OBJ_REMOVE || code == US_OP_OBJ_TRACK ||
           code == US_OP_OBJ_SCROLL;
}

static void stop_operands(const us_op_t *op, uint32_t *obj, uint32_t *stop, uint32_t *stop_new) {
    switch ((uint32_t)op->code) {
    case US_OP_OBJ_SET:
        *obj = op->u.obj_set.obj, *stop = op->u.obj_set.stop, *stop_new = op->u.obj_set.stop_new;
        return;
    case US_OP_OBJ_TWEEN:
        *obj = op->u.obj_tween.obj, *stop = op->u.obj_tween.stop, *stop_new = op->u.obj_tween.stop_new;
        return;
    case US_OP_OBJ_REMOVE:
        *obj = op->u.obj_remove.obj, *stop = op->u.obj_remove.stop, *stop_new = op->u.obj_remove.stop_new;
        return;
    case US_OP_OBJ_TRACK:
        *obj = op->u.obj_track.obj, *stop = op->u.obj_track.stop, *stop_new = op->u.obj_track.stop_new;
        return;
    default:
        *obj = op->u.obj_scroll.obj, *stop = op->u.obj_scroll.stop, *stop_new = op->u.obj_scroll.stop_new;
        return;
    }
}

int64_t us_play_stop_motion(us_play_t *p, const us_op_t *op, int64_t now) {
    us_play_ledger_t *s = p->led;
    if (!stops((uint32_t)op->code)) {
        return now;
    }
    uint32_t obj = 0;
    uint32_t stop = 0;
    uint32_t stop_new = 0;
    stop_operands(op, &obj, &stop, &stop_new);
    const bool scroll = op->code == US_OP_OBJ_SCROLL;
    if (stop != 0u) { // a removal's record is its object's motion until it ends (W3-R34)
        now = us_play_stop_removal(p, obj, now, stop_new);
    } else {
        if (scroll) {
            s->scrolls = op->u.obj_scroll.speed != 0 ? s->scrolls | (1ull << obj) : s->scrolls & ~(1ull << obj);
            s->moved[obj] = now;
        }
        return now;
    }
    uint32_t moving = 0;
    for (uint32_t q = 0; q < 5u; q++) {
        const us_play_fx_t *f = &s->fx[us_play_key(obj, q)];
        if (f->on && (f->effect == US_PLAY_ENDLESS || f->effect > now)) {
            moving |= 1u << q;
        }
    }
    const bool fresh = s->moved[obj] != US_PLAY_NONE && us_play_frame(p, s->moved[obj]) == us_play_frame(p, now);
    const bool scrolling = (s->scrolls & (1ull << obj)) != 0u;
    const int64_t held = moving != 0u || scrolling ? us_play_handoff(p, now, fresh ? stop_new : stop) : now;
    for (uint32_t q = 0; q < 5u; q++) { // the manager's pass ends it while the op holds
        if ((moving & (1u << q)) != 0u) {
            s->fx[us_play_key(obj, q)].effect = held;
            s->fx[us_play_key(obj, q)].end = held;
        }
    }
    s->scrolls &= ~(1ull << obj);
    if (scroll && op->u.obj_scroll.speed != 0) {
        s->scrolls |= 1ull << obj;
        s->moved[obj] = held;
    }
    return held;
}

// ---- waits on effects
// -------------------------------------------------------------------------------------------------------

// A wait on effects that ended by `end` resumes in the pass after their end steps (effects.consumed).
void us_play_consumed(us_play_t *p, uint32_t key, int64_t end) {
    us_play_fx_t *f = &p->led->fx[key];
    if (!f->on || f->end == US_PLAY_ENDLESS || f->end > end || !f->has_rq) {
        return;
    }
    const int64_t after = us_play_after_end(p, &f->rq, f->end);
    if (after != US_PLAY_NONE && after > end) {
        f->taken = f->taken != US_PLAY_NONE && f->taken > end ? f->taken : end;
    } else {
        f->has_rq = 0;
        f->taken = US_PLAY_NONE;
    }
}

// Whether `key` belongs to `target` as WAIT_FX names it (the scene: the objects, the background and the scene).
static bool of_target(uint32_t key, uint32_t target) {
    const uint32_t t = us_play_key_target(key);
    return t == target || (target == US_TARGET_SCENE && (us_play_is_object(t) || t == US_TARGET_BACKGROUND));
}

// When a WAIT_FX on `target` from `now` ends (effects._wait_fx_end): its effects' ends, its layers' end states'
// presents; skip mode ends the rest at once but a record's loop.
static int64_t wait_fx_end(us_play_t *p, uint32_t target, uint32_t flags, int64_t now) {
    const us_play_ledger_t *s = p->led;
    const int64_t shown_at = us_play_wait_shown(p, target, now);
    if (p->skipping && (flags & (uint32_t)US_WAIT_FLAGS_RECORD) == 0u) {
        return shown_at;
    }
    int64_t end = shown_at;
    for (uint32_t k = 0; k < US_PLAY_KEYS; k++) {
        const us_play_fx_t *f = &s->fx[k];
        if (!f->on || f->effect == US_PLAY_ENDLESS || !of_target(k, target)) {
            continue;
        }
        // a shake's wait resumes at the pass after the motion manager's that ends it (ruling W3-R45)
        end = us_play_max(end, is_shake_key(k) ? us_play_yields(p, f->effect, 1u) : f->effect);
    }
    return (flags & (uint32_t)US_WAIT_FLAGS_POLLED) != 0u ? us_play_polled(p, now, end) : end;
}

void us_play_wait_end(us_play_t *p, uint32_t target, int64_t t) {
    us_play_ledger_t *s = p->led;
    for (uint32_t k = 0; k < US_PLAY_KEYS; k++) {
        us_play_fx_t *f = &s->fx[k];
        if (f->on && f->effect != US_PLAY_ENDLESS && f->effect > t && of_target(k, target) && !is_shake_key(k)) {
            f->effect = t;
            f->end = t;
        }
    }
}

int64_t us_play_wait_shown(const us_play_t *p, uint32_t target, int64_t t) {
    const us_play_ledger_t *s = p->led;
    int64_t shown = t;
    for (uint32_t l = 0; l < US_PLAY_LAYERS; l++) {
        const uint32_t lt = layer_target(l);
        if (s->presented[l] != US_PLAY_NONE &&
            (lt == target || (target == US_TARGET_SCENE && lt == US_TARGET_BACKGROUND))) {
            shown = us_play_max(shown, s->presented[l]);
        }
    }
    return shown;
}

int64_t us_play_wait_fx(us_play_t *p, uint32_t target, uint32_t flags, int64_t now) {
    us_play_ledger_t *s = p->led;
    if (us_play_is_object(target) && s->removal[target].on) {
        while (s->removal[target].on) {
            now = us_play_loop_yield(p, now);
        }
        return now;
    }
    const int64_t end = wait_fx_end(p, target, flags, now);
    us_play_take(p, end); // it returns in the pass after its effects' end steps'
    return end;
}

// A HELD removal's fade start after its lead, on a shown layer (effects.held_lead); US_PLAY_NONE: it holds nothing.
int64_t us_play_held_lead(us_play_t *p, const us_op_t *op, int64_t now) {
    const uint32_t code = (uint32_t)op->code;
    if (!us_play_held_op(code) || (p->led->layers & (1u << (uint32_t)layer_of(code))) == 0u) {
        return US_PLAY_NONE;
    }
    const uint32_t lead = code == US_OP_FILTER_OFF    ? op->u.filter_off.lead
                          : code == US_OP_BLUR_OFF    ? op->u.blur_off.lead
                          : code == US_OP_MAGNIFY_OFF ? op->u.magnify_off.lead
                                                      : op->u.diffuse_off.lead;
    const int64_t at = now + us_play_gate(p, us_play_us(lead));
    us_play_catch_up(p, at);
    return at;
}

// When a HELD removal whose fade started at `at` ends: its fade waited for as WAIT_FX on its layer, then its tail.
int64_t us_play_held_end(us_play_t *p, const us_op_t *op, int64_t at) {
    const uint32_t code = (uint32_t)op->code;
    const int64_t end = wait_fx_end(p, layer_target((uint32_t)layer_of(code)), 0, at);
    us_play_take(p, end);
    const uint32_t tail = code == US_OP_FILTER_OFF    ? op->u.filter_off.tail
                          : code == US_OP_BLUR_OFF    ? op->u.blur_off.tail
                          : code == US_OP_MAGNIFY_OFF ? op->u.magnify_off.tail
                                                      : op->u.diffuse_off.tail;
    return end + us_play_gate(p, us_play_us(tail));
}

// ---- what is shown (effects.shown_op)
// OBJ_REMOVE's picture: with `free` (immediate) a record that frees it later, else gone at its fade's end, its endless
// motions with it.
static void removed(us_play_t *p, const us_op_obj_remove_t *o, int64_t now, bool staged) {
    us_play_ledger_t *s = p->led;
    if (o->obj >= US_LIMIT_OBJECTS) {
        return; // refused before the procedure (us_play_target_ok)
    }
    if (o->free != 0u && !staged) { // freed when its record ends (W3-R34)
        if (shown(p, o->obj) || s->anim[o->obj].on) {
            us_play_removal_add(p, o->obj, now + (shown(p, o->obj) ? us_play_gate(p, us_play_us(o->fade)) : 0));
        }
        return;
    }
    const int64_t until = now + us_play_gate(p, us_play_us(o->fade));
    s->shown &= ~(1ull << o->obj);
    s->scrolls &= ~(1ull << o->obj);
    for (uint32_t q = 0; q < US_PLAY_OBJ_PROPS; q++) {
        us_play_fx_t *f = &s->fx[us_play_key(o->obj, q)];
        if (f->on && f->end == US_PLAY_ENDLESS) {
            f->end = until;
        }
    }
}

// -----------------------------------------------------------------------------------------

void us_play_shown_op(us_play_t *p, const us_op_t *op, int64_t now, bool staged) {
    us_play_ledger_t *s = p->led;
    switch ((uint32_t)op->code) {
    case US_OP_OBJ_SET:
        s->shown |= op->u.obj_set.asset != 0u ? 1ull << op->u.obj_set.obj : 0u;
        return;
    case US_OP_OBJ_XFADE:
        if ((shown(p, op->u.obj_xfade.obj) || (op->u.obj_xfade.flags & (uint32_t)US_OBJ_FLAGS_ONLY_SHOWN) == 0u) &&
            op->u.obj_xfade.asset != 0u) {
            s->shown |= 1ull << op->u.obj_xfade.obj;
        }
        return;
    case US_OP_OBJ_REMOVE:
        removed(p, &op->u.obj_remove, now, staged);
        return;
    default: // the background
        s->bg_shown = true;
        return;
    }
}

bool us_play_obj_shown(const us_play_t *p, uint32_t obj) {
    return shown(p, obj);
}

uint32_t us_play_shake_key(uint32_t target) {
    return shake_key(target);
}

bool us_play_is_shake_key(uint32_t key) {
    return is_shake_key(key);
}
