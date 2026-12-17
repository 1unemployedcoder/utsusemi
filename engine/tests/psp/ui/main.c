// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The ui smoke (testing.md T-SMOKE's piece for ui; ADR-0016, ADR-0053, ADR-0068, ui.md sections 1-3): an EBOOT that
// runs ui's draw (us_ui_draw, called as render's ui hook) over the real gpu, text, scene and save in PPSSPPHeadless's
// software renderer. It reads the synthetic package's font, its interface text block (the converter's [text.ui]
// builder: the port's own words, laid out) and its save list's strings ([text.strings]: ui checks the converter's
// table when it starts) beside the EBOOT, as app does at boot, writes a synthetic unit block
// (choice option pages, ADV pages with a name plate, a page of three rows: glyphs of the font that draw) and backlog
// entries, drives ui with synthetic pad samples, and in each case draws one frame of striped background and ui's draw,
// then compares every pixel with the frame computed on the CPU. The step-1
// screens' fills come from the parameters alone (the choice's buttons, runtime.ui.params.choice and the choice
// window's text area; the backlog's dim and the selected entry's highlight, the entries' heights from their synthetic
// baselines; the mark of auto or skip mode in the reading's corner, runtime.ui.params.mode); the menus', the config's
// and the error screen's fills come from ui's laid-out primitives (their geometry is the host tests'); every glyph run
// is drawn on the CPU from the sprites text's glyph frame gives for the records ui gathers: the palettes as text.h
// defines them from the parameters, the atlas page's T4 texels read in the GE's swizzled order, the level as a texel
// modulation, premultiplied over (../fx/model.c's GE arithmetic). Results go to uismoke.txt next to the EBOOT, one
// key=value per line, ending with uismoke.done=1; engine/tests/psp/run.sh checks them. Synthetic data only.

#include <stdio.h>
#include <string.h>

#include <pspkernel.h>

#include "../fx/model.h"
#include "base/us_assert.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "gen/us_ops.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "io/io.h"
#include "mem/mem.h"
#include "pack/pack.h"
#include "render/render.h"
#include "save/save.h"
#include "sys/sys.h"
#include "text/text.h"
#include "ui/ui_int.h"

PSP_MODULE_INFO("uismoke", PSP_MODULE_USER, 1, 0);
PSP_MAIN_THREAD_ATTR(THREAD_ATTR_USER);
PSP_MAIN_THREAD_PRIORITY(US_BUDGET_THREAD_US_MAIN_PRIORITY);
PSP_MAIN_THREAD_STACK_SIZE_KB(US_BUDGET_THREAD_US_MAIN_STACK_BYTES / 1024u);
PSP_HEAP_SIZE_KB(64);

#define W            MODEL_W
#define H            MODEL_H
#define STRIDE       US_VRAM_STRIDE_PX
#define OUT_MAX      8192u
#define PATH_MAX_LEN 128u
#define BLOCK_BYTES  4096u
#define STRIPE       3 // the background's stripes, px
#define STRIPES      5u
#define RGB          0x00FFFFFFu
#define OPT_PAGES    4u  // the block's choice option pages
#define LONG         12u // the long choice's options, cycling over them
#define ENTRIES      5u  // the backlog's entries
#define ROW          (US_BUDGET_TEXT_WINDOW_BACKLOG_TEXT_H / US_BUDGET_TEXT_WINDOW_BACKLOG_LINES)
#define INKED        10u    // the font's glyphs the synthetic block names: the first that draw
#define TEXTS_MAX    65536u // the interface text block's room
#define STRINGS_MAX  4096u  // the save list's strings' room
#define GLYPH_BYTES  20u    // a [font.glyph] record
#define PAGE_W       US_FORMATS_META_PAGE_T4_WIDTH_PX
#define LEVELS       US_TEXT_LEVELS
#define CLUTS        (US_TEXT_CLUT_COLOUR + US_BUDGET_TEXT_COLOURS_COUNT)
#define FADE_US      200000u // the fading choice's options fade

