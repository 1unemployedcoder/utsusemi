// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: the GE's blend product ((2c + 1)(2f + 1)) >> 10 (provenance.md PF-13) and PPSSPP's software
// renderer's texel modulation t (c + 1) >> 8, as lane E3 measured it with a probe EBOOT (black box, 2026-12-03;
// tests/psp/fx/model.h); the 4-bit texel order, the left texel in the low nibble, is the converter's (psp.atlas)
// and a public fact this smoke checks.
// The gpu smoke (testing.md T-SMOKE's first piece; ADR-0016): an EBOOT that runs base, mem, sys, gpu and vram
// as the engine will, in PPSSPPHeadless's software renderer. Through the real frame pipeline it draws a test
// pattern per frame (a clear, fills, a swizzled RAM texture the CPU wrote and wrote back, a copy into SNAP
// sampled back after TEXSYNC, a blur band rendered into and sampled back, a swizzled T4 texture through
// two 16-entry palettes: replacing, then modulated and blended as premultiplied colour, the glyphs' draw of
// text.md section 4, and a batch of sprites drawn in two calls, ruling LR-24's), reads the frame buffers through
// the uncached mirror, and compares every pixel's colour
// with the pattern computed on the CPU: the frame on screen must be the last pattern, the back buffer the one
// before (the ping-pong and the swap). It checks the fence and the vblanks on the way, and with gpu's recording on that
// each frame end's facts give what the display itself reported after the vblank: the frame buffer asked for, never the
// one the list handed over draws (render.md section 11); then it shows the debug text screen and checks that it drew.
// Dither stays off (INV-GPU-3): PPSSPP's software renderer dithers 8888 output when it is on, so a dithered pattern
// fails the comparison (the seeded error of lane E3's step 1 measured it). Results go to gpusmoke.txt next to the
// EBOOT, one key=value per line, ending with gpusmoke.done=1; engine/tests/psp/run.sh checks them.

#include <stdio.h>
#include <string.h>

#include <pspdisplay.h>
#include <pspkernel.h>

#include "base/us_assert.h"
#include "gen/us_budget.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "mem/mem.h"
#include "sys/sys.h"
#include "vram/vram.h"

PSP_MODULE_INFO("gpusmoke", PSP_MODULE_USER, 1, 0);
PSP_MAIN_THREAD_ATTR(THREAD_ATTR_USER);
PSP_MAIN_THREAD_PRIORITY(US_BUDGET_THREAD_US_MAIN_PRIORITY);
PSP_MAIN_THREAD_STACK_SIZE_KB(US_BUDGET_THREAD_US_MAIN_STACK_BYTES / 1024u);
PSP_HEAP_SIZE_KB(64);

#define W            US_VRAM_SCREEN_W
#define H            US_VRAM_SCREEN_H
#define STRIDE       US_VRAM_STRIDE_PX
#define FRAMES       6u
#define TEX          64u // the RAM texture's and the band's side
#define TEX_LOG2     6u
#define OUT_MAX      2048u
#define PATH_MAX_LEN 256u
// The T4 texture: 128 x 32 texels, 64 bytes a row (four swizzle blocks), drawn 1:1 at T4_X0 (replacing) and
// T4_X1 (blended), both at row T4_Y.
#define T4_W      128u
#define T4_H      32u
#define T4_LOG2_W 7u
#define T4_LOG2_H 5u
#define T4_BYTES  (T4_W * T4_H / 2u)
#define T4_X0     16u
#define T4_X1     160u
#define T4_Y      140u
#define PAL_T4    US_GPU_CLUT_ENTRIES_T4
// The batch: the RAM texture cut into BATCH_STRIPS vertical strips, slot i holding strip i drawn mirrored in place at
// BATCH_X (strip 0 rightmost), one slot more left unwritten; slots [0, BATCH_FULL) drawn as they are in one call, the
// rest modulated by BATCH_GREY in another.
#define BATCH_X      400u
#define BATCH_STRIPS 8u
#define BATCH_W      (TEX / BATCH_STRIPS)
#define BATCH_FULL   4u
#define BATCH_GREY   0x80u

