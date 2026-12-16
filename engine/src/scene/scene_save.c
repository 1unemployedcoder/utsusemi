// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The scene's part of a game save (spec/formats.toml [save.game] scene; ADR-0050, ADR-0017, ADR-0019): one walk over
// the scene's state that writes it, or reads it back to check, look up or restore it, so the two directions cannot
// drift apart. Ids that a build assigns never reach the record: assets, masks and tracks go by asset key, curves by
// curve key (us_scene_keys_t, play's mapping); positions and scales are the scene's own canvas units and every time
// is on the session clock, which the save's position carries. Only objects that differ from an object never set are
// written, each with the effects, outgoing layer, shake and sway it has.
//
// Layout (version 1), in order: now_us u64, pass_us u64; the background (kind u8, mask key, soft u32, its change's
// tween, the current and the previous picture: key, sequence anchor and end u64, frames and rate u32, layer; its
// shake); the scene band's layer; the camera's two tweens; the six effect layers (level tween, shown u8, off u8, eight
// u32 parameters, the rain's first its mask's key); the quake; the window (level tween, shake, shown, style, faded,
// bar u8); the transition; the objects (count u8, each its index u8 and its fields); the batch (count u8, each its op's
// code u8, its operand words with assets and curves by key, its facts). A tween is start u64, duration u32, from and
// to i32, curve key, on u8; a layer five tweens and the reciprocal bit u8.

#include <stddef.h>
#include <string.h>

#include "base/us_assert.h"
#include "scene/scene_int.h"

// The objects' and the batch's counts fit a byte.
_Static_assert(US_LIMIT_OBJECTS <= 255u && US_LIMIT_STAGED_BATCH <= 255u, "a count of the scene save is a u8");

// The largest object record (its base fields, six effects, outgoing layer, shake, sway: the walk's sizes) and the
// room the default object's check writes one into; the record of an object never set (no effect, part or key).
#define OBJ_RECORD  1024u
#define REST_RECORD 128u

// The record of an object never set, written once (obj_default compares every object's record with it).
static struct {
    uint8_t rest[REST_RECORD];
    uint32_t rest_bytes;
} s_rest;

// A walk over the scene's state: writing it (`write`), or reading it to check its bytes (`keys` NULL), look its keys
// up, or restore it (`apply`).
typedef struct io_t {
    us_serial_t *s;
    const us_scene_keys_t *keys;
    bool write;
    bool apply;
    us_err_t err; // the first failure
} io_t;

static void fail(io_t *io, us_err_t err) {
    io->err = io->err == US_OK ? err : io->err;
}

static void io_u8(io_t *io, uint8_t *v) {
    if (io->write) {
        us_serial_put_u8(io->s, *v);
    } else {
        *v = us_serial_get_u8(io->s);
    }
}

static void io_u16(io_t *io, uint16_t *v) {
    if (io->write) {
        us_serial_put_u16(io->s, *v);
    } else {
        *v = us_serial_get_u16(io->s);
    }
}

static void io_u32(io_t *io, uint32_t *v) {
    if (io->write) {
        us_serial_put_u32(io->s, *v);
    } else {
        *v = us_serial_get_u32(io->s);
    }
}

static void io_i32(io_t *io, int32_t *v) {
    if (io->write) {
        us_serial_put_i32(io->s, *v);
    } else {
        *v = us_serial_get_i32(io->s);
    }
}

static void io_u64(io_t *io, uint64_t *v) {
    if (io->write) {
        us_serial_put_u64(io->s, *v);
    } else {
        *v = us_serial_get_u64(io->s);
    }
}

static void io_i32s(io_t *io, int32_t *v, uint32_t n) {
    for (uint32_t i = 0; i < n; i++) {
        io_i32(io, &v[i]);
    }
}

// A flag byte read back: 0 or 1.
static void io_bit(io_t *io, uint8_t *v) {
    io_u8(io, v);
    if (*v > 1u) {
        fail(io, US_E_SAVE_CORRUPT);
    }
}

