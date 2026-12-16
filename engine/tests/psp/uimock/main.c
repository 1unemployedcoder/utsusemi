// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The interface mock-ups (ui.md section 2; PLAN Stage 4: the owner approves each screen's mock-up, then its look on
// the PSP): an EBOOT that draws with the engine's own code in PPSSPPHeadless's software renderer (the GE's stand-in,
// ADR-0016) and writes each frame's pixels beside itself. Three kinds of frame:
// - a window case: a unit's page typed by text (us_text_frame, us_text_draw) over the window's panel pictures ui makes
//   of the interface pieces (us_ui_art, us_text_set_panel), over a screen-sized backdrop, at a transparency setting;
// - a screen: a list of draws in order - a picture of the copy's interface art 1:1 (us_text_draw_picture), a fill, a
//   page of the mock-up's own texts in its own font (us_text_draw_glyphs_in), a page of the package's (its records or
//   its name plate's), a backdrop;
// - a ui screen: the runtime's own ui booted from the package as app boots it, brought to the screen through ui's
//   public calls only and drawn by us_ui_draw over a backdrop as the scene (uiscreen.c).
// It reads the package beside it (the font, the unit blocks; for a ui screen the text, ui and script classes and the
// pictures) and uimock.bin, which the mock-up driver (tools/uimock.py) writes outside the repository: a run of
// sections, each a 16-byte head (kind, bytes, index, spare) and its bytes, each 64-aligned (the kinds below). The data
// are the owner's copies' and stay outside the repository; nothing here holds any. Results: uimock.txt (key=value
// lines ending with uimock.done=1), uimock_<case>.raw and uimock_s<screen>.raw (480 x 272 RGBA rows).

#include <stdio.h>
#include <string.h>

#include <pspkernel.h>

#include "base/us_assert.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "gen/us_ops.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "io/io.h"
#include "mem/mem.h"
#include "pack/pack.h"
#include "scene/scene.h"
#include "sys/sys.h"
#include "text/text.h"
#include "ui/ui.h"
#include "uimock.h"

PSP_MODULE_INFO("uimock", PSP_MODULE_USER, 1, 0);
PSP_MAIN_THREAD_ATTR(THREAD_ATTR_USER);
PSP_MAIN_THREAD_PRIORITY(US_BUDGET_THREAD_US_MAIN_PRIORITY);
PSP_MAIN_THREAD_STACK_SIZE_KB(US_BUDGET_THREAD_US_MAIN_STACK_BYTES / 1024u);
PSP_HEAP_SIZE_KB(64);

#define W          US_VRAM_SCREEN_W
#define H          US_VRAM_SCREEN_H
#define STRIDE     US_VRAM_STRIDE_PX
#define OUT_MAX    8192u
#define PATH_LEN   160u
#define INPUT_MAX  (12u << 20u) // uimock.bin's room
#define BLOCK_MAX  (2u << 20u)  // the largest unit block's room
#define MAGIC      0x324D4955u  // "UIM2"
#define HEAD_BYTES 16u
#define CASE_WORDS 6u // unit, page, style, transparency, backdrop, reveal (0: the page's every record)
#define ITEM_WORDS 6u // kind, index, x, y, a, b
#define PIECES_MAX US_FORMATS_UI_LAYOUT_PIECES_MAX
#define SLOTS      UIMOCK_SLOTS // pictures, backdrops, font assets
#define RECORDS    2048u        // the glyph records one draw of a page takes
#define TILE_PX    US_FORMATS_META_TILE_8888_BLOCK_PX
#define TILE_BYTES (TILE_PX * TILE_PX * 4u)
#define NO_SPEAKER 0xFFu // a page without a name plate (formats.toml [text.page] speaker)