static uint32_t s_model[H][W];    // a pattern as the CPU computes it
static uint32_t s_copy[TEX][TEX]; // the rectangle the pattern copies into SNAP
static us_dma_buf_t s_tex[2];     // the RAM textures, one per list parity
static us_dma_buf_t s_t4[2];      // the T4 textures, one per list parity
static char s_out[OUT_MAX];
static size_t s_used;
static char s_path[PATH_MAX_LEN];

// ---- results ---------------------------------------------------------------------------------------

static void put(const char *key, const char *value) {
    const int n = snprintf(s_out + s_used, OUT_MAX - s_used, "%s=%s\n", key, value);
    if (n > 0 && (size_t)n < OUT_MAX - s_used) {
        s_used += (size_t)n;
    }
}

static void put_u(const char *key, uint32_t value) {
    char v[16];
    (void)snprintf(v, sizeof v, "%u", (unsigned)value);
    put(key, v);
}

static void verdict(const char *key, bool ok) {
    put(key, ok ? "pass" : "fail");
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
    put("gpusmoke.panic", v);
    write_out();
    us_sys_exit();
}

// ---- the pattern -----------------------------------------------------------------------------------

// An opaque colour that differs per frame and per use, so a stale or misplaced pixel shows.
static uint32_t colour(uint32_t k, uint32_t salt) {
    const uint32_t h = (k * 0x9E3779B1u) ^ (salt * 0x85EBCA77u);
    return 0xFF000000u | ((h >> 8) & 0x00FFFFFFu);
}

static uint32_t texel(uint32_t k, uint32_t u, uint32_t v) {
    return 0xFF000000u | (u * 4u) | ((v * 4u) << 8) | (((k * 16u + 3u) & 0xFFu) << 16);
}

// The T4 texture of frame k: a 4-bit index per texel, hashed from its place, so that a texel read from the
// wrong nibble, block or row shows.
static uint32_t t4_index(uint32_t k, uint32_t u, uint32_t v) {
    uint32_t h = (u * 0x9E3779B1u) ^ (v * 0x85EBCA77u) ^ (k * 0xC2B2AE35u);
    h ^= h >> 15;
    h *= 0x2C1B3C6Du;
    h ^= h >> 13;
    return (h >> 7) & 0xFu;
}

// Entry i of frame k's opaque palette (the replacing draw).
static uint32_t t4_opaque(uint32_t k, uint32_t i) {
    return colour(k, 16u + i);
}

// Entry i of frame k's glyph palette: a colour premultiplied by alpha 17 i (text.md section 4's levels).
static uint32_t t4_glyph(uint32_t k, uint32_t i) {
    const uint32_t a = 17u * i;
    const uint32_t c = colour(k, 40u);
    uint32_t out = a << 24;
    for (uint32_t ch = 0; ch < 3u; ch++) {
        out |= ((((c >> (8u * ch)) & 0xFFu) * a + 127u) / 255u) << (8u * ch);
    }
    return out;
}

// The level frame k's blended draw modulates every channel of the glyph palette by.
static uint32_t t4_level(uint32_t k) {
    return 0x80u + 0x10u * k;
}

// The GE's blend product of a colour byte and a factor byte (PF-13).
static uint32_t ge_mul(uint32_t c, uint32_t f) {
    return ((2u * c + 1u) * (2u * f + 1u)) >> 10;
}

// A glyph texel t modulated by the level l in all four channels and blended over d as premultiplied colour
// (ONE, ONE_MINUS_SRC_ALPHA; ONE is the fixed colour white, exact under PF-13).
static uint32_t t4_blend(uint32_t t, uint32_t l, uint32_t d) {
    uint32_t m[4];
    for (uint32_t ch = 0; ch < 4u; ch++) {
        m[ch] = (((t >> (8u * ch)) & 0xFFu) * (l + 1u)) >> 8;
    }
    uint32_t out = d & 0xFF000000u;
    for (uint32_t ch = 0; ch < 3u; ch++) {
        const uint32_t v = ge_mul(m[ch], 255u) + ge_mul((d >> (8u * ch)) & 0xFFu, 255u - m[3]);
        out |= (v > 255u ? 255u : v) << (8u * ch);
    }
    return out;
}