// The background's stripes: colours whose channels differ, so a blend that mixes, drops or reorders one shows.
static const uint32_t k_stripe[STRIPES] = {0x00306090u, 0x00C08040u, 0x0050F0A0u, 0x00FFFFFFu, 0x00000000u};
// The window band's hook as `app` registers it (render.h): the draw under test is called through it.
static const us_render_hooks_t k_hooks = {.ui_draw = us_ui_draw};
// The synthetic block's pages after the options: an ADV page with the name plate (one row at baseline 12, the plate's
// at 14) and a page of three rows (baselines 12, 30, 48), no plate.
enum { PAGE_PLATED = OPT_PAGES, PAGE_TALL = OPT_PAGES + 1u, PAGES = OPT_PAGES + 2u };
// The entries pushed, oldest first: which page each is.
static const uint32_t k_entry_page[ENTRIES] = {PAGE_TALL, PAGE_PLATED, PAGE_PLATED, PAGE_TALL, PAGE_PLATED};

static char s_out[OUT_MAX];
static size_t s_used;
static char s_path[PATH_MAX_LEN];
static char s_dir[PATH_MAX_LEN]; // the EBOOT's folder: the package's pack files lie beside it
static us_text_t s_text;
static us_text_block_t s_block;
static uint8_t s_block_bytes[BLOCK_BYTES] US_ALIGNED(64);
static us_text_block_t s_texts;
static us_dma_buf_t s_texts_buf;
static us_dma_buf_t s_strings_buf;
static uint32_t s_strings_bytes; // the save list's strings read (0: the package holds none)
static uint16_t s_inked[INKED];  // the font's first glyphs that draw
static us_text_glyph_t s_run[US_UI_RECORDS];
static uint32_t s_back; // the frame buffer of the last frame
static model_img_t s_bg;
static model_img_t s_want;
static uint32_t s_pal[CLUTS][LEVELS];
static us_ui_frame_t s_frame;

// ---- results ---------------------------------------------------------------------------------------

static void smoke_put(const char *key, const char *value) {
    const int n = snprintf(s_out + s_used, OUT_MAX - s_used, "%s=%s\n", key, value);
    if (n > 0 && (size_t)n < OUT_MAX - s_used) {
        s_used += (size_t)n;
    }
}

static void smoke_put_u(const char *key, uint32_t value) {
    char v[16];
    (void)snprintf(v, sizeof v, "%u", (unsigned)value);
    smoke_put(key, v);
}

static void smoke_verdict(const char *key, bool ok) {
    smoke_put(key, ok ? "pass" : "fail");
}

static void write_out(void) {
    FILE *f = fopen(s_path, "w");
    if (f != NULL) {
        (void)fwrite(s_out, 1, s_used, f);
        (void)fclose(f);
    }
}

// A failed US_ASSERT ends the run with its place in the results.
static void panic_hook(const us_panic_t *p) {
    char v[96];
    (void)snprintf(v, sizeof v, "%s:%u err %d", p->file, (unsigned)p->line, (int)p->err);
    smoke_put("uismoke.panic", v);
    write_out();
    us_sys_exit();
}

// ---- boot: the font, the blocks --------------------------------------------------------------------

static bool arena(uint32_t bytes, us_mem_arena_t *a) {
    void *mem = NULL;
    if (us_sys_mem_alloc(bytes, &mem) != US_OK) {
        return false;
    }
    us_mem_arena_init(a, mem, bytes);
    return true;
}

static void put_le(uint8_t *p, uint32_t v, uint32_t bytes) {
    for (uint32_t i = 0; i < bytes; i++) {
        p[i] = (uint8_t)(v >> (8u * i));
    }
}

static uint32_t align64(uint32_t v) {
    return (v + 63u) & ~63u;
}

// Reads asset `a` whole into `dst` from its first byte, a chunk at a time (pack.h: main, at boot).
static bool read_asset(const us_pack_asset_t *a, const us_dma_buf_t *dst) {
    for (uint32_t at = 0; at < a->size; at += US_IO_CHUNK_BYTES) {
        const uint32_t left = a->size - at;
        if (us_pack_read(a, at, dst, at, left < US_IO_CHUNK_BYTES ? left : US_IO_CHUNK_BYTES) != US_OK) {
            return false;
        }
    }
    return true;
}