// The sections of uimock.bin.
enum {
    SEC_END = 0,
    SEC_LAYOUT = 1,   // the interface layout ([ui.layout]) of the window's pieces
    SEC_PIECE = 2,    // a window piece's picture, index its order in the layout
    SEC_BACKDROP = 3, // W x H straight RGBA, opaque
    SEC_CASES = 4,    // the window cases, CASE_WORDS words each
    SEC_PICTURE = 5,  // a picture asset of the copy's interface art at native scale, index its number
    SEC_FONT = 6,     // the mock-up's own font pack's asset `index` (0 the glyph table, then the atlas pages)
    SEC_TEXTS = 7,    // the mock-up's own texts: a block of pages ([unit.block], pages only) in its own font
    SEC_SCREEN = 8,   // a screen's draws, ITEM_WORDS words each; index the screen's number
    SEC_UI = 9,       // a ui screen's commands (uiscreen.c); index the screen's number
};

// A screen's draws.
enum {
    ITEM_PICTURE = 1,  // picture `index` at (x, y), level a (0 ... 255)
    ITEM_FILL = 2,     // a fill of w = index & 0xFFFF, h = index >> 16 at (x, y), premultiplied 0xAABBGGRR a
    ITEM_TEXT = 3,     // page `index` of the mock-up's texts, its text area's top-left at (x, y), colours a, b
    ITEM_PAGE = 4,     // unit `index & 0xFFFF`'s page `index >> 16` of the package, its records at (x, y), colours a, b
    ITEM_PLATE = 5,    // the same page's name plate's records
    ITEM_BACKDROP = 6, // backdrop `index` over the whole frame
};

static char s_out[OUT_MAX];
static size_t s_used;
static char s_dir[PATH_LEN - 32u];
static us_text_t s_text; // the package's font: the window cases, the package's pages
static us_text_t s_mock; // the mock-up's own font: its texts
static bool s_mock_ready;
static us_scene_t s_scene;
static us_dma_buf_t s_input;
static uint32_t s_input_bytes;
static us_dma_buf_t s_block;
static us_dma_buf_t s_pieces[PIECES_MAX];
static uint32_t s_piece_bytes[PIECES_MAX];
static const uint8_t *s_layout;
static uint32_t s_layout_bytes;
static us_dma_buf_t s_picture[SLOTS];
static uint32_t s_picture_bytes[SLOTS];
static const uint8_t *s_backdrop[SLOTS];
static const uint8_t *s_cases;
static uint32_t s_case_count;
static us_text_block_t s_texts;
static bool s_texts_ready;
static us_text_glyph_t s_records[RECORDS];

void uimock_put(const char *key, uint32_t v) {
    const int n = snprintf(s_out + s_used, OUT_MAX - s_used, "%s=%u\n", key, (unsigned)v);
    if (n > 0 && (size_t)n < OUT_MAX - s_used) {
        s_used += (size_t)n;
    }
}

static void path(char *out, const char *name) {
    (void)snprintf(out, PATH_LEN, "%s%s", s_dir, name);
}

static void write_out(void) {
    char p[PATH_LEN];
    path(p, "uimock.txt");
    FILE *f = fopen(p, "w");
    if (f != NULL) {
        (void)fwrite(s_out, 1, s_used, f);
        (void)fclose(f);
    }
}

static void panic_hook(const us_panic_t *p) {
    char v[96];
    (void)snprintf(v, sizeof v, "%s:%u err %d", p->file, (unsigned)p->line, (int)p->err);
    const int n = snprintf(s_out + s_used, OUT_MAX - s_used, "uimock.panic=%s\n", v);
    if (n > 0 && (size_t)n < OUT_MAX - s_used) {
        s_used += (size_t)n;
    }
    write_out();
    us_sys_exit();
}

bool uimock_arena(uint32_t bytes, us_mem_arena_t *a) {
    void *mem = NULL;
    if (us_sys_mem_alloc(bytes, &mem) != US_OK) {
        return false;
    }
    us_mem_arena_init(a, mem, bytes);
    return true;
}