static void model_fill(uint32_t x0, uint32_t y0, uint32_t x1, uint32_t y1, uint32_t c) {
    for (uint32_t y = y0; y < y1; y++) {
        for (uint32_t x = x0; x < x1; x++) {
            s_model[y][x] = c;
        }
    }
}

// The pixels inside the band rectangle the pattern fills (the rest of the band is cleared).
static bool in_band_fill(uint32_t x, uint32_t y) {
    return x >= 8u && x < 24u && y >= 8u && y < 40u;
}

// The texel the batch draws at column c, row v of its rectangle: strip 7 - c / BATCH_W of the RAM texture, modulated
// by BATCH_GREY in every channel (PPSSPP's t (c + 1) >> 8) in the strips of the second call.
static uint32_t batch_texel(uint32_t k, uint32_t c, uint32_t v) {
    const uint32_t strip = BATCH_STRIPS - 1u - c / BATCH_W;
    const uint32_t t = texel(k, strip * BATCH_W + c % BATCH_W, v);
    if (strip < BATCH_FULL) {
        return t;
    }
    uint32_t out = 0;
    for (uint32_t ch = 0; ch < 4u; ch++) {
        out |= ((((t >> (8u * ch)) & 0xFFu) * (BATCH_GREY + 1u)) >> 8) << (8u * ch);
    }
    return out;
}

// Frame k's pattern as the CPU computes it, in the order draw_pattern draws it: the clear; fill A at
// (16, 16)-(144, 80); the RAM texture 1:1 at (160, 16); the back buffer's (100, 40)-(164, 104) as it is at the
// copy, sampled back from SNAP at (240, 16); the band at (320, 16); fill B at (200, 60)-(260, 120) over them;
// the T4 texture through the opaque palette at (T4_X0, T4_Y) and through the glyph palette, modulated and
// blended over the clear, at (T4_X1, T4_Y); the batch at (BATCH_X, 16).
static void model_pattern(uint32_t k) {
    model_fill(0u, 0u, W, H, colour(k, 0u));
    model_fill(16u, 16u, 144u, 80u, colour(k, 1u));
    for (uint32_t v = 0; v < TEX; v++) {
        for (uint32_t u = 0; u < TEX; u++) {
            s_model[16u + v][160u + u] = texel(k, u, v);
        }
    }
    for (uint32_t y = 0; y < TEX; y++) {
        for (uint32_t x = 0; x < TEX; x++) {
            s_copy[y][x] = s_model[40u + y][100u + x];
        }
    }
    for (uint32_t y = 0; y < TEX; y++) {
        for (uint32_t x = 0; x < TEX; x++) {
            s_model[16u + y][240u + x] = s_copy[y][x];
            s_model[16u + y][320u + x] = colour(k, in_band_fill(x, y) ? 3u : 2u);
        }
    }
    model_fill(200u, 60u, 260u, 120u, colour(k, 4u));
    for (uint32_t v = 0; v < T4_H; v++) {
        for (uint32_t u = 0; u < T4_W; u++) {
            const uint32_t i = t4_index(k, u, v);
            s_model[T4_Y + v][T4_X0 + u] = t4_opaque(k, i);
            s_model[T4_Y + v][T4_X1 + u] = t4_blend(t4_glyph(k, i), t4_level(k), s_model[T4_Y + v][T4_X1 + u]);
        }
    }
    for (uint32_t v = 0; v < TEX; v++) {
        for (uint32_t c = 0; c < TEX; c++) {
            s_model[16u + v][BATCH_X + c] = batch_texel(k, c, v);
        }
    }
}

