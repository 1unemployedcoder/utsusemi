// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of a waiting message's auto advance (play/play_msg.c; script.md section 6, analysis note A-15: the
// cursor's first picture at the first poll at or after the voice's end, the advance due the auto delay later, found at
// the first poll at or after it, the message returning at the poll after) on the session of a one-unit package with a
// page (us_test_play.h; us_test_text.h's synthetic font): a step evaluates only the advance's polls due by its vblank,
// each a pass of the threads, not every poll of the wait at once where the typing ended (lane CPUFRAME: on the PSP that
// one step took 15 to 29 ms where a line waited seconds in a scene that presents at every pass, and missed its
// vblanks); its return, the player's confirm and auto mode switched off and on during the wait end the message where
// they did. The scene presents at every pass here (the particle layer shown, which nothing else of this package
// draws), so the advance polls at every vblank. Every expected value is worked out beside it on the grid of
// US_VM_VBLANK_US = 16680 us (vblank k at 16680 k us) and the package's auto table (9000 us a byte at every setting).
// INV-TIME-4 INV-SCR-4 INV-TXT-1

#include <inttypes.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#include "base/us_assert.h"
#include "gen/us_ops.h"
#include "play/play.h"
#include "play/play_int.h"
#include "us_test.h"
#include "us_test_play.h"
#include "us_test_text.h"

// The message's auto bytes: an auto delay of 200 x 9000 us = 1.8 s, 107.9 vblanks.
#define AUTO_BYTES 200u
#define DELAY_US   ((int64_t)AUTO_BYTES * 9000)

static uint8_t s_font_table[FONT_GLYPHS * sizeof(us_font_glyph_t)];
static uint8_t s_font_page[PAGE_ASSET_BYTES];

// The MSG's end and the typing's end it followed (us_play_op_t b), as its trace saw them.
static uint64_t s_msg_end;
static int64_t s_typed;

static void trace(void *ctx, uint32_t unit, uint32_t pc, const us_op_t *op, uint64_t start_us, uint64_t end_us) {
    (void)ctx, (void)unit, (void)pc, (void)start_us;
    if (op->code == US_OP_MSG) {
        s_msg_end = end_us;
        s_typed = s_pt_play.op.b;
    }
}

// The package: the window shown, page 0 (one glyph, ADV), a waiting MSG of AUTO_BYTES without a voice, END; the
// synthetic font of one atlas page.
static void package(void) {
    block_src_t src = {.code_words = 0};
    add_glyph(&src, 1, 4, 14, 0);
    add_page(&src, 0, 0, 0xFF);
    const uint32_t code[] = {(uint32_t)US_OP_WINDOW_SHOW | 6u << 8u,
                             0,
                             0,
                             0,
                             0,
                             0,
                             0,
                             (uint32_t)US_OP_PAGE | 2u << 8u,
                             0,
                             0,
                             (uint32_t)US_OP_MSG | 5u << 8u,
                             1,
                             0,
                             AUTO_BYTES,
                             (uint32_t)US_MSG_FLAGS_WAIT,
                             1,
                             (uint32_t)US_OP_END};
    const uint32_t n = (uint32_t)(sizeof code / sizeof code[0]);
    src.code_words = n;
    us_text_block_t tb;
    build_block(&src, &tb);
    for (uint32_t i = 0; i < n; i++) {
        put_le(s_block + 64u + (size_t)4u * i, code[i], 4);
    }
    for (uint32_t i = 0; i < FONT_GLYPHS; i++) {
        const us_font_glyph_t g = font_glyph_on(i, 1);
        write_font_glyph(s_font_table + (size_t)i * sizeof(us_font_glyph_t), &g);
    }
    write_page_header(s_font_page, 2, TILE_OFFSET);
    static const us_test_asset_t font[2] = {{s_font_table, sizeof s_font_table, 0},
                                            {s_font_page, sizeof s_font_page, 0}};
    us_test_package_t extra = {0};
    extra.assets[US_ASSET_CLASS_FONT] = font;
    extra.count[US_ASSET_CLASS_FONT] = 2;
    s_pt_block_raw = s_block;
    s_pt_block_raw_bytes = s_block_bytes;
    const us_play_hooks_t hooks = {.trace = trace};
    US_TEST_CHECK(pt_package(code, n, &extra, &hooks));
    s_pt_block_raw = NULL;
}

static int64_t vb(int64_t k) {
    return k * (int64_t)US_VM_VBLANK_US;
}

