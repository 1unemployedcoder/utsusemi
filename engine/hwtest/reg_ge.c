// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: the GE's blend product ((2c + 1)(2f + 1)) >> 10 (provenance.md PF-13); the GE's swizzled blocks of 16
// bytes by 8 rows (gpu.h); A-17 section 4's luminance tint as fx.h states it; PPSSPP's texel modulation t (c + 1) >> 8
// and its bilinear weights in sixteenths (engine/tests/psp/fx/model.h, measured by lane E3 with a probe, black box).
// The GE regression probes on the PSP (testing.md T-HW-REG; rulings LR-10, LR-15, LR-21, LR-22): each draws one frame
// through gpu or fx and compares every pixel with its exact model computed here, writing the bad pixels, the largest
// channel difference and the frame's CRC (for engine/hwtest/expected.txt, recorded once on the PSP). Where the PSP's
// arithmetic is the open question (the texel modulation), the probe records which formula matches.

#include <stdio.h>
#include <string.h>

#include "base/base.h"
#include "fx/fx.h"
#include "gen/us_budget.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "hw.h"
#include "reg.h"
#include "sys/sys.h"
#include "vram/vram.h"

#define W      US_VRAM_SCREEN_W
#define H      US_VRAM_SCREEN_H
#define STRIDE US_VRAM_STRIDE_PX
#define SIDE   256u

static struct {
    us_dma_buf_t rgba;  // SIDE x SIDE 8888 noise, linear
    us_dma_buf_t t8;    // SIDE x SIDE T8, swizzled
    us_dma_buf_t t4;    // SIDE x 64 T4
    us_dma_buf_t ramp;  // SIDE x 8 8888: texel u has every byte u
    us_dma_buf_t aramp; // SIDE x 8 8888: white with alpha u
    us_dma_buf_t block; // 128 x 128 8888: a cache block's worth (64 KiB)
    uint16_t pal16[256];
    uint32_t pal4[16];
    bool made;
} s;

uint32_t hw_ch(uint32_t c, uint32_t k) {
    return (c >> (8u * k)) & 0xFFu;
}

uint32_t hw_mul(uint32_t c, uint32_t f) {
    return ((2u * c + 1u) * (2u * f + 1u)) >> 10;
}

static uint32_t t8_at(uint32_t u, uint32_t v) {
    return (u * 3u + v * 5u + (u * v >> 4)) & 0xFFu;
}

static void make(void) {
    if (s.made) {
        return;
    }
    uint32_t seed = 0x6E6E0000u;
    s.rgba = hw_take(SIDE * SIDE * 4u);
    uint32_t *p = s.rgba.ptr;
    for (uint32_t i = 0; i < SIDE * SIDE; i++) {
        p[i] = hw_rand(&seed) | 0xFF000000u;
    }
    s.t8 = hw_take(SIDE * SIDE);
    uint8_t *t = s.t8.ptr;
    for (uint32_t v = 0; v < SIDE; v++) {
        for (uint32_t u = 0; u < SIDE; u++) {
            const uint32_t block = (v / 8u) * (SIDE / 16u) + u / 16u;
            t[block * 128u + (v % 8u) * 16u + u % 16u] = (uint8_t)t8_at(u, v);
        }
    }
    s.t4 = hw_take(SIDE / 2u * 64u);
    uint8_t *q = s.t4.ptr;
    for (uint32_t i = 0; i < SIDE / 2u * 64u; i++) {
        q[i] = (uint8_t)hw_rand(&seed);
    }
    s.ramp = hw_take(SIDE * 8u * 4u);
    s.aramp = hw_take(SIDE * 8u * 4u);
    uint32_t *r = s.ramp.ptr;
    uint32_t *a = s.aramp.ptr;
    for (uint32_t i = 0; i < SIDE * 8u; i++) {
        r[i] = (i % SIDE) * 0x01010101u;
        a[i] = (i % SIDE) << 24 | 0x00FFFFFFu;
    }
    s.block = hw_take(128u * 128u * 4u);
    for (uint32_t i = 0; i < 256u; i++) {
        s.pal16[i] = (uint16_t)(((i * 7u + 3u) & 0xFFu) << 8);
    }
    for (uint32_t i = 0; i < 16u; i++) {
        s.pal4[i] = 0xFF000000u | ((i * 0x00111111u) ^ (i * 0x00050307u));
    }
    us_sys_dma_to_device(&s.rgba, 0, s.rgba.bytes);
    us_sys_dma_to_device(&s.t8, 0, s.t8.bytes);
    us_sys_dma_to_device(&s.t4, 0, s.t4.bytes);
    us_sys_dma_to_device(&s.ramp, 0, s.ramp.bytes);
    us_sys_dma_to_device(&s.aramp, 0, s.aramp.bytes);
    s.made = true;
}