// An asset id as its key (0: none). Read with no mapping, a present asset becomes a placeholder id.
static void io_asset(io_t *io, uint32_t *id) {
    uint64_t key = 0;
    if (io->write) {
        if (*id != 0u && !io->keys->asset_key(io->keys->ctx, *id, &key)) {
            fail(io, US_E_SAVE_FAILED);
        }
        us_serial_put_u64(io->s, key);
        return;
    }
    key = us_serial_get_u64(io->s);
    *id = key != 0u ? 1u : 0u;
    if (key != 0u && io->keys != NULL && !io->keys->asset_id(io->keys->ctx, key, id)) {
        fail(io, US_E_SAVE_REVISION);
    }
}

// A curve index as its key (index 0, the linear curve, is key 0).
static void io_curve(io_t *io, uint32_t *curve) {
    uint64_t key = 0;
    if (io->write) {
        if (*curve != 0u && !io->keys->curve_key(io->keys->ctx, *curve, &key)) {
            fail(io, US_E_SAVE_FAILED);
        }
        us_serial_put_u64(io->s, key);
        return;
    }
    key = us_serial_get_u64(io->s);
    *curve = 0;
    if (key != 0u && io->keys != NULL && !io->keys->curve_index(io->keys->ctx, key, curve)) {
        fail(io, US_E_SAVE_REVISION);
    }
}

static void io_curve8(io_t *io, uint8_t *curve) {
    uint32_t c = *curve;
    io_curve(io, &c);
    *curve = c <= UINT8_MAX ? (uint8_t)c : 0u;
}

// A track's bytes as its asset's key; read back, its resident bytes (NULL until they are, or with no mapping).
static void io_track(io_t *io, const uint8_t **track) {
    uint32_t asset = 0;
    if (io->write && !io->keys->track_asset(io->keys->ctx, *track, &asset)) {
        fail(io, US_E_SAVE_FAILED);
    }
    io_asset(io, &asset);
    if (io->write) {
        return;
    }
    uint32_t bytes = 0;
    *track = NULL;
    if (io->keys != NULL && io->err == US_OK && !io->keys->track_bytes(io->keys->ctx, asset, track, &bytes)) {
        fail(io, US_E_SAVE_REVISION);
    }
    US_ASSERT(!io->apply || io->err != US_OK || *track != NULL); // play applies once every track is resident
}

// ---- the parts ------------------------------------------------------------------------------------------------------

static void io_tween(io_t *io, us_scene_tween_t *w) {
    io_u64(io, &w->start_us);
    io_u32(io, &w->dur_us);
    io_i32(io, &w->from);
    io_i32(io, &w->to);
    io_curve8(io, &w->curve);
    io_bit(io, &w->on);
}

static void io_layer(io_t *io, us_scene_layer_t *l) {
    for (uint32_t i = 0; i < 5u; i++) {
        io_tween(io, &l->v[i]);
    }
    io_bit(io, &l->recip);
}

static void io_shake(io_t *io, us_scene_shake_t *k) {
    io_i32(io, &k->amp);
    io_i32(io, &k->dir);
    io_i32(io, &k->spread);
    io_i32(io, &k->unit);
    uint32_t *const u[10] = {&k->seg_ticks, &k->tick_us,  &k->decay, &k->count,    &k->segs,
                             &k->k,         &k->distance, &k->rng,   &k->settle_n, &k->settle_k};
    for (uint32_t i = 0; i < 10u; i++) {
        io_u32(io, u[i]);
    }
    io_i32s(io, k->p, 3u);
    io_i32s(io, k->q, 3u);
    io_i32s(io, k->off, 3u);
    io_bit(io, &k->on);
    io_bit(io, &k->depth);
    io_bit(io, &k->settling);
}

static void io_sway(io_t *io, us_scene_sway_t *w) {
    io_u32(io, &w->period);
    io_u32(io, &w->phase);
    int32_t *const v[6] = {&w->amp, &w->speed, &w->amp0, &w->speed0, &w->amp1, &w->speed1};
    for (uint32_t i = 0; i < 6u; i++) {
        io_i32(io, v[i]);
    }
    io_u32(io, &w->n);
    io_u32(io, &w->k);
    io_u32(io, &w->tick_us);
    io_i32(io, &w->unit);
    io_bit(io, &w->on);
}

