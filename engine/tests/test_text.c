// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module text (C-TEST-1): the font pack's placement and checks, the palettes, a unit block's text
// sections and asset keys, the shown page's copy and its checks, the typing primitive (script.md section 6, analysis
// note A-15) against its measured case and an explicit model of every node, the long-unit split's internal wait, and
// the sprites of a frame (render.md section 3.3 pass 10): order, rectangles, palettes and levels. Synthetic fonts and
// blocks only (us_test_text.h). The backlog is in test_text_backlog.c, the sprites' GE draw in test_text_draw.c; the
// draw's pixels are the PPSSPP smoke's (tests/psp/text).

#include <inttypes.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

#include "text/text_int.h"
#include "us_test_text.h"

static const uint64_t MS = 1000;         // a millisecond in the virtual clock's us
static const uint64_t PSP_FRAME = 16680; // the PSP's vblank in us (the vm's US_VM_VBLANK_US)
static const uint64_t IDLE = (uint64_t)US_BUDGET_PLAY_IDLE_SLEEP_MS * 1000u; // after a typing poll that drew nothing

// ---- the font ------------------------------------------------------------------------------------------------------

static void test_font(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    US_TEST_CHECK(us_text_atlas_pages(&s_text) == FONT_PAGES);
    uint32_t offset = 0;
    const us_dma_buf_t *page = us_text_atlas(&s_text, 1, &offset);
    US_TEST_CHECK(offset == TILE_OFFSET);
    US_TEST_CHECK(((const uint8_t *)page->ptr)[TILE_OFFSET] == 1u); // page 1's first texel byte
    US_TEST_CHECK((uintptr_t)page->ptr % 64u == 0u && page->bytes % 64u == 0u && page->bytes >= PAGE_ASSET_BYTES);
    // a table of part records, a page that is not T4, a glyph off its page: the font pack is damaged
    US_TEST_CHECK(load_font(1) == US_E_PACK_ASSET);
    US_TEST_CHECK(load_font(2) == US_E_PACK_ASSET);
    US_TEST_CHECK(load_font(3) == US_E_PACK_ASSET);
    US_TEST_CHECK(us_text_atlas_pages(&s_text) == 0u);
    // the atlas region holds US_TEXT_ATLAS_PAGES pages; an asset beyond its room fails, as does an empty one
    us_mem_arena_init(&s_text_arena, s_text_mem, (uint32_t)sizeof(s_text_mem));
    US_TEST_CHECK(us_text_init(&s_text, &s_text_arena) == US_OK);
    us_dma_buf_t dst;
    US_TEST_CHECK(us_text_font_dst(&s_text, 0, 0, &dst) == US_E_PACK_ASSET);
    US_TEST_CHECK(us_text_font_dst(&s_text, 0, US_BUDGET_TEXT_ATLAS_BYTES + 1u, &dst) == US_E_MEM_BUDGET);
    US_TEST_CHECK(dst.ptr == NULL);
    US_TEST_CHECK(us_text_font_dst(&s_text, 0, 20, &dst) == US_OK && dst.bytes == 64u);
    for (uint32_t p = 0; p < US_TEXT_ATLAS_PAGES; p++) {
        US_TEST_CHECK(us_text_font_dst(&s_text, 1u + p, PAGE_ASSET_BYTES, &dst) == US_OK);
    }
    US_TEST_CHECK(us_text_font_dst(&s_text, 1u + US_TEXT_ATLAS_PAGES, 64, &dst) == US_E_PACK_ASSET);
    // text's arena is exactly its manifest budget: one byte less does not hold it
    us_mem_arena_init(&s_text_arena, s_text_mem, (uint32_t)sizeof(s_text_mem) - 1u);
    US_TEST_CHECK(us_text_init(&s_text, &s_text_arena) == US_E_MEM_BUDGET);
}

static void test_clut(void) {
    uint32_t clut[US_TEXT_LEVELS];
    us_text_clut(US_TEXT_CLUT_COLOUR, clut); // white: level k is k / 15 of everything
    US_TEST_CHECK(clut[0] == 0u && clut[15] == 0xFFFFFFFFu && clut[1] == 0x11111111u && clut[8] == 0x88888888u);
    us_text_clut(US_TEXT_CLUT_SHADOW, clut); // black: alpha only, premultiplied colour stays zero
    US_TEST_CHECK(clut[0] == 0u && clut[15] == 0xFF000000u && clut[3] == 0x33000000u);
}

