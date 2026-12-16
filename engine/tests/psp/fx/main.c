// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The fx smoke (testing.md T-SMOKE's piece for fx; ADR-0016): an EBOOT that runs base, mem, sys, gpu, vram and fx
// in PPSSPPHeadless's software renderer. Each case is one frame of the real frame pipeline: synthetic content
// drawn on the back buffer (SNAP copied from other content where the pass reads it), one fx pass, then every
// pixel compared with the pass computed on the CPU (model.c): exact where the pass is exact, else within the
// error render.md states, with the distance measured and written. Branch A of the luminance filter is exact on
// the PSP alone (ADR-0029): here it is compared with what a GE without a texture cache draws (the passes in
// sequence), so the tiles, palettes and blends are checked, and T-HW-REG checks the PSP. Results go to
// fxsmoke.txt next to the EBOOT, one key=value per line, ending with fxsmoke.done=1; engine/tests/psp/run.sh
// checks them.

#include <stdio.h>
#include <string.h>

#include <pspkernel.h>

#include "base/us_assert.h"
#include "gen/us_budget.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "mem/mem.h"
#include "smoke.h"
#include "sys/sys.h"
#include "vram/vram.h"

PSP_MODULE_INFO("fxsmoke", PSP_MODULE_USER, 1, 0);
PSP_MAIN_THREAD_ATTR(THREAD_ATTR_USER);
PSP_MAIN_THREAD_PRIORITY(US_BUDGET_THREAD_US_MAIN_PRIORITY);
PSP_MAIN_THREAD_STACK_SIZE_KB(US_BUDGET_THREAD_US_MAIN_STACK_BYTES / 1024u);
PSP_HEAP_SIZE_KB(64);

#define W            MODEL_W
#define H            MODEL_H
#define STRIDE       US_VRAM_STRIDE_PX
#define TEX_BYTES    (STRIDE * H * 4u)
#define TILE_SIDE    256u
#define TILE_PAYLOAD 254u
#define TILE_BYTES   (TILE_SIDE * TILE_SIDE)
#define HL_BYTES     (SMOKE_HL_SIDE * SMOKE_HL_SIDE * 4u)
#define OUT_MAX      16384u
#define PATH_MAX_LEN 256u

static model_img_t s_img[CONTENTS];
static model_img_t s_want;
static uint8_t s_mask[H][W];
static uint32_t s_hl[2][SMOKE_HL_SIDE][SMOKE_HL_SIDE]; // the multiply term, then the screen term
static us_dma_buf_t s_tex[CONTENTS];
static us_dma_buf_t s_tiles;
static us_dma_buf_t s_hl_tex[2];
static uint32_t s_back; // the frame buffer of the case's list
static char s_out[OUT_MAX];
static size_t s_used;
static char s_path[PATH_MAX_LEN];

// ---- results ---------------------------------------------------------------------------------------

void smoke_put(const char *key, const char *value) {
    const int n = snprintf(s_out + s_used, OUT_MAX - s_used, "%s=%s\n", key, value);
    if (n > 0 && (size_t)n < OUT_MAX - s_used) {
        s_used += (size_t)n;
    }
}

void smoke_put_u(const char *key, uint32_t value) {
    char v[16];
    (void)snprintf(v, sizeof v, "%u", (unsigned)value);
    smoke_put(key, v);
}

void smoke_verdict(const char *key, bool ok) {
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
    smoke_put("fxsmoke.panic", v);
    write_out();
    us_sys_exit();
}

// ---- the contents ----------------------------------------------------------------------------------

static uint32_t xs32(uint32_t *state) {
    uint32_t x = *state;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    *state = x;
    return x;
}

static void make_contents(void) {
    uint32_t seed[2] = {0xA11CEu, 0x5EEDu};
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            s_img[CONTENT_SCENE].px[y][x] = xs32(&seed[0]);
            s_img[CONTENT_OLD].px[y][x] = xs32(&seed[1]);
            const uint32_t e = ((x / 37u) & 1u) != 0u ? 0xFFu : 0u;
            s_img[CONTENT_EDGE].px[y][x] = 0xFF000000u | e * 0x010101u;
            const uint32_t r = x * 255u / (W - 1u);
            const uint32_t g = y * 255u / (H - 1u);
            const uint32_t b = (x + 2u * y) * 255u / (W - 1u + 2u * (H - 1u));
            s_img[CONTENT_GRAD].px[y][x] = 0xFF000000u | b << 16 | g << 8 | r;
            // the rule mask: a diagonal ramp over every level, with a little noise
            const int32_t base = (int32_t)((x * 255u / (W - 1u) + y * 255u / (H - 1u)) / 2u);
            const int32_t v = base + (int32_t)(xs32(&seed[0]) & 15u) - 8;
            s_mask[y][x] = (uint8_t)(v < 0 ? 0 : (v > 255 ? 255 : v));
        }
    }
}