static void io_pic(io_t *io, us_scene_pic_t *p) {
    io_asset(io, &p->asset);
    io_u64(io, &p->seq_anchor_us);
    io_u64(io, &p->seq_end_us);
    io_u32(io, &p->seq_frames);
    io_u32(io, &p->seq_fps);
    io_layer(io, &p->layer);
}

static void io_bg(io_t *io, us_scene_bg_t *b) {
    io_u8(io, &b->kind);
    if (b->kind != 0u && b->kind != US_OP_BG_FADE && b->kind != US_OP_BG_RULE && b->kind != US_OP_BG_SEQ) {
        fail(io, US_E_SAVE_CORRUPT);
    }
    io_asset(io, &b->mask);
    io_u32(io, &b->soft);
    if (b->soft > US_SCENE_SOFT_MAX) {
        fail(io, US_E_SAVE_CORRUPT);
    }
    io_tween(io, &b->change);
    io_pic(io, &b->cur);
    io_pic(io, &b->prev);
    io_shake(io, &b->shake);
}

static void io_effect(io_t *io, us_scene_layer_fx_t *e, uint32_t index) {
    io_tween(io, &e->level);
    io_bit(io, &e->shown);
    io_bit(io, &e->off);
    for (uint32_t i = 0; i < 8u; i++) {
        if ((index == US_SCENE_E_RAIN && i == 0u) || (index == US_SCENE_E_PARTICLES && i == US_SCENE_P_PICTURE)) {
            io_asset(io, &e->p[i]); // RAIN's mask, the lights' system picture: assets, by key (ruling LR-45)
        } else {
            io_u32(io, &e->p[i]);
        }
    }
}

static void io_quake(io_t *io, us_scene_quake_t *q) {
    io_u64(io, &q->start_us);
    io_u32(io, &q->step_us);
    io_u32(io, &q->steps);
    io_i32(io, &q->amp);
    io_i32(io, &q->f);
    io_i32(io, &q->stride);
    io_i32s(io, q->corner_s, 2u);
    io_i32s(io, q->corner_e, 2u);
    io_i32s(io, q->off, 2u);
    uint32_t *const u[5] = {&q->frames, &q->cycles, &q->cycle, &q->decay, &q->rng};
    for (uint32_t i = 0; i < 5u; i++) {
        io_u32(io, u[i]);
    }
    io_i32(io, &q->unit);
    io_u8(io, &q->pattern);
    io_bit(io, &q->on);
}

static void io_window(io_t *io, us_scene_window_t *w) {
    io_tween(io, &w->level);
    io_shake(io, &w->shake);
    io_bit(io, &w->shown);
    io_u8(io, &w->style);
    io_bit(io, &w->faded);
    io_bit(io, &w->bar);
    w->faded = io->write ? w->faded : 0u; // every session starts unfaded, a loaded one too (script.md section 10)
}

static void io_transition(io_t *io, us_scene_transition_t *t) {
    io_u64(io, &t->snap_us);
    io_u64(io, &t->start_us);
    io_u32(io, &t->half_us);
    io_u32(io, &t->hold_us);
    io_asset(io, &t->mask);
    io_u32(io, &t->soft);
    io_u32(io, &t->scale);
    io_u32(io, &t->clear_below);
    io_u32(io, &t->owned);
    io_u8(io, &t->kind);
    io_u8(io, &t->mode);
    io_curve8(io, &t->curve);
    io_u8(io, &t->state);
    io_bit(io, &t->gated);
    const bool kind_ok = t->kind == 0u || (t->kind >= US_OP_COMMIT_FADE && t->kind <= US_OP_COMMIT_MOVE);
    if (!kind_ok || t->state > US_SCENE_TR_RUNNING || t->owned > US_LIMIT_STAGED_BATCH || t->soft > US_SCENE_SOFT_MAX) {
        fail(io, US_E_SAVE_CORRUPT);
    }
}

// ---- objects ------------------------------------------------------------------------------------------------------