// ---- unit blocks and the shown page --------------------------------------------------------------------------------

static block_src_t s_src;
static us_text_block_t s_b;

// The fixture's block of two pages (us_test_text.h fixture_two_pages) into s_src and s_b.
static void two_pages(void) {
    fixture_two_pages(&s_src, &s_b);
}

static void test_block(void) {
    two_pages();
    US_TEST_CHECK(s_b.page_count == 3u && s_b.glyph_count == 9u && s_b.run_count == 1u && s_b.key_count == 3u);
    US_TEST_CHECK(s_b.pages == s_block + 128u); // after the 64-byte header and 5 code words, each aligned
    uint32_t id = 0;
    US_TEST_CHECK(us_text_asset_id(&s_b, 0x2222, &id) && id == 9u);
    US_TEST_CHECK(us_text_asset_id(&s_b, 0x1111, &id) && id == 5u);
    US_TEST_CHECK(us_text_asset_id(&s_b, 0x3333, &id) && id == 7u);
    US_TEST_CHECK(!us_text_asset_id(&s_b, 0x2223, &id) && id == 0u);
    us_text_block_t b;
    US_TEST_CHECK(us_text_block(s_block, s_block_bytes - 64u, &b) == US_E_VM_BAD_HEADER); // the keys leave it
    US_TEST_CHECK(us_text_block(s_block, 20, &b) == US_E_VM_BAD_HEADER);
}

static void test_page(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    two_pages();
    const uint32_t serial = s_text.serial;
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 3) == US_E_VM_BAD_OP);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 2) == US_E_VM_BAD_OP); // a backlog-only page is not the window's
    US_TEST_CHECK(s_text.serial == serial); // a refused page binds nothing: the shown page keeps its id
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    US_TEST_CHECK(s_text.shown_glyphs == 5u && s_text.shown_plate == 1u && s_text.shown[5].glyph == 7u);
    // each page bound has a new id (the frame recorder's page key), the same page bound again too
    US_TEST_CHECK(s_text.serial == serial + 1u && us_text_page(&s_text, &s_b, 0) == US_OK);
    US_TEST_CHECK(s_text.serial == serial + 2u);
    // the page is a copy: the block's bytes may change while it is shown
    const uint8_t keep = s_block[s_b.glyphs - s_block];
    s_block[s_b.glyphs - s_block] = 0x3F;
    US_TEST_CHECK(s_text.shown[0].glyph == 1u);
    s_block[s_b.glyphs - s_block] = keep;
    // a glyph beyond the font, a colour beyond the palette, a page and plate beyond the window's records: the
    // script is damaged and the shown page stays
    s_src.glyph[1].glyph = FONT_GLYPHS;
    build_block(&s_src, &s_b);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_E_VM_BAD_HEADER);
    s_src.glyph[1].glyph = 2;
    s_src.glyph[8].color = 1;
    build_block(&s_src, &s_b);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_E_VM_BAD_HEADER);
    s_src.glyph[8].color = 0;
    s_src.page[1].glyphs = US_TEXT_PAGE_GLYPHS + 1u;
    build_block(&s_src, &s_b);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 1) == US_E_VM_BAD_HEADER); // its records also leave the block
    s_src.page[0].speaker = 1;                                           // a run the block does not hold
    build_block(&s_src, &s_b);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_E_VM_BAD_HEADER);
    US_TEST_CHECK(s_text.shown_glyphs == 5u && s_text.shown_page == 0u);
}

// ---- the typing primitive ------------------------------------------------------------------------------------------

// The time of vblank k on a grid of num / den us per vblank (the vm's us_vm_grid_t: ceil(k x num / den)).
static uint64_t vblank(uint64_t k, uint64_t num, uint64_t den) {
    return (k * num + den - 1u) / den;
}