// Writes frame k's texture into its buffer in the GE's swizzled order (blocks of 16 bytes by 8 rows, row-major)
// and writes it back for the GE (C-MEM-2).
static void write_texture(uint32_t k) {
    const us_dma_buf_t *t = &s_tex[k & 1u];
    uint32_t *px = t->ptr;
    const uint32_t blocks_per_row = TEX * 4u / 16u;
    for (uint32_t v = 0; v < TEX; v++) {
        for (uint32_t u = 0; u < TEX; u++) {
            const uint32_t block = (v / 8u) * blocks_per_row + u / 4u;
            px[block * 32u + (v % 8u) * 4u + u % 4u] = texel(k, u, v);
        }
    }
    us_sys_dma_to_device(t, 0, t->bytes);
}

// Writes frame k's T4 texture into its buffer: two texels a byte, the left one in the low nibble, in the GE's
// swizzled order (blocks of 16 bytes, 32 texels, by 8 rows, row-major), and writes it back for the GE.
static void write_t4(uint32_t k) {
    const us_dma_buf_t *t = &s_t4[k & 1u];
    uint8_t *b = t->ptr;
    const uint32_t row_bytes = T4_W / 2u;
    const uint32_t blocks_per_row = row_bytes / 16u;
    for (uint32_t v = 0; v < T4_H; v++) {
        for (uint32_t x = 0; x < row_bytes; x++) {
            const uint32_t block = (v / 8u) * blocks_per_row + x / 16u;
            b[block * 128u + (v % 8u) * 16u + x % 16u] =
                (uint8_t)(t4_index(k, 2u * x, v) | (t4_index(k, 2u * x + 1u, v) << 4));
        }
    }
    us_sys_dma_to_device(t, 0, t->bytes);
}

static us_gpu_rect_t rect(int x0, int y0, int x1, int y1) {
    return (us_gpu_rect_t){.x0 = (int16_t)x0, .y0 = (int16_t)y0, .x1 = (int16_t)x1, .y1 = (int16_t)y1};
}

static void draw_texture(uint32_t k) {
    const us_gpu_tex_t t = {
        .ram = &s_tex[k & 1u], .stride_px = TEX, .log2_w = TEX_LOG2, .log2_h = TEX_LOG2, .swizzled = true};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    const us_gpu_rect_t r = rect(160, 16, 224, 80);
    const us_gpu_rect_t uv = rect(0, 0, 64, 64);
    us_gpu_sprite(&r, &uv);
}

static void draw_copy(void) {
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const us_gpu_surface_t snap = {.offset = us_vram_alloc(US_VRAM_SNAP).offset, .stride_px = STRIDE, .w = W, .h = H};
    const us_gpu_rect_t from = rect(100, 40, 164, 104);
    us_gpu_copy(&back, &from, &snap, 0u, 0u);
    const us_gpu_tex_t t = {.offset = snap.offset, .stride_px = STRIDE, .log2_w = 9u, .log2_h = 9u};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_VRAM_COPY);
    const us_gpu_rect_t r = rect(240, 16, 304, 80);
    const us_gpu_rect_t uv = rect(0, 0, 64, 64);
    us_gpu_sprite(&r, &uv);
}

static void draw_band(uint32_t k) {
    const us_gpu_surface_t band = {
        .offset = us_vram_alloc(US_VRAM_BLUR_BAND_A).offset, .stride_px = STRIDE, .w = TEX, .h = TEX};
    us_gpu_target(&band);
    us_gpu_clear(colour(k, 2u));
    const us_gpu_rect_t inner = rect(8, 8, 24, 40);
    us_gpu_fill(&inner, colour(k, 3u));
    const us_gpu_surface_t back = us_gpu_back_buffer();
    us_gpu_target(&back);
    const us_gpu_tex_t t = {.offset = band.offset, .stride_px = STRIDE, .log2_w = TEX_LOG2, .log2_h = TEX_LOG2};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_VRAM_TARGET);
    const us_gpu_rect_t r = rect(320, 16, 384, 80);
    const us_gpu_rect_t uv = rect(0, 0, 64, 64);
    us_gpu_sprite(&r, &uv);
}

