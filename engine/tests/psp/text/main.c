// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The text smoke (testing.md T-SMOKE's piece for text; ADR-0016, ADR-0047): an EBOOT that runs text's glyph draw
// (us_text_draw, called as render's text hook) over the real pack, io, gpu and scene in PPSSPPHeadless's software
// renderer, on the synthetic package `utsusemi convert --synthetic` builds (its pack files copied beside the EBOOT;
// synthetic data only). It reads the package's font pack into text and finds its unit block with pages, then each case
// shows a page (typed whole, mid-typing, under a translucent window; an ADV page with its name plate, an NVL page with
// a ruby glyph), draws one frame of striped background and the window's text, and compares every pixel with the frame
// computed on the CPU: the window's panel at the first boot's transparency (a premultiplied fill over the background),
// then each sprite of the frame (us_text_sprite_next) through the palettes as text.h defines them from the parameters,
// the atlas page's T4 texels read in the GE's swizzled order, the level as a texel modulation and a premultiplied
// blend (../fx/model.c's GE arithmetic). Results go to textsmoke.txt next to the
// EBOOT, one key=value per line, ending with textsmoke.done=1; engine/tests/psp/run.sh checks them.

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
#include "scene/scene.h"
#include "sys/sys.h"
#include "text/text.h"

PSP_MODULE_INFO("textsmoke", PSP_MODULE_USER, 1, 0);
PSP_MAIN_THREAD_ATTR(THREAD_ATTR_USER);
PSP_MAIN_THREAD_PRIORITY(US_BUDGET_THREAD_US_MAIN_PRIORITY);
PSP_MAIN_THREAD_STACK_SIZE_KB(US_BUDGET_THREAD_US_MAIN_STACK_BYTES / 1024u);
PSP_HEAP_SIZE_KB(64);

#define W            MODEL_W
#define H            MODEL_H
#define STRIDE       US_VRAM_STRIDE_PX
#define OUT_MAX      8192u
#define PATH_MAX_LEN 128u
#define BLOCK_MAX    (64u * 1024u) // room for a unit block of the synthetic script
#define FRAME_US     16680u        // a vblank in us: the polls' cadence while a MSG types
#define POLLS        6u            // the typing case's polls: about 100 ms into a 30 ms interval and a 150 ms fade
#define STRIPE       3             // the background's stripes, px
#define STRIPES      5u
#define LEVELS       US_TEXT_LEVELS
#define CLUTS        (US_TEXT_CLUT_COLOUR + US_BUDGET_TEXT_COLOURS_COUNT)
#define PAGE_W       US_FORMATS_META_PAGE_T4_WIDTH_PX
#define RGB          0x00FFFFFFu

// The background's stripes: colours whose channels differ, so a blend that mixes, drops or reorders one shows.
static const uint32_t k_stripe[STRIPES] = {0x00306090u, 0x00C08040u, 0x0050F0A0u, 0x00FFFFFFu, 0x00000000u};
// The speed the typing case types at: a glyph every 30 ms, a fade of 150 ms (synthetic numbers).
static const us_script_speed_t k_speed = {.glyph_us = 30000u, .fade_us = 150000u, .form_feed_us = 400000u};
// The window band's hook as `app` registers it (render.h): the draw under test is called through it.
static const us_render_hooks_t k_hooks = {.text_draw = us_text_draw};

static char s_out[OUT_MAX];
static size_t s_used;
static char s_dir[PATH_MAX_LEN]; // the EBOOT's folder, with its '/'
static char s_path[PATH_MAX_LEN];
static us_text_t s_text;
static us_scene_t s_scene;
static us_text_block_t s_block;
static us_dma_buf_t s_block_buf;
static uint64_t s_now = 1000000u;
static uint32_t s_back; // the frame buffer of the last frame
static model_img_t s_bg;
static model_img_t s_want;
static uint32_t s_pal[CLUTS][LEVELS];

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
    smoke_put("textsmoke.panic", v);
    write_out();
    us_sys_exit();
}

// ---- boot and the package --------------------------------------------------------------------------

static bool arena(uint32_t bytes, us_mem_arena_t *a) {
    void *mem = NULL;
    if (us_sys_mem_alloc(bytes, &mem) != US_OK) {
        return false;
    }
    us_mem_arena_init(a, mem, bytes);
    return true;
}