// A's typing at the reference's 60 Hz grid (analysis note A-15 section 2.2, without its ruby reading): four nodes,
// glyph interval 48, fade 150, the call at a vblank (44 967 ms) whose pass presented; every typing poll draws, so
// the polls are the next vblanks, and the typing ends at 45 267 ms (300 ms), the 18th poll.
static void test_typing_measured(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    s_src = (block_src_t){0};
    for (uint32_t i = 0; i < 4u; i++) {
        add_glyph(&s_src, 1u + i, 10u * i, 12, 0);
    }
    add_page(&s_src, 0, 0, 0xFF);
    build_block(&s_src, &s_b);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    const uint64_t k0 = 2698; // 44 967 ms on the 50000 / 3 grid
    const us_script_speed_t speed = speed_ms(48, 150);
    US_TEST_CHECK(us_text_msg_begin(&s_text, 4, 0, &speed, false, vblank(k0, 50000, 3)) == US_OK);
    uint64_t end = 0;
    uint32_t polls = 0;
    for (uint64_t k = k0 + 1u; k < k0 + 40u && end == 0u; k++) {
        const us_text_poll_t p = us_text_msg_poll(&s_text, vblank(k, 50000, 3));
        polls++;
        US_TEST_CHECK(p.drew || p.ended);
        end = p.ended ? vblank(k, 50000, 3) : 0u;
    }
    US_TEST_CHECK(polls == 18u && (end + 999u) / 1000u == 45267u);
    US_TEST_CHECK(us_text_msg_poll(&s_text, end + 20u * MS).ended); // it stays ended
}

// The explicit model: node delays one by one (A-15 section 2.1), a poll drawing when any node faded or was shown in
// its steps. Returns the end time of a typing at `t0` on the PSP's vblank with the idle sleep after a silent poll.
static uint64_t model_end(const uint32_t *delays, uint32_t n, uint32_t fade, uint64_t t0) {
    const uint64_t frame = PSP_FRAME;
    uint32_t last = 0;
    for (uint32_t i = 0; i < n; i++) {
        last = delays[i] + fade + 1u > last ? delays[i] + fade + 1u : last;
    }
    const uint64_t base = (t0 + 999u) / 1000u;
    uint64_t p = (t0 / frame + 1u) * frame;
    uint32_t before = 0;
    for (uint32_t j = 1;; j++) {
        const uint32_t count = (uint32_t)((p + 999u) / 1000u - base) + j;
        if (count >= last) {
            return (p / frame + 1u) * frame;
        }
        bool drew = false;
        for (uint32_t i = 0; i < n; i++) {
            drew = drew || (delays[i] < count && delays[i] + fade + 1u > before);
        }
        before = count;
        p = drew ? (p / frame + 1u) * frame : p + IDLE;
    }
}

// Runs the shown page's typing as play would (polls at the next vblank after a drawing poll, the idle sleep after a
// silent one); returns the end time and counts the silent polls in *silent.
static uint64_t run_typing(uint64_t t0, uint32_t *silent) {
    const uint64_t frame = PSP_FRAME;
    uint64_t p = (t0 / frame + 1u) * frame;
    *silent = 0;
    for (uint32_t guard = 0; guard < 100000u; guard++) {
        const us_text_poll_t r = us_text_msg_poll(&s_text, p);
        if (r.ended) {
            return p;
        }
        *silent += r.drew ? 0u : 1u;
        p = r.drew ? (p / frame + 1u) * frame : p + IDLE;
    }
    return 0;
}

static void test_typing_model(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    two_pages(); // page 0: nodes 0, (space) 2, ruby with 2, 3, 4
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    static const uint32_t delays_at[5] = {0, 1, 2, 3, 4}; // node indices; the space is node 1, the ruby none
    const uint32_t speeds[3][2] = {{30, 150}, {48, 150}, {400, 150}};
    for (uint32_t s = 0; s < 3u; s++) {
        uint32_t delays[5];
        for (uint32_t i = 0; i < 5u; i++) {
            delays[i] = delays_at[i] * speeds[s][0];
        }
        const uint64_t t0 = 1234567u + 777u * s;
        US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
        const us_script_speed_t speed = speed_ms(speeds[s][0], speeds[s][1]);
        US_TEST_CHECK(us_text_msg_begin(&s_text, 5, 0, &speed, false, t0) == US_OK);
        US_TEST_CHECK(s_text.typing.nodes == 5u && s_text.typing.last == 4u * speeds[s][0] + speeds[s][1] + 1u);
        uint32_t silent = 0;
        US_TEST_CHECK(run_typing(t0, &silent) == model_end(delays, 5, speeds[s][1], t0));
        // a glyph interval longer than the fade leaves silent polls between one node's end and the next's start
        US_TEST_CHECK(s == 2u ? silent > 0u : silent == 0u);
    }
}