// The first vblank at or after t.
static int64_t vb_at(int64_t t) {
    return (t + (int64_t)US_VM_VBLANK_US - 1) / (int64_t)US_VM_VBLANK_US * (int64_t)US_VM_VBLANK_US;
}

// What one input does in frame `at` of a run (none: frame UINT32_MAX).
typedef struct when_t {
    uint32_t at;
    us_play_input_t in;
} when_t;

// The session started in auto mode (the player's toggle in its first frame), its scene presenting at every pass from
// then on, run with `inputs` (in frame order) until it ends: the most advance polls one step evaluated, the polls in
// all, and the frame of the typing's end (the first poll).
static uint32_t run(const when_t *inputs, uint32_t count, uint32_t *total, uint32_t *typed_frame) {
    package();
    const us_play_config_t config = {.auto_wait = 2, .text_speed = 0, .effects = true};
    s_msg_end = 0;
    s_typed = US_PLAY_NONE;
    US_TEST_CHECK(us_play_start(&s_pt_play, 0, 1u, &config) == US_OK);
    s_pt_play.led->layers |= 1u << US_PLAY_L_PARTICLES; // shown: every pass of the threads presents
    uint32_t most = 0;
    uint32_t k = 0;
    const uint32_t from = us_play_advance_polls();
    *typed_frame = UINT32_MAX;
    for (uint32_t f = 0; f < 600u && !us_play_ended(&s_pt_play); f++) {
        us_play_input_t in = {.auto_toggle = f == 0u};
        if (k < count && inputs[k].at == f) {
            in = inputs[k++].in;
        }
        const uint32_t before = us_play_advance_polls();
        US_TEST_CHECK(pt_frame(in, false) == US_OK);
        const uint32_t polls = us_play_advance_polls() - before;
        most = polls > most ? polls : most;
        *typed_frame = polls > 0u && *typed_frame == UINT32_MAX ? f : *typed_frame;
    }
    US_TEST_CHECK(us_play_ended(&s_pt_play) && s_typed != US_PLAY_NONE);
    *total = us_play_advance_polls() - from;
    return most;
}

// Auto mode throughout: the advance polls at every vblank from the typing's end b (the cursor's first picture there:
// no voice) and finds the delay run out at the first vblank at or after b + 1.8 s, the message returning at the
// vblank after it; one poll a step, where the typing's end evaluated all 109 at once.
static void check_one_poll_a_step(void) {
    uint32_t total = 0;
    uint32_t typed = 0;
    const uint32_t most = run(NULL, 0, &total, &typed);
    const int64_t found = vb_at(s_typed + DELAY_US);
    US_TEST_CHECK(s_msg_end == (uint64_t)(found + vb(1)));
    // the polls: b, then each vblank after it up to `found`
    const uint32_t polls = 1u + (uint32_t)((found - vb_at(s_typed + 1)) / (int64_t)US_VM_VBLANK_US + 1);
    US_TEST_CHECK(total == polls);
    if (most > 2u) {
        (void)printf("test_play_msg: one step evaluated %" PRIu32 " of the advance's %" PRIu32 " polls\n", most, total);
    }
    US_TEST_CHECK(most <= 2u && "a step evaluates the polls due by its vblank");
}

// The player's confirm in the wait ends the message at that step's vblank (frame f's step runs at vblank f - 1: the
// session's first frame steps at vblank 0); auto mode switched off in the wait waits for the player again, and switched
// on once the advance's return has passed ends it at once (at that step's vblank).
static void check_input_in_the_wait(void) {
    uint32_t whole = 0;
    uint32_t typed = 0;
    (void)run(NULL, 0, &whole, &typed);
    const uint32_t at = typed + 10u; // ten frames into the wait
    const when_t confirm[] = {{at, {.confirm = true}}};
    uint32_t total = 0;
    (void)run(confirm, 1, &total, &typed);
    US_TEST_CHECK(s_msg_end == (uint64_t)vb(at - 1u));
    // the confirm met the advance with every poll's pass taken, as the typing's end took them before
    US_TEST_CHECK(total == whole && "the input meets the advance with all its polls taken");
    const uint32_t back = typed + 200u; // the advance's return (about 108 vblanks after the typing's end) has passed
    const when_t toggled[] = {{at, {.auto_toggle = true}}, {back, {.auto_toggle = true}}};
    const uint32_t most = run(toggled, 2, &total, &typed);
    US_TEST_CHECK(s_msg_end == (uint64_t)vb(back - 1u));
    // switched off: all its polls taken; switched on again past its return: the advance from the typing's end once
    // more, every poll of it in the past, taken in that step
    US_TEST_CHECK(total == 2u * whole && most == whole);
}

