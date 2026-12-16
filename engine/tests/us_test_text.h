// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The text module's host-test harness (C-TEST-1), shared by test_text.c and test_text_backlog.c: a synthetic font
// pack (a glyph table and atlas pages as the converter writes them, formats.toml [font.glyph] and [asset.picture]
// format T4) read into text's arena, and unit blocks assembled from page, glyph, run and asset-key records
// (formats.toml [unit.block]). Synthetic numbers only.

#ifndef US_TEST_TEXT_H
#define US_TEST_TEXT_H

#include <stddef.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "mem/mem.h"
#include "scene/scene.h"
#include "text/text.h"
#include "us_test.h"

enum {
    FONT_GLYPHS = 64,    // glyphs of the synthetic font
    FONT_PAGES = 2,      // its atlas pages
    BLANK = 32,          // a glyph without a bitmap (a space's)
    TILE_OFFSET = 2048,  // where a page's texels start in its asset (one sector, as psp.atlas writes it)
    BLOCK_BYTES = 40960, // room for one unit block (a page at the window's most records among them)
    PAGE_ASSET_BYTES = TILE_OFFSET + 65536,
    PAGES_MAX = 8,
    GLYPHS_MAX = US_BUDGET_TEXT_PAGE_GLYPHS_MAX + 64,
    RUNS_MAX = 4,
    KEYS_MAX = 8,
};

// text's arena (spec/modules.toml runtime.text ram_bytes)
static uint8_t s_text_mem[US_BUDGET_TEXT_BYTES] US_ALIGNED(64);
static us_mem_arena_t s_text_arena;
static us_text_t s_text;
static us_scene_t s_scene;

// ---- little-endian writers ----------------------------------------------------------------------------------------

static inline void put_le(uint8_t *p, uint64_t v, uint32_t bytes) {
    for (uint32_t i = 0; i < bytes; i++) {
        p[i] = (uint8_t)(v >> (8u * i));
    }
}

// ---- the font ------------------------------------------------------------------------------------------------------

// Glyph `i`'s bitmap of a font of `pages` atlas pages: on page i % pages at (8 * (i / 2), 0), 6 x 10 texels from (1,
// -9) off the pen; its shadow on the next page at (10 * (i / 2), 40), 8 x 12 from (0, -8); glyph BLANK has neither.
static inline us_font_glyph_t font_glyph_on(uint32_t i, uint32_t pages) {
    if (i == BLANK) {
        return (us_font_glyph_t){.dx = 0};
    }
    return (us_font_glyph_t){.x = (uint16_t)(8u * (i / 2u)),
                             .y = 0,
                             .shadow_x = (uint16_t)(10u * (i / 2u)),
                             .shadow_y = 40,
                             .page = (uint8_t)(i % pages),
                             .w = 6,
                             .h = 10,
                             .dx = 1,
                             .dy = -9,
                             .shadow_page = (uint8_t)((i + 1u) % pages),
                             .shadow_w = 8,
                             .shadow_h = 12,
                             .shadow_dx = 0,
                             .shadow_dy = -8};
}

// Glyph `i` of the synthetic font (FONT_PAGES pages).
static inline us_font_glyph_t font_glyph(uint32_t i) {
    return font_glyph_on(i, FONT_PAGES);
}

static inline void write_font_glyph(uint8_t *p, const us_font_glyph_t *g) {
    put_le(p + 0, g->x, 2);
    put_le(p + 2, g->y, 2);
    put_le(p + 4, g->shadow_x, 2);
    put_le(p + 6, g->shadow_y, 2);
    p[8] = g->page;
    p[9] = g->w;
    p[10] = g->h;
    p[11] = (uint8_t)g->dx;
    p[12] = (uint8_t)g->dy;
    p[13] = g->shadow_page;
    p[14] = g->shadow_w;
    p[15] = g->shadow_h;
    p[16] = (uint8_t)g->shadow_dx;
    p[17] = (uint8_t)g->shadow_dy;
    p[18] = 0;
    p[19] = 0;
}

