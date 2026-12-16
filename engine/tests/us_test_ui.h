// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The ui module's host-test harness (C-TEST-1), shared by test_ui.c and test_ui_screens.c: the synthetic font and a
// unit block of choice option pages and ADV pages (us_test_text.h), an interface text block of one glyph record per
// text, save on a fresh arena and dlg's in-memory card, ui started on all of it in a reading session, the pad's
// frames and presses, backlog entries, and the host GE. Synthetic data only.

#ifndef US_TEST_UI_H
#define US_TEST_UI_H

#include <stddef.h>
#include <stdint.h>

#include "dlg/host/dlg_host.h"
#include "gpu/gpu_port.h"
#include "gpu/host/gpu_host.h"
#include "save/save.h"
#include "sys/host/sys_host.h"
#include "ui/ui_int.h"
#include "us_test_text.h"

#define ROW       (US_BUDGET_TEXT_WINDOW_BACKLOG_TEXT_H / US_BUDGET_TEXT_WINDOW_BACKLOG_LINES)
#define DELAY     US_BUDGET_UI_REPEAT_DELAY_FRAMES
#define EVERY     US_BUDGET_UI_REPEAT_INTERVAL_FRAMES
#define BTN_W     (US_BUDGET_TEXT_WINDOW_CHOICE_TEXT_W + 2u * US_BUDGET_UI_CHOICE_FRAME_PAD_X)
#define BTN_H     (US_BUDGET_TEXT_WINDOW_CHOICE_TEXT_H + 2u * US_BUDGET_UI_CHOICE_FRAME_PAD_Y)
#define OPTS      12u // the options of the long choice
#define OPT_PG    4u  // the option pages of the synthetic block (the long choice's options cycle over them)
#define NONE_P    0u  // no button held
#define CHARS     3u  // the voice mute table's characters
#define SPEEDS    6u  // the text speeds
#define LONG_ROWS 20u // the long page's rows (one record each, a row apart)
// The interface texts of the synthetic block: every fixed one and the characters' names.
#define TEXTS ((uint32_t)US_UI_TEXT_CHARACTERS + CHARS)

static block_src_t s_src;
static us_text_block_t s_b;
static uint32_t s_opt[OPTS]; // the long choice's options' pages
static uint32_t s_adv;       // an ADV page with a name plate (run 0), one row
static uint32_t s_tall;      // an ADV page of three rows, no plate
static uint32_t s_long;      // an ADV page of LONG_ROWS rows, taller than the backlog view
static uint8_t s_gpu_mem[US_BUDGET_GPU_BYTES] US_ALIGNED(64);
static uint8_t s_ui_mem[US_BUDGET_UI_BYTES] US_ALIGNED(64);
static uint8_t s_save_mem[US_BUDGET_SAVE_BYTES] US_ALIGNED(64);
// After the interface texts, the save strings' panel lines (us_ui_save_init's first_line): the first two rows a pitch
// apart (runtime.ui.params.save line_pitch), the second one row.
#define SAVE_LINES  2u
#define TEXT_PAGES  (TEXTS + SAVE_LINES)
#define TEXT_GLYPHS (TEXT_PAGES + 1u)
static uint8_t s_texts_bytes[64u + 16u * TEXT_PAGES + 8u * TEXT_GLYPHS + 128u] US_ALIGNED(64);
static us_text_block_t s_texts;
static uint8_t s_chars[8u * CHARS]; // [script.character] records: keys 0xC0 + i
static us_ui_setup_t s_setup;
static us_ui_frame_t s_frame;
static const uint8_t *s_strings; // the save list's strings ui_restart gives ui (NULL: none)
static uint32_t s_strings_bytes;

static us_ui_reading_t frame(uint32_t held) {
    const us_pad_t p = {.held = held};
    return us_ui_input(&p);
}

// A press of `held` and its release.
static us_ui_reading_t tap(uint32_t held) {
    const us_ui_reading_t r = frame(held);
    (void)frame(NONE_P);
    return r;
}

// The glyph of interface text `id`'s one record (a font glyph with a bitmap: never BLANK).
static inline uint32_t text_glyph(uint32_t id) {
    const uint32_t g = 1u + id % (FONT_GLYPHS - 2u);
    return g >= BLANK ? g + 1u : g;
}