// INV-TXT-1: a backlog line over three messages keeps every voice they took, in their order (the original's backlog
// replays them in turn, census 3bff02683e192e35:100-116): voiced, unvoiced, voiced and ending the line. The package:
// the window shown, page 0 (three glyphs, ADV), the three MSGs without wait, END; voice ids V1 and V2 keyed 0xA1 and
// 0xA2 in the unit's key table.
#define V1 US_PACK_ID(US_ASSET_CLASS_VOICE, 1)
#define V2 US_PACK_ID(US_ASSET_CLASS_VOICE, 2)

static void check_line_voices(void) {
    block_src_t src = {.code_words = 0};
    add_glyph(&src, 1, 4, 14, 0);
    add_glyph(&src, 2, 14, 14, 0);
    add_glyph(&src, 3, 24, 14, 0);
    add_page(&src, 0, 0, 0xFF);
    src.key[src.keys++] = (us_unit_asset_key_t){.key = 0xA1, .asset = V1};
    src.key[src.keys++] = (us_unit_asset_key_t){.key = 0xA2, .asset = V2};
    const uint32_t msg = (uint32_t)US_OP_MSG | 5u << 8u;
    const uint32_t code[] = {(uint32_t)US_OP_WINDOW_SHOW | 6u << 8u,
                             0,
                             0,
                             0,
                             0,
                             0,
                             0,
                             (uint32_t)US_OP_PAGE | 2u << 8u,
                             0,
                             0,
                             msg,
                             1,
                             V1,
                             1,
                             0,
                             1,
                             msg,
                             2,
                             0,
                             1,
                             0,
                             1,
                             msg,
                             3,
                             V2,
                             1,
                             (uint32_t)US_MSG_FLAGS_LINE_END,
                             1,
                             (uint32_t)US_OP_END};
    const uint32_t n = (uint32_t)(sizeof code / sizeof code[0]);
    src.code_words = n;
    us_text_block_t tb;
    build_block(&src, &tb);
    for (uint32_t i = 0; i < n; i++) {
        put_le(s_block + 64u + (size_t)4u * i, code[i], 4);
    }
    for (uint32_t i = 0; i < FONT_GLYPHS; i++) {
        const us_font_glyph_t g = font_glyph_on(i, 1);
        write_font_glyph(s_font_table + (size_t)i * sizeof(us_font_glyph_t), &g);
    }
    write_page_header(s_font_page, 2, TILE_OFFSET);
    static const us_test_asset_t font[2] = {{s_font_table, sizeof s_font_table, 0},
                                            {s_font_page, sizeof s_font_page, 0}};
    us_test_package_t extra = {0};
    extra.assets[US_ASSET_CLASS_FONT] = font;
    extra.count[US_ASSET_CLASS_FONT] = 2;
    s_pt_block_raw = s_block;
    s_pt_block_raw_bytes = s_block_bytes;
    const us_play_hooks_t hooks = {.trace = NULL};
    US_TEST_CHECK(pt_package(code, n, &extra, &hooks));
    s_pt_block_raw = NULL;
    const us_play_config_t config = {.auto_wait = 2, .text_speed = 0, .effects = true};
    US_TEST_CHECK(us_play_start(&s_pt_play, 0, 1u, &config) == US_OK);
    for (uint32_t f = 0; f < 600u && !us_play_ended(&s_pt_play); f++) {
        US_TEST_CHECK(pt_frame((us_play_input_t){.confirm = false}, false) == US_OK);
    }
    US_TEST_CHECK(us_play_ended(&s_pt_play) && us_text_backlog_count(&s_pt_play.text) == 1u);
    us_text_entry_t e = {.voices = 0};
    (void)us_text_backlog_entry(&s_pt_play.text, 0, &e);
    US_TEST_CHECK(e.glyphs == 3u && e.voices == 2u && "the line keeps both messages' voices");
    if (e.voices == 2u) {
        const us_text_voice_t a = us_text_backlog_voice(&s_pt_play.text, &e, 0);
        const us_text_voice_t b = us_text_backlog_voice(&s_pt_play.text, &e, 1);
        US_TEST_CHECK(a.id == V1 && a.key == 0xA1u && b.id == V2 && b.key == 0xA2u);
    }
}

int main(void) {
    check_one_poll_a_step();
    check_input_in_the_wait();
    check_line_voices();
    return us_test_result("test_play_msg");
}