static void test_typing_forms(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    two_pages();
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    const us_script_speed_t speed = speed_ms(30, 150);
    // instant: all at the first poll, which draws; the next ends it
    US_TEST_CHECK(us_text_msg_begin(&s_text, 2, 0, &speed, true, 0) == US_OK);
    us_text_poll_t p = us_text_msg_poll(&s_text, 5 * MS);
    US_TEST_CHECK(p.drew && !p.ended);
    p = us_text_msg_poll(&s_text, 6 * MS);
    US_TEST_CHECK(!p.drew && p.ended);
    // the next MSG types from there; a click shows all of it, and the next poll ends it
    US_TEST_CHECK(us_text_msg_begin(&s_text, 5, 0, &speed, false, 10 * MS) == US_OK);
    US_TEST_CHECK(s_text.typing.first == 2u && s_text.typing.nodes == 2u); // the blank and glyph 4; ruby none
    p = us_text_msg_poll(&s_text, 20 * MS);
    US_TEST_CHECK(p.drew && !p.ended && s_text.typing.count == 11u);
    us_text_msg_finish(&s_text);
    p = us_text_msg_poll(&s_text, 21 * MS);
    US_TEST_CHECK(p.ended);
    // no glyph to type: instant; beyond the page or no page: the op is bad
    US_TEST_CHECK(us_text_msg_begin(&s_text, 5, 0, &speed, false, 30 * MS) == US_OK && s_text.typing.last == 1u);
    US_TEST_CHECK(us_text_msg_begin(&s_text, 6, 0, &speed, false, 30 * MS) == US_E_VM_BAD_OP);
    US_TEST_CHECK(load_font(0) == US_OK); // no page shown
    US_TEST_CHECK(us_text_msg_begin(&s_text, 0, 0, &speed, false, 0) == US_E_VM_BAD_OP);
    US_TEST_CHECK(us_text_msg_poll(&s_text, 0).ended);
}

// Three pages of three records.
static void three_pages(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    s_src = (block_src_t){0};
    for (uint32_t p = 0; p < 3u; p++) {
        const uint32_t first = add_glyph(&s_src, 1, 0, 12, 0);
        add_glyph(&s_src, 2, 10, 12, 0);
        add_glyph(&s_src, 3, 20, 12, 0);
        add_page(&s_src, first, 0, 0xFF);
    }
    build_block(&s_src, &s_b);
}

// The long-unit split: a MSG over three pages types each to its end, waits there, and goes on.
static void test_runs_on(void) {
    three_pages();
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    const us_script_speed_t speed = speed_ms(30, 150);
    US_TEST_CHECK(us_text_msg_continue(&s_text, &s_b, 0) == US_E_VM_BAD_OP); // nothing runs on
    US_TEST_CHECK(us_text_msg_begin(&s_text, 2, 2, &speed, true, 0) == US_OK);
    US_TEST_CHECK(s_text.typing.end == 3u && !us_text_msg_runs_on(&s_text));
    US_TEST_CHECK(!us_text_msg_poll(&s_text, MS).ended && us_text_msg_poll(&s_text, 2 * MS).ended);
    US_TEST_CHECK(us_text_msg_runs_on(&s_text));
    US_TEST_CHECK(us_text_msg_continue(&s_text, &s_b, 50 * MS) == US_OK);
    US_TEST_CHECK(s_text.shown_page == 1u && s_text.typing.first == 0u && s_text.typing.end == 3u);
    US_TEST_CHECK(!us_text_msg_poll(&s_text, 51 * MS).ended && us_text_msg_poll(&s_text, 52 * MS).ended);
    US_TEST_CHECK(us_text_msg_continue(&s_text, &s_b, 60 * MS) == US_OK);
    US_TEST_CHECK(s_text.shown_page == 2u && s_text.typing.end == 2u && s_text.revealed == 2u);
    US_TEST_CHECK(!us_text_msg_poll(&s_text, 61 * MS).ended && us_text_msg_poll(&s_text, 62 * MS).ended);
    US_TEST_CHECK(!us_text_msg_runs_on(&s_text));
}