static uint32_t noise_at(uint32_t x, uint32_t y) {
    const uint32_t *p = s.rgba.ptr;
    return p[(y % SIDE) * SIDE + x % SIDE];
}

// Bad pixels of `fb` in [x0, x1) x [y0, y1) against `want` (colour bytes, or all four with `alpha`); the largest
// channel difference into *diff.
static uint32_t compare(const uint32_t *fb, const us_gpu_rect_t *r, hw_model_t want, bool alpha, uint32_t *diff) {
    uint32_t bad = 0;
    *diff = 0;
    const uint32_t mask = alpha ? 0xFFFFFFFFu : 0x00FFFFFFu;
    for (uint32_t y = (uint32_t)r->y0; y < (uint32_t)r->y1; y++) {
        for (uint32_t x = (uint32_t)r->x0; x < (uint32_t)r->x1; x++) {
            const uint32_t got = fb[y * STRIDE + x];
            const uint32_t exp = want(x, y);
            if (((got ^ exp) & mask) != 0u) {
                bad++;
                for (uint32_t k = 0; k < (alpha ? 4u : 3u); k++) {
                    const uint32_t d =
                        hw_ch(got, k) > hw_ch(exp, k) ? hw_ch(got, k) - hw_ch(exp, k) : hw_ch(exp, k) - hw_ch(got, k);
                    *diff = d > *diff ? d : *diff;
                }
            }
        }
    }
    return bad;
}

// Writes a probe's bad pixels (through hw_measure), its largest difference and its frame CRC, and its verdict:
// pass when at most `tolerance` per channel (0: exact).
static void verdict(const char *name, uint32_t bad, uint32_t diff, uint32_t tolerance, const char *why) {
    char k[64];
    (void)snprintf(k, sizeof k, "reg.ge.%s.bad_px", name);
    const uint32_t b = hw_measure(k, tolerance == 0u ? bad : (diff > tolerance ? bad : 0u));
    (void)snprintf(k, sizeof k, "reg.ge.%s.max_diff", name);
    hw_put_u(k, diff);
    (void)snprintf(k, sizeof k, "reg.ge.%s.crc", name);
    hw_put_x(k, us_base_crc32(0u, hw_frame_px(), STRIDE * H * 4u));
    (void)snprintf(k, sizeof k, "reg.ge.%s", name);
    hw_verdict(k, b == 0u, why);
}

static us_gpu_tex_t tex8888(const us_dma_buf_t *b, uint32_t log2_h, bool linear) {
    return (us_gpu_tex_t){.ram = b, .stride_px = SIDE, .log2_w = 8u, .log2_h = (uint8_t)log2_h, .linear = linear};
}

static void sprite(const us_gpu_rect_t *r, const us_gpu_rect_t *uv) {
    us_gpu_sprite(r, uv);
}

// ---- a VRAM copy right after a draw, sampled through TEXSYNC (LR-10, LR-15) ----------------------------

static void draw_copy(void *arg) {
    (void)arg;
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const us_gpu_surface_t snap = {.offset = us_vram_alloc(US_VRAM_SNAP).offset, .stride_px = STRIDE, .w = W, .h = H};
    const us_gpu_surface_t band = {
        .offset = us_vram_alloc(US_VRAM_BLUR_BAND_A).offset, .stride_px = STRIDE, .w = W, .h = 64u};
    us_gpu_fill(&(us_gpu_rect_t){0, 0, (int16_t)W, (int16_t)H}, 0xFF000000u);
    us_gpu_target(&snap);
    us_gpu_tex_t t = tex8888(&s.rgba, 8u, false);
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    const us_gpu_rect_t r = {0, 0, 256, 64};
    sprite(&r, &r);
    us_gpu_target(&back);
    us_gpu_copy(&snap, &r, &band, 0u, 0u);
    const us_gpu_tex_t bt = {.offset = band.offset, .stride_px = STRIDE, .log2_w = 9u, .log2_h = 6u};
    us_gpu_tex_bind(&bt, US_GPU_ORIGIN_VRAM_COPY);
    sprite(&r, &r);
}