// A 16-entry palette of this list from `entry(k, i)`, loaded.
static void load_t4_palette(uint32_t k, uint32_t (*entry)(uint32_t, uint32_t)) {
    uint32_t *pal = us_gpu_list_memory(PAL_T4 * 4u);
    for (uint32_t i = 0; i < PAL_T4; i++) {
        pal[i] = entry(k, i);
    }
    us_gpu_clut(pal, US_GPU_CLUT_8888, PAL_T4, 0u);
}

// The T4 texture through the opaque palette, then through the glyph palette as text draws a glyph: modulated
// by a level in all four channels, blended as premultiplied colour; the draw state back to the base after.
static void draw_t4(uint32_t k) {
    const us_gpu_tex_t t = {.ram = &s_t4[k & 1u],
                            .stride_px = T4_W,
                            .log2_w = T4_LOG2_W,
                            .log2_h = T4_LOG2_H,
                            .format = US_GPU_FORMAT_T4,
                            .swizzled = true};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    const us_gpu_rect_t uv = rect(0, 0, T4_W, T4_H);
    load_t4_palette(k, t4_opaque);
    const us_gpu_rect_t r0 = rect(T4_X0, T4_Y, T4_X0 + T4_W, T4_Y + T4_H);
    us_gpu_sprite(&r0, &uv);
    load_t4_palette(k, t4_glyph);
    static const us_gpu_blend_t k_premultiplied = {.op = US_GPU_BLEND_ADD,
                                                   .src = US_GPU_FACTOR_FIX,
                                                   .dst = US_GPU_FACTOR_ONE_MINUS_SRC_ALPHA,
                                                   .src_fix = 0x00FFFFFFu};
    us_gpu_modulate(t4_level(k) * 0x01010101u);
    us_gpu_blend(&k_premultiplied);
    const us_gpu_rect_t r1 = rect(T4_X1, T4_Y, T4_X1 + T4_W, T4_Y + T4_H);
    us_gpu_sprite(&r1, &uv);
    us_gpu_blend(NULL);
    us_gpu_modulate(0xFFFFFFFFu);
}

// The batch (ruling LR-24): one vertex array of BATCH_STRIPS + 1 slots, BATCH_STRIPS written out of order, drawn in two
// calls with the modulation changed between them; the base state after.
static void draw_batch(uint32_t k) {
    const us_gpu_tex_t t = {
        .ram = &s_tex[k & 1u], .stride_px = TEX, .log2_w = TEX_LOG2, .log2_h = TEX_LOG2, .swizzled = true};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    const us_gpu_batch_t b = us_gpu_batch(BATCH_STRIPS + 1u);
    for (uint32_t n = 0; n < BATCH_STRIPS; n++) {
        const uint32_t i = (n * 3u) % BATCH_STRIPS; // every slot once, not in order
        const int x = (int)(BATCH_X + (BATCH_STRIPS - 1u - i) * BATCH_W);
        const us_gpu_rect_t r = rect(x, 16, x + (int)BATCH_W, 16 + (int)TEX);
        const us_gpu_rect_t uv = rect((int)(i * BATCH_W), 0, (int)((i + 1u) * BATCH_W), (int)TEX);
        us_gpu_batch_set(&b, i, &r, &uv);
    }
    us_gpu_batch_draw(&b, 0u, BATCH_FULL);
    us_gpu_modulate(BATCH_GREY * 0x01010101u);
    us_gpu_batch_draw(&b, BATCH_FULL, BATCH_STRIPS - BATCH_FULL);
    us_gpu_modulate(0xFFFFFFFFu);
}

// Frame k's pattern, into the list being built (model_pattern computes the same on the CPU).
static void draw_pattern(uint32_t k) {
    us_gpu_clear(colour(k, 0u));
    const us_gpu_rect_t a = rect(16, 16, 144, 80);
    us_gpu_fill(&a, colour(k, 1u));
    draw_texture(k);
    draw_copy();
    draw_band(k);
    const us_gpu_rect_t b = rect(200, 60, 260, 120);
    us_gpu_fill(&b, colour(k, 4u));
    draw_t4(k);
    draw_batch(k);
}

