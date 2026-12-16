// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The session's timing state in a game save (spec/formats.toml [save.game] scene, after the scene's own part: the
// running effects' ends and present requests, the staged batch's changes and the committed scene, the motion
// manager's tick grids, the original's own threads as of the resume op's start: the animation queue, the running
// flipbooks, the removal records, the frame sequences, the rain's redraws; script.md section 5, rulings W3-R43,
// W3-R47). One walk writes it or reads it back to check or restore it; times are on the session clock, assets go by
// asset key and curves by curve key (play_save.c's mapping), and only what runs is written. The window's faded mark
// is not kept: every session starts unfaded, a loaded one too (script.md section 10); the page is rebuilt from the
// resume op (play_save.c), so no page id is kept either.
//
// Layout (version 1), in order: the effects (count u16, each its key u16, effect, end and taken i64, on and has_rq u8,
// its requester); the staged changes (count u16, each dur i64, requester, key u16, has_rq and set u8); the pending
// object changes (count u8, each key u32, asset key, obj, shows, set u8); the tick grids (count u8, each target u8,
// first and step i64); the move times (count u8, each obj u8, i64); the presented ends (ten i64); the opacities (mask
// u64, an i32 per bit); the levels (ten i32); the sort keys (count u8, each obj u8, key u32); the object and layer
// bits (shown, committed, idle, scrolls u64, layers u32, bg_shown u8); the presents clock (drawn, stepped,
// threads_at, quake_start, quake_end i64, quake and quake_held u8); the queue (count u8 of its entries, each kind
// u8, obj u8, interval i64 and the messages it stands for u32, version 4: play_clock.c queue_push; then freeing u8 and
// started u64); the flipbooks (count u8, each obj u8, start and interval i64); the
// removals (count u8, in their order, each obj u8, fade_end i64, taken and posted u8); the rain (on u8, start,
// interval, until i64); the sequences (count u8, each anchor and until i64, fps u32); the voices and the sound
// effects (per channel on u8, then key, start and end i64; a sound effect without start); the music (a key per
// channel); the next voice (on u8, channel u32, end i64), the carried voice and the timer (i64); the window and text
// (window, joined, fed u8, style and bar u32); the typing overrides (speed and scene_speed i32, scene_wait u32); the
// reading unit (its hold, the next voice's and the carried voice's holds at their plays i64, the nodes typed since its
// last turn u32; version 3, ruling LR-94). A
// requester is start and natural i64, delta i32, total u32, kind u8, curve key, staged and after u8.

#include "base/us_assert.h"
#include "play/play_int.h"

_Static_assert(US_PLAY_KEYS <= UINT16_MAX && US_PLAY_STAGED <= UINT16_MAX, "a ledger count is a u16");
_Static_assert(US_PLAY_QUEUE <= UINT8_MAX && US_PLAY_TARGETS <= UINT8_MAX, "a ledger count is a u8");

typedef struct lio_t {
    us_serial_t *s;
    const us_scene_keys_t *keys; // NULL: the bytes alone are checked
    bool write;
    bool apply;
    us_err_t err;
} lio_t;

static void fail(lio_t *io, us_err_t err) {
    io->err = io->err == US_OK ? err : io->err;
}

static void io_u8(lio_t *io, uint8_t *v) {
    if (io->write) {
        us_serial_put_u8(io->s, *v);
    } else {
        *v = us_serial_get_u8(io->s);
    }
}

static void io_u16(lio_t *io, uint16_t *v) {
    if (io->write) {
        us_serial_put_u16(io->s, *v);
    } else {
        *v = us_serial_get_u16(io->s);
    }
}

static void io_u32(lio_t *io, uint32_t *v) {
    if (io->write) {
        us_serial_put_u32(io->s, *v);
    } else {
        *v = us_serial_get_u32(io->s);
    }
}

static void io_i32(lio_t *io, int32_t *v) {
    if (io->write) {
        us_serial_put_i32(io->s, *v);
    } else {
        *v = us_serial_get_i32(io->s);
    }
}