// io, the package's packs, gpu, a scene with the window shown opaque, text on its arena at the first boot's window
// transparency, the unit block's buffer.
static bool boot(void) {
    us_mem_arena_t files;
    us_mem_arena_t gpu;
    us_mem_arena_t text;
    us_mem_arena_t block;
    if (!arena(US_BUDGET_PACK_BYTES, &files) || !arena(US_BUDGET_GPU_BYTES, &gpu) ||
        !arena(US_BUDGET_TEXT_BYTES, &text) || !arena(BLOCK_MAX, &block)) {
        return false;
    }
    if (us_pack_init(&files, s_dir) != US_OK || us_gpu_init(&gpu) != US_OK ||
        us_scene_init(&s_scene, NULL, 0) != US_OK || us_text_init(&s_text, &text) != US_OK ||
        us_mem_arena_take_dma(&block, BLOCK_MAX, &s_block_buf) != US_OK) {
        return false;
    }
    us_scene_window_set(&s_scene, true, US_WINDOW_ADV);
    us_scene_window_fade(&s_scene, US_SCENE_LEVEL_FULL, 0, 0);
    us_text_window_transparency(&s_text, US_BUDGET_TEXT_WINDOW_TRANSPARENCY_DEFAULT);
    return true;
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

// The font pack into text, as the loader reads it at boot: the glyph table, then the atlas pages, each where
// us_text_font_dst places it; then text's check.
static bool load_font(void) {
    const uint32_t n = us_pack_count(US_ASSET_CLASS_FONT);
    for (uint32_t i = 0; i < n; i++) {
        us_pack_asset_t a;
        us_dma_buf_t dst;
        if (us_pack_locate(US_PACK_ID(US_ASSET_CLASS_FONT, i), &a) != US_OK ||
            us_text_font_dst(&s_text, i, a.size, &dst) != US_OK || !read_asset(&a, &dst)) {
            return false;
        }
    }
    const bool ready = n > 1u && us_text_font_ready(&s_text) == US_OK;
    smoke_put_u("text.atlas_pages", us_text_atlas_pages(&s_text));
    return ready;
}

// The script class's first unit block with pages (asset 0 is the script directory).
static bool load_block(void) {
    for (uint32_t i = 1; i < us_pack_count(US_ASSET_CLASS_SCRIPT); i++) {
        us_pack_asset_t a;
        if (us_pack_locate(US_PACK_ID(US_ASSET_CLASS_SCRIPT, i), &a) != US_OK || a.size > s_block_buf.bytes) {
            continue;
        }
        if (!read_asset(&a, &s_block_buf)) {
            return false;
        }
        if (us_text_block(s_block_buf.ptr, a.size, &s_block) == US_OK && s_block.page_count > 0u) {
            smoke_put_u("text.pages", s_block.page_count);
            return true;
        }
    }
    return false;
}

// ---- the model -------------------------------------------------------------------------------------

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

// ---- frames ----------------------------------------------------------------------------------------

// What a frame drew: its sprites, and those whose level lies strictly between none and full.
typedef struct drawn_t {
    uint32_t sprites;
    uint32_t mids;
} drawn_t;

// The background in vertical stripes: fills, which replace the colour (gpu's base state).
static void background(void) {
    for (int32_t x = 0; x < (int32_t)W; x += STRIPE) {
        const us_gpu_rect_t r = {(int16_t)x, 0, (int16_t)(x + STRIPE), (int16_t)H};
        us_gpu_fill(&r, k_stripe[(uint32_t)(x / STRIPE) % STRIPES]);
    }
}

// A premultiplied fill of colour `c` over s_want inside [x0, x1) x [y0, y1): ONE as the fixed colour,
// ONE_MINUS_SRC_ALPHA (the window's panel).
static void model_fill(int32_t x0, int32_t y0, int32_t x1, int32_t y1, uint32_t c) {
    for (int32_t y = y0 < 0 ? 0 : y0; y < y1 && y < (int32_t)H; y++) {
        for (int32_t x = x0 < 0 ? 0 : x0; x < x1 && x < (int32_t)W; x++) {
            s_want.px[y][x] = model_blend(c, 255u, s_want.px[y][x], 255u - (c >> 24u), false);
        }
    }
}

// One frame at s_now: the background, then the window's text through the hook; the GE finishes it. The model draws
// the same frame's panel and sprites over the background.
static drawn_t frame(void) {
    us_gpu_frame_begin();
    s_back = us_gpu_back_buffer().offset;
    background();
    us_text_frame_t f;
    us_text_frame(&s_text, &s_scene, s_now, &f);
    us_text_frame_t m = f;
    k_hooks.text_draw(&s_text, &f);
    us_gpu_frame_end();
    us_gpu_drain();
    s_want = s_bg;
    if (m.panel_abgr != 0u) {
        model_fill(m.panel.x0, m.panel.y0, m.panel.x1, m.panel.y1, m.panel_abgr);
    }
    drawn_t d = {0};
    us_text_sprite_t sp;
    while (us_text_sprite_next(&s_text, &m, &sp)) {
        model_sprite(&sp);
        d.sprites++;
        d.mids += sp.level > 0u && sp.level < US_TEXT_OPAQUE ? 1u : 0u;
    }
    s_now += FRAME_US;
    return d;
}

// Records text.`name`.{sprites,mids,ink,bad} and the verdict text.`name`: sprites drawn, ink on the model's frame (a
// pixel off the background), no pixel's colour off the model's, and with `mid` a level strictly between.
static void verdict(const char *name, drawn_t d, bool mid) {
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
                (void)snprintf(k, sizeof k, "text.%s.first_bad", name);
                smoke_put(k, v);
            }
            bad += off ? 1u : 0u;
            ink += ((want ^ s_bg.px[y][x]) & RGB) != 0u ? 1u : 0u;
        }
    }
    const char *field[4] = {"sprites", "mids", "ink", "bad"};
    const uint32_t value[4] = {d.sprites, d.mids, ink, bad};
    for (uint32_t i = 0; i < 4u; i++) {
        (void)snprintf(k, sizeof k, "text.%s.%s", name, field[i]);
        smoke_put_u(k, value[i]);
    }
    (void)snprintf(k, sizeof k, "text.%s", name);
    smoke_verdict(k, bad == 0u && ink > 0u && d.sprites > 0u && (!mid || d.mids > 0u));
}