// The pixels of [x0, x1) x [y0, y1) of the frame buffer at `offset` whose colour differs from s_model (the alpha
// byte is not compared: colour draws leave it, ADR-0011).
static uint32_t bad_in(uint32_t offset, uint32_t x0, uint32_t y0, uint32_t x1, uint32_t y1) {
    const uint32_t *fb = us_gpu_vram_view(offset);
    uint32_t bad = 0;
    for (uint32_t y = y0; y < y1; y++) {
        for (uint32_t x = x0; x < x1; x++) {
            bad += ((fb[y * STRIDE + x] ^ s_model[y][x]) & 0x00FFFFFFu) != 0u ? 1u : 0u;
        }
    }
    return bad;
}

static uint32_t bad_pixels(uint32_t offset) {
    return bad_in(offset, 0u, 0u, W, H);
}

// The T4 draws and the batch of the pattern on screen, each its own verdict: the palette lookup (replacing), the glyph
// path (modulated, blended) and the batch's two calls.
static void check_t4(uint32_t shown) {
    const uint32_t replace = bad_in(shown, T4_X0, T4_Y, T4_X0 + T4_W, T4_Y + T4_H);
    const uint32_t blend = bad_in(shown, T4_X1, T4_Y, T4_X1 + T4_W, T4_Y + T4_H);
    put_u("gpu.t4.replace_bad_pixels", replace);
    put_u("gpu.t4.blend_bad_pixels", blend);
    verdict("gpu.t4.replace", replace == 0u);
    verdict("gpu.t4.blend", blend == 0u);
    const uint32_t batch = bad_in(shown, BATCH_X, 16u, BATCH_X + TEX, 16u + TEX);
    put_u("gpu.batch_bad_pixels", batch);
    verdict("gpu.batch", batch == 0u);
}

// The VRAM offset of the frame buffer the display scans out, read from the display itself, not from gpu's own
// record of it.
static uint32_t displayed_offset(void) {
    void *top = NULL;
    int width = 0;
    int format = 0;
    if (sceDisplayGetFrameBuf(&top, &width, &format, PSP_DISPLAY_SETBUF_IMMEDIATE) < 0 || top == NULL) {
        return UINT32_MAX;
    }
    return (uint32_t)((uintptr_t)top & (US_VRAM_TOTAL_BYTES - 1u));
}

// ---- the run ---------------------------------------------------------------------------------------

static bool boot(void) {
    void *gpu_mem = NULL;
    void *tex_mem = NULL;
    us_mem_arena_t gpu_arena;
    us_mem_arena_t tex_arena;
    const uint32_t tex_bytes = 2u * (TEX * TEX * 4u + T4_BYTES);
    if (us_sys_mem_alloc(US_BUDGET_GPU_BYTES, &gpu_mem) != US_OK || us_sys_mem_alloc(tex_bytes, &tex_mem) != US_OK) {
        return false;
    }
    us_mem_arena_init(&gpu_arena, gpu_mem, US_BUDGET_GPU_BYTES);
    us_mem_arena_init(&tex_arena, tex_mem, tex_bytes);
    for (uint32_t i = 0; i < 2u; i++) {
        if (us_mem_arena_take_dma(&tex_arena, TEX * TEX * 4u, &s_tex[i]) != US_OK ||
            us_mem_arena_take_dma(&tex_arena, T4_BYTES, &s_t4[i]) != US_OK) {
            return false;
        }
    }
    return us_gpu_init(&gpu_arena) == US_OK;
}

