// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The font pack, unit blocks and the shown page (text.md sections 4-5; ADR-0047, ADR-0048): the arena, the font
// assets the loader reads into the atlas region and their checks, the palettes, a unit block's text sections and
// asset keys, and the page the window shows, copied from its block when it is bound, its clear and its form feed.

#include <stddef.h>

#include "base/us_assert.h"
#include "text/text_int.h"

// formats.toml [asset.picture] format 2: a T4 picture (the glyph atlas pages).
#define FORMAT_T4 2u
// The section alignment of a unit block.
#define ALIGN ((uint64_t)US_FORMATS_UNIT_BLOCK_SECTION_ALIGN_BYTES)
// The bytes of one atlas page's texels: one block (formats.toml meta.page_t4, 4 bits a texel).
#define PAGE_TEXEL_BYTES (US_FORMATS_META_PAGE_T4_WIDTH_PX * US_FORMATS_META_PAGE_T4_HEIGHT_PX / 2u)

// The window styles' palette and the shadow (spec/modules.toml runtime.text.params, straight ABGR).
static const uint32_t COLOURS[] = US_BUDGET_TEXT_COLOURS;

_Static_assert(PAGE_TEXEL_BYTES == US_FORMATS_META_BLOCK, "an atlas page is one block");
_Static_assert(US_TEXT_STORE_GLYPHS < 0x10000u, "an entry's record counts are u16");

us_err_t us_text_init(us_text_t *t, us_mem_arena_t *arena) {
    *t = (us_text_t){0};
    us_err_t err = us_mem_arena_take_dma(arena, US_BUDGET_TEXT_ATLAS_BYTES, &t->atlas);
    void *store = NULL;
    void *shown = NULL;
    if (err == US_OK) {
        err = us_mem_arena_take(arena, US_TEXT_STORE_GLYPHS * (uint32_t)sizeof(us_text_glyph_t),
                                (uint32_t)_Alignof(us_text_glyph_t), &store);
    }
    if (err == US_OK) {
        err = us_mem_arena_take(arena, US_TEXT_PAGE_GLYPHS * (uint32_t)sizeof(us_text_glyph_t),
                                (uint32_t)_Alignof(us_text_glyph_t), &shown);
    }
    t->store = store;
    t->shown = shown;
    return err;
}

us_err_t us_text_font_dst(us_text_t *t, uint32_t asset, uint32_t bytes, us_dma_buf_t *dst) {
    US_ASSERT(!t->ready && asset == t->assets && t->atlas.ptr != NULL);
    *dst = (us_dma_buf_t){0};
    if (bytes == 0u || asset > US_TEXT_ATLAS_PAGES) {
        return US_E_PACK_ASSET;
    }
    const uint64_t granules = ((uint64_t)bytes + (US_DMA_ALIGN - 1u)) / US_DMA_ALIGN;
    const uint64_t n = granules * US_DMA_ALIGN;
    if (n > (uint64_t)(t->atlas.bytes - t->atlas_used)) {
        return US_E_MEM_BUDGET;
    }
    t->asset[asset] = (us_dma_buf_t){(uint8_t *)t->atlas.ptr + t->atlas_used, (uint32_t)n};
    t->asset_bytes[asset] = bytes;
    t->atlas_used += (uint32_t)n;
    t->assets++;
    *dst = t->asset[asset];
    return US_OK;
}

// Whether a bitmap of w x h texels at (x, y) on page `page` lies on an atlas page that exists (an empty one: always).
static bool bitmap_fits(uint32_t pages, uint32_t page, uint32_t x, uint32_t y, uint32_t w, uint32_t h) {
    if (w == 0u || h == 0u) {
        return true;
    }
    return page < pages && x + w <= US_FORMATS_META_PAGE_T4_WIDTH_PX && y + h <= US_FORMATS_META_PAGE_T4_HEIGHT_PX;
}