// The package's font pack into text, as app reads it at boot (the glyph table, then the atlas pages, each where
// us_text_font_dst places it; then text's check), and the table's first INKED glyphs with a bitmap (formats.toml
// [font.glyph] w, h) into s_inked.
static bool load_font(void) {
    const uint32_t n = us_pack_count(US_ASSET_CLASS_FONT);
    uint32_t inked = 0;
    for (uint32_t i = 0; i < n; i++) {
        us_pack_asset_t a;
        us_dma_buf_t dst;
        if (us_pack_locate(US_PACK_ID(US_ASSET_CLASS_FONT, i), &a) != US_OK ||
            us_text_font_dst(&s_text, i, a.size, &dst) != US_OK || !read_asset(&a, &dst)) {
            return false;
        }
        const uint8_t *t = dst.ptr;
        for (uint32_t g = 0; i == 0u && g < a.size / GLYPH_BYTES && inked < INKED; g++) {
            if (t[GLYPH_BYTES * g + 9u] != 0u && t[GLYPH_BYTES * g + 10u] != 0u) {
                s_inked[inked++] = (uint16_t)g;
            }
        }
    }
    return n > 1u && inked == INKED && us_text_font_ready(&s_text) == US_OK;
}

// The block (formats.toml [unit.block]: the header's counts, then each section 64-byte aligned; no code, sites, seen
// rows or asset keys): OPT_PAGES choice option pages of one glyph, the plated ADV page, the tall page, one plate run;
// record g names the font's inked glyph g.
static bool write_block(void) {
    static const uint32_t glyph_y[] = {14, 14, 14, 14, 12, 12, 12, 30, 48, 14}; // options, plated, tall, the plate
    const uint32_t glyphs = (uint32_t)(sizeof glyph_y / sizeof glyph_y[0]);
    static const uint32_t page_first[PAGES] = {0, 1, 2, 3, 4, 6};
    static const uint32_t page_glyphs[PAGES] = {1, 1, 1, 1, 2, 3};
    memset(s_block_bytes, 0, sizeof s_block_bytes);
    const uint32_t counts[9] = {0, 0, PAGES, glyphs, 0, 0, 0, 1, 0};
    for (uint32_t i = 0; i < 9u; i++) {
        put_le(s_block_bytes + 4u * i, counts[i], 4);
    }
    uint32_t at = 64u;
    for (uint32_t p = 0; p < PAGES; p++, at += 16u) {
        put_le(s_block_bytes + at, page_first[p], 4);
        put_le(s_block_bytes + at + 4u, page_glyphs[p], 2);
        s_block_bytes[at + 6u] = (uint8_t)(p < OPT_PAGES ? US_UI_STYLE_CHOICE : US_WINDOW_ADV);
        s_block_bytes[at + 7u] = (uint8_t)(p == PAGE_PLATED ? 0u : 0xFFu);
    }
    at = align64(at);
    for (uint32_t g = 0; g < glyphs; g++, at += 8u) {
        put_le(s_block_bytes + at, s_inked[g], 2);
        put_le(s_block_bytes + at + 2u, 10u * g, 2);
        put_le(s_block_bytes + at + 4u, glyph_y[g], 2);
    }
    at = align64(at);
    put_le(s_block_bytes + at, glyphs - 1u, 4); // the plate run: the last glyph
    put_le(s_block_bytes + at + 4u, 1, 2);
    at = align64(at + 8u);
    return us_text_block(s_block_bytes, at, &s_block) == US_OK && s_block.page_count == PAGES;
}

// The interface text block (formats.toml [text.ui]: the text class's one asset) read whole, as app reads it at boot.
static bool load_texts(void) {
    us_pack_asset_t a;
    if (us_pack_count(US_ASSET_CLASS_TEXT) == 0u || us_pack_locate(US_PACK_ID(US_ASSET_CLASS_TEXT, 0u), &a) != US_OK ||
        a.size > s_texts_buf.bytes || !read_asset(&a, &s_texts_buf) ||
        us_text_block(s_texts_buf.ptr, a.size, &s_texts) != US_OK) {
        return false;
    }
    s_strings_bytes = 0;
    if (us_pack_count(US_ASSET_CLASS_TEXT) > 1u) { // the save list's strings, the class's second asset
        if (us_pack_locate(US_PACK_ID(US_ASSET_CLASS_TEXT, 1u), &a) != US_OK || a.size > s_strings_buf.bytes ||
            !read_asset(&a, &s_strings_buf)) {
            return false;
        }
        s_strings_bytes = a.size;
    }
    smoke_put_u("ui.strings.bytes", s_strings_bytes);
    return true;
}