static uint32_t want_copy(uint32_t x, uint32_t y) {
    return noise_at(x, y);
}

// ---- dither off: a blended draw equals the blend formula on every pixel (INV-GPU-3) --------------------

static void draw_dither(void *arg) {
    (void)arg;
    hw_image_draw(HW_IMG_GRADIENT);
    const us_gpu_blend_t b = {US_GPU_BLEND_ADD, US_GPU_FACTOR_FIX, US_GPU_FACTOR_FIX, 0x00606060u, 0x009F9F9Fu};
    us_gpu_blend(&b);
    hw_image_draw(HW_IMG_NOISE);
    us_gpu_blend(NULL);
}

static uint32_t want_dither(uint32_t x, uint32_t y) {
    const uint32_t n = hw_image_px(HW_IMG_NOISE, x, y);
    const uint32_t g = hw_image_px(HW_IMG_GRADIENT, x, y);
    uint32_t out = 0;
    for (uint32_t k = 0; k < 3u; k++) {
        const uint32_t v = hw_mul(hw_ch(n, k), 0x60u) + hw_mul(hw_ch(g, k), 0x9Fu);
        out |= (v > 255u ? 255u : v) << (8u * k);
    }
    return out;
}

// ---- the 16-bit alias from a swizzled RAM T8 tile, its palette in list memory (LR-15) ------------------

static void draw_alias(void *arg) {
    (void)arg;
    const us_gpu_surface_t back = us_gpu_back_buffer();
    hw_image_draw(HW_IMG_GRADIENT);
    us_gpu_target_alias16(&back);
    uint16_t *pal = us_gpu_list_memory(sizeof s.pal16);
    memcpy(pal, s.pal16, sizeof s.pal16);
    us_gpu_clut(pal, US_GPU_CLUT_5650, US_GPU_CLUT_ENTRIES, 0u);
    const us_gpu_tex_t t = {
        .ram = &s.t8, .stride_px = SIDE, .log2_w = 8u, .log2_h = 8u, .format = US_GPU_FORMAT_T8, .swizzled = true};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    const us_gpu_rect_t r = {0, 0, 256, 256};
    sprite(&r, &r);
    us_gpu_target(&back);
}

static uint32_t want_alias(uint32_t x, uint32_t y) {
    return (uint32_t)s.pal16[t8_at(2u * x, y)] | (uint32_t)s.pal16[t8_at(2u * x + 1u, y)] << 16;
}

// ---- T4: the nibble order, the 16-entry palette load and its mask (LR-21) ------------------------------

static void draw_t4(void *arg) {
    (void)arg;
    uint32_t *pal = us_gpu_list_memory(sizeof s.pal4);
    memcpy(pal, s.pal4, sizeof s.pal4);
    us_gpu_clut(pal, US_GPU_CLUT_8888, US_GPU_CLUT_ENTRIES_T4, 0u);
    const us_gpu_tex_t t = {.ram = &s.t4, .stride_px = SIDE, .log2_w = 8u, .log2_h = 6u, .format = US_GPU_FORMAT_T4};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    const us_gpu_rect_t r = {0, 0, 256, 64};
    sprite(&r, &r);
}

static uint32_t want_t4(uint32_t x, uint32_t y) {
    const uint8_t *q = s.t4.ptr;
    const uint32_t b = q[y * (SIDE / 2u) + x / 2u];
    return s.pal4[(x % 2u) != 0u ? b >> 4 : b & 15u];
}

// ---- the texel modulation of colour and alpha (LR-15, LR-21) -------------------------------------------

static const uint32_t k_mod[5] = {0x00u, 0x40u, 0x80u, 0xC0u, 0xFFu};