// A reveal_end beyond its last page fails at the continue, the shown page kept.
static void test_runs_on_beyond(void) {
    three_pages();
    const us_script_speed_t speed = speed_ms(30, 150);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 1) == US_OK);
    US_TEST_CHECK(us_text_msg_begin(&s_text, 4, 1, &speed, true, 0) == US_OK);
    (void)us_text_msg_poll(&s_text, MS);
    (void)us_text_msg_poll(&s_text, 2 * MS);
    US_TEST_CHECK(us_text_msg_continue(&s_text, &s_b, 3 * MS) == US_E_VM_BAD_OP && s_text.shown_page == 1u);
    // a MSG whose `pages` reach past the unit's last page fails there too (ruling LR-17: the op says its pages)
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 2) == US_OK);
    US_TEST_CHECK(us_text_msg_begin(&s_text, 1, 1, &speed, true, 4 * MS) == US_OK);
    (void)us_text_msg_poll(&s_text, 5 * MS);
    (void)us_text_msg_poll(&s_text, 6 * MS);
    US_TEST_CHECK(us_text_msg_continue(&s_text, &s_b, 7 * MS) == US_E_VM_BAD_OP && s_text.shown_page == 2u);
}

// INV-TXT-2 (ruling LR-87): the nodes a MSG over pages types on all of them (the first page's rest, each later page,
// the last to its reveal_end; a ruby record none, each space one), the one cadence's copy of its typing, and every page
// shown at once (skip mode, a load's re-reveal) ending on the last.
static void test_runs_on_cadence(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    s_src = (block_src_t){0};
    for (uint32_t p = 0; p < 3u; p++) {
        const uint32_t first = add_glyph(&s_src, 1, 0, 12, 0);
        add_glyph(&s_src, 2, 10, 12, 1u << 1u); // a space typed before it: two nodes
        add_glyph(&s_src, 3, 20, 12, 1u);       // a ruby record: none
        add_glyph(&s_src, 1, 30, 12, 0);
        add_page(&s_src, first, 0, 0xFF);
    }
    build_block(&s_src, &s_b);
    const us_script_speed_t speed = speed_ms(30, 150);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    US_TEST_CHECK(us_text_msg_begin(&s_text, 1, 0, &speed, false, 0) == US_OK); // one record revealed before
    US_TEST_CHECK(us_text_msg_begin(&s_text, 2, 2, &speed, false, 0) == US_OK);
    // the first page's rest (3 nodes), the second page (4), the third up to its second record (3)
    US_TEST_CHECK(us_text_msg_page_nodes(&s_text) == 3u && us_text_msg_nodes(&s_text, &s_b) == 10u);
    us_text_typing_t one = us_text_msg_cadence(&s_text, 10u, 40u * MS);
    US_TEST_CHECK(one.nodes == 10u && one.last == 9u * 30u + 150u + 1u && one.pages_on == 0u);
    US_TEST_CHECK(us_text_typing_delay(&one, 7u) == 7u * 30u && s_text.typing.nodes == 3u); // the MSG's own untouched
    const us_text_poll_t r = us_text_typing_poll(&one, 50u * MS);
    US_TEST_CHECK(r.drew && !r.ended && one.count == 11u); // 10 ms since the call plus one
    const us_script_speed_t instant = speed_ms(0, 0);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    US_TEST_CHECK(us_text_msg_begin(&s_text, 2, 2, &instant, false, 60u * MS) == US_OK);
    us_text_typing_t now = us_text_msg_cadence(&s_text, 10u, 60u * MS);
    US_TEST_CHECK(us_text_typing_delay(&now, 7u) == 0u); // shown at once: every node at the first poll
    US_TEST_CHECK(us_text_msg_show_all(&s_text, &s_b, 60u * MS) == US_OK);
    US_TEST_CHECK(s_text.shown_page == 2u && s_text.revealed == 2u && !us_text_msg_runs_on(&s_text));
    US_TEST_CHECK(us_text_msg_poll(&s_text, 61u * MS).ended); // shown: the next poll ends it
    // a MSG whose pages reach past the unit's last counts no nodes (the continue then fails)
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 2) == US_OK);
    US_TEST_CHECK(us_text_msg_begin(&s_text, 1, 1, &speed, false, 70u * MS) == US_OK);
    US_TEST_CHECK(us_text_msg_nodes(&s_text, &s_b) == 0u);
    US_TEST_CHECK(us_text_msg_show_all(&s_text, &s_b, 70u * MS) == US_E_VM_BAD_OP);
}