static uint32_t word(uint32_t offset) {
    const uint8_t *p = (const uint8_t *)s_input.ptr + offset;
    return (uint32_t)p[0] | (uint32_t)p[1] << 8u | (uint32_t)p[2] << 16u | (uint32_t)p[3] << 24u;
}

static uint32_t align64(uint32_t v) {
    return (v + 63u) & ~63u;
}

// Asset `a` read whole into `dst`, a chunk at a time (pack.h: main, at boot).
bool uimock_read_asset(const us_pack_asset_t *a, const us_dma_buf_t *dst) {
    for (uint32_t at = 0; at < a->size; at += US_IO_CHUNK_BYTES) {
        const uint32_t left = a->size - at;
        if (us_pack_read(a, at, dst, at, left < US_IO_CHUNK_BYTES ? left : US_IO_CHUNK_BYTES) != US_OK) {
            return false;
        }
    }
    return true;
}

// The package's font pack into text, as app reads it at boot.
static bool load_font(void) {
    const uint32_t n = us_pack_count(US_ASSET_CLASS_FONT);
    for (uint32_t i = 0; i < n; i++) {
        us_pack_asset_t a;
        us_dma_buf_t dst;
        if (us_pack_locate(US_PACK_ID(US_ASSET_CLASS_FONT, i), &a) != US_OK ||
            us_text_font_dst(&s_text, i, a.size, &dst) != US_OK || !uimock_read_asset(&a, &dst)) {
            return false;
        }
    }
    return n > 1u && us_text_font_ready(&s_text) == US_OK;
}

// uimock.bin whole into s_input, a buffer of its size (at most INPUT_MAX; the memory left is the cache's for a ui
// screen): the magic, then the sections.
static bool load_input(void) {
    char p[PATH_LEN];
    path(p, "uimock.bin");
    FILE *f = fopen(p, "rb");
    if (f == NULL) {
        return false;
    }
    const long size = fseek(f, 0, SEEK_END) == 0 ? ftell(f) : -1;
    us_mem_arena_t room;
    const bool fits = size >= 64 && (uint32_t)size < INPUT_MAX && fseek(f, 0, SEEK_SET) == 0 &&
                      uimock_arena((uint32_t)size + 128u, &room) &&
                      us_mem_arena_take_dma(&room, (uint32_t)size, &s_input) == US_OK;
    const size_t n = fits ? fread(s_input.ptr, 1, (size_t)size, f) : 0u;
    (void)fclose(f);
    s_input_bytes = (uint32_t)n;
    return fits && n == (size_t)size && word(0) == MAGIC;
}

// A section's index and bytes checked against its kind's room; false ends the run.
static bool section(uint32_t kind, uint32_t index, uint32_t at, uint32_t bytes) {
    const uint8_t *p = (const uint8_t *)s_input.ptr + at;
    switch (kind) {
    case SEC_LAYOUT:
        s_layout = p;
        s_layout_bytes = bytes;
        return true;
    case SEC_PIECE:
        if (index >= PIECES_MAX) {
            return false;
        }
        s_pieces[index] = (us_dma_buf_t){(void *)p, align64(bytes)};
        s_piece_bytes[index] = bytes;
        return true;
    case SEC_BACKDROP:
        s_backdrop[index < SLOTS ? index : 0] = p;
        return index < SLOTS && bytes == W * H * 4u;
    case SEC_CASES:
        s_cases = p;
        s_case_count = bytes / (4u * CASE_WORDS);
        return true;
    case SEC_PICTURE:
        if (index >= SLOTS) {
            return false;
        }
        s_picture[index] = (us_dma_buf_t){(void *)p, align64(bytes)};
        s_picture_bytes[index] = bytes;
        return true;
    case SEC_FONT: {
        us_dma_buf_t dst;
        if (us_text_font_dst(&s_mock, index, bytes, &dst) != US_OK) {
            return false;
        }
        memcpy(dst.ptr, p, bytes);
        return true;
    }
    case SEC_TEXTS:
        s_texts_ready = us_text_block(p, bytes, &s_texts) == US_OK;
        return s_texts_ready;
    default:
        return kind == SEC_SCREEN || kind == SEC_UI;
    }
}