// ---- the cases -------------------------------------------------------------------------------------

// Shows the block's first page of window style `style` (an ADV one with a name plate); false when it has none.
static bool show_page(uint32_t style) {
    for (uint32_t p = 0; p < s_block.page_count; p++) {
        if (us_text_page(&s_text, &s_block, p) == US_OK && s_text.shown_style == style &&
            (style != US_WINDOW_ADV || s_text.shown_plate > 0u)) {
            return true;
        }
    }
    return false;
}

// Starts a MSG over the whole shown page at s_now (at once with `instant`).
static bool type_page(bool instant) {
    return us_text_msg_begin(&s_text, s_text.shown_glyphs, 0, &k_speed, instant, s_now) == US_OK;
}

// An ADV page and its name plate typed whole: every glyph opaque over its shadow.
static bool case_adv_full(void) {
    if (!show_page(US_WINDOW_ADV) || !type_page(true)) {
        return false;
    }
    (void)us_text_msg_poll(&s_text, s_now);
    verdict("adv.full", frame(), false);
    return true;
}

// The same page mid-typing: the glyphs typed earliest fade in at levels between none and full.
static bool case_adv_typing(void) {
    if (!show_page(US_WINDOW_ADV) || !type_page(false)) {
        return false;
    }
    for (uint32_t i = 0; i < POLLS; i++) {
        s_now += FRAME_US;
        (void)us_text_msg_poll(&s_text, s_now);
    }
    verdict("adv.typing", frame(), true);
    return true;
}

// The page typed out under a window at 5/8 of its opacity: every sprite modulated, its alpha included.
static bool case_adv_window(void) {
    us_text_msg_finish(&s_text);
    (void)us_text_msg_poll(&s_text, s_now);
    us_scene_window_fade(&s_scene, US_SCENE_LEVEL_FULL * 5u / 8u, 0, 0);
    verdict("adv.window", frame(), true);
    us_scene_window_fade(&s_scene, US_SCENE_LEVEL_FULL, 0, 0);
    return true;
}

// An NVL page with a ruby glyph over its base, typed whole.
static bool case_nvl_ruby(void) {
    if (!show_page(US_WINDOW_NVL) || !type_page(true)) {
        return false;
    }
    (void)us_text_msg_poll(&s_text, s_now);
    verdict("nvl.ruby", frame(), false);
    return true;
}

static bool cases_run(void) {
    model_palettes();
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            s_bg.px[y][x] = k_stripe[(x / (uint32_t)STRIPE) % STRIPES];
        }
    }
    const bool adv = case_adv_full() && case_adv_typing() && case_adv_window();
    const bool nvl = case_nvl_ruby();
    return adv && nvl;
}

// ---- the run ---------------------------------------------------------------------------------------

int main(int argc, char *argv[]) {
    const char *self = argc > 0 ? argv[0] : "";
    const char *slash = strrchr(self, '/');
    const size_t len = slash != NULL ? (size_t)(slash - self) + 1u : 0u;
    if (len == 0u || len + sizeof "textsmoke.txt" > sizeof s_path) {
        us_sys_exit();
    }
    memcpy(s_dir, self, len);
    s_dir[len] = '\0';
    memcpy(s_path, self, len);
    memcpy(s_path + len, "textsmoke.txt", sizeof "textsmoke.txt");
    us_panic_set_hook(panic_hook);
    smoke_put("textsmoke.format", "utsusemi-psptest/1");
    const bool booted = boot();
    smoke_verdict("text.init", booted);
    const bool font = booted && load_font();
    smoke_verdict("text.font", font);
    const bool block = font && load_block();
    smoke_verdict("text.block", block);
    smoke_verdict("text.cases", block && cases_run());
    smoke_put("textsmoke.done", "1");
    write_out();
    us_sys_exit();
}