static void io_fx(io_t *io, us_scene_fx_t *fx) {
    io_u8(io, &fx->kind);
    io_u8(io, &fx->props);
    if (fx->kind < US_SCENE_FX_SET || fx->kind > US_SCENE_FX_TRACK || (fx->props & ~US_SCENE_PROPS_ALL) != 0u) {
        fail(io, US_E_SAVE_CORRUPT);
        return; // the rest of its layout depends on its kind
    }
    io_curve8(io, &fx->curve_move);
    io_curve8(io, &fx->curve_rot);
    io_u64(io, &fx->start_us);
    io_u32(io, &fx->dur_us);
    io_i32s(io, fx->from, US_SCENE_PROPS);
    io_i32s(io, fx->to, US_SCENE_PROPS);
    if (fx->kind == US_SCENE_FX_XFADE) {
        io_asset(io, &fx->old_asset); // the picture faded from
    } else {
        io_u32(io, &fx->old_asset); // a removal's hold for its record
    }
    io_i32(io, &fx->old_origin_x);
    io_i32(io, &fx->old_origin_y);
    if (fx->kind == US_SCENE_FX_TRACK) {
        io_track(io, &fx->track);
    } else {
        fx->track = NULL;
    }
}

static void io_out(io_t *io, us_scene_out_t *o) {
    io_asset(io, &o->asset);
    io_u64(io, &o->start_us);
    io_u32(io, &o->dur_us);
    io_i32s(io, o->v, US_SCENE_PROPS);
    io_i32(io, &o->origin_x);
    io_i32(io, &o->origin_y);
    io_u32(io, &o->key);
    io_u32(io, &o->sway_phase);
    io_i32(io, &o->sway_amp);
    io_u8(io, &o->blend);
}

// An object's base values and flags.
static void io_obj_base(io_t *io, us_scene_obj_t *o) {
    io_asset(io, &o->asset);
    io_asset(io, &o->mask);
    io_i32s(io, o->v, US_SCENE_PROPS);
    io_i32(io, &o->origin_x);
    io_i32(io, &o->origin_y);
    io_u32(io, &o->key);
    io_i32(io, &o->scroll_speed);
    io_i32(io, &o->scroll_base);
    io_u64(io, &o->scroll_start_us);
    io_u64(io, &o->flip_start_us);
    io_u32(io, &o->flip_interval_us);
    io_u16(io, &o->flip_frames);
    io_u8(io, &o->blend);
    io_bit(io, &o->scrolling);
    io_bit(io, &o->hold);
    io_bit(io, &o->shake_out);
    io_bit(io, &o->sway_out);
}

static bool zero(const void *p, size_t n) {
    const uint8_t *b = p;
    for (size_t i = 0; i < n; i++) {
        if (b[i] != 0u) {
            return false;
        }
    }
    return true;
}

static void io_parts(io_t *io, us_scene_obj_t *o);

// An object: its base, a bit per effect slot in use and those effects, then its parts (io_parts).
static void io_obj(io_t *io, us_scene_obj_t *o) {
    io_obj_base(io, o);
    uint8_t used = 0;
    for (uint32_t i = 0; io->write && i < US_SCENE_OBJ_FX; i++) {
        used |= o->fx[i].kind != US_SCENE_FX_NONE ? (uint8_t)(1u << i) : 0u;
    }
    io_u8(io, &used);
    for (uint32_t i = 0; i < US_SCENE_OBJ_FX; i++) {
        if ((used & (1u << i)) != 0u) {
            io_fx(io, &o->fx[i]);
        } else {
            o->fx[i] = io->write ? o->fx[i] : (us_scene_fx_t){0};
        }
    }
    if ((used & ~((1u << US_SCENE_OBJ_FX) - 1u)) != 0u) {
        fail(io, US_E_SAVE_CORRUPT);
    }
    io_parts(io, o);
}