// A page asset's picture header (formats.toml [asset.picture], format T4) with `format` and `tile_offset`.
static inline void write_page_header(uint8_t *p, uint32_t format, uint32_t tile_offset) {
    us_test_fill(p, 0, 48);
    put_le(p + 0, 512, 2);
    put_le(p + 2, 256, 2);
    put_le(p + 4, 0x10000u, 4);
    put_le(p + 12, 512, 2);
    put_le(p + 14, 256, 2);
    p[16] = (uint8_t)format;
    p[17] = 1;
    p[18] = 1;
    p[19] = 1;
    put_le(p + 28, tile_offset, 4);
    put_le(p + 32, 48, 4);
}

// Starts text on a fresh arena and reads a synthetic font of `pages` atlas pages into it; `bad` spoils one part (0:
// none, 1: the table's size, 2: a page's format, 3: a glyph off its page). Returns us_text_font_ready's result.
static inline us_err_t load_font_on(uint32_t bad, uint32_t pages) {
    us_mem_arena_init(&s_text_arena, s_text_mem, (uint32_t)sizeof(s_text_mem));
    US_TEST_CHECK(us_text_init(&s_text, &s_text_arena) == US_OK);
    us_dma_buf_t dst;
    const uint32_t table = FONT_GLYPHS * (uint32_t)sizeof(us_font_glyph_t) - (bad == 1u ? 4u : 0u);
    US_TEST_CHECK(us_text_font_dst(&s_text, 0, table, &dst) == US_OK);
    for (uint32_t i = 0; i < FONT_GLYPHS; i++) {
        us_font_glyph_t g = font_glyph_on(i, pages);
        if (bad == 3u && i == 5u) {
            g.y = 250; // 10 rows from 250 leave the 256 of a page
        }
        if ((i + 1u) * sizeof(us_font_glyph_t) <= table) {
            write_font_glyph((uint8_t *)dst.ptr + i * sizeof(us_font_glyph_t), &g);
        }
    }
    for (uint32_t p = 0; p < pages; p++) {
        US_TEST_CHECK(us_text_font_dst(&s_text, 1u + p, PAGE_ASSET_BYTES, &dst) == US_OK);
        write_page_header(dst.ptr, bad == 2u && p == 1u ? 1u : 2u, TILE_OFFSET);
        uint8_t *texels = (uint8_t *)dst.ptr + TILE_OFFSET;
        for (uint32_t i = 0; i < 65536u; i++) {
            texels[i] = (uint8_t)(i * 7u + p);
        }
    }
    return us_text_font_ready(&s_text);
}

// The synthetic font (FONT_PAGES pages), as load_font_on reads it.
static inline us_err_t load_font(uint32_t bad) {
    return load_font_on(bad, FONT_PAGES);
}

// ---- unit blocks ---------------------------------------------------------------------------------------------------

// The records of a unit block under assembly.
typedef struct block_src_t {
    us_text_page_t page[PAGES_MAX];
    us_text_glyph_t glyph[GLYPHS_MAX];
    us_text_run_t run[RUNS_MAX];
    us_unit_asset_key_t key[KEYS_MAX];
    uint32_t pages;
    uint32_t glyphs;
    uint32_t runs;
    uint32_t keys;
    uint32_t code_words; // code before the text sections (zero words written)
} block_src_t;

static uint8_t s_block[BLOCK_BYTES] US_ALIGNED(64);
static uint32_t s_block_bytes;

static inline uint32_t align64(uint32_t v) {
    return (v + 63u) & ~63u;
}

// Appends a glyph record to `b`; returns its index.
static inline uint32_t add_glyph(block_src_t *b, uint32_t glyph, uint32_t x, uint32_t y, uint32_t flags) {
    const uint32_t k = b->glyphs++;
    b->glyph[k] = (us_text_glyph_t){(uint16_t)glyph, (uint16_t)x, (uint16_t)y, 0, (uint8_t)flags};
    return k;
}

// Appends a page of the glyph records from `first` to the last one, with `style` and `speaker` (0xFF none).
static inline uint32_t add_page(block_src_t *b, uint32_t first, uint32_t style, uint32_t speaker) {
    const uint32_t k = b->pages++;
    b->page[k] = (us_text_page_t){.first_glyph = first,
                                  .glyphs = (uint16_t)(b->glyphs - first),
                                  .style = (uint8_t)style,
                                  .speaker = (uint8_t)speaker,
                                  .lang = 0};
    return k;
}