// Whether the block holds the interface texts (ui.md section 2): a page for every id up to the characters', and every
// label, both layouts of the quit and retry lines, every hex digit with glyphs.
static bool texts_real(void) {
    bool ok = s_texts.page_count >= (uint32_t)US_UI_TEXT_CHARACTERS;
    for (uint32_t id = 0; ok && id < (uint32_t)US_UI_TEXT_ERRORS; id++) {
        us_text_page_t p;
        us_text_page_read(s_texts.pages + (size_t)id * sizeof(us_text_page_t), &p);
        ok = p.glyphs > 0u;
    }
    smoke_put_u("ui.texts.pages", s_texts.page_count);
    smoke_put_u("ui.texts.glyphs", s_texts.glyph_count);
    return ok;
}

// io and the package's packs, gpu, text on its arena with the package's font, the blocks, save, ui on all of it in a
// reading session.
static bool boot(void) {
    us_mem_arena_t files;
    us_mem_arena_t gpu;
    us_mem_arena_t text;
    us_mem_arena_t save;
    us_mem_arena_t ui;
    us_mem_arena_t texts;
    if (!arena(US_BUDGET_PACK_BYTES, &files) || !arena(US_BUDGET_GPU_BYTES, &gpu) ||
        !arena(US_BUDGET_TEXT_BYTES, &text) || !arena(US_BUDGET_SAVE_BYTES, &save) || !arena(US_BUDGET_UI_BYTES, &ui) ||
        !arena(TEXTS_MAX + STRINGS_MAX, &texts) || us_mem_arena_take_dma(&texts, TEXTS_MAX, &s_texts_buf) != US_OK ||
        us_mem_arena_take_dma(&texts, STRINGS_MAX, &s_strings_buf) != US_OK) {
        return false;
    }
    if (us_pack_init(&files, s_dir) != US_OK || us_gpu_init(&gpu) != US_OK || us_text_init(&s_text, &text) != US_OK ||
        !load_font() || !write_block() || !load_texts() || us_save_init(&save) != US_OK) {
        return false;
    }
    us_dlg_init(); // the system's settings its saves hand the utility
    const us_ui_setup_t setup = {.text = &s_text,
                                 .texts = &s_texts,
                                 .speeds = 5,
                                 .game_title = "SMOKE",
                                 .strings = s_strings_bytes != 0u ? (const uint8_t *)s_strings_buf.ptr : NULL,
                                 .strings_bytes = s_strings_bytes};
    s_frame = (us_ui_frame_t){.session = true, .load_ok = true};
    if (us_ui_init(&setup, &ui) != US_OK) {
        return false;
    }
    us_ui_frame(&s_frame);
    return true;
}

// ---- the model -------------------------------------------------------------------------------------

// A premultiplied fill of colour `c` over s_want inside [x0, x1) x [y0, y1): ONE as the fixed colour,
// ONE_MINUS_SRC_ALPHA.
static void model_fill(int32_t x0, int32_t y0, int32_t x1, int32_t y1, uint32_t c) {
    for (int32_t y = y0 < 0 ? 0 : y0; y < y1 && y < (int32_t)H; y++) {
        for (int32_t x = x0 < 0 ? 0 : x0; x < x1 && x < (int32_t)W; x++) {
            s_want.px[y][x] = model_blend(c, 255u, s_want.px[y][x], 255u - (c >> 24u), false);
        }
    }
}

// Colour `c` at `level` of 256, every channel scaled (a fading overlay's frames).
static uint32_t model_scale(uint32_t c, uint32_t level) {
    uint32_t out = 0;
    for (uint32_t ch = 0; ch < 4u; ch++) {
        out |= (model_ch(c, ch) * level / 256u) << (8u * ch);
    }
    return level >= 256u ? c : out;
}

