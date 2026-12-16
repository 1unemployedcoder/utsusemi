// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: analysis note A-15 section 2.1 (the reference's typing primitive, observed, no code), script.md
// section 6, ruling W3-R46.
// The typing primitive (script.md section 6): a MSG's glyph nodes, node i waiting i glyph intervals and fading in over
// the fade, counted in steps of the engine clock's ms at the primitive's polls only, each poll the ms since the
// previous poll (the call's for the first) plus one; a node is shown at its delay plus the fade plus one, and the
// typing ends at the poll after the one that shows the last node. The converter's planning run models the same
// polls (`ir.textpoll`), so the runtime's typing ends where its timeline does. `play` decides when the polls come
// (the next vblank after a poll that drew, the idle sleep after one that did not).

#include "base/us_assert.h"
#include "text/text_int.h"

// The engine clock's whole ms at virtual time `t_us`: rounded up, as the reference's clock reaches a vblank instant at
// its rounded-up ms (A-15 section 1). A session's clock stays below 2^32 ms (49 days).
static uint32_t engine_ms(uint64_t t_us) {
    return (uint32_t)((t_us + 999u) / 1000u);
}

uint32_t us_text_nodes(const us_text_glyph_t *g, uint32_t first, uint32_t end) {
    uint32_t n = 0;
    for (uint32_t k = first; k < end; k++) {
        n += us_text_spaces(&g[k]) + (us_text_ruby(&g[k]) ? 0u : 1u);
    }
    return n;
}

// Whether typing `ty` shows everything at its first poll: instant text, no interval, or nothing to type.
static bool at_once(const us_text_typing_t *ty) {
    return ty->instant != 0u || ty->interval == 0u || ty->nodes == 0u;
}

// Starts typing `ty`'s nodes at `t0_us` with its speed: the step that shows the last node is its delay plus the fade
// plus one (at once: the first poll's).
static void start(us_text_typing_t *ty, uint64_t t0_us) {
    ty->base_ms = engine_ms(t0_us);
    ty->polls = 0;
    ty->count = 0;
    ty->last = at_once(ty) ? 1u : (ty->nodes - 1u) * ty->interval + ty->fade + 1u;
    ty->state = US_TEXT_TYPING_ON;
}

// Starts typing the shown page's records from those revealed to `end` at `t0_us` with the typing's speed.
static void type_to(us_text_t *t, uint32_t end, uint64_t t0_us) {
    us_text_typing_t *ty = &t->typing;
    ty->first = t->revealed;
    ty->end = end > t->revealed ? end : t->revealed;
    ty->nodes = us_text_nodes(t->shown, ty->first, ty->end);
    start(ty, t0_us);
    t->revealed = ty->end;
    t->plate_on = 1;
}

// A form feed that has run its time takes the records it faded off the page.
static void feed_done(us_text_t *t) {
    if (t->feeding != 0u) {
        t->hidden = t->feed_below > t->hidden ? t->feed_below : t->hidden;
        t->feeding = 0;
    }
}

us_err_t us_text_msg_begin(us_text_t *t, uint32_t reveal_end, uint32_t pages_on, const us_script_speed_t *speed,
                           bool instant, uint64_t t0_us) {
    if (t->has_page == 0u || (pages_on == 0u && reveal_end > t->shown_glyphs)) {
        return US_E_VM_BAD_OP;
    }
    feed_done(t);
    us_text_typing_t *ty = &t->typing;
    ty->interval = speed->glyph_us / 1000u;
    ty->fade = speed->fade_us / 1000u > 0u ? speed->fade_us / 1000u : 1u;
    ty->instant = instant ? 1u : 0u;
    ty->reveal = reveal_end;
    ty->pages_on = pages_on;
    type_to(t, pages_on > 0u ? t->shown_glyphs : reveal_end, t0_us);
    return US_OK;
}

// Whether a poll whose steps run from `before` (exclusive) to `count` draws: some node fading in them or shown at one
// of them. Node delays are the multiples of the interval below nodes x interval, so the latest that started before
// `count` is the one to test; the step a delay reaches zero starts its fade at level zero, which draws nothing.
static bool draws(const us_text_typing_t *ty, uint32_t before, uint32_t count) {
    uint32_t k = (count - 1u) / ty->interval;
    k = k < ty->nodes - 1u ? k : ty->nodes - 1u;
    return k * ty->interval + ty->fade + 1u > before;
}

us_text_poll_t us_text_msg_poll(us_text_t *t, uint64_t now_us) {
    return us_text_typing_poll(&t->typing, now_us);
}