// An object's parts: a bit each for its outgoing layer, shake and sway, then those present (read back, the others
// none).
static void io_parts(io_t *io, us_scene_obj_t *o) {
    uint8_t parts = io->write ? (uint8_t)((o->out.asset != 0u ? 1u : 0u) | (o->shake.on != 0u ? 2u : 0u) |
                                          (zero(&o->sway, sizeof o->sway) ? 0u : 4u))
                              : 0u;
    io_u8(io, &parts);
    if ((parts & ~7u) != 0u) {
        fail(io, US_E_SAVE_CORRUPT);
    }
    if ((parts & 1u) != 0u) {
        io_out(io, &o->out);
    } else if (!io->write) {
        o->out = (us_scene_out_t){0};
    }
    if ((parts & 2u) != 0u) {
        io_shake(io, &o->shake);
    } else if (!io->write) {
        o->shake = (us_scene_shake_t){0};
    }
    if ((parts & 4u) != 0u) {
        io_sway(io, &o->sway);
    } else if (!io->write) {
        o->sway = (us_scene_sway_t){0};
    }
}

static uint32_t s_obj_walks; // us_scene_obj_walks

uint32_t us_scene_obj_walks(void) {
    return s_obj_walks;
}

// Whether object `o` writes as an object never set does (then it is not written): the two records compared, so the
// test cannot drift from the walk.
static bool obj_default(const io_t *io, const us_scene_obj_t *o) {
    s_obj_walks++;
    if (s_rest.rest_bytes == 0u) {
        us_scene_obj_t fresh;
        us_scene_obj_reset(&fresh);
        us_serial_t b;
        us_serial_writer(&b, s_rest.rest, sizeof s_rest.rest);
        io_t ib = {.s = &b, .keys = NULL, .write = true}; // an object never set names no asset
        io_obj(&ib, &fresh);
        US_ASSERT(us_serial_status(&b) == US_OK && ib.err == US_OK);
        s_rest.rest_bytes = b.pos;
    }
    uint8_t mine[OBJ_RECORD];
    us_serial_t a;
    us_serial_writer(&a, mine, sizeof mine);
    io_t ia = {.s = &a, .keys = io->keys, .write = true};
    io_obj(&ia, (us_scene_obj_t *)o); // a walk that writes changes nothing
    return ia.err == US_OK && us_serial_status(&a) == US_OK && a.pos == s_rest.rest_bytes &&
           memcmp(mine, s_rest.rest, a.pos) == 0;
}

// The objects that differ from an object never set (each walked once): their count, then each one's index and record.
static void objects_write(io_t *io, us_scene_t *sc) {
    _Static_assert(US_LIMIT_OBJECTS <= 64, "an object's bit in a 64-bit set");
    uint64_t set = 0;
    uint32_t n = 0;
    for (uint32_t i = 0; i < US_LIMIT_OBJECTS; i++) {
        if (!obj_default(io, &sc->obj[i])) {
            set |= (uint64_t)1u << i;
            n++;
        }
    }
    uint8_t count = (uint8_t)n; // at most US_LIMIT_OBJECTS (asserted static above)
    io_u8(io, &count);
    for (uint32_t i = 0; i < US_LIMIT_OBJECTS; i++) {
        if ((set >> i & 1u) != 0u) {
            uint8_t index = (uint8_t)i;
            io_u8(io, &index);
            io_obj(io, &sc->obj[i]);
        }
    }
}

// Reads the objects back: those not listed are objects never set.
static void objects_read(io_t *io, us_scene_t *sc) {
    uint8_t count = 0;
    io_u8(io, &count);
    if (count > US_LIMIT_OBJECTS) {
        fail(io, US_E_SAVE_CORRUPT);
        return;
    }
    uint32_t next = 0;
    for (uint32_t n = 0; n < count && io->err == US_OK; n++) {
        uint8_t index = 0;
        io_u8(io, &index);
        if (index >= US_LIMIT_OBJECTS || index < next) {
            fail(io, US_E_SAVE_CORRUPT); // the indices rise
            return;
        }
        us_scene_obj_t o;
        us_scene_obj_reset(&o);
        io_obj(io, &o);
        for (uint32_t k = next; io->apply && io->err == US_OK && k <= index; k++) {
            if (k == index) {
                sc->obj[k] = o;
            } else {
                us_scene_obj_reset(&sc->obj[k]);
            }
        }
        next = (uint32_t)index + 1u;
    }
    for (uint32_t k = next; io->apply && io->err == US_OK && k < US_LIMIT_OBJECTS; k++) {
        us_scene_obj_reset(&sc->obj[k]);
    }
}