// A picture asset (formats.toml [asset.picture]: one 8888 frame of tiles at native scale) as a panel picture of its
// stored rectangle, placed by its crop; false for one that is not.
static bool panel_of(uint32_t k, us_text_panel_t *out, int32_t *crop_x, int32_t *crop_y) {
    if (k >= SLOTS || s_picture[k].ptr == NULL || s_picture_bytes[k] < (uint32_t)sizeof(us_asset_picture_t)) {
        return false;
    }
    us_asset_picture_t h;
    us_asset_picture_read(s_picture[k].ptr, &h);
    const uint64_t tiles = (uint64_t)h.tiles_x * h.tiles_y;
    if (h.format != 0u || h.frames != 1u || h.w == 0u || h.h == 0u || h.tile_offset % 16u != 0u ||
        h.tile_offset + tiles * (uint64_t)TILE_BYTES > s_picture_bytes[k] ||
        (uint32_t)h.tiles_x * US_FORMATS_META_TILE_8888_PAYLOAD_PX < h.w ||
        (uint32_t)h.tiles_y * US_FORMATS_META_TILE_8888_PAYLOAD_PX < h.h) {
        return false;
    }
    *out = (us_text_panel_t){.buf = &s_picture[k],
                             .tile_offset = h.tile_offset,
                             .w = h.w,
                             .h = h.h,
                             .tiles_x = h.tiles_x,
                             .tiles_y = h.tiles_y};
    *crop_x = h.crop_x;
    *crop_y = h.crop_y;
    return true;
}

// Backdrop texture `b` (W x H, 8888 linear) drawn over the whole frame, replacing it.
void uimock_backdrop(const uint8_t *b) {
    static us_dma_buf_t buf;
    buf = (us_dma_buf_t){(void *)b, align64(W * H * 4u)};
    const us_gpu_tex_t tex = {.ram = &buf,
                              .offset = 0,
                              .stride_px = W,
                              .log2_w = 9,
                              .log2_h = 9,
                              .format = US_GPU_FORMAT_8888,
                              .swizzled = false,
                              .linear = false};
    us_gpu_tex_bind(&tex, US_GPU_ORIGIN_RAM);
    us_gpu_blend(NULL);
    const us_gpu_rect_t r = {0, 0, (int16_t)W, (int16_t)H};
    us_gpu_sprite(&r, &r);
}

// The frame drawn so far into `name` beside the EBOOT.
bool uimock_dump(uint32_t back, const char *name) {
    us_gpu_drain();
    const uint32_t *fb = us_gpu_vram_view(back);
    static uint32_t rows[W * H];
    for (uint32_t y = 0; y < H; y++) {
        memcpy(&rows[y * W], &fb[y * STRIDE], W * 4u);
    }
    char p[PATH_LEN];
    path(p, name);
    FILE *out = fopen(p, "wb");
    const bool ok = out != NULL && fwrite(rows, 4, W * H, out) == W * H;
    if (out != NULL) {
        (void)fclose(out);
    }
    return ok;
}

// The window's pieces as its panel pictures (us_ui_art) where uimock.bin holds a layout.
static bool art(void) {
    if (s_layout == NULL) {
        return true;
    }
    uint32_t count = 0;
    while (count < PIECES_MAX && s_pieces[count].ptr != NULL) {
        count++;
    }
    us_text_panel_t panel[US_TEXT_PANELS];
    uint32_t set = 0;
    const us_err_t err = us_ui_art(s_layout, s_layout_bytes, s_pieces, s_piece_bytes, count, panel, &set);
    uimock_put("uimock.art", err == US_OK ? set : 0xFFFFu);
    for (uint32_t style = 0; err == US_OK && style < US_TEXT_PANELS; style++) {
        us_text_set_panel(&s_text, style, (set & (1u << style)) != 0u ? &panel[style] : NULL);
    }
    return err == US_OK;
}