us_text_poll_t us_text_typing_poll(us_text_typing_t *ty, uint64_t now_us) {
    if (ty->state == US_TEXT_TYPING_SHOWN) {
        ty->state = US_TEXT_TYPING_ENDED;
    }
    if (ty->state != US_TEXT_TYPING_ON) {
        return (us_text_poll_t){.drew = false, .ended = true};
    }
    const uint32_t ms = engine_ms(now_us);
    US_ASSERT(ms >= ty->base_ms);
    ty->polls++;
    const uint32_t count = ms - ty->base_ms + ty->polls;
    if (count >= ty->last) {
        ty->count = count;
        ty->state = US_TEXT_TYPING_SHOWN;
        return (us_text_poll_t){.drew = true, .ended = false};
    }
    const bool drew = draws(ty, ty->count, count);
    ty->count = count;
    return (us_text_poll_t){.drew = drew, .ended = false};
}

void us_text_msg_finish(us_text_t *t) {
    us_text_typing_t *ty = &t->typing;
    if (ty->state == US_TEXT_TYPING_ON) {
        ty->count = ty->last;
        ty->state = US_TEXT_TYPING_SHOWN;
    }
}

bool us_text_msg_runs_on(const us_text_t *t) {
    return t->typing.state == US_TEXT_TYPING_ENDED && t->typing.pages_on > 0u;
}

us_err_t us_text_msg_continue(us_text_t *t, const us_text_block_t *b, uint64_t t0_us) {
    const uint32_t next = t->shown_page + 1u;
    if (!us_text_msg_runs_on(t) || next >= b->page_count) {
        return US_E_VM_BAD_OP;
    }
    us_text_page_t p;
    us_text_run_t plate;
    us_err_t err = us_text_page_record(b, next, &p, &plate);
    if (err != US_OK) {
        return err;
    }
    const uint32_t pages_on = t->typing.pages_on - 1u;
    if (pages_on == 0u && t->typing.reveal > p.glyphs) {
        return US_E_VM_BAD_OP;
    }
    const us_text_typing_t keep = t->typing;
    err = us_text_bind(t, b, next);
    if (err != US_OK) {
        return err;
    }
    t->typing = keep;
    t->typing.pages_on = pages_on;
    type_to(t, pages_on > 0u ? t->shown_glyphs : keep.reveal, t0_us);
    return US_OK;
}

// The typing nodes of block `b`'s page `page`'s records from `first` to `end` (at most the page's records).
static uint32_t block_nodes(const us_text_block_t *b, const us_text_page_t *page, uint32_t first, uint32_t end) {
    uint32_t n = 0;
    for (uint32_t k = first; k < end && k < page->glyphs; k++) {
        const us_text_glyph_t g = us_text_block_glyph(b, page->first_glyph + k);
        n += us_text_spaces(&g) + (us_text_ruby(&g) ? 0u : 1u);
    }
    return n;
}

uint32_t us_text_block_nodes(const us_text_block_t *b, uint32_t page, uint32_t first, uint32_t end) {
    us_text_page_t p;
    us_text_run_t plate;
    if (page >= b->page_count || us_text_page_record(b, page, &p, &plate) != US_OK) {
        return 0;
    }
    return block_nodes(b, &p, first, end);
}

uint32_t us_text_msg_nodes(const us_text_t *t, const us_text_block_t *b) {
    const us_text_typing_t *ty = &t->typing;
    uint32_t n = ty->nodes;
    for (uint32_t k = 1; k <= ty->pages_on; k++) {
        const uint32_t page = t->shown_page + k;
        us_text_page_t p;
        us_text_run_t plate;
        if (page >= b->page_count || us_text_page_record(b, page, &p, &plate) != US_OK) {
            return 0;
        }
        n += block_nodes(b, &p, 0u, k == ty->pages_on ? ty->reveal : p.glyphs);
    }
    return n;
}

uint32_t us_text_msg_page_nodes(const us_text_t *t) {
    return t->typing.nodes;
}

us_text_typing_t us_text_msg_cadence(const us_text_t *t, uint32_t nodes, uint64_t t0_us) {
    us_text_typing_t ty = t->typing;
    ty.first = 0;
    ty.end = 0;
    ty.nodes = nodes;
    ty.pages_on = 0;
    start(&ty, t0_us);
    return ty;
}

uint32_t us_text_typing_delay(const us_text_typing_t *ty, uint32_t node) {
    return at_once(ty) ? 0u : node * ty->interval;
}

us_err_t us_text_msg_show_all(us_text_t *t, const us_text_block_t *b, uint64_t now_us) {
    while (t->typing.pages_on > 0u) {
        us_text_msg_finish(t);
        (void)us_text_msg_poll(t, now_us); // the shown page's typing ends
        const us_err_t err = us_text_msg_continue(t, b, now_us);
        if (err != US_OK) {
            return err;
        }
    }
    us_text_msg_finish(t);
    return US_OK;
}