static void draw_modulate(void *arg) {
    (void)arg;
    us_gpu_fill(&(us_gpu_rect_t){0, 0, 256, 80}, 0xFF000000u);
    us_gpu_tex_t t = tex8888(&s.ramp, 3u, false);
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    for (uint32_t i = 0; i < 5u; i++) {
        us_gpu_modulate(k_mod[i] * 0x01010101u);
        const us_gpu_rect_t r = {0, (int16_t)(8u * i), 256, (int16_t)(8u * i + 8u)};
        const us_gpu_rect_t uv = {0, 0, 256, 8};
        sprite(&r, &uv);
    }
    t = tex8888(&s.aramp, 3u, false);
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    const us_gpu_blend_t b = {US_GPU_BLEND_ADD, US_GPU_FACTOR_SRC_ALPHA, US_GPU_FACTOR_ONE_MINUS_SRC_ALPHA, 0u, 0u};
    us_gpu_blend(&b);
    for (uint32_t i = 0; i < 5u; i++) {
        us_gpu_modulate(k_mod[i] << 24 | 0x00FFFFFFu);
        const us_gpu_rect_t r = {0, (int16_t)(40u + 8u * i), 256, (int16_t)(48u + 8u * i)};
        const us_gpu_rect_t uv = {0, 0, 256, 8};
        sprite(&r, &uv);
    }
    us_gpu_blend(NULL);
    us_gpu_modulate(0xFFFFFFFFu);
}

const char *const hw_formula_name[HW_FORMULAS] = {"ppsspp", "blend_product", "rounded", "floored"};

uint32_t hw_formula(uint32_t f, uint32_t t, uint32_t c) {
    switch (f) {
    case 0:
        return t * (c + 1u) >> 8; // PPSSPP's software renderer
    case 1:
        return hw_mul(t, c); // the blend product
    case 2:
        return (t * c + 127u) / 255u; // rounded
    default:
        return t * c / 255u; // floored
    }
}

static void modulate_probe(void) {
    (void)hw_ge_us(draw_modulate, NULL);
    const uint32_t *fb = hw_frame_px();
    char k[64];
    for (uint32_t part = 0; part < 2u; part++) {
        uint32_t match = 4u;
        for (uint32_t f = 0; f < 4u; f++) {
            uint32_t bad = 0;
            for (uint32_t i = 0; i < 5u; i++) {
                for (uint32_t x = 0; x < SIDE; x++) {
                    const uint32_t got = hw_ch(fb[(40u * part + 8u * i + 4u) * STRIDE + x], 0);
                    // part 1: the white texel's colour (255) times the modulated alpha, through the blend product
                    const uint32_t want =
                        part == 0u ? hw_formula(f, x, k_mod[i]) : hw_mul(255u, hw_formula(f, x, k_mod[i]));
                    bad += got != want ? 1u : 0u;
                }
            }
            (void)snprintf(k, sizeof k, "reg.ge.modulate.%s.%s_bad", part == 0u ? "colour" : "alpha",
                           hw_formula_name[f]);
            hw_put_u(k, bad);
            match = bad == 0u && match == 4u ? f : match;
        }
        (void)snprintf(k, sizeof k, "reg.ge.modulate.%s.formula", part == 0u ? "colour" : "alpha");
        hw_put(k, match < 4u ? hw_formula_name[match] : "none of the four");
        (void)snprintf(k, sizeof k, "reg.ge.modulate.%s.as_ppsspp", part == 0u ? "colour" : "alpha");
        const uint32_t m = hw_measure(k, match == 0u ? 1u : 0u);
        hw_verdict(k, m == 1u,
                   "the PSP's modulation is not PPSSPP's t (c + 1) >> 8 (fx's and text's models assume it)");
    }
}

// ---- half-texel taps by a moved quad, and nearest sampling at the pixel centre (LR-15, LR-22) ----------

