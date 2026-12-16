// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The MOVIE op's procedure with a player (the bytecode spec's MOVIE doc; script.md section 5; video.md section 2): a
// movie its skip rule lets skip mode skip holds nothing; otherwise its header is read (its play length, duration_us:
// the timeline's, ruling LR-87), it is marked seen, its `lead` held, then handed to `video` through app's hook
// (`movie_play`, with whether the player may skip it), and the script waits for its end (`movie_done`, polled once per
// step: the condition wait ends at the vblank the movie has ended by, which presents the scene again) and for its play
// length from its start, then holds its `tail`. With no movie hook (the trace oracle's host run) the movie is the
// media procedure's, timed by its header's length as `ir.timeline` models it (play_media.c).

#include "base/us_assert.h"
#include "pack/pack.h"
#include "play/play_int.h"

enum { S_START = 0, S_LEAD = 1, S_PLAYING = 2, S_TAIL = 3 };

// The movies the seen bitset holds: one bit per movie-class asset index (the game's movies and their tracks fit).
#define SEEN_MOVIES 64u

bool us_play_movie_seen(const us_play_t *p, uint32_t asset) {
    const uint32_t i = US_PACK_INDEX(asset);
    return i < SEEN_MOVIES && ((p->seen_movie >> i) & 1u) != 0u;
}

bool us_play_movie_skipped(const us_play_t *p, const us_op_movie_t *o) {
    const bool rule =
        o->skip == US_MOVIE_SKIP_ALWAYS || (o->skip == US_MOVIE_SKIP_IF_SEEN && us_play_movie_seen(p, o->asset));
    return p->skipping && rule;
}

// Marks the movie seen (the system save's seen_movie bitset, ADR-0075).
static void mark_seen(us_play_t *p, uint32_t asset) {
    const uint32_t i = US_PACK_INDEX(asset);
    if (i < SEEN_MOVIES && (p->seen_movie & (uint64_t)1u << i) == 0u) {
        p->seen_movie |= (uint64_t)1u << i;
        us_play_system_dirty(p); // the system save's (LR-52)
    }
}

// The movie handed to video at `now`, after its lead: the script waits for its end, and its play length from now.
static void start(us_play_t *p, const us_op_movie_t *o, int64_t now) {
    p->hooks.movie_play(p->hooks.ctx, o->asset, p->op.n != 0u);
    p->op.c = now + p->op.c;
    p->op.stage = S_PLAYING;
    p->op.event = true;
    us_vm_wait_event(&p->vm);
}

us_err_t us_play_h_movie(us_play_t *p, const us_op_t *op) {
    const us_op_movie_t *o = &op->u.movie;
    const int64_t now = (int64_t)us_vm_now(&p->vm);
    switch (p->op.stage) {
    case S_START: {
        if (us_play_movie_skipped(p, o)) {
            return US_OK; // a skipped movie holds nothing
        }
        us_play_facts_t f = {.track_ms = 0, .length_us = 0};
        bool ready = true;
        const us_err_t err = us_play_facts(p, op, &f, &ready);
        if (err != US_OK || !ready) { // its header not resident: a residency stall holds the clocks until it is
            if (err == US_OK && !p->op.event) {
                p->op.event = true;
                us_vm_wait_event(&p->vm);
            }
            return err;
        }
        p->op.event = false;
        p->op.c = f.length_us; // its play length (start: from its start)
        const bool seen = us_play_movie_seen(p, o->asset);
        p->op.n = o->skip == US_MOVIE_SKIP_ALWAYS || (o->skip == US_MOVIE_SKIP_IF_SEEN && seen) ? 1u : 0u;
        mark_seen(p, o->asset);
        p->op.stage = S_LEAD;
        if (!us_play_until(p, now + us_play_us(o->lead))) {
            start(p, o, now);
        }
        return US_OK;
    }
    case S_LEAD:
        start(p, o, now);
        return US_OK;
    case S_PLAYING: // the movie ended by this vblank: the scene is presented again, then the rest of its play length
        p->op.event = false;
        p->led->drawn = us_play_max(p->led->drawn, now);
        p->op.stage = S_TAIL;
        (void)us_play_until(p, us_play_max(now, p->op.c) + us_play_us(o->tail));
        return US_OK;
    default:
        return US_OK;
    }
}

void us_play_movie_poll(us_play_t *p) {
    if (p->op.code == US_OP_MOVIE && p->op.event && p->op.stage == S_PLAYING && p->hooks.movie_done != NULL &&
        p->hooks.movie_done(p->hooks.ctx)) {
        us_vm_wake(&p->vm, us_vm_vblank_us(&p->vm));
    }
}