// Window case `k`: unit c[0]'s page c[1] in window style c[2] (its records up to c[5], all for 0) typed at once over
// backdrop c[4], at transparency c[3]; its frame's pixels into uimock_<k>.raw.
static bool case_run(uint32_t k, const uint32_t *c) {
    us_pack_asset_t a;
    us_text_block_t blk;
    if (c[4] >= SLOTS || s_backdrop[c[4]] == NULL || c[2] > 1u || c[3] >= US_BUDGET_TEXT_WINDOW_TRANSPARENCY_STEPS ||
        us_pack_locate(US_PACK_ID(US_ASSET_CLASS_SCRIPT, 1u + c[0]), &a) != US_OK || a.size > s_block.bytes ||
        !uimock_read_asset(&a, &s_block) || us_text_block(s_block.ptr, a.size, &blk) != US_OK ||
        c[1] >= blk.page_count || us_text_page(&s_text, &blk, c[1]) != US_OK) {
        return false;
    }
    us_text_page_t pg;
    us_text_page_read(blk.pages + (size_t)c[1] * sizeof pg, &pg);
    const uint32_t reveal = c[5] != 0u && c[5] < pg.glyphs ? c[5] : pg.glyphs;
    const us_script_speed_t speed = {.glyph_us = 0, .fade_us = 1000, .form_feed_us = 0};
    if (us_text_msg_begin(&s_text, reveal, 0, &speed, true, 0) != US_OK) {
        return false;
    }
    (void)us_text_msg_poll(&s_text, 1000);
    us_scene_window_set(&s_scene, true, c[2]);
    us_scene_window_fade(&s_scene, US_SCENE_LEVEL_FULL, 0, 0);
    us_text_window_transparency(&s_text, c[3]);
    us_gpu_frame_begin();
    const uint32_t back = us_gpu_back_buffer().offset;
    uimock_backdrop(s_backdrop[c[4]]);
    us_text_frame_t f;
    us_text_frame(&s_text, &s_scene, 2000, &f);
    us_text_draw(&s_text, &f);
    us_gpu_frame_end();
    char name[32];
    (void)snprintf(name, sizeof name, "uimock_%u.raw", (unsigned)k);
    uimock_put("uimock.case", k);
    return uimock_dump(back, name);
}

// Page `page` of block `b` and its name plate's run (none: a run of no records); false for a page beyond the block's
// or a plate run beyond its runs (us_text_records checks the records).
static bool page_of(const us_text_block_t *b, uint32_t page, us_text_page_t *pg, us_text_run_t *run) {
    if (page >= b->page_count) {
        return false;
    }
    us_text_page_read(b->pages + (size_t)page * sizeof *pg, pg);
    *run = (us_text_run_t){0};
    if (pg->speaker == NO_SPEAKER) {
        return true;
    }
    if (pg->speaker >= b->run_count) {
        return false;
    }
    us_text_run_read(b->runs + (size_t)pg->speaker * sizeof *run, run);
    return true;
}

// The records of the package's unit `unit`, page `page` (its own, or its name plate's) into s_records: their count,
// or UINT32_MAX for a page the package does not hold.
static uint32_t package_records(uint32_t unit, uint32_t page, bool plate) {
    us_pack_asset_t a;
    us_text_block_t blk;
    us_text_page_t pg;
    us_text_run_t run;
    if (us_pack_locate(US_PACK_ID(US_ASSET_CLASS_SCRIPT, 1u + unit), &a) != US_OK || a.size > s_block.bytes ||
        !uimock_read_asset(&a, &s_block) || us_text_block(s_block.ptr, a.size, &blk) != US_OK ||
        !page_of(&blk, page, &pg, &run)) {
        return UINT32_MAX;
    }
    const uint32_t first = plate ? run.first_glyph : pg.first_glyph;
    const uint32_t count = plate ? run.glyphs : pg.glyphs;
    if (count > RECORDS || us_text_records(&s_text, &blk, first, count, s_records) != US_OK) {
        return UINT32_MAX;
    }
    return count;
}