static void draw_taps(void *arg) {
    (void)arg;
    us_gpu_fill(&(us_gpu_rect_t){0, 0, 272, 96}, 0xFF000000u);
    us_gpu_tex_t t = tex8888(&s.rgba, 8u, true);
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    const us_gpu_quad_t half = {8, 0, 256 * 16 + 8, 64 * 16, 0, 0, 256 * 16, 64 * 16};
    us_gpu_sprite_fine(&half, 0u);
    t.linear = false;
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    const us_gpu_quad_t near1 = {0, 64 * 16, 256 * 16, 80 * 16, 1, 0, 256 * 16 + 1, 16 * 16};
    us_gpu_sprite_fine(&near1, 0u);
    const us_gpu_quad_t near9 = {0, 80 * 16, 256 * 16, 96 * 16, 9, 0, 256 * 16 + 9, 16 * 16};
    us_gpu_sprite_fine(&near9, 0u);
}

static uint32_t want_half(uint32_t x, uint32_t y) {
    const uint32_t a = noise_at(x - 1u, y);
    const uint32_t b = noise_at(x, y);
    uint32_t out = 0;
    for (uint32_t k = 0; k < 3u; k++) {
        out |= ((hw_ch(a, k) + hw_ch(b, k)) / 2u) << (8u * k);
    }
    return out;
}

static uint32_t want_near(uint32_t x, uint32_t y) {
    return y < 80u ? noise_at(x, y - 64u) : noise_at(x + 1u < SIDE ? x + 1u : SIDE - 1u, y - 80u);
}

// ---- the blur's half-texel tap from a VRAM band, in its pieces (Check 3 item 1) -----------------------
// fx_blur.c's taps sample a blur band half a texel between two texels; on the PSP a bilinear sample of a sprite whose
// width times height is not a power of two lands a hair below its coordinate (Check 3 item 1, in the run where the
// half-texel probe above passed on its 256 x 64 sprite), so fx draws its bilinear pieces 64 px wide with the band's
// rows as 64 and 4. The tap drawn that way must average its two texels; drawn as item 1 measured it (the same strips
// over the band's rows whole) its bad pixels are recorded beside the verdict: the two differ in the rows alone.

#define TAP_ROWS  US_BUDGET_RENDER_BLUR_BAND_ROWS
#define SUB       US_GPU_SUB
#define TAP_OLD_Y 100u // the rows of the earlier geometry's tap on the screen

// The half-texel tap over the screen's rows [y, y + TAP_ROWS) from the band bound: pieces `piece_w` px wide from
// half a pixel on, the band's rows as 64 and 4 (`split`) or whole.
static void band_tap(uint32_t y, uint32_t piece_w, bool split) {
    for (uint32_t r = 0; r < TAP_ROWS;) {
        const uint32_t rows = !split ? TAP_ROWS : (TAP_ROWS - r >= 64u ? 64u : TAP_ROWS - r);
        for (uint32_t x = 0; x < SIDE; x += piece_w) {
            const us_gpu_quad_t q = {.x0 = (int32_t)x * SUB + SUB / 2,
                                     .y0 = (int32_t)(y + r) * SUB,
                                     .x1 = (int32_t)(x + piece_w) * SUB + SUB / 2,
                                     .y1 = (int32_t)(y + r + rows) * SUB,
                                     .u0 = (int32_t)x * SUB,
                                     .v0 = (int32_t)r * SUB,
                                     .u1 = (int32_t)(x + piece_w) * SUB,
                                     .v1 = (int32_t)(r + rows) * SUB};
            us_gpu_sprite_fine(&q, 0u);
        }
        r += rows;
    }
}

static void draw_band_tap(void *arg) {
    (void)arg;
    us_gpu_fill(&(us_gpu_rect_t){0, 0, (int16_t)W, (int16_t)H}, 0xFF000000u);
    const us_gpu_surface_t band = {
        .offset = us_vram_alloc(US_VRAM_BLUR_BAND_A).offset, .stride_px = STRIDE, .w = SIDE, .h = TAP_ROWS};
    us_gpu_target(&band);
    const us_gpu_tex_t t = tex8888(&s.rgba, 8u, false);
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    const us_gpu_rect_t r = {0, 0, (int16_t)SIDE, (int16_t)TAP_ROWS};
    sprite(&r, &r);
    const us_gpu_surface_t back = us_gpu_back_buffer();
    us_gpu_target(&back);
    const us_gpu_tex_t bt = {.offset = band.offset, .stride_px = STRIDE, .log2_w = 9u, .log2_h = 7u, .linear = true};
    us_gpu_tex_bind(&bt, US_GPU_ORIGIN_VRAM_TARGET);
    band_tap(0u, 64u, true);
    band_tap(TAP_OLD_Y, 64u, false);
}