// The interface text block: page `id` one record of text_glyph(id) at (2, 14) (formats.toml [unit.block]: no code,
// sites, seen rows, runs or keys).
static inline void texts_build(void) {
    us_test_fill(s_texts_bytes, 0, sizeof s_texts_bytes);
    put_le(s_texts_bytes + 8, TEXT_PAGES, 4);   // pages
    put_le(s_texts_bytes + 12, TEXT_GLYPHS, 4); // glyphs
    uint32_t at = 64u;
    for (uint32_t i = 0; i < TEXT_PAGES; i++, at += 16u) {
        put_le(s_texts_bytes + at, i <= TEXTS ? i : i + 1u, 4); // the first save line has two records
        put_le(s_texts_bytes + at + 4u, i == TEXTS ? 2u : 1u, 2);
        s_texts_bytes[at + 7u] = 0xFF;
    }
    at = align64(at);
    for (uint32_t i = 0; i < TEXT_GLYPHS; i++, at += 8u) {
        put_le(s_texts_bytes + at, text_glyph(i), 2);
        put_le(s_texts_bytes + at + 2u, 2, 2);
        put_le(s_texts_bytes + at + 4u, i == TEXTS + 1u ? 14u + US_BUDGET_UI_SAVE_LINE_PITCH : 14u, 2);
    }
    at = align64(at);
    US_TEST_CHECK(us_text_block(s_texts_bytes, at, &s_texts) == US_OK && s_texts.page_count == TEXT_PAGES);
}

// A block of OPT_PG choice option pages (one glyph each), an ADV page with a plate, a three-row ADV page; voice ids
// 5 and 9 (keys 0x1111, 0x2222).
static void block(void) {
    s_src = (block_src_t){0};
    for (uint32_t i = 0; i < OPTS; i++) {
        if (i < OPT_PG) {
            const uint32_t g = add_glyph(&s_src, 1u + i, 4u, 14u, 0);
            (void)add_page(&s_src, g, US_UI_STYLE_CHOICE, 0xFF);
        }
        s_opt[i] = i % OPT_PG;
    }
    const uint32_t adv = add_glyph(&s_src, 20, 0, 12, 0);
    add_glyph(&s_src, 21, 10, 12, 0);
    s_adv = add_page(&s_src, adv, US_WINDOW_ADV, 0);
    const uint32_t tall = add_glyph(&s_src, 22, 0, 12, 0);
    add_glyph(&s_src, 23, 0, 30, 0);
    add_glyph(&s_src, 24, 0, 48, 0);
    s_tall = add_page(&s_src, tall, US_WINDOW_ADV, 0xFF);
    const uint32_t first = add_glyph(&s_src, 26, 0, 12, 0);
    for (uint32_t r = 1; r < LONG_ROWS; r++) {
        add_glyph(&s_src, 26u + r % 8u, 0, 12u + r * ROW, 0);
    }
    s_long = add_page(&s_src, first, US_WINDOW_ADV, 0xFF);
    const uint32_t plate = add_glyph(&s_src, 25, 0, 14, 0);
    s_src.run[s_src.runs++] = (us_text_run_t){.first_glyph = plate, .glyphs = 1};
    s_src.key[s_src.keys++] = (us_unit_asset_key_t){.key = 0x1111, .asset = 5};
    s_src.key[s_src.keys++] = (us_unit_asset_key_t){.key = 0x2222, .asset = 9};
    build_block(&s_src, &s_b);
}

// Hands ui this frame's facts (s_frame).
static inline void facts(void) {
    us_ui_frame(&s_frame);
}

// ui started again on the current text and block (save started again first: it forgets registrations), in a reading
// session that may save and load, at scene time 0.
static inline void ui_restart(void) {
    us_mem_arena_t sa;
    us_mem_arena_init(&sa, s_save_mem, (uint32_t)sizeof s_save_mem);
    US_TEST_CHECK(us_save_init(&sa) == US_OK);
    us_dlg_init(); // the system's settings, as the boot reads them
    us_mem_arena_t ua;
    us_mem_arena_init(&ua, s_ui_mem, (uint32_t)sizeof s_ui_mem);
    for (uint32_t i = 0; i < CHARS; i++) {
        put_le(s_chars + (size_t)8u * i, 0xC0u + i, 8);
    }
    s_setup = (us_ui_setup_t){.text = &s_text,
                              .texts = &s_texts,
                              .characters = s_chars,
                              .character_count = CHARS,
                              .speeds = SPEEDS,
                              .game_title = "TITLE",
                              .strings = s_strings,
                              .strings_bytes = s_strings_bytes};
    US_TEST_CHECK(us_ui_init(&s_setup, &ua) == US_OK);
    s_frame = (us_ui_frame_t){.session = true, .save_ok = true, .load_ok = true, .speakers = (1u << CHARS) - 1u};
    facts();
}