static void io_u64(lio_t *io, uint64_t *v) {
    if (io->write) {
        us_serial_put_u64(io->s, *v);
    } else {
        *v = us_serial_get_u64(io->s);
    }
}

static void io_i64(lio_t *io, int64_t *v) {
    uint64_t u = (uint64_t)*v;
    io_u64(io, &u);
    *v = (int64_t)u;
}

static void io_bit(lio_t *io, uint8_t *v) {
    io_u8(io, v);
    if (*v > 1u) {
        fail(io, US_E_SAVE_CORRUPT);
    }
}

static void io_flag(lio_t *io, bool *v) {
    uint8_t b = *v ? 1u : 0u;
    io_bit(io, &b);
    *v = b != 0u;
}

// A count: written as given, read back no larger than `max`.
static uint32_t io_count(lio_t *io, uint32_t n, uint32_t max, bool wide) {
    if (wide) {
        uint16_t c = (uint16_t)n;
        io_u16(io, &c);
        n = c;
    } else {
        uint8_t c = (uint8_t)n;
        io_u8(io, &c);
        n = c;
    }
    if (n > max) {
        fail(io, US_E_SAVE_CORRUPT);
        return 0;
    }
    return n;
}

static void io_asset(lio_t *io, uint32_t *id) {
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

static void io_curve(lio_t *io, uint8_t *curve) {
    uint64_t key = 0;
    if (io->write) {
        if (*curve != 0u && !io->keys->curve_key(io->keys->ctx, *curve, &key)) {
            fail(io, US_E_SAVE_FAILED);
        }
        us_serial_put_u64(io->s, key);
        return;
    }
    key = us_serial_get_u64(io->s);
    uint32_t c = 0;
    if (key != 0u && io->keys != NULL && !io->keys->curve_index(io->keys->ctx, key, &c)) {
        fail(io, US_E_SAVE_REVISION);
    }
    *curve = c <= UINT8_MAX ? (uint8_t)c : 0u;
}

// The next index of a sparse list: written as `i`, read back above the one before (`*prev`, UINT32_MAX at the list's
// start) and below `count`; false when it is not (the list is corrupt).
static bool io_index(lio_t *io, uint32_t *i, uint32_t *prev, uint32_t count) {
    uint8_t v = (uint8_t)*i;
    io_u8(io, &v);
    *i = v;
    if (v >= count || (*prev != UINT32_MAX && v <= *prev)) {
        fail(io, US_E_SAVE_CORRUPT);
        return false;
    }
    *prev = v;
    return true;
}

// ---- the parts
// --------------------------------------------------------------------------------------------------------

static void io_rq(lio_t *io, us_play_rq_t *r) {
    io_i64(io, &r->start);
    io_i64(io, &r->natural);
    io_i32(io, &r->delta);
    io_u32(io, &r->total);
    io_u8(io, &r->kind);
    io_curve(io, &r->curve);
    io_bit(io, &r->staged);
    io_bit(io, &r->after);
    if (r->kind > US_PLAY_RQ_TICKS) {
        fail(io, US_E_SAVE_CORRUPT);
    }
}

static bool fx_listed(const us_play_fx_t *f) {
    return f->on != 0u || f->has_rq != 0u;
}

// One effect of the list: its key (a u16, rising), then its fields.
static bool fx_entry(lio_t *io, us_play_ledger_t *s, uint32_t k, uint32_t *prev) {
    uint16_t key = (uint16_t)k;
    io_u16(io, &key);
    if (key >= US_PLAY_KEYS || (*prev != UINT32_MAX && key <= *prev)) {
        fail(io, US_E_SAVE_CORRUPT);
        return false;
    }
    *prev = key;
    us_play_fx_t f = io->write ? s->fx[key] : (us_play_fx_t){.taken = US_PLAY_NONE};
    io_i64(io, &f.effect);
    io_i64(io, &f.end);
    io_i64(io, &f.taken);
    io_bit(io, &f.on);
    io_bit(io, &f.has_rq);
    io_rq(io, &f.rq);
    s->fx[key] = io->apply && io->err == US_OK ? f : s->fx[key];
    if (s->fx[key].has_rq) {
        us_play_rq_mark(s, key); // the presents rule's index
    }
    return true;
}

static void walk_fx(lio_t *io, us_play_ledger_t *s) {
    uint32_t n = 0;
    for (uint32_t k = 0; io->write && k < US_PLAY_KEYS; k++) {
        n += fx_listed(&s->fx[k]) ? 1u : 0u;
    }
    n = io_count(io, n, US_PLAY_KEYS, true);
    uint32_t prev = UINT32_MAX;
    for (uint32_t k = 0; io->write && k < US_PLAY_KEYS; k++) {
        if (fx_listed(&s->fx[k])) {
            (void)fx_entry(io, s, k, &prev);
        }
    }
    for (uint32_t d = 0; !io->write && d < n && fx_entry(io, s, 0, &prev); d++) {
    }
}

static void walk_staged(lio_t *io, us_play_ledger_t *s) {
    const uint32_t n = io_count(io, s->staged_count, US_PLAY_STAGED, true);
    for (uint32_t i = 0; i < n; i++) {
        us_play_staged_t e = io->write ? s->staged[i] : (us_play_staged_t){0};
        io_i64(io, &e.dur);
        io_rq(io, &e.rq);
        io_u16(io, &e.key);
        io_bit(io, &e.has_rq);
        io_bit(io, &e.set);
        if (e.key >= US_PLAY_KEYS) {
            fail(io, US_E_SAVE_CORRUPT);
        }
        s->staged[i] = io->apply && io->err == US_OK ? e : s->staged[i];
    }
    s->staged_count = io->apply && io->err == US_OK ? n : s->staged_count;
    const uint32_t m = io_count(io, s->pending_count, US_LIMIT_STAGED_BATCH, false);
    for (uint32_t i = 0; i < m; i++) {
        us_play_pending_t e = io->write ? s->pending[i] : (us_play_pending_t){0};
        io_u32(io, &e.key);
        io_asset(io, &e.asset);
        io_u8(io, &e.obj);
        io_bit(io, &e.shows);
        io_bit(io, &e.set);
        if (e.obj >= US_LIMIT_OBJECTS) {
            fail(io, US_E_SAVE_CORRUPT);
        }
        s->pending[i] = io->apply && io->err == US_OK ? e : s->pending[i];
    }
    s->pending_count = io->apply && io->err == US_OK ? m : s->pending_count;
}

// The entries of `count` slots that differ from their rest: their count, then each one's index and value (an i64).
static void walk_times(lio_t *io, int64_t *t, uint32_t count, int64_t rest) {
    uint32_t n = 0;
    for (uint32_t i = 0; io->write && i < count; i++) {
        n += t[i] != rest ? 1u : 0u;
    }
    n = io_count(io, n, count, false);
    uint32_t prev = UINT32_MAX;
    for (uint32_t i = 0, d = 0; io->write ? i < count : d < n; i++) {
        if (io->write && t[i] == rest) {
            continue;
        }
        uint32_t index = i;
        if (!io_index(io, &index, &prev, count)) {
            return;
        }
        int64_t v = t[index];
        io_i64(io, &v);
        t[index] = io->apply && io->err == US_OK ? v : t[index];
        d++;
    }
}

static void walk_grids(lio_t *io, us_play_ledger_t *s) {
    uint32_t n = 0;
    for (uint32_t i = 0; io->write && i < US_PLAY_TARGETS; i++) {
        n += s->shakes[i].step != 0 ? 1u : 0u;
    }
    n = io_count(io, n, US_PLAY_TARGETS, false);
    uint32_t prev = UINT32_MAX;
    for (uint32_t i = 0, d = 0; io->write ? i < US_PLAY_TARGETS : d < n; i++) {
        if (io->write && s->shakes[i].step == 0) {
            continue;
        }
        uint32_t index = i;
        if (!io_index(io, &index, &prev, US_PLAY_TARGETS)) {
            return;
        }
        us_play_ticks_t k = s->shakes[index];
        io_i64(io, &k.first);
        io_i64(io, &k.step);
        s->shakes[index] = io->apply && io->err == US_OK ? k : s->shakes[index];
        d++;
    }
    walk_times(io, s->moved, US_LIMIT_OBJECTS, US_PLAY_NONE);
    for (uint32_t l = 0; l < US_PLAY_LAYERS; l++) {
        int64_t v = s->presented[l];
        io_i64(io, &v);
        s->presented[l] = io->apply && io->err == US_OK ? v : s->presented[l];
    }
}

static void walk_objects(lio_t *io, us_play_ledger_t *s) {
    uint64_t mask = s->has_opacity;
    io_u64(io, &mask);
    for (uint32_t i = 0; i < US_LIMIT_OBJECTS; i++) {
        if ((mask & (1ull << i)) != 0u) {
            int32_t v = s->opacity[i];
            io_i32(io, &v);
            s->opacity[i] = io->apply && io->err == US_OK ? v : s->opacity[i];
        }
    }
    s->has_opacity = io->apply && io->err == US_OK ? mask : s->has_opacity;
    for (uint32_t l = 0; l < US_PLAY_LAYERS; l++) {
        int32_t v = s->level[l];
        io_i32(io, &v);
        s->level[l] = io->apply && io->err == US_OK ? v : s->level[l];
    }
    uint64_t keys = 0;
    for (uint32_t i = 0; io->write && i < US_LIMIT_OBJECTS; i++) {
        keys |= s->keys[i] != 0u ? 1ull << i : 0u;
    }
    io_u64(io, &keys);
    for (uint32_t i = 0; i < US_LIMIT_OBJECTS; i++) {
        if ((keys & (1ull << i)) != 0u) {
            uint32_t v = s->keys[i];
            io_u32(io, &v);
            s->keys[i] = io->apply && io->err == US_OK ? v : s->keys[i];
        }
    }
}

// The committed scene's object and layer bits.
static void walk_bits(lio_t *io, us_play_ledger_t *s) {
    uint64_t bits[4] = {s->shown, s->committed, s->idle, s->scrolls};
    for (uint32_t i = 0; i < 4u; i++) {
        io_u64(io, &bits[i]);
    }
    uint32_t layers = s->layers;
    io_u32(io, &layers);
    bool bg = s->bg_shown;
    io_flag(io, &bg);
    if (io->apply && io->err == US_OK) {
        s->shown = bits[0], s->committed = bits[1], s->idle = bits[2], s->scrolls = bits[3];
        s->layers = layers;
        s->bg_shown = bg;
    }
}

static void walk_clock(lio_t *io, us_play_ledger_t *s) {
    int64_t t[5] = {s->drawn, s->stepped, s->threads_at, s->quake_start, s->quake_end};
    for (uint32_t i = 0; i < 5u; i++) {
        io_i64(io, &t[i]);
    }
    bool quake = s->quake;
    bool held = s->quake_held;
    io_flag(io, &quake);
    io_flag(io, &held);
    if (io->apply && io->err == US_OK) {
        s->drawn = t[0], s->stepped = t[1], s->threads_at = t[2], s->quake_start = t[3], s->quake_end = t[4];
        s->quake = quake;
        s->quake_held = held;
    }
}

static void walk_queue(lio_t *io, us_play_ledger_t *s) {
    const uint32_t n = io_count(io, s->queue_entries, US_PLAY_QUEUE, false);
    uint64_t messages = 0;
    for (uint32_t i = 0; i < n; i++) {
        us_play_msg_t m = io->write ? s->queue[(s->queue_head + i) % US_PLAY_QUEUE] : (us_play_msg_t){0};
        io_u8(io, &m.kind);
        io_u8(io, &m.obj);
        io_i64(io, &m.interval);
        io_u32(io, &m.count);
        if (m.kind > US_PLAY_Q_START || m.obj >= US_LIMIT_OBJECTS || m.count == 0u ||
            (m.kind == US_PLAY_Q_START && m.count != 1u)) {
            fail(io, US_E_SAVE_CORRUPT);
        }
        messages += m.count;
        s->queue[i] = io->apply && io->err == US_OK ? m : s->queue[i]; // read back from the ring's start
    }
    if (messages > UINT32_MAX) {
        fail(io, US_E_SAVE_CORRUPT);
    }
    bool freeing = s->freeing;
    io_flag(io, &freeing);
    uint64_t started = s->started;
    io_u64(io, &started);
    if (io->apply && io->err == US_OK) {
        s->queue_head = 0;
        s->queue_entries = n;
        s->queue_count = (uint32_t)messages;
        s->freeing = freeing;
        s->started = started;
    }
}

static void walk_threads(lio_t *io, us_play_ledger_t *s) {
    uint32_t n = 0;
    for (uint32_t i = 0; io->write && i < US_LIMIT_OBJECTS; i++) {
        n += s->anim[i].on != 0u ? 1u : 0u;
    }
    n = io_count(io, n, US_LIMIT_OBJECTS, false);
    uint32_t prev = UINT32_MAX;
    for (uint32_t i = 0, d = 0; io->write ? i < US_LIMIT_OBJECTS : d < n; i++) {
        if (io->write && s->anim[i].on == 0u) {
            continue;
        }
        uint32_t obj = i;
        if (!io_index(io, &obj, &prev, US_LIMIT_OBJECTS)) {
            return;
        }
        us_play_anim_t a = {.start = s->anim[obj].start, .interval = s->anim[obj].interval, .on = 1};
        io_i64(io, &a.start);
        io_i64(io, &a.interval);
        s->anim[obj] = io->apply && io->err == US_OK ? a : s->anim[obj];
        d++;
    }
}

// The removal records, in the order they were made.
static void walk_removals(lio_t *io, us_play_ledger_t *s) {
    const uint32_t m = io_count(io, s->rem_count, US_LIMIT_OBJECTS, false);
    for (uint32_t i = 0; i < m; i++) {
        uint8_t obj = io->write ? s->rem_order[i] : 0u;
        io_u8(io, &obj);
        us_play_removal_t r = io->write ? s->removal[obj] : (us_play_removal_t){.on = 1};
        io_i64(io, &r.fade_end);
        io_bit(io, &r.taken);
        io_bit(io, &r.posted);
        if (obj >= US_LIMIT_OBJECTS) {
            fail(io, US_E_SAVE_CORRUPT);
            return;
        }
        if (io->apply && io->err == US_OK) {
            s->removal[obj] = r;
            s->rem_order[i] = obj;
        }
    }
    s->rem_count = io->apply && io->err == US_OK ? m : s->rem_count;
}

static void walk_layers(lio_t *io, us_play_ledger_t *s) {
    bool rain = s->rain;
    io_flag(io, &rain);
    int64_t t[3] = {s->rain_start, s->rain_interval, s->rain_until};
    for (uint32_t i = 0; i < 3u; i++) {
        io_i64(io, &t[i]);
    }
    if (io->apply && io->err == US_OK) {
        s->rain = rain, s->rain_start = t[0], s->rain_interval = t[1], s->rain_until = t[2];
    }
    const uint32_t n = io_count(io, s->seqs, US_PLAY_SEQS, false);
    for (uint32_t i = 0; i < n; i++) {
        us_play_seq_t q = io->write ? s->seq[i] : (us_play_seq_t){0};
        io_i64(io, &q.anchor);
        io_i64(io, &q.until);
        io_u32(io, &q.fps);
        s->seq[i] = io->apply && io->err == US_OK ? q : s->seq[i];
    }
    s->seqs = io->apply && io->err == US_OK ? n : s->seqs;
}

// A sound channel: on, then its asset's key, its start (`start`: voices) and its end.
static void io_sound(lio_t *io, us_play_sound_t *v, bool start) {
    us_play_sound_t x = io->write ? *v : (us_play_sound_t){0};
    io_bit(io, &x.on);
    if (x.on != 0u) {
        io_asset(io, &x.asset);
        if (start) {
            io_i64(io, &x.start);
        }
        io_i64(io, &x.end);
    }
    *v = io->apply && io->err == US_OK ? x : *v;
}

static void walk_sounds(lio_t *io, us_play_ledger_t *s) {
    for (uint32_t c = 0; c < US_LIMIT_VOICE_CHANNELS; c++) {
        io_sound(io, &s->voice[c], true);
    }
    for (uint32_t c = 0; c < US_LIMIT_SE_CHANNELS; c++) {
        io_sound(io, &s->se[c], false);
    }
    for (uint32_t c = 0; c < US_LIMIT_MUSIC_CHANNELS; c++) {
        uint32_t a = s->music[c];
        io_asset(io, &a);
        s->music[c] = io->apply && io->err == US_OK ? a : s->music[c];
    }
    bool next_on = s->voice_next_on;
    io_flag(io, &next_on);
    uint32_t ch = s->voice_next_ch;
    io_u32(io, &ch);
    int64_t t[3] = {s->voice_next_end, s->carried, s->timer};
    for (uint32_t i = 0; i < 3u; i++) {
        io_i64(io, &t[i]);
    }
    if (ch >= US_LIMIT_VOICE_CHANNELS) {
        fail(io, US_E_SAVE_CORRUPT);
    }
    if (io->apply && io->err == US_OK) {
        s->voice_next_on = next_on, s->voice_next_ch = ch;
        s->voice_next_end = t[0], s->carried = t[1], s->timer = t[2];
    }
}

static void walk_window(lio_t *io, us_play_ledger_t *s) {
    bool b[3] = {s->window, s->joined, s->fed};
    for (uint32_t i = 0; i < 3u; i++) {
        io_flag(io, &b[i]);
    }
    uint32_t style = s->style;
    uint32_t bar = s->bar;
    io_u32(io, &style);
    io_u32(io, &bar);
    int32_t speed[2] = {s->speed, s->scene_speed};
    io_i32(io, &speed[0]);
    io_i32(io, &speed[1]);
    uint32_t wait = s->scene_wait;
    io_u32(io, &wait);
    int64_t hold[3] = {s->unit_hold, s->voice_next_hold, s->carried_hold};
    uint32_t typed = s->unit_typed;
    for (uint32_t i = 0; i < 3u; i++) {
        io_i64(io, &hold[i]);
    }
    io_u32(io, &typed);
    if (style > US_WINDOW_NVL || bar > 1u || hold[0] < 0 || hold[1] < 0 || hold[2] < 0) {
        fail(io, US_E_SAVE_CORRUPT);
    }
    if (io->apply && io->err == US_OK) {
        s->window = b[0], s->joined = b[1], s->fed = b[2];
        s->faded = false; // every session starts unfaded, a loaded one too (script.md section 10)
        s->style = style, s->bar = bar;
        s->speed = speed[0], s->scene_speed = speed[1], s->scene_wait = wait;
        s->unit_hold = hold[0], s->voice_next_hold = hold[1], s->carried_hold = hold[2];
        s->unit_typed = typed;
    }
}

// The whole walk.
static us_err_t walk(lio_t *io, us_play_ledger_t *s) {
    walk_fx(io, s);
    walk_staged(io, s);
    walk_grids(io, s);
    walk_objects(io, s);
    walk_bits(io, s);
    walk_clock(io, s);
    walk_queue(io, s);
    walk_threads(io, s);
    walk_removals(io, s);
    walk_layers(io, s);
    walk_sounds(io, s);
    walk_window(io, s);
    const us_err_t err = us_serial_status(io->s);
    if (err != US_OK) {
        return io->write ? err : US_E_SAVE_CORRUPT;
    }
    return io->err;
}

us_err_t us_play_ledger_save(us_play_t *p, us_serial_t *w, const us_scene_keys_t *keys) {
    lio_t io = {.s = w, .keys = keys, .write = true};
    return walk(&io, p->led);
}

us_err_t us_play_ledger_load(us_play_t *p, us_serial_t *r, const us_scene_keys_t *keys, bool apply) {
    US_ASSERT(!apply || keys != NULL);
    lio_t io = {.s = r, .keys = keys, .write = false, .apply = apply};
    if (apply) {
        us_play_ledger_start(p->led);
    }
    return walk(&io, p->led);
}