static uint32_t want_band_tap(uint32_t x, uint32_t y) {
    const uint32_t row = y >= TAP_OLD_Y ? y - TAP_OLD_Y : y;
    const uint32_t a = noise_at(x - 1u, row);
    const uint32_t b = noise_at(x, row);
    uint32_t out = 0;
    for (uint32_t k = 0; k < 3u; k++) {
        out |= ((hw_ch(a, k) + hw_ch(b, k)) / 2u) << (8u * k);
    }
    return out;
}

static void band_tap_probe(void) {
    hw_probe("half_texel_band", draw_band_tap, want_band_tap, &(us_gpu_rect_t){1, 0, (int16_t)SIDE, (int16_t)TAP_ROWS},
             false, 1u, "the blur's half-texel tap from a VRAM band, in its pieces, did not average its two texels");
    uint32_t diff = 0;
    const us_gpu_rect_t old = {1, (int16_t)TAP_OLD_Y, (int16_t)SIDE, (int16_t)(TAP_OLD_Y + TAP_ROWS)};
    hw_put_u("reg.ge.half_texel_band.strips64_bad_px", compare(hw_frame_px(), &old, want_band_tap, false, &diff));
    hw_put_u("reg.ge.half_texel_band.strips64_max_diff", diff);
}

// ---- the band sub-surface's scissor (LR-22): a fill past the band's rows stays inside them ------------

#define BAND_Y 100u
#define BAND_H 34u

static void draw_scissor(void *arg) {
    (void)arg;
    const us_gpu_surface_t back = us_gpu_back_buffer();
    hw_image_draw(HW_IMG_GRADIENT);
    const us_gpu_surface_t band = {
        .offset = back.offset + BAND_Y * STRIDE * 4u, .stride_px = STRIDE, .w = W, .h = BAND_H};
    us_gpu_target(&band);
    us_gpu_fill(&(us_gpu_rect_t){0, 0, (int16_t)W, (int16_t)(BAND_H + 40u)}, 0xFFFFFFFFu);
    us_gpu_target(&back);
}

static uint32_t want_scissor(uint32_t x, uint32_t y) {
    return y >= BAND_Y && y < BAND_Y + BAND_H ? 0x00FFFFFFu : hw_image_px(HW_IMG_GRADIENT, x, y);
}

// ---- the luminance tint within 4 LSB of A-17 (LR-22), banded (exact passes on any GE) ------------------

typedef struct luma_t {
    uint32_t colour;
    uint32_t level;
} luma_t;
static luma_t s_luma;

static void draw_luma(void *arg) {
    (void)arg;
    hw_image_draw(HW_IMG_NOISE);
    us_fx_filter(US_FILTER_LUMA, s_luma.colour, s_luma.level, US_VRAM_FILTER_BANDED);
}

static uint32_t want_luma(uint32_t x, uint32_t y) {
    const uint32_t p = hw_image_px(HW_IMG_NOISE, x, y);
    const uint32_t l = (77u * hw_ch(p, 0) + 151u * hw_ch(p, 1) + 28u * hw_ch(p, 2)) / 512u;
    const uint32_t lv = s_luma.level;
    const uint32_t t = (l + 1u) * lv < 32767u ? (l + 1u) * lv : 32767u;
    uint32_t out = 0;
    for (uint32_t k = 0; k < 3u; k++) {
        const uint32_t v = hw_ch(p, k) * (256u - lv) / 256u + 2u * (t * hw_ch(s_luma.colour, k) / 65536u);
        out |= (v > 255u ? 255u : v) << (8u * k);
    }
    return out;
}

// ---- block reuse after the GE's fence: a block rewritten after its list completed is sampled anew -------