// The choice of `count` options with `selected` selected and `first` shown first at `level`: the button frames of the
// options that fit the screen within the margins, a centred list (runtime.ui.params.choice; the choice window's text
// area).
static void model_choice(uint32_t count, uint32_t selected, uint32_t first, uint32_t level) {
    const uint32_t bw = US_BUDGET_TEXT_WINDOW_CHOICE_TEXT_W + 2u * US_BUDGET_UI_CHOICE_FRAME_PAD_X;
    const uint32_t bh = US_BUDGET_TEXT_WINDOW_CHOICE_TEXT_H + 2u * US_BUDGET_UI_CHOICE_FRAME_PAD_Y;
    const uint32_t step = bh + US_BUDGET_UI_CHOICE_GAP;
    const uint32_t rows = (H - 2u * US_BUDGET_UI_CHOICE_MARGIN + US_BUDGET_UI_CHOICE_GAP) / step;
    const uint32_t shown = count < rows ? count : rows;
    const int32_t left = (int32_t)((W - bw) / 2u);
    const int32_t top = (int32_t)((H - (shown * step - US_BUDGET_UI_CHOICE_GAP)) / 2u);
    for (uint32_t i = 0; i < shown; i++) {
        const int32_t y = top + (int32_t)(i * step);
        const uint32_t c = first + i == selected ? US_BUDGET_UI_CHOICE_COLOUR_SELECTED : US_BUDGET_UI_CHOICE_COLOUR;
        model_fill(left, y, left + (int32_t)bw, y + (int32_t)bh, model_scale(c, level));
    }
}

// The rows' height of the synthetic entry of page `page`: a plate's row and its one row, or three rows' span plus a
// row.
static int32_t entry_h(uint32_t page) {
    return page == PAGE_PLATED ? (int32_t)(2u * ROW) : (int32_t)(48u - 12u + ROW);
}

// The backlog with entry `selected` (back from the newest) selected and every entry shown: the screen dimmed, the
// selected entry's highlight over the view's width, the entries stacked from the bottom of the view with gaps.
static void model_backlog(uint32_t selected) {
    model_fill(0, 0, (int32_t)W, (int32_t)H, US_BUDGET_UI_BACKLOG_DIM);
    int32_t y = (int32_t)(US_BUDGET_UI_BACKLOG_TEXT_Y + US_BUDGET_TEXT_WINDOW_BACKLOG_TEXT_H);
    for (uint32_t back = 0; back <= selected; back++) {
        const int32_t h = entry_h(k_entry_page[ENTRIES - 1u - back]);
        if (back == selected) {
            const int32_t x = (int32_t)US_BUDGET_UI_BACKLOG_TEXT_X;
            model_fill(x, y - h, x + (int32_t)US_BUDGET_TEXT_WINDOW_BACKLOG_TEXT_W, y,
                       US_BUDGET_UI_BACKLOG_COLOUR_SELECTED);
        }
        y -= h + (int32_t)US_BUDGET_UI_BACKLOG_GAP;
    }
}

// The palettes as text.h defines them, from the parameters alone (spec/modules.toml runtime.text.params shadow_colour,
// colours: straight ABGR): entry k of a colour is the colour at k / 15 of its alpha, rounded to the nearest,
// premultiplied.
static void model_palettes(void) {
    static const uint32_t colours[] = US_BUDGET_TEXT_COLOURS;
    for (uint32_t c = 0; c < CLUTS; c++) {
        const uint32_t s = c == US_TEXT_CLUT_SHADOW ? US_BUDGET_TEXT_SHADOW_COLOUR : colours[c - US_TEXT_CLUT_COLOUR];
        for (uint32_t k = 0; k < LEVELS; k++) {
            const uint32_t a = (model_ch(s, 3) * k + (LEVELS - 1u) / 2u) / (LEVELS - 1u);
            uint32_t px = a << 24u;
            for (uint32_t ch = 0; ch < 3u; ch++) {
                px |= ((model_ch(s, ch) * a + 127u) / 255u) << (8u * ch);
            }
            s_pal[c][k] = px;
        }
    }
}