// Checks atlas page `page`'s picture header and notes where its texels start.
static us_err_t check_page(us_text_t *t, uint32_t page) {
    const uint32_t bytes = t->asset_bytes[1u + page];
    if (bytes < sizeof(us_asset_picture_t)) {
        return US_E_PACK_ASSET;
    }
    us_asset_picture_t h;
    us_asset_picture_read(t->asset[1u + page].ptr, &h);
    const bool shape = h.format == FORMAT_T4 && h.w == US_FORMATS_META_PAGE_T4_WIDTH_PX &&
                       h.h == US_FORMATS_META_PAGE_T4_HEIGHT_PX && h.tiles_x == 1u && h.tiles_y == 1u;
    if (!shape || h.tile_offset % 16u != 0u || (uint64_t)h.tile_offset + PAGE_TEXEL_BYTES > bytes) {
        return US_E_PACK_ASSET;
    }
    t->tile_offset[page] = h.tile_offset;
    return US_OK;
}

us_err_t us_text_font_ready(us_text_t *t) {
    US_ASSERT(!t->ready);
    const uint32_t record = (uint32_t)sizeof(us_font_glyph_t);
    if (t->assets == 0u || t->asset_bytes[0] % record != 0u || t->asset_bytes[0] / record > 0x10000u) {
        return US_E_PACK_ASSET;
    }
    const uint32_t pages = t->assets - 1u;
    for (uint32_t p = 0; p < pages; p++) {
        const us_err_t err = check_page(t, p);
        if (err != US_OK) {
            return err;
        }
    }
    const uint32_t glyphs = t->asset_bytes[0] / record;
    const uint8_t *table = t->asset[0].ptr;
    for (uint32_t i = 0; i < glyphs; i++) {
        us_font_glyph_t g;
        us_font_glyph_read(table + (size_t)i * record, &g);
        if (!bitmap_fits(pages, g.page, g.x, g.y, g.w, g.h) ||
            !bitmap_fits(pages, g.shadow_page, g.shadow_x, g.shadow_y, g.shadow_w, g.shadow_h)) {
            return US_E_PACK_ASSET;
        }
    }
    t->glyphs = glyphs;
    t->ready = true;
    return US_OK;
}

uint32_t us_text_atlas_pages(const us_text_t *t) {
    return t->ready ? t->assets - 1u : 0u;
}

const us_dma_buf_t *us_text_atlas(const us_text_t *t, uint32_t page, uint32_t *offset) {
    US_ASSERT(page < us_text_atlas_pages(t));
    *offset = t->tile_offset[page];
    return &t->asset[1u + page];
}

us_font_glyph_t us_text_font_glyph(const us_text_t *t, uint32_t id) {
    US_ASSERT(id < t->glyphs);
    us_font_glyph_t g;
    us_font_glyph_read((const uint8_t *)t->asset[0].ptr + (size_t)id * sizeof(us_font_glyph_t), &g);
    return g;
}

// `v` (0 ... 255) times `f` (0 ... 255) over 255, rounded to the nearest.
static uint32_t scale255(uint32_t v, uint32_t f) {
    return (v * f + 127u) / 255u;
}

void us_text_clut(uint32_t clut, uint32_t out[US_TEXT_LEVELS]) {
    const uint32_t colours = (uint32_t)(sizeof(COLOURS) / sizeof(COLOURS[0]));
    US_ASSERT(clut < US_TEXT_CLUT_COLOUR + colours);
    us_text_clut_colour(
        clut == US_TEXT_CLUT_SHADOW ? US_BUDGET_TEXT_SHADOW_COLOUR : COLOURS[clut - US_TEXT_CLUT_COLOUR], out);
}

void us_text_clut_colour(uint32_t c, uint32_t out[US_TEXT_LEVELS]) {
    const uint32_t top = US_TEXT_LEVELS - 1u;
    for (uint32_t k = 0; k < US_TEXT_LEVELS; k++) {
        const uint32_t a = ((c >> 24u) * k + top / 2u) / top;
        const uint32_t r = scale255(c & 0xFFu, a);
        const uint32_t g = scale255((c >> 8u) & 0xFFu, a);
        const uint32_t b = scale255((c >> 16u) & 0xFFu, a);
        out[k] = a << 24u | b << 16u | g << 8u | r;
    }
}