// Writes every content into its RAM texture (linear, stride STRIDE) and writes it back (C-MEM-2).
static void fill_textures(void) {
    for (uint32_t c = 0; c < CONTENTS; c++) {
        uint32_t *px = s_tex[c].ptr;
        for (uint32_t y = 0; y < H; y++) {
            memcpy(px + y * STRIDE, s_img[c].px[y], W * 4u);
        }
        us_sys_dma_to_device(&s_tex[c], 0, s_tex[c].bytes);
    }
}

// The mask level at canvas pixel (x, y), the picture's own edge repeated beyond it (the tiles' outer gutters).
static uint8_t mask_at(int32_t x, int32_t y) {
    const int32_t cx = x < 0 ? 0 : (x >= (int32_t)W ? (int32_t)W - 1 : x);
    const int32_t cy = y < 0 ? 0 : (y >= (int32_t)H ? (int32_t)H - 1 : y);
    return s_mask[cy][cx];
}

// The mask as four swizzled T8 tiles (blocks of 16 bytes by 8 rows, row-major), each a 254-pixel payload at
// texel (1, 1) with a gutter of its neighbours' pixels.
static void fill_tiles(void) {
    uint8_t *out = s_tiles.ptr;
    for (uint32_t t = 0; t < SMOKE_MASK_TILES; t++) {
        const int32_t ox = (int32_t)((t % 2u) * TILE_PAYLOAD) - 1;
        const int32_t oy = (int32_t)((t / 2u) * TILE_PAYLOAD) - 1;
        for (uint32_t v = 0; v < TILE_SIDE; v++) {
            for (uint32_t u = 0; u < TILE_SIDE; u++) {
                const uint32_t block = (v / 8u) * (TILE_SIDE / 16u) + u / 16u;
                out[t * TILE_BYTES + block * 128u + (v % 8u) * 16u + u % 16u] =
                    mask_at(ox + (int32_t)u, oy + (int32_t)v);
            }
        }
    }
    us_sys_dma_to_device(&s_tiles, 0, s_tiles.bytes);
}

// Hard light's terms of a synthetic picture with straight colour c and alpha al per channel: the multiply term
// al (255 - 2c) / 255 where 2c < 255, the screen term al (2c - 255) / 255 where 2c > 255 (render.md section 2).
static void fill_hard_light(void) {
    uint32_t seed = 0xC0FFEEu;
    for (uint32_t v = 0; v < SMOKE_HL_SIDE; v++) {
        for (uint32_t u = 0; u < SMOKE_HL_SIDE; u++) {
            const uint32_t al = u < 8u ? 0u : (v < 8u ? 128u : 255u);
            uint32_t mt = 0xFF000000u;
            uint32_t st = 0xFF000000u;
            for (uint32_t k = 0; k < 3u; k++) {
                const uint32_t c = xs32(&seed) & 0xFFu;
                const uint32_t m = 2u * c < 255u ? (al * (255u - 2u * c) + 127u) / 255u : 0u;
                const uint32_t sc = 2u * c > 255u ? (al * (2u * c - 255u) + 127u) / 255u : 0u;
                mt |= m << (8u * k);
                st |= sc << (8u * k);
            }
            s_hl[0][v][u] = mt;
            s_hl[1][v][u] = st;
        }
    }
    for (uint32_t i = 0; i < 2u; i++) {
        memcpy(s_hl_tex[i].ptr, s_hl[i], HL_BYTES);
        us_sys_dma_to_device(&s_hl_tex[i], 0, HL_BYTES);
    }
}

const model_img_t *smoke_img(smoke_content_t c) {
    return &s_img[c];
}

uint8_t smoke_mask(uint32_t x, uint32_t y) {
    return s_mask[y][x];
}

us_gpu_tex_t smoke_mask_tile(uint32_t i) {
    return (us_gpu_tex_t){.ram = &s_tiles,
                          .offset = i * TILE_BYTES,
                          .stride_px = TILE_SIDE,
                          .log2_w = 8u,
                          .log2_h = 8u,
                          .format = US_GPU_FORMAT_T8,
                          .swizzled = true};
}

us_gpu_tex_t smoke_hard_light_tex(bool screen) {
    return (us_gpu_tex_t){.ram = &s_hl_tex[screen ? 1 : 0], .stride_px = SMOKE_HL_SIDE, .log2_w = 6u, .log2_h = 6u};
}

uint32_t smoke_hard_light_texel(bool screen, uint32_t u, uint32_t v) {
    return s_hl[screen ? 1 : 0][v][u];
}

// ---- frames ----------------------------------------------------------------------------------------