// A form feed that has run its time is off the page once settled (the records it covered and the name plate, as a
// clear takes them: what a load's page rebuild gives, T-SAVE-RT); one still running is not; settling twice changes
// nothing.
static void test_feed_settle(void) {
    three_pages();
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    const us_script_speed_t instant = speed_ms(0, 0);
    US_TEST_CHECK(us_text_msg_begin(&s_text, 3, 0, &instant, false, 0) == US_OK);
    us_text_feed(&s_text, 10u * MS, 100u * MS);
    us_text_settle(&s_text, 109u * MS);
    US_TEST_CHECK(s_text.feeding == 1u && s_text.hidden == 0u && s_text.plate_on == 1u); // still running
    us_text_settle(&s_text, 110u * MS);
    US_TEST_CHECK(s_text.feeding == 0u && s_text.hidden == 3u && s_text.plate_on == 0u);
    us_text_settle(&s_text, 200u * MS);
    US_TEST_CHECK(s_text.feeding == 0u && s_text.hidden == 3u && s_text.revealed == 3u);
}

// ---- the sprites ---------------------------------------------------------------------------------------------------

// The frame's sprites at `now_us` into `out` (up to `room`); their number.
static uint32_t sprites(uint64_t now_us, us_text_sprite_t *out, uint32_t room) {
    us_text_frame_t f;
    us_text_frame(&s_text, &s_scene, now_us, &f);
    uint32_t n = 0;
    us_text_sprite_t sp;
    while (us_text_sprite_next(&s_text, &f, &sp)) {
        if (n < room) {
            out[n] = sp;
        }
        n++;
    }
    return n;
}

// Whether `sp` is glyph record `g`'s shadow (`shadow`) or bitmap at the run origin (x0, y0), at `level`.
static bool sprite_is(const us_text_sprite_t *sp, const us_text_glyph_t *g, bool shadow, int32_t x0, int32_t y0,
                      uint32_t level) {
    const us_font_glyph_t fg = font_glyph(g->glyph);
    const int32_t x = x0 + g->x + (shadow ? fg.shadow_dx : fg.dx);
    const int32_t y = y0 + g->y + (shadow ? fg.shadow_dy : fg.dy);
    const int32_t w = shadow ? fg.shadow_w : fg.w;
    const int32_t h = shadow ? fg.shadow_h : fg.h;
    const int32_t u = shadow ? fg.shadow_x : fg.x;
    const int32_t v = shadow ? fg.shadow_y : fg.y;
    return sp->r.x0 == x && sp->r.y0 == y && sp->r.x1 == x + w && sp->r.y1 == y + h && sp->uv.x0 == u &&
           sp->uv.y0 == v && sp->uv.x1 == u + w && sp->uv.y1 == v + h &&
           sp->page == (shadow ? fg.shadow_page : fg.page) &&
           sp->clut == (shadow ? US_TEXT_CLUT_SHADOW : US_TEXT_CLUT_COLOUR) && sp->level == level;
}