// Frames 1..FRAMES draw the pattern; one empty frame more puts the last pattern on screen. The fence and the
// vblanks are checked at each frame's end.
static void run_frames(uint32_t *back_offset) {
    bool fence = true;
    bool vblanks = true;
    bool facts = true;
    put_u("gpu.record_ns", us_gpu_record(true));
    for (uint32_t k = 1; k <= FRAMES + 1u; k++) {
        us_gpu_frame_begin();
        const uint32_t n = us_gpu_list_number();
        // the texture buffer of this parity was last sampled by list n - 2, which must be done (the fence the
        // cache waits for before it reuses a block)
        fence = fence && (n < 3u || us_gpu_list_done(n - 2u));
        if (k <= FRAMES) {
            write_texture(k);
            write_t4(k);
            draw_pattern(k);
        } else {
            *back_offset = us_gpu_back_buffer().offset;
        }
        const uint32_t v0 = us_gpu_vblank_count();
        const uint32_t drawn = us_gpu_back_buffer().offset;
        us_gpu_frame_end();
        vblanks = vblanks && us_gpu_vblank_count() - v0 >= 1u;
        fence = fence && !us_gpu_list_done(n) && (n < 2u || us_gpu_list_done(n - 1u));
        const us_gpu_facts_t f = us_gpu_facts();
        facts = facts && f.list == n && f.drawn == drawn && f.shown == us_gpu_display_offset() && f.seen == f.shown &&
                f.seen_next == f.shown && f.seen != f.drawn && f.done_vcount >= v0 &&
                f.done_vcount < us_gpu_vblank_count();
    }
    us_gpu_drain();
    (void)us_gpu_record(false);
    verdict("gpu.fence", fence);
    verdict("gpu.vblanks", vblanks);
    verdict("gpu.facts", facts);
}

// The debug text screen draws white text from the top left of a black screen: some pixels of the first text
// row are lit and none below it.
static void check_debug_text(void) {
    us_gpu_debug_text("utsusemi gpu smoke");
    const uint32_t shown = displayed_offset();
    verdict("gpu.debug_text.display", shown == us_gpu_display_offset());
    const uint32_t *fb = us_gpu_vram_view(shown < US_VRAM_TOTAL_BYTES ? shown : 0u);
    uint32_t lit_top = 0;
    uint32_t lit_below = 0;
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            const bool lit = (fb[y * STRIDE + x] & 0x00FFFFFFu) != 0u;
            lit_top += lit && y < 8u ? 1u : 0u;
            lit_below += lit && y >= 8u ? 1u : 0u;
        }
    }
    put_u("gpu.debug_text.lit_top", lit_top);
    put_u("gpu.debug_text.lit_below", lit_below);
    verdict("gpu.debug_text", lit_top > 0u && lit_below == 0u);
}

int main(int argc, char *argv[]) {
    const char *self = argc > 0 ? argv[0] : "";
    const char *slash = strrchr(self, '/');
    const size_t len = slash != NULL ? (size_t)(slash - self) : 0u;
    if (len == 0u || len + sizeof "/gpusmoke.txt" > sizeof s_path) {
        us_sys_exit();
    }
    memcpy(s_path, self, len);
    memcpy(s_path + len, "/gpusmoke.txt", sizeof "/gpusmoke.txt");
    us_panic_set_hook(panic_hook);
    put("gpusmoke.format", "utsusemi-psptest/1");
    const bool booted = boot();
    verdict("gpu.init", booted);
    if (booted) {
        uint32_t back = 0;
        run_frames(&back);
        // on screen: the last pattern; the empty frame's back buffer: the pattern before it, untouched since
        const uint32_t shown = displayed_offset();
        verdict("gpu.display", shown == us_gpu_display_offset());
        model_pattern(FRAMES);
        const uint32_t shown_bad = shown < US_VRAM_TOTAL_BYTES ? bad_pixels(shown) : W * H;
        model_pattern(FRAMES - 1u);
        const uint32_t back_bad = bad_pixels(back);
        put_u("gpu.pattern.shown_bad_pixels", shown_bad);
        put_u("gpu.pattern.back_bad_pixels", back_bad);
        verdict("gpu.swap", back != shown);
        verdict("gpu.pattern", shown_bad == 0u && back_bad == 0u);
        model_pattern(FRAMES);
        if (shown < US_VRAM_TOTAL_BYTES) {
            check_t4(shown);
        }
        check_debug_text();
    }
    put("gpusmoke.done", "1");
    write_out();
    us_sys_exit();
}