void smoke_draw(smoke_content_t c) {
    const us_gpu_tex_t t = {.ram = &s_tex[c], .stride_px = STRIDE, .log2_w = 9u, .log2_h = 9u};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    const us_gpu_rect_t r = {.x0 = 0, .y0 = 0, .x1 = (int16_t)W, .y1 = (int16_t)H};
    us_gpu_sprite(&r, &r);
}

void smoke_begin(bool snap) {
    us_gpu_frame_begin();
    const us_gpu_surface_t back = us_gpu_back_buffer();
    s_back = back.offset;
    if (snap) {
        smoke_draw(CONTENT_OLD);
        const us_gpu_surface_t sn = {.offset = us_vram_alloc(US_VRAM_SNAP).offset, .stride_px = STRIDE, .w = W, .h = H};
        const us_gpu_rect_t r = {.x0 = 0, .y0 = 0, .x1 = (int16_t)W, .y1 = (int16_t)H};
        us_gpu_copy(&back, &r, &sn, 0u, 0u);
    }
}

void smoke_end(void) {
    us_gpu_frame_end();
    us_gpu_drain();
}

const uint32_t *smoke_frame(void) {
    return us_gpu_vram_view(s_back);
}

model_img_t *smoke_want(void) {
    return &s_want;
}

uint32_t smoke_bad(const model_img_t *want, bool alpha) {
    const uint32_t *fb = smoke_frame();
    const uint32_t mask = alpha ? 0xFFFFFFFFu : 0x00FFFFFFu;
    uint32_t bad = 0;
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            bad += ((fb[y * STRIDE + x] ^ want->px[y][x]) & mask) != 0u ? 1u : 0u;
        }
    }
    return bad;
}

uint32_t smoke_max_diff(const model_img_t *want) {
    const uint32_t *fb = smoke_frame();
    uint32_t worst = 0;
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            for (uint32_t k = 0; k < 3u; k++) {
                const int32_t d = (int32_t)model_ch(fb[y * STRIDE + x], k) - (int32_t)model_ch(want->px[y][x], k);
                const uint32_t a = (uint32_t)(d < 0 ? -d : d);
                worst = a > worst ? a : worst;
            }
        }
    }
    return worst;
}

// ---- the run ---------------------------------------------------------------------------------------

static bool take(us_mem_arena_t *a, uint32_t bytes, us_dma_buf_t *out) {
    return us_mem_arena_take_dma(a, bytes, out) == US_OK;
}

static bool boot(void) {
    const uint32_t data = CONTENTS * TEX_BYTES + SMOKE_MASK_TILES * TILE_BYTES + 2u * HL_BYTES;
    void *gpu_mem = NULL;
    void *data_mem = NULL;
    if (us_sys_mem_alloc(US_BUDGET_GPU_BYTES, &gpu_mem) != US_OK || us_sys_mem_alloc(data, &data_mem) != US_OK) {
        return false;
    }
    us_mem_arena_t gpu_arena;
    us_mem_arena_t arena;
    us_mem_arena_init(&gpu_arena, gpu_mem, US_BUDGET_GPU_BYTES);
    us_mem_arena_init(&arena, data_mem, data);
    bool ok = true;
    for (uint32_t c = 0; c < CONTENTS; c++) {
        ok = ok && take(&arena, TEX_BYTES, &s_tex[c]);
    }
    ok = ok && take(&arena, SMOKE_MASK_TILES * TILE_BYTES, &s_tiles);
    ok = ok && take(&arena, HL_BYTES, &s_hl_tex[0]) && take(&arena, HL_BYTES, &s_hl_tex[1]);
    return ok && us_gpu_init(&gpu_arena) == US_OK;
}

int main(int argc, char *argv[]) {
    const char *self = argc > 0 ? argv[0] : "";
    const char *slash = strrchr(self, '/');
    const size_t len = slash != NULL ? (size_t)(slash - self) : 0u;
    if (len == 0u || len + sizeof "/fxsmoke.txt" > sizeof s_path) {
        us_sys_exit();
    }
    memcpy(s_path, self, len);
    memcpy(s_path + len, "/fxsmoke.txt", sizeof "/fxsmoke.txt");
    us_panic_set_hook(panic_hook);
    smoke_put("fxsmoke.format", "utsusemi-psptest/1");
    const bool booted = boot();
    smoke_verdict("fx.init", booted);
    if (booted) {
        make_contents();
        fill_textures();
        fill_tiles();
        fill_hard_light();
        cases_rule();
        cases_composite();
        cases_move();
        cases_filter();
        cases_magnify();
        cases_hard_light();
        cases_blur();
        cases_particles();
    }
    smoke_put("fxsmoke.done", "1");
    write_out();
    us_sys_exit();
}