// A fresh text with the synthetic font and block, an empty backlog, an empty card, and ui on it.
static void start(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    block();
    texts_build();
    us_dlg_host_reset();
    ui_restart();
}

// Opens a choice on `count` options of s_opt at once (no fades) and takes play's first poll (the options up).
static inline void choice_up(uint32_t count) {
    us_ui_choice_open(NULL, &s_b, s_opt, count, 0, 0, 0);
    US_TEST_CHECK(us_ui_choice_take(NULL) == US_UI_NO_ANSWER);
}

// Adds page `page` of the block whole as the newest backlog entry with voice id `voice` (0 none).
static inline void entry_add(uint32_t page, uint32_t voice) {
    const us_key_site_t site = {.file = 0x1234u, .src = 0x40u + us_text_backlog_count(&s_text), .kind = 1};
    us_text_page_t p;
    us_text_page_read(s_b.pages + (size_t)page * sizeof p, &p);
    US_TEST_CHECK(us_text_backlog_page(&s_text, &s_b, page, 0, p.glyphs, &site, voice) == US_OK);
}

// Starts a list on the host GE, which starts once a process (gpu.c asserts it).
static void ge_start(void) {
    static bool started;
    if (!started) {
        us_sys_host_reset();
        us_gpu_host_reset();
        us_mem_arena_t a;
        us_mem_arena_init(&a, s_gpu_mem, (uint32_t)sizeof s_gpu_mem);
        US_TEST_CHECK(us_gpu_init(&a) == US_OK);
        started = true;
    }
    us_gpu_frame_begin();
}

// The index in the frame's primitives of the first glyph run of `kind` for `index` (UINT32_MAX: none).
static inline uint32_t prim_find(us_ui_prim_kind_t kind, uint32_t index) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    for (uint32_t i = 0; i < l->n; i++) {
        if (l->p[i].kind == kind && l->p[i].index == index) {
            return i;
        }
    }
    return UINT32_MAX;
}

// ---- the screens' tests' helpers ---------------------------------------------------------------------------------

#define FRAMES 512u // frames a request may take on the host's card (the slot scan: a read of each of the 64 slots)

// One frame's update of ui's request as app's overlay drives it: save's word first (us_save_still: the test's frames
// are still, and the player's request waiting behind a background save urges it), then ui's update.
static inline void dialogs(void) {
    us_save_still(true, us_ui_request_waiting());
    us_ui_dialogs();
}

// Runs the request ui started to its end, a frame at a time; its frames.
static inline uint32_t run_request(void) {
    uint32_t f = 0;
    while (us_ui_sys_running() && f < FRAMES) {
        dialogs();
        f++;
    }
    US_TEST_CHECK(!us_ui_sys_running());
    return f;
}

// The frame's glyph run of interface text `id`: its opacity (UINT32_MAX: none).
static inline uint32_t text_level(uint32_t id) {
    const uint32_t i = prim_find(US_UI_PRIM_TEXT, id);
    return i == UINT32_MAX ? UINT32_MAX : us_ui_frame_prims()->p[i].opacity;
}

// The label of the selected button of the screen shown, the topmost (the question's over its menu's; UINT32_MAX:
// none).
static inline uint32_t selected_label(void) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    uint32_t label = UINT32_MAX;
    for (uint32_t i = 0; i + 1u < l->n; i++) {
        if (l->p[i].kind == US_UI_PRIM_FILL && l->p[i].abgr == US_BUDGET_UI_CHOICE_COLOUR_SELECTED) {
            label = l->p[i + 1u].index;
        }
    }
    return label;
}

// Moves down on the open list until the selected button's label is `label`; false when it never is.
static inline bool select_label(uint32_t label) {
    for (uint32_t k = 0; k < 32u; k++) {
        if (selected_label() == label) {
            return true;
        }
        (void)tap(US_PAD_DOWN);
    }
    return false;
}

#endif // US_TEST_UI_H