// ---- the staged batch -----------------------------------------------------------------------------------------------

#define NONE     0xFFu
#define WORDS(T) ((uint8_t)(sizeof(T) / 4u))
#define AT(T, f) ((uint8_t)(offsetof(T, f) / 4u))

// The ops that stage (spec/bytecode.toml `staged`): their operand words, the word of the asset they name and the
// words of their curves (NONE: none).
typedef struct staged_kind_t {
    uint8_t code;
    uint8_t words;
    uint8_t asset;
    uint8_t curve[2];
} staged_kind_t;

static const staged_kind_t STAGED[] = {
    {US_OP_BG_SET, WORDS(us_op_bg_set_t), AT(us_op_bg_set_t, asset), {NONE, NONE}},
    {US_OP_OBJ_SET, WORDS(us_op_obj_set_t), AT(us_op_obj_set_t, asset), {NONE, NONE}},
    {US_OP_OBJ_TWEEN,
     WORDS(us_op_obj_tween_t),
     NONE,
     {AT(us_op_obj_tween_t, curve_move), AT(us_op_obj_tween_t, curve_rot)}},
    {US_OP_OBJ_XFADE, WORDS(us_op_obj_xfade_t), AT(us_op_obj_xfade_t, asset), {NONE, NONE}},
    {US_OP_OBJ_REMOVE, WORDS(us_op_obj_remove_t), NONE, {NONE, NONE}},
    {US_OP_OBJ_TRACK, WORDS(us_op_obj_track_t), AT(us_op_obj_track_t, track), {NONE, NONE}},
    {US_OP_OBJ_MASK, WORDS(us_op_obj_mask_t), AT(us_op_obj_mask_t, mask), {NONE, NONE}},
    {US_OP_CAMERA, WORDS(us_op_camera_t), NONE, {AT(us_op_camera_t, curve), NONE}},
    {US_OP_PARTICLES_OFF, WORDS(us_op_particles_off_t), NONE, {NONE, NONE}},
    {US_OP_RAIN, WORDS(us_op_rain_t), AT(us_op_rain_t, mask), {NONE, NONE}},
};

// Copies `n` bytes (an op's operand words, which every op struct lays out as u32 and i32 fields).
static void copy_bytes(void *dst, const void *src, size_t n) {
    uint8_t *d = dst;
    const uint8_t *from = src;
    for (size_t i = 0; i < n; i++) {
        d[i] = from[i];
    }
}

static const staged_kind_t *staged_kind(uint32_t code) {
    for (uint32_t i = 0; i < sizeof STAGED / sizeof STAGED[0]; i++) {
        if (STAGED[i].code == code) {
            return &STAGED[i];
        }
    }
    return NULL;
}

// A staged op: its code, its operand words (its asset and curves by key), its facts (a track's bytes from its asset).
static void io_staged(io_t *io, us_scene_staged_t *e) {
    uint8_t code = (uint8_t)e->op.code;
    io_u8(io, &code);
    const staged_kind_t *k = staged_kind(code);
    if (k == NULL) {
        fail(io, US_E_SAVE_CORRUPT);
        return;
    }
    uint32_t w[US_OPS_FIXED_MAX];
    copy_bytes(w, &e->op.u, (size_t)k->words * 4u);
    for (uint32_t i = 0; i < k->words; i++) {
        if (i == k->asset) {
            io_asset(io, &w[i]);
        } else if (i == k->curve[0] || i == k->curve[1]) {
            io_curve(io, &w[i]);
        } else {
            io_u32(io, &w[i]);
        }
    }
    io_i32(io, &e->facts.w_px);
    io_i32(io, &e->facts.h_px);
    io_u32(io, &e->facts.seq_frames);
    io_u32(io, &e->facts.seq_fps);
    io_i32(io, &e->facts.val);
    if (io->write) {
        return;
    }
    e->op = (us_op_t){.code = (us_opcode_t)code, .n = k->words};
    copy_bytes(&e->op.u, w, (size_t)k->words * 4u);
    e->facts.track = NULL;
    e->facts.track_bytes = 0;
    if (code == US_OP_OBJ_TRACK && io->keys != NULL && io->err == US_OK &&
        !io->keys->track_bytes(io->keys->ctx, e->op.u.obj_track.track, &e->facts.track, &e->facts.track_bytes)) {
        fail(io, US_E_SAVE_REVISION);
    }
}