// All typed: the plate's shadow, the page's shadows (the blank glyph has none), the plate, the page's glyphs.
static void test_draw_order(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    two_pages();
    window_on();
    us_text_sprite_t sp[16];
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    US_TEST_CHECK(sprites(0, sp, 16) == 0u); // nothing revealed, no MSG yet: no plate either
    const us_script_speed_t speed = speed_ms(30, 150);
    US_TEST_CHECK(us_text_msg_begin(&s_text, 5, 0, &speed, true, 0) == US_OK);
    (void)us_text_msg_poll(&s_text, MS);
    US_TEST_CHECK(sprites(MS, sp, 16) == 10u);
    const int32_t ax = US_BUDGET_TEXT_WINDOW_ADV_TEXT_X;
    const int32_t ay = US_BUDGET_TEXT_WINDOW_ADV_TEXT_Y;
    const int32_t px = US_BUDGET_TEXT_WINDOW_NAMEPLATE_TEXT_X;
    const int32_t py = US_BUDGET_TEXT_WINDOW_NAMEPLATE_TEXT_Y;
    const uint32_t page[4] = {0, 1, 2, 4}; // record 3 is the blank glyph
    US_TEST_CHECK(sprite_is(&sp[0], &s_src.glyph[8], true, px, py, US_TEXT_OPAQUE));
    US_TEST_CHECK(sprite_is(&sp[5], &s_src.glyph[8], false, px, py, US_TEXT_OPAQUE));
    for (uint32_t i = 0; i < 4u; i++) {
        US_TEST_CHECK(sprite_is(&sp[1u + i], &s_src.glyph[page[i]], true, ax, ay, US_TEXT_OPAQUE));
        US_TEST_CHECK(sprite_is(&sp[6u + i], &s_src.glyph[page[i]], false, ax, ay, US_TEXT_OPAQUE));
    }
    // an NVL page has no plate and sits in the full page's text area; the window's shake moves both
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 1) == US_OK);
    US_TEST_CHECK(us_text_msg_begin(&s_text, 2, 0, &speed, true, 0) == US_OK);
    (void)us_text_msg_poll(&s_text, MS);
    s_scene.window.shake = (us_scene_shake_t){.on = 1, .unit = 1, .off = {2, -3, 0}};
    US_TEST_CHECK(sprites(MS, sp, 16) == 4u);
    const int32_t nx = US_BUDGET_TEXT_WINDOW_NVL_TEXT_X + 2;
    const int32_t ny = US_BUDGET_TEXT_WINDOW_NVL_TEXT_Y - 3;
    US_TEST_CHECK(sprite_is(&sp[0], &s_src.glyph[5], true, nx, ny, US_TEXT_OPAQUE));
    US_TEST_CHECK(sprite_is(&sp[3], &s_src.glyph[6], false, nx, ny, US_TEXT_OPAQUE));
}

// A MSG's glyphs fade in by its last poll: interval 10, fade 20; nodes 0, (space) 1, 2, ruby with 2, 3, 4.
static void test_draw_levels(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    two_pages();
    window_on();
    us_text_sprite_t sp[16];
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    const us_script_speed_t speed = speed_ms(10, 20);
    US_TEST_CHECK(us_text_msg_begin(&s_text, 5, 0, &speed, false, 0) == US_OK);
    US_TEST_CHECK(sprites(0, sp, 16) == 2u); // before its first poll only the plate shows, its shadow and glyph
    const us_text_poll_t p = us_text_msg_poll(&s_text, 29 * MS); // 30 steps
    US_TEST_CHECK(p.drew && s_text.typing.count == 30u);
    // glyph 1 (delay 0) full; glyph 2 and its ruby (delay 20) half; the blank (30) and glyph 4 (40) not yet
    US_TEST_CHECK(sprites(29 * MS, sp, 16) == 8u);
    US_TEST_CHECK(sprite_is(&sp[1], &s_src.glyph[0], true, US_BUDGET_TEXT_WINDOW_ADV_TEXT_X,
                            US_BUDGET_TEXT_WINDOW_ADV_TEXT_Y, US_TEXT_OPAQUE));
    US_TEST_CHECK(sp[2].level == 127u && sp[3].level == 127u && sp[6].level == 127u && sp[7].level == 127u);
    // a window at half its opacity halves every level
    us_scene_window_fade(&s_scene, US_SCENE_LEVEL_FULL / 2u, 0, 0);
    US_TEST_CHECK(sprites(29 * MS, sp, 16) == 8u && sp[0].level == 127u && sp[2].level == 63u);
    us_scene_window_fade(&s_scene, 0, 0, 0);
    US_TEST_CHECK(sprites(29 * MS, sp, 16) == 0u);
    us_scene_window_fade(&s_scene, US_SCENE_LEVEL_FULL, 0, 0);
    // a form feed fades the page and the plate, then takes them off; the next MSG shows on the cleared page
    us_text_msg_finish(&s_text);
    us_text_feed(&s_text, 100 * MS, 100 * MS);
    US_TEST_CHECK(sprites(150 * MS, sp, 16) == 10u && sp[0].level == 127u && sp[9].level == 127u);
    US_TEST_CHECK(sprites(200 * MS, sp, 16) == 0u);
    us_text_clear(&s_text);
    US_TEST_CHECK(sprites(200 * MS, sp, 16) == 0u);
}

static void test_draw(void) {
    test_draw_order();
    test_draw_levels();
}

// ---- T-CODEC: the synthetic package's font pack and unit block -----------------------------------------------------

static uint8_t s_file[1u << 20u];
static uint8_t s_unit[1u << 16u] US_ALIGNED(64);