// One draw of a screen; false for one that names what uimock.bin or the package does not hold.
static bool item_run(const uint32_t *it) {
    const int32_t x = (int32_t)it[2];
    const int32_t y = (int32_t)it[3];
    switch (it[0]) {
    case ITEM_PICTURE: {
        us_text_panel_t p;
        int32_t cx = 0;
        int32_t cy = 0;
        if (it[4] > 255u || !panel_of(it[1], &p, &cx, &cy)) {
            return false;
        }
        us_text_draw_picture(&p, x + cx, y + cy, it[4] * US_TEXT_OPAQUE / 255u);
        return true;
    }
    case ITEM_FILL: {
        static const us_gpu_blend_t over = {.op = US_GPU_BLEND_ADD,
                                            .src = US_GPU_FACTOR_FIX,
                                            .dst = US_GPU_FACTOR_ONE_MINUS_SRC_ALPHA,
                                            .src_fix = 0x00FFFFFFu};
        const us_gpu_rect_t r = {(int16_t)x, (int16_t)y, (int16_t)(x + (int32_t)(it[1] & 0xFFFFu)),
                                 (int16_t)(y + (int32_t)(it[1] >> 16u))};
        us_gpu_blend(&over);
        us_gpu_fill(&r, it[4]);
        us_gpu_blend(NULL);
        return true;
    }
    case ITEM_TEXT: {
        us_text_page_t pg;
        us_text_run_t run;
        if (!s_texts_ready || !s_mock_ready || !page_of(&s_texts, it[1], &pg, &run) || pg.glyphs > RECORDS ||
            us_text_records(&s_mock, &s_texts, pg.first_glyph, pg.glyphs, s_records) != US_OK) {
            return false;
        }
        us_text_draw_glyphs_in(&s_mock, s_records, pg.glyphs, x, y, US_SCENE_LEVEL_FULL, it[4], it[5]);
        return true;
    }
    case ITEM_PAGE:
    case ITEM_PLATE: {
        const uint32_t n = package_records(it[1] & 0xFFFFu, it[1] >> 16u, it[0] == ITEM_PLATE);
        if (n == UINT32_MAX) {
            return false;
        }
        us_text_draw_glyphs_in(&s_text, s_records, n, x, y, US_SCENE_LEVEL_FULL, it[4], it[5]);
        return true;
    }
    case ITEM_BACKDROP:
        if (it[1] >= SLOTS || s_backdrop[it[1]] == NULL) {
            return false;
        }
        uimock_backdrop(s_backdrop[it[1]]);
        return true;
    default:
        return false;
    }
}

// Screen `k`: its draws in order over black, the frame's pixels into uimock_s<k>.raw.
static bool screen_run(uint32_t k, uint32_t at, uint32_t bytes) {
    us_gpu_frame_begin();
    const uint32_t back = us_gpu_back_buffer().offset;
    const us_gpu_rect_t all = {0, 0, (int16_t)W, (int16_t)H};
    us_gpu_fill(&all, 0xFF000000u);
    for (uint32_t i = 0; i + 4u * ITEM_WORDS <= bytes; i += 4u * ITEM_WORDS) {
        uint32_t it[ITEM_WORDS];
        for (uint32_t w = 0; w < ITEM_WORDS; w++) {
            it[w] = word(at + i + 4u * w);
        }
        if (!item_run(it)) {
            us_gpu_frame_end();
            uimock_put("uimock.screen_failed", k);
            uimock_put("uimock.screen_item", i / (4u * ITEM_WORDS));
            return false;
        }
    }
    us_gpu_frame_end();
    char name[32];
    (void)snprintf(name, sizeof name, "uimock_s%u.raw", (unsigned)k);
    uimock_put("uimock.screen", k);
    return uimock_dump(back, name);
}