// The batch; its entry count.
static uint32_t io_batch(io_t *io, us_scene_t *sc) {
    uint8_t count = (uint8_t)sc->batch_count;
    io_u8(io, &count);
    if (count > US_LIMIT_STAGED_BATCH) {
        fail(io, US_E_SAVE_CORRUPT);
        return 0;
    }
    for (uint32_t i = 0; i < count && io->err == US_OK; i++) {
        us_scene_staged_t e = sc->batch[i];
        io_staged(io, &e);
        if (io->apply && io->err == US_OK) {
            sc->batch[i] = e;
        }
    }
    if (io->apply && io->err == US_OK) {
        sc->batch_count = count;
    }
    return count;
}

// ---- the whole scene ------------------------------------------------------------------------------------------------

// The parts before the objects, each walked on a copy and restored only when the walk applies; the entries of the
// batch a pending transition owns.
static uint32_t io_fixed(io_t *io, us_scene_t *s) {
    uint64_t clock[2] = {s->now_us, s->pass_us};
    io_u64(io, &clock[0]);
    io_u64(io, &clock[1]);
    us_scene_bg_t bg = s->bg;
    io_bg(io, &bg);
    us_scene_layer_t band = s->band;
    io_layer(io, &band);
    us_scene_tween_t camera[2] = {s->camera[0], s->camera[1]};
    io_tween(io, &camera[0]);
    io_tween(io, &camera[1]);
    if (io->apply && io->err == US_OK) {
        s->now_us = clock[0];
        s->pass_us = clock[1];
        s->bg = bg;
        s->band = band;
        s->camera[0] = camera[0];
        s->camera[1] = camera[1];
    }
    for (uint32_t i = 0; i < US_SCENE_EFFECTS; i++) {
        us_scene_layer_fx_t e = s->effect[i];
        io_effect(io, &e, i);
        s->effect[i] = io->apply && io->err == US_OK ? e : s->effect[i];
    }
    us_scene_quake_t q = s->quake;
    io_quake(io, &q);
    us_scene_window_t w = s->window;
    io_window(io, &w);
    us_scene_transition_t t = s->tr;
    io_transition(io, &t);
    if (io->apply && io->err == US_OK) {
        s->quake = q;
        s->window = w;
        s->tr = t;
    }
    return t.state == US_SCENE_TR_PENDING ? t.owned : 0u; // a running one has applied its entries already
}

us_err_t us_scene_save(const us_scene_t *sc, us_serial_t *w, const us_scene_keys_t *keys) {
    io_t io = {.s = w, .keys = keys, .write = true};
    us_scene_t *walked = (us_scene_t *)sc; // a walk that writes reads its state and changes none of it
    (void)io_fixed(&io, walked);
    objects_write(&io, walked);
    (void)io_batch(&io, walked);
    const us_err_t err = us_serial_status(w);
    return io.err != US_OK ? io.err : err;
}

us_err_t us_scene_load(us_scene_t *sc, us_serial_t *r, const us_scene_keys_t *keys, bool apply) {
    US_ASSERT(!apply || keys != NULL);
    io_t io = {.s = r, .keys = keys, .write = false, .apply = apply};
    const uint32_t owned = io_fixed(&io, sc);
    objects_read(&io, sc);
    const uint32_t staged = io_batch(&io, sc);
    if (us_serial_status(r) != US_OK) {
        return US_E_SAVE_CORRUPT;
    }
    if (io.err == US_OK && owned > staged) {
        io.err = US_E_SAVE_CORRUPT; // a pending transition owning entries the batch lacks
    }
    return io.err;
}