// The u32 at `at` of the s_file's `size` bytes, advancing `at`; UINT32_MAX past the end.
static uint32_t file_u32(size_t size, size_t *at) {
    if (*at + 4u > size) {
        return UINT32_MAX;
    }
    const uint32_t v = us_le32(s_file + *at);
    *at += 4u;
    return v;
}

// Reads `path` (written by converter/tests/test_text_codec.py: the u32 count of font assets, then per asset its u32
// length and bytes; the unit block's u32 length and bytes; the speed's glyph interval and fade in us) into text's
// font, s_unit and *speed. The block's length, 0 when the file is not one.
static uint32_t load_codec(const char *path, us_script_speed_t *speed) {
    FILE *f = fopen(path, "rb");
    if (f == NULL) {
        return 0;
    }
    const size_t size = fread(s_file, 1, sizeof s_file, f);
    if (fclose(f) != 0 || size == sizeof s_file) {
        return 0;
    }
    us_mem_arena_init(&s_text_arena, s_text_mem, (uint32_t)sizeof(s_text_mem));
    size_t at = 0;
    const uint32_t assets = file_u32(size, &at);
    if (us_text_init(&s_text, &s_text_arena) != US_OK || assets > 1u + US_TEXT_ATLAS_PAGES) {
        return 0;
    }
    for (uint32_t a = 0; a < assets; a++) {
        const uint32_t bytes = file_u32(size, &at);
        us_dma_buf_t dst;
        if (bytes > size - at || us_text_font_dst(&s_text, a, bytes, &dst) != US_OK) {
            return 0;
        }
        us_test_copy(dst.ptr, s_file + at, bytes);
        at += bytes;
    }
    const uint32_t block = file_u32(size, &at);
    if (us_text_font_ready(&s_text) != US_OK || block > sizeof s_unit || block > size - at) {
        return 0;
    }
    us_test_copy(s_unit, s_file + at, block);
    at += block;
    speed->glyph_us = file_u32(size, &at);
    speed->fade_us = file_u32(size, &at);
    speed->form_feed_us = 0;
    return speed->fade_us == UINT32_MAX ? 0u : block;
}

// Types every page of the block in turn from virtual time 0 as play polls it, and prints its typing's end and the
// frame's sprites at that time.
static int run_codec(const char *path) {
    us_script_speed_t speed;
    const uint32_t bytes = load_codec(path, &speed);
    us_text_block_t b;
    if (bytes == 0u || us_text_block(s_unit, bytes, &b) != US_OK) {
        return 2;
    }
    window_on();
    for (uint32_t p = 0; p < b.page_count; p++) {
        us_text_page_t rec;
        us_text_page_read(b.pages + (size_t)p * sizeof rec, &rec);
        if (rec.style != US_TEXT_STYLE_ADV && rec.style != US_TEXT_STYLE_NVL) {
            continue; // a choice's option page: ui draws it (us_ui_choice_start), no message types it
        }
        if (us_text_page(&s_text, &b, p) != US_OK ||
            us_text_msg_begin(&s_text, s_text.shown_glyphs, 0, &speed, false, 0) != US_OK) {
            return 1;
        }
        uint32_t silent = 0;
        const uint64_t end = run_typing(0, &silent);
        (void)printf("end %" PRIu32 " %" PRIu64 "\n", p, end);
        us_text_sprite_t sp[64];
        const uint32_t n = sprites(end, sp, 64);
        for (uint32_t i = 0; i < n && i < 64u; i++) {
            const us_text_sprite_t *x = &sp[i];
            (void)printf("sprite %" PRIu32 " %" PRIu32 " %" PRIu32 " %" PRIu32 " %d %d %d %d %d %d %d %d\n", p, x->page,
                         x->clut, x->level, x->r.x0, x->r.y0, x->r.x1, x->r.y1, x->uv.x0, x->uv.y0, x->uv.x1, x->uv.y1);
        }
    }
    return s_test_failures == 0 ? 0 : 1;
}

int main(int argc, char **argv) {
    if (argc == 3) {
        return run_codec(argv[2]);
    }
    test_font();
    test_clut();
    test_block();
    test_page();
    test_typing_measured();
    test_typing_model();
    test_typing_forms();
    test_runs_on();
    test_runs_on_beyond();
    test_runs_on_cadence();
    test_feed_settle();
    test_draw();
    return us_test_result("test_text");
}