// Writes `b` as a unit block into s_block (formats.toml [unit.block]: header, code, sites, seen, pages, glyphs,
// runs, asset keys, each section 64-byte aligned) and reads its text sections into *out.
static inline void build_block(const block_src_t *b, us_text_block_t *out) {
    us_test_fill(s_block, 0, sizeof(s_block));
    const uint32_t counts[9] = {b->code_words, 0, b->pages, b->glyphs, b->keys, 0, 0, b->runs, 0};
    for (uint32_t i = 0; i < 9u; i++) {
        put_le(s_block + (size_t)4u * i, counts[i], 4);
    }
    uint32_t at = align64(align64(align64(64u + 4u * b->code_words)));
    for (uint32_t i = 0; i < b->pages; i++, at += 16u) {
        const us_text_page_t *p = &b->page[i];
        put_le(s_block + at, p->first_glyph, 4);
        put_le(s_block + at + 4u, p->glyphs, 2);
        s_block[at + 6u] = p->style;
        s_block[at + 7u] = p->speaker;
        s_block[at + 8u] = p->lang;
    }
    at = align64(at);
    for (uint32_t i = 0; i < b->glyphs; i++, at += 8u) {
        const us_text_glyph_t *g = &b->glyph[i];
        put_le(s_block + at, g->glyph, 2);
        put_le(s_block + at + 2u, g->x, 2);
        put_le(s_block + at + 4u, g->y, 2);
        s_block[at + 6u] = g->color;
        s_block[at + 7u] = g->flags;
    }
    at = align64(at);
    for (uint32_t i = 0; i < b->runs; i++, at += 8u) {
        put_le(s_block + at, b->run[i].first_glyph, 4);
        put_le(s_block + at + 4u, b->run[i].glyphs, 2);
    }
    at = align64(at);
    for (uint32_t i = 0; i < b->keys; i++, at += 16u) {
        put_le(s_block + at, b->key[i].key, 8);
        put_le(s_block + at + 8u, b->key[i].asset, 4);
    }
    s_block_bytes = align64(at);
    US_TEST_CHECK(us_text_block(s_block, s_block_bytes, out) == US_OK);
}

// A block of two pages into *src and *out: page 0 ADV with a name plate (run 0), page 1 NVL; and a third page of the
// backlog style. Voice keys: id 5 is 0x1111, id 9 0x2222, id 7 0x3333.
static inline void fixture_two_pages(block_src_t *src, us_text_block_t *out) {
    *src = (block_src_t){.code_words = 5};
    add_glyph(src, 1, 0, 12, 0);
    add_glyph(src, 2, 10, 12, 1u << 1u); // one space typed before it
    add_glyph(src, 3, 5, 2, 1);          // a ruby glyph over it
    add_glyph(src, BLANK, 20, 12, 0);
    add_glyph(src, 4, 30, 12, 0);
    add_page(src, 0, 0, 0);
    const uint32_t nvl = add_glyph(src, 9, 0, 30, 0);
    add_glyph(src, 10, 8, 30, 0);
    add_page(src, nvl, 1, 0xFF);
    const uint32_t backlog = add_glyph(src, 11, 0, 12, 0);
    add_page(src, backlog, 2, 0xFF);
    const uint32_t plate = add_glyph(src, 7, 0, 14, 0);
    src->run[src->runs++] = (us_text_run_t){.first_glyph = plate, .glyphs = 1};
    src->key[src->keys++] = (us_unit_asset_key_t){.key = 0x1111, .asset = 5};
    src->key[src->keys++] = (us_unit_asset_key_t){.key = 0x2222, .asset = 9};
    src->key[src->keys++] = (us_unit_asset_key_t){.key = 0x3333, .asset = 7};
    build_block(src, out);
}

// Shows the window at full opacity, unshaken, at scene time 0.
static inline void window_on(void) {
    US_TEST_CHECK(us_scene_init(&s_scene, NULL, 0) == US_OK);
    us_scene_window_set(&s_scene, true, 0);
    us_scene_window_fade(&s_scene, US_SCENE_LEVEL_FULL, 0, 0);
}

// The speed record of a glyph interval and a fade in ms.
static inline us_script_speed_t speed_ms(uint32_t glyph_ms, uint32_t fade_ms) {
    return (us_script_speed_t){glyph_ms * 1000u, fade_ms * 1000u, 0};
}

#endif // US_TEST_TEXT_H