// The texel (u, v) of atlas page `page`: the GE's swizzled blocks of 16 bytes by 8 rows over rows of PAGE_W / 2
// bytes, the left texel of a byte in its low nibble (gpu.h US_GPU_FORMAT_T4, formats.toml meta.page_t4).
static uint32_t texel(uint32_t page, uint32_t u, uint32_t v) {
    uint32_t offset = 0;
    const us_dma_buf_t *buf = us_text_atlas(&s_text, page, &offset);
    const uint8_t *px = (const uint8_t *)buf->ptr + offset;
    const uint32_t x = u / 2u;
    const uint32_t at = ((v / 8u) * (PAGE_W / 2u / 16u) + x / 16u) * 128u + (v % 8u) * 16u + x % 16u;
    return u % 2u == 0u ? px[at] & 0xFu : (uint32_t)px[at] >> 4u;
}

// Sprite `sp` drawn into s_want: each pixel's texel 1:1 through the sprite's palette, modulated by its level in all
// four channels, premultiplied over (ONE, ONE_MINUS_SRC_ALPHA).
static void model_sprite(const us_text_sprite_t *sp) {
    for (int32_t y = sp->r.y0; y < sp->r.y1; y++) {
        for (int32_t x = sp->r.x0; x < sp->r.x1; x++) {
            if (x < 0 || y < 0 || x >= (int32_t)W || y >= (int32_t)H) {
                continue;
            }
            const uint32_t i =
                texel(sp->page, (uint32_t)(sp->uv.x0 + x - sp->r.x0), (uint32_t)(sp->uv.y0 + y - sp->r.y0));
            const uint32_t s = model_modulate(s_pal[sp->clut][i], sp->level);
            s_want.px[y][x] = model_blend(s, 255u, s_want.px[y][x], 255u - (s >> 24u), false);
        }
    }
}

// The frame's primitives as ui lays them out drawn into s_want in order: with `fills`, each fill; each glyph run's
// sprites (the records ui gathers, through text's glyph frame). The sprites drawn.
static uint32_t model_prims(bool fills) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    uint32_t sprites = 0;
    for (uint32_t i = 0; i < l->n; i++) {
        const us_ui_prim_t *p = &l->p[i];
        if (p->kind == US_UI_PRIM_FILL) {
            if (fills) {
                model_fill(p->r.x0, p->r.y0, p->r.x1, p->r.y1, p->abgr);
            }
            continue;
        }
        us_text_frame_t f;
        us_text_glyphs_frame(&s_text, s_run, us_ui_gather(p, s_run, US_UI_RECORDS), p->x, p->y, p->opacity, &f);
        us_text_sprite_t sp;
        while (us_text_sprite_next(&s_text, &f, &sp)) {
            model_sprite(&sp);
            sprites++;
        }
    }
    return sprites;
}

// ---- frames ----------------------------------------------------------------------------------------

// A frame of pad buttons `held` (pad's names), then one with none: a press and its release.
static void tap(uint32_t held) {
    const us_pad_t p = {.held = held};
    const us_pad_t none = {.held = 0};
    (void)us_ui_input(&p);
    (void)us_ui_input(&none);
}

// The background in vertical stripes: fills, which replace the colour (gpu's base state).
static void background(void) {
    for (int32_t x = 0; x < (int32_t)W; x += STRIPE) {
        const us_gpu_rect_t r = {(int16_t)x, 0, (int16_t)(x + STRIPE), (int16_t)H};
        us_gpu_fill(&r, k_stripe[(uint32_t)(x / STRIPE) % STRIPES]);
    }
}

// One frame: the background, then ui's draw through the hook; the GE finishes it. The model starts from the
// background.
static void frame(void) {
    us_gpu_frame_begin();
    s_back = us_gpu_back_buffer().offset;
    background();
    k_hooks.ui_draw();
    us_gpu_frame_end();
    us_gpu_drain();
    s_want = s_bg;
}