// ---- unit blocks ---------------------------------------------------------------------------------------------------

// `v` rounded up to the section alignment.
static uint64_t align_up(uint64_t v) {
    return (v + (ALIGN - 1u)) & ~(ALIGN - 1u);
}

us_err_t us_text_block(const uint8_t *block, uint32_t bytes, us_text_block_t *out) {
    *out = (us_text_block_t){0};
    if (bytes < sizeof(us_unit_block_t)) {
        return US_E_VM_BAD_HEADER;
    }
    us_unit_block_t h;
    us_unit_block_read(block, &h);
    // formats.toml [unit.block] order: header, code, sites, seen, pages, glyphs, runs, asset keys, ...
    uint64_t at = align_up(sizeof(us_unit_block_t));
    at = align_up(at + (uint64_t)h.code_words * 4u);
    at = align_up(at + (uint64_t)h.site_count * sizeof(us_unit_site_t));
    at = align_up(at + (uint64_t)h.seen * sizeof(us_unit_seen_t));
    const uint64_t pages = at;
    at = align_up(at + (uint64_t)h.pages * sizeof(us_text_page_t));
    const uint64_t glyphs = at;
    at = align_up(at + (uint64_t)h.glyphs * sizeof(us_text_glyph_t));
    const uint64_t runs = at;
    at = align_up(at + (uint64_t)h.runs * sizeof(us_text_run_t));
    const uint64_t keys = at;
    if (keys + (uint64_t)h.asset_keys * sizeof(us_unit_asset_key_t) > bytes) {
        return US_E_VM_BAD_HEADER;
    }
    *out = (us_text_block_t){.pages = block + pages,
                             .glyphs = block + glyphs,
                             .runs = block + runs,
                             .keys = block + keys,
                             .page_count = h.pages,
                             .glyph_count = h.glyphs,
                             .run_count = h.runs,
                             .key_count = h.asset_keys};
    return US_OK;
}

bool us_text_asset_id(const us_text_block_t *b, uint64_t key, uint32_t *id) {
    uint32_t lo = 0;
    uint32_t hi = b->key_count;
    while (lo < hi) {
        const uint32_t mid = lo + (hi - lo) / 2u;
        us_unit_asset_key_t k;
        us_unit_asset_key_read(b->keys + (size_t)mid * sizeof(us_unit_asset_key_t), &k);
        if (k.key == key) {
            *id = k.asset;
            return true;
        }
        if (k.key < key) {
            lo = mid + 1u;
        } else {
            hi = mid;
        }
    }
    *id = 0;
    return false;
}

us_text_glyph_t us_text_block_glyph(const us_text_block_t *b, uint32_t k) {
    US_ASSERT(k < b->glyph_count);
    us_text_glyph_t g;
    us_text_glyph_read(b->glyphs + (size_t)k * sizeof(us_text_glyph_t), &g);
    return g;
}

us_err_t us_text_page_record(const us_text_block_t *b, uint32_t page, us_text_page_t *p, us_text_run_t *plate) {
    US_ASSERT(page < b->page_count);
    us_text_page_read(b->pages + (size_t)page * sizeof(us_text_page_t), p);
    *plate = (us_text_run_t){0};
    if ((uint64_t)p->first_glyph + p->glyphs > b->glyph_count) {
        return US_E_VM_BAD_HEADER;
    }
    if (p->speaker != US_TEXT_NO_SPEAKER) {
        if (p->speaker >= b->run_count) {
            return US_E_VM_BAD_HEADER;
        }
        us_text_run_read(b->runs + (size_t)p->speaker * sizeof(us_text_run_t), plate);
        if ((uint64_t)plate->first_glyph + plate->glyphs > b->glyph_count) {
            return US_E_VM_BAD_HEADER;
        }
    }
    return US_OK;
}