// Every section in order: the ones that set up first (the window's art once its pieces are in, the mock-up's font
// once its assets are), then each window case and screen as it comes.
static bool run(void) {
    const uimock_ui_t ui = {.text = &s_text, .block = &s_block, .backdrops = s_backdrop};
    uint32_t at = 64u;
    bool font_seen = false;
    while (at + HEAD_BYTES <= s_input_bytes) {
        const uint32_t kind = word(at);
        const uint32_t bytes = word(at + 4u);
        const uint32_t index = word(at + 8u);
        const uint32_t body = at + HEAD_BYTES;
        if (kind == SEC_END) {
            return true;
        }
        if (bytes > s_input_bytes - body || !section(kind, index, body, bytes)) {
            uimock_put("uimock.bad_section", at);
            return false;
        }
        font_seen = font_seen || kind == SEC_FONT;
        if (kind != SEC_FONT && font_seen && !s_mock_ready) {
            s_mock_ready = us_text_font_ready(&s_mock) == US_OK;
            uimock_put("uimock.mock_font", s_mock_ready ? 1u : 0u);
        }
        if (kind == SEC_CASES) {
            if (!art()) {
                return false;
            }
            for (uint32_t k = 0; k < s_case_count; k++) {
                uint32_t c[CASE_WORDS];
                for (uint32_t i = 0; i < CASE_WORDS; i++) {
                    c[i] = word(body + 4u * (CASE_WORDS * k + i));
                }
                if (!case_run(k, c)) {
                    uimock_put("uimock.failed", k);
                    return false;
                }
            }
        }
        if (kind == SEC_SCREEN && !screen_run(index, body, bytes)) {
            return false;
        }
        if (kind == SEC_UI && !uimock_ui_run(&ui, index, (const uint8_t *)s_input.ptr + body, bytes)) {
            return false;
        }
        at = align64(body + bytes);
    }
    return false;
}

static bool boot(void) {
    us_mem_arena_t files;
    us_mem_arena_t gpu;
    us_mem_arena_t text;
    us_mem_arena_t mock;
    us_mem_arena_t mine;
    if (!uimock_arena(US_BUDGET_PACK_BYTES, &files) || !uimock_arena(US_BUDGET_GPU_BYTES, &gpu) ||
        !uimock_arena(US_BUDGET_TEXT_BYTES, &text) || !uimock_arena(US_BUDGET_TEXT_BYTES, &mock) ||
        !uimock_arena(BLOCK_MAX + 64u, &mine) || us_mem_arena_take_dma(&mine, BLOCK_MAX, &s_block) != US_OK) {
        return false;
    }
    return us_pack_init(&files, s_dir) == US_OK && us_gpu_init(&gpu) == US_OK &&
           us_text_init(&s_text, &text) == US_OK && us_text_init(&s_mock, &mock) == US_OK && load_font() &&
           load_input() && us_scene_init(&s_scene, NULL, 0) == US_OK;
}

int main(int argc, char *argv[]) {
    const char *self = argc > 0 ? argv[0] : "";
    const char *slash = strrchr(self, '/');
    const size_t len = slash != NULL ? (size_t)(slash - self) + 1u : 0u;
    if (len == 0u || len + 24u > sizeof s_dir) {
        us_sys_exit();
    }
    memcpy(s_dir, self, len);
    s_dir[len] = '\0';
    us_panic_set_hook(panic_hook);
    const bool booted = boot();
    uimock_put("uimock.boot", booted ? 1u : 0u);
    uimock_put("uimock.ok", booted && run() ? 1u : 0u);
    uimock_put("uimock.done", 1u);
    write_out();
    us_sys_exit();
}