// Records ui.`name`.{ink,bad,sprites} and the verdict ui.`name`: no pixel's colour off the model's, and ink on the
// model's frame (a pixel off the background) and sprites drawn unless `blank`, then none.
static void verdict(const char *name, uint32_t sprites, bool blank) {
    const uint32_t *fb = us_gpu_vram_view(s_back);
    uint32_t bad = 0;
    uint32_t ink = 0;
    char k[64];
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            const uint32_t want = s_want.px[y][x];
            const bool off = ((fb[y * STRIDE + x] ^ want) & RGB) != 0u;
            if (off && bad == 0u) {
                char v[64]; // the first pixel off: where, what the GE drew, what the model wants
                (void)snprintf(v, sizeof v, "%u,%u,%08x,%08x", (unsigned)x, (unsigned)y, (unsigned)fb[y * STRIDE + x],
                               (unsigned)want);
                (void)snprintf(k, sizeof k, "ui.%s.first_bad", name);
                smoke_put(k, v);
            }
            bad += off ? 1u : 0u;
            ink += ((want ^ s_bg.px[y][x]) & RGB) != 0u ? 1u : 0u;
        }
    }
    const char *field[3] = {"ink", "bad", "sprites"};
    const uint32_t value[3] = {ink, bad, sprites};
    for (uint32_t i = 0; i < 3u; i++) {
        (void)snprintf(k, sizeof k, "ui.%s.%s", name, field[i]);
        smoke_put_u(k, value[i]);
    }
    (void)snprintf(k, sizeof k, "ui.%s", name);
    smoke_verdict(k, bad == 0u && (blank ? ink == 0u : ink > 0u && sprites > 0u));
}

// ---- the cases -------------------------------------------------------------------------------------

// Opens a choice on `count` of `pages` fading in over `fade_us` from 0 and takes play's first poll.
static void choice_up(const uint32_t *pages, uint32_t count, uint32_t fade_us) {
    us_ui_choice_open(NULL, &s_block, pages, count, 0, fade_us, 0);
    (void)us_ui_choice_take(NULL);
}

// Three options, the first selected; then a press of down selects the second.
static void case_choice(void) {
    static const uint32_t pages[3] = {0, 1, 2};
    choice_up(pages, 3, 0);
    frame();
    model_choice(3, 0, 0, 256);
    verdict("choice.first", model_prims(false), false);
    tap(US_PAD_DOWN);
    frame();
    model_choice(3, 1, 0, 256);
    verdict("choice.moved", model_prims(false), false);
}

// More options than fit: up from the first wraps to the last, the list scrolled to end with it; up again keeps it.
static void case_choice_scroll(void) {
    uint32_t pages[LONG];
    for (uint32_t i = 0; i < LONG; i++) {
        pages[i] = i % OPT_PAGES;
    }
    choice_up(pages, LONG, 0);
    tap(US_PAD_UP);
    tap(US_PAD_UP);
    frame();
    const uint32_t bh = US_BUDGET_TEXT_WINDOW_CHOICE_TEXT_H + 2u * US_BUDGET_UI_CHOICE_FRAME_PAD_Y;
    const uint32_t rows =
        (H - 2u * US_BUDGET_UI_CHOICE_MARGIN + US_BUDGET_UI_CHOICE_GAP) / (bh + US_BUDGET_UI_CHOICE_GAP);
    model_choice(LONG, LONG - 2u, LONG - rows, 256);
    verdict("choice.scroll", model_prims(false), false);
    tap(US_PAD_CONFIRM);
    smoke_put_u("ui.choice.answer", (uint32_t)us_ui_choice_take(NULL));
}

// The options window half faded in: the frames' colours and the glyphs at half the level.
static void case_choice_fade(void) {
    static const uint32_t pages[2] = {2, 3};
    choice_up(pages, 2, FADE_US);
    s_frame.scene_us = FADE_US / 2u;
    us_ui_frame(&s_frame);
    frame();
    model_choice(2, 0, 0, 128);
    verdict("choice.fade", model_prims(false), false);
    tap(US_PAD_CONFIRM);
    (void)us_ui_choice_take(NULL);
    s_frame.scene_us += 2u * FADE_US; // faded out: closed
    us_ui_frame(&s_frame);
}

// The backlog over the entries, each with a voice (the cursor is only ever on such an entry: text.md section 6):
// opened on the newest; two presses of up select the third newest.
static void case_backlog(void) {
    for (uint32_t i = 0; i < ENTRIES; i++) {
        const us_key_site_t site = {.file = 0x1234u, .src = 0x40u + i, .kind = 1};
        const uint32_t page = k_entry_page[i];
        const uint32_t glyphs = page == PAGE_PLATED ? 2u : 3u;
        if (us_text_backlog_page(&s_text, &s_block, page, 0, glyphs, &site, 1u + i) != US_OK) {
            smoke_put("ui.backlog.entries", "fail");
            return;
        }
    }
    tap(US_PAD_SQUARE);
    frame();
    model_backlog(0);
    verdict("backlog.newest", model_prims(false), false);
    tap(US_PAD_UP);
    tap(US_PAD_UP);
    frame();
    model_backlog(2);
    verdict("backlog.older", model_prims(false), false);
    tap(US_PAD_CANCEL);
}