static void draw_block(void *arg) {
    (void)arg;
    const us_gpu_tex_t t = {.ram = &s.block, .stride_px = 128u, .log2_w = 7u, .log2_h = 7u};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    const us_gpu_rect_t r = {0, 0, 128, 128};
    sprite(&r, &r);
}

static uint32_t s_block_seed;
static uint32_t want_block(uint32_t x, uint32_t y) {
    return (x * 0x010203u + y * 0x030201u) ^ s_block_seed;
}

static void block_fill(uint32_t seed) {
    s_block_seed = seed;
    uint32_t *p = s.block.ptr;
    for (uint32_t y = 0; y < 128u; y++) {
        for (uint32_t x = 0; x < 128u; x++) {
            p[y * 128u + x] = want_block(x, y) | 0xFF000000u;
        }
    }
    us_sys_dma_to_device(&s.block, 0, s.block.bytes);
}

// ---- the probes ----------------------------------------------------------------------------------------

void hw_probe(const char *name, hw_draw_t draw, hw_model_t want, const us_gpu_rect_t *r, bool alpha, uint32_t tolerance,
              const char *why) {
    char st[48];
    (void)snprintf(st, sizeof st, "reg ge %s", name);
    hw_stage(st);
    (void)hw_ge_us(draw, NULL);
    uint32_t diff = 0;
    const uint32_t bad = compare(hw_frame_px(), r, want, alpha, &diff);
    verdict(name, bad, diff, tolerance, why);
}

void hw_reg_ge(void) {
    hw_images_make();
    make();
    hw_probe("copy_texsync", draw_copy, want_copy, &(us_gpu_rect_t){0, 0, 256, 64}, false, 0u,
             "a texture copied by the GE right after the draw was not sampled whole (TEXSYNC)");
    hw_probe("dither_off", draw_dither, want_dither, &(us_gpu_rect_t){0, 0, (int16_t)W, (int16_t)H}, false, 0u,
             "a blended draw differs from the blend formula: dithering, or another product");
    hw_probe("alias_alpha", draw_alias, want_alias, &(us_gpu_rect_t){0, 0, 128, 256}, true, 0u,
             "the 16-bit alias from a swizzled T8 tile did not write the palette's bytes");
    hw_probe("t4_palette16", draw_t4, want_t4, &(us_gpu_rect_t){0, 0, 256, 64}, false, 0u,
             "a T4 texel did not take its 16-entry palette's colour (nibble order, load or mask)");
    hw_stage("reg ge modulate");
    modulate_probe();
    hw_probe("half_texel", draw_taps, want_half, &(us_gpu_rect_t){1, 0, 256, 64}, false, 1u,
             "a quad moved by half a pixel did not average its two texels within 1 LSB");
    hw_probe("nearest_centre", draw_taps, want_near, &(us_gpu_rect_t){0, 64, 256, 96}, false, 0u,
             "nearest sampling did not take the texel under the pixel's centre");
    band_tap_probe();
    hw_probe("scissor_band", draw_scissor, want_scissor, &(us_gpu_rect_t){0, 0, (int16_t)W, (int16_t)H}, false, 0u,
             "a draw into a band's sub-surface reached outside its rows");
    static const luma_t k_luma[3] = {{0x00FFFFFFu, US_FX_LEVEL_FULL}, {0x00E6E6E6u, 120u}, {0x000000FFu, 200u}};
    for (uint32_t i = 0; i < 3u; i++) {
        s_luma = k_luma[i];
        char name[16];
        (void)snprintf(name, sizeof name, "luma%lu", (unsigned long)i);
        hw_probe(name, draw_luma, want_luma, &(us_gpu_rect_t){0, 0, (int16_t)W, (int16_t)H}, false, 4u,
                 "the banded luminance tint is more than 4 LSB from A-17's formula");
    }
    block_fill(0x00A5A5A5u);
    hw_probe("block_first", draw_block, want_block, &(us_gpu_rect_t){0, 0, 128, 128}, false, 0u,
             "the block's first content was not sampled");
    block_fill(0x005A3C1Eu); // rewritten after the fence of the list that sampled it
    hw_probe("block_reuse", draw_block, want_block, &(us_gpu_rect_t){0, 0, 128, 128}, false, 0u,
             "a block rewritten after its list's fence was sampled stale");
}