// ---- the shown page ------------------------------------------------------------------------------------------------

uint32_t us_text_area_h(uint32_t style) {
    return style == US_TEXT_STYLE_NVL ? US_BUDGET_TEXT_WINDOW_NVL_TEXT_H : US_BUDGET_TEXT_WINDOW_ADV_TEXT_H;
}

bool us_text_records_valid(const us_text_t *t, const us_text_block_t *b, uint32_t first, uint32_t n) {
    const uint32_t colours = (uint32_t)(sizeof(COLOURS) / sizeof(COLOURS[0]));
    for (uint32_t k = 0; k < n; k++) {
        const us_text_glyph_t g = us_text_block_glyph(b, first + k);
        if (g.glyph >= t->glyphs || g.color >= colours) {
            return false;
        }
    }
    return true;
}

us_err_t us_text_records(const us_text_t *t, const us_text_block_t *b, uint32_t first, uint32_t count,
                         us_text_glyph_t *out) {
    if ((uint64_t)first + count > b->glyph_count || !us_text_records_valid(t, b, first, count)) {
        return US_E_VM_BAD_HEADER;
    }
    for (uint32_t k = 0; k < count; k++) {
        out[k] = us_text_block_glyph(b, first + k);
    }
    return US_OK;
}

us_err_t us_text_bind(us_text_t *t, const us_text_block_t *b, uint32_t page) {
    if (page >= b->page_count) {
        return US_E_VM_BAD_OP;
    }
    us_text_page_t p;
    us_text_run_t plate;
    const us_err_t err = us_text_page_record(b, page, &p, &plate);
    if (err != US_OK) {
        return err;
    }
    if (p.style != US_TEXT_STYLE_ADV && p.style != US_TEXT_STYLE_NVL) {
        return US_E_VM_BAD_OP;
    }
    if ((uint32_t)p.glyphs + plate.glyphs > US_TEXT_PAGE_GLYPHS ||
        !us_text_records_valid(t, b, p.first_glyph, p.glyphs) ||
        !us_text_records_valid(t, b, plate.first_glyph, plate.glyphs)) {
        return US_E_VM_BAD_HEADER;
    }
    us_text_line_leave(t);
    for (uint32_t k = 0; k < p.glyphs; k++) {
        t->shown[k] = us_text_block_glyph(b, p.first_glyph + k);
    }
    for (uint32_t k = 0; k < plate.glyphs; k++) {
        t->shown[(uint32_t)p.glyphs + k] = us_text_block_glyph(b, plate.first_glyph + k);
    }
    t->shown_glyphs = p.glyphs;
    t->shown_plate = plate.glyphs;
    t->shown_page = page;
    t->serial++;
    t->shown_style = p.style;
    t->shown_lang = p.lang;
    t->has_page = 1;
    t->revealed = 0;
    t->hidden = 0;
    t->feeding = 0;
    t->plate_on = 0;
    t->typing.state = US_TEXT_TYPING_NONE;
    t->line_from = 0;
    return US_OK;
}

us_err_t us_text_page(us_text_t *t, const us_text_block_t *b, uint32_t page) {
    return us_text_bind(t, b, page);
}

void us_text_clear(us_text_t *t) {
    t->hidden = t->revealed;
    t->feeding = 0;
    t->plate_on = 0;
    t->typing.state = US_TEXT_TYPING_NONE;
}

void us_text_settle(us_text_t *t, uint64_t now_us) {
    if (t->feeding != 0u && now_us >= t->feed_start_us + t->feed_us) {
        t->hidden = t->feed_below > t->hidden ? t->feed_below : t->hidden;
        t->feeding = 0;
        t->plate_on = 0;
    }
}

void us_text_feed(us_text_t *t, uint64_t start_us, uint32_t dur_us) {
    if (dur_us == 0u) {
        us_text_clear(t);
        return;
    }
    t->feeding = 1;
    t->feed_start_us = start_us;
    t->feed_us = dur_us;
    t->feed_below = t->revealed;
}