// The mark of the mode that runs in the reading's corner: Auto while auto mode is on, its panel from the parameters
// (runtime.ui.params.mode), its glyphs from ui's run; then Skip over it while skip mode runs.
static void case_mode(void) {
    s_frame.auto_mode = true;
    us_ui_frame(&s_frame);
    const int32_t x = (int32_t)US_BUDGET_UI_MODE_X;
    const int32_t y = (int32_t)US_BUDGET_UI_MODE_Y;
    frame();
    model_fill(x, y, x + (int32_t)US_BUDGET_UI_MODE_W, y + (int32_t)US_BUDGET_UI_MODE_H, US_BUDGET_UI_MODE_COLOUR);
    verdict("mode.auto", model_prims(false), false);
    s_frame.skipping = true;
    us_ui_frame(&s_frame);
    frame();
    model_fill(x, y, x + (int32_t)US_BUDGET_UI_MODE_W, y + (int32_t)US_BUDGET_UI_MODE_H, US_BUDGET_UI_MODE_COLOUR);
    verdict("mode.skip", model_prims(false), false);
    s_frame.auto_mode = false;
    s_frame.skipping = false;
    us_ui_frame(&s_frame);
}

// The window hidden by the player: ui draws nothing.
static void case_hidden(void) {
    static const uint32_t pages[2] = {0, 1};
    choice_up(pages, 2, 0);
    tap(US_PAD_TRIANGLE);
    frame();
    verdict("hidden", 0, true);
    tap(US_PAD_TRIANGLE);
    tap(US_PAD_CONFIRM);
    (void)us_ui_choice_take(NULL);
}

// The in-game menu with no save allowed (two buttons' labels dimmed), then the config from it, then the error screen
// of a fatal error with a site key.
static void case_screens(void) {
    tap(US_PAD_CANCEL);
    frame();
    verdict("menu", model_prims(true), false);
    for (uint32_t k = 0; k < 6u; k++) { // from load (save cannot be taken): quick load ... config
        tap(US_PAD_DOWN);
    }
    tap(US_PAD_CONFIRM);
    frame();
    smoke_put_u("ui.config.screen", (uint32_t)us_ui_screen());
    verdict("config", model_prims(true), false);
    const us_key_site_t site = {.file = 0x0123456789ABCDEFull, .src = 0xBEEFu};
    us_ui_error_show(US_E_PACK_ASSET, &site);
    frame();
    verdict("error", model_prims(true), false);
}

static bool cases_run(void) {
    model_palettes();
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            s_bg.px[y][x] = k_stripe[(x / (uint32_t)STRIPE) % STRIPES];
        }
    }
    case_choice();
    case_choice_scroll();
    case_choice_fade();
    case_mode();
    case_backlog();
    case_hidden();
    case_screens();
    return us_ui_error() == US_OK;
}

// ---- the run ---------------------------------------------------------------------------------------

int main(int argc, char *argv[]) {
    const char *self = argc > 0 ? argv[0] : "";
    const char *slash = strrchr(self, '/');
    const size_t len = slash != NULL ? (size_t)(slash - self) + 1u : 0u;
    if (len == 0u || len + sizeof "uismoke.txt" > sizeof s_path) {
        us_sys_exit();
    }
    memcpy(s_dir, self, len);
    s_dir[len] = '\0';
    memcpy(s_path, self, len);
    memcpy(s_path + len, "uismoke.txt", sizeof "uismoke.txt");
    us_panic_set_hook(panic_hook);
    smoke_put("uismoke.format", "utsusemi-psptest/1");
    const bool booted = boot();
    smoke_verdict("ui.init", booted);
    smoke_verdict("ui.texts", booted && texts_real());
    smoke_verdict("ui.cases", booted && cases_run());
    smoke_put("uismoke.done", "1");
    write_out();
    us_sys_exit();
}
