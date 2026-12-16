// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The fx smoke's cases but the blur's (blur.c) and the moves' (moves.c): the rule alpha and the composites, the
// colour filter's kinds, the magnify and hard light, each drawn by fx in one frame and compared on every pixel with
// the model or with A-17's result within the pass's stated bound.

#include <stdio.h>

#include "fx/fx.h"
#include "gen/us_vram.h"
#include "smoke.h"

#define W MODEL_W
#define H MODEL_H

// Records fx.`name`.bad and the verdict fx.`name`: no pixel off.
static void exact(const char *name, uint32_t bad) {
    char k[64];
    (void)snprintf(k, sizeof k, "fx.%s.bad", name);
    smoke_put_u(k, bad);
    (void)snprintf(k, sizeof k, "fx.%s", name);
    smoke_verdict(k, bad == 0u);
}

static us_gpu_quad_t quad(int32_t x0, int32_t y0, int32_t x1, int32_t y1, int32_t u0, int32_t v0, int32_t u1,
                          int32_t v1) {
    return (us_gpu_quad_t){.x0 = x0, .y0 = y0, .x1 = x1, .y1 = y1, .u0 = u0, .v0 = v0, .u1 = u1, .v1 = v1};
}

static const model_img_t *img(smoke_content_t c) {
    return smoke_img(c);
}

// A level (0 .. US_FX_LEVEL_FULL) as the factor byte fx.h's passes blend with.
static uint32_t level8(uint32_t level) {
    return (level * 255u + 128u) / 256u;
}

// Records fx.`name`.max_diff and the verdict fx.`name`: no channel more than `bound` off A-17's result.
static void within(const char *name, const model_img_t *want, uint32_t bound) {
    char k[64];
    const uint32_t d = smoke_max_diff(want);
    (void)snprintf(k, sizeof k, "fx.%s.max_diff", name);
    smoke_put_u(k, d);
    (void)snprintf(k, sizeof k, "fx.%s", name);
    smoke_verdict(k, d <= bound);
}

// ---- the rule alpha and the composites ----------------------------------------------------------------

// The four mask tiles, each payload at its place on the screen, clipped to it.
static void draw_mask(void) {
    for (uint32_t i = 0; i < SMOKE_MASK_TILES; i++) {
        const int32_t x0 = (int32_t)((i % 2u) * 254u);
        const int32_t y0 = (int32_t)((i / 2u) * 254u);
        const int32_t x1 = x0 + 254 < (int32_t)W ? x0 + 254 : (int32_t)W;
        const int32_t y1 = y0 + 254 < (int32_t)H ? y0 + 254 : (int32_t)H;
        const us_gpu_tex_t t = smoke_mask_tile(i);
        const us_gpu_quad_t q =
            quad(x0 * 16, y0 * 16, x1 * 16, y1 * 16, 16, 16, (1 + x1 - x0) * 16, (1 + y1 - y0) * 16);
        us_fx_rule_alpha_draw(&t, US_GPU_ORIGIN_RAM, &q);
    }
}

static void rule_pass(uint32_t p, uint32_t soft) {
    us_fx_rule_alpha_begin(p, soft);
    draw_mask();
    us_fx_rule_alpha_end();
}

// The alias pass alone: every pixel's alpha and green A-17's weight of its mask level as the factor fx.h states,
// red and blue zero.
static void rule_alpha(const char *name, uint32_t p, uint32_t soft) {
    smoke_begin(false);
    smoke_draw(CONTENT_SCENE);
    rule_pass(p, soft);
    smoke_end();
    model_img_t *want = smoke_want();
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            const uint32_t a = model_weight_factor(model_rule_weight(smoke_mask(x, y), p, soft));
            want->px[y][x] = a << 24 | a << 8;
        }
    }
    exact(name, smoke_bad(want, true));
}

// Pass 1, then the new scene over the clobbered colour, then pass 6: A-17's mix old + floor((new - old) w),
// within 1 LSB.
static void composite_rule(const char *name, uint32_t p, uint32_t soft) {
    smoke_begin(true);
    rule_pass(p, soft);
    smoke_draw(CONTENT_SCENE);
    us_fx_composite_rule();
    smoke_end();
    model_img_t *want = smoke_want();
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            const uint32_t w = model_rule_weight(smoke_mask(x, y), p, soft);
            want->px[y][x] = model_mix(img(CONTENT_OLD)->px[y][x], img(CONTENT_SCENE)->px[y][x], w);
        }
    }
    within(name, want, 1u);
}

// The bytes |a - b| of channel k.
static uint32_t ch_dist(uint32_t a, uint32_t b, uint32_t k) {
    const int32_t d = (int32_t)model_ch(a, k) - (int32_t)model_ch(b, k);
    return (uint32_t)(d < 0 ? -d : d);
}

// The frame of the step before (main thread only; too large for a stack frame).
static model_img_t s_prev;

// The progress steps p0 .. p1 of a rule wipe at softness `soft`, each one frame as render draws a COMMIT_RULE frame
// (pass 1, the new scene, pass 6 over SNAP). Returns the pixels of the steps after p0 that went back towards the old
// picture beyond the GE's rounding: a channel farther from the new picture than at the step before by over 2 LSB
// (each frame lies within 1 LSB of A-17's mix, which only nears the new picture); *diff gets the largest distance of
// a channel from A-17's mix on Check 3 item 7 (d)'s grid (every 8th pixel of every 8th row).
static uint32_t wipe_steps(uint32_t soft, uint32_t p0, uint32_t p1, uint32_t *diff) {
    const model_img_t *old = img(CONTENT_OLD);
    const model_img_t *now = img(CONTENT_SCENE);
    uint32_t back = 0;
    *diff = 0;
    for (uint32_t p = p0; p <= p1; p++) {
        smoke_begin(true);
        rule_pass(p, soft);
        smoke_draw(CONTENT_SCENE);
        us_fx_composite_rule();
        smoke_end();
        const uint32_t *fb = smoke_frame();
        for (uint32_t y = 0; y < H; y++) {
            for (uint32_t x = 0; x < W; x++) {
                const uint32_t c = fb[y * US_VRAM_STRIDE_PX + x];
                bool went_back = false;
                for (uint32_t k = 0; k < 3u && p > p0; k++) {
                    went_back =
                        went_back || ch_dist(c, now->px[y][x], k) > ch_dist(s_prev.px[y][x], now->px[y][x], k) + 2u;
                }
                back += went_back ? 1u : 0u;
                if (x % 8u == 4u && y % 8u == 4u) {
                    const uint32_t want =
                        model_mix(old->px[y][x], now->px[y][x], model_rule_weight(smoke_mask(x, y), p, soft));
                    for (uint32_t k = 0; k < 3u; k++) {
                        *diff = ch_dist(c, want, k) > *diff ? ch_dist(c, want, k) : *diff;
                    }
                }
                s_prev.px[y][x] = c;
            }
        }
    }
    return back;
}

// The game's wipe (softness 0 at every rule site, A-17 section 5.3) at every progress step: no pixel goes back towards
// the old picture and each step is within 1 LSB of A-17's mix (the fifth PSP run's flicker was item 7 (d)'s banded
// softness 15); the check's seed, kept runnable: the banded softness 15 over 20 steps must show pixels going back.
static void wipe(void) {
    uint32_t diff = 0;
    const uint32_t back = wipe_steps(0u, 0u, US_FX_LEVEL_FULL, &diff);
    smoke_put_u("fx.rule.wipe.back_px", back);
    smoke_put_u("fx.rule.wipe.max_diff", diff);
    smoke_verdict("fx.rule.wipe", back == 0u && diff <= 1u);
    const uint32_t banded = wipe_steps(15u, 100u, 120u, &diff);
    smoke_put_u("fx.rule.wipe_banded_seed.back_px", banded);
    smoke_verdict("fx.rule.wipe_banded_seed", banded > 0u && diff <= 1u);
}

void cases_rule(void) {
    rule_alpha("rule.alpha", 100u, 0u);
    rule_alpha("rule.alpha_hard", 192u, 7u);
    rule_alpha("rule.alpha_banded", 150u, 9u);
    composite_rule("composite.rule", 154u, 0u);
    composite_rule("composite.rule_banded", 90u, 10u);
    wipe();
}

static void composite_fade(void) {
    const uint32_t t = 19661u;
    const uint32_t a = (t * 255u + 32768u) >> 16;
    smoke_begin(true);
    smoke_draw(CONTENT_SCENE);
    us_fx_composite_fade(t);
    smoke_end();
    model_img_t *want = smoke_want();
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            want->px[y][x] = model_blend(img(CONTENT_OLD)->px[y][x], 255u - a, img(CONTENT_SCENE)->px[y][x], a, false);
        }
    }
    exact("composite.fade", smoke_bad(want, false));
}

void cases_composite(void) {
    composite_fade();
}

// ---- the colour filter (A-17 section 4) -----------------------------------------------------------------

// One filter over the scene against A-17's result, within `bound`.
static void filter(const char *name, us_filter_t kind, uint32_t colour, uint32_t level, us_vram_filter_t branch,
                   uint32_t bound) {
    smoke_begin(false);
    smoke_draw(CONTENT_SCENE);
    us_fx_filter(kind, colour, level, branch);
    smoke_end();
    model_img_t *want = smoke_want();
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            want->px[y][x] = model_filter((uint32_t)kind, colour, level, img(CONTENT_SCENE)->px[y][x]);
        }
    }
    within(name, want, bound);
}

// Branch A in PPSSPP, which has no texture cache: each palette pass reads the pixel the previous one left, so the
// negative's per-channel maps give (f_R(R), f_G(0), f_B(0)); exact on the PSP alone (ADR-0029).
static void negative_in_place(void) {
    const uint32_t c = 0x00FFFFFFu;
    const uint32_t level = 100u;
    smoke_begin(false);
    smoke_draw(CONTENT_SCENE);
    us_fx_filter(US_FILTER_NEGATIVE, c, level, US_VRAM_FILTER_IN_PLACE);
    smoke_end();
    model_img_t *want = smoke_want();
    const uint32_t zero = model_filter(3u, c, level, 0u);
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            const uint32_t r = model_filter(3u, c, level, img(CONTENT_SCENE)->px[y][x]) & 0xFFu;
            want->px[y][x] = r | (zero & 0x00FFFF00u);
        }
    }
    exact("filter.negative_in_place", smoke_bad(want, false));
}

void cases_filter(void) {
    filter("filter.blend", US_FILTER_BLEND, 0x00336699u, 100u, US_VRAM_FILTER_BANDED, 1u);
    filter("filter.blend_full", US_FILTER_BLEND, 0x00FFFFFFu, US_FX_LEVEL_FULL, US_VRAM_FILTER_BANDED, 0u);
    filter("filter.add", US_FILTER_ADD, 0x00204080u, 180u, US_VRAM_FILTER_BANDED, 0u);
    filter("filter.negative_full", US_FILTER_NEGATIVE, 0x00FFFFFFu, US_FX_LEVEL_FULL, US_VRAM_FILTER_BANDED, 0u);
    filter("filter.xor_colour", US_FILTER_NEGATIVE, 0x009664FFu, US_FX_LEVEL_FULL, US_VRAM_FILTER_BANDED, 0u);
    filter("filter.negative_banded", US_FILTER_NEGATIVE, 0x00FFFFFFu, 100u, US_VRAM_FILTER_BANDED, 0u);
    filter("filter.luma_white", US_FILTER_LUMA, 0x00FFFFFFu, US_FX_LEVEL_FULL, US_VRAM_FILTER_BANDED, 4u);
    filter("filter.luma_grey", US_FILTER_LUMA, 0x00E6E6E6u, 120u, US_VRAM_FILTER_BANDED, 4u);
    filter("filter.luma_red", US_FILTER_LUMA, 0x000000FFu, US_FX_LEVEL_FULL, US_VRAM_FILTER_BANDED, 4u);
    negative_in_place();
}

// ---- the magnify --------------------------------------------------------------------------------------

// The rectangle [100, 220) x [60.25, 128.25), four times smaller than the screen both ways (so every sample
// falls on a sixteenth of a texel), magnified at `level`: its right edge on a pixel boundary, so the last
// column's samples reach into the pixel after it, which fx copies as the far margin.
static void magnify(const char *name, uint32_t level) {
    const us_fx_rect_t src = {.x0 = 1600, .y0 = 964, .x1 = 3520, .y1 = 2052};
    smoke_begin(false);
    smoke_draw(CONTENT_SCENE);
    us_fx_magnify(&src, level);
    smoke_end();
    // the copy fx takes: pixels [100, 221) x [60, 130), the rectangle's bounds and one more on the far sides
    const model_tex_t box = {.px = &img(CONTENT_SCENE)->px[60][100], .w = 121u, .h = 70u, .stride = W};
    const us_gpu_quad_t q =
        quad(0, 0, (int32_t)W * 16, (int32_t)H * 16, src.x0 - 1600, src.y0 - 960, src.x1 - 1600, src.y1 - 960);
    const uint32_t a = level8(level);
    model_img_t *want = smoke_want();
    for (uint32_t y = 0; y < H; y++) {
        const int32_t v = model_coord((int32_t)y, q.y0, q.y1, q.v0, q.v1);
        for (uint32_t x = 0; x < W; x++) {
            const uint32_t m = model_bilinear(&box, model_coord((int32_t)x, q.x0, q.x1, q.u0, q.u1), v);
            want->px[y][x] = a == 255u ? m : model_blend(m, a, img(CONTENT_SCENE)->px[y][x], 255u - a, false);
        }
    }
    exact(name, smoke_bad(want, false));
}

void cases_magnify(void) {
    magnify("magnify.full", US_FX_LEVEL_FULL);
    magnify("magnify.level", 150u);
}

// ---- hard light ---------------------------------------------------------------------------------------

// The two passes on pixel d: d x (1 - T_m), then T_s x (1 - d') + d', per channel, both terms modulated by a.
static uint32_t hard_light_model(uint32_t d, uint32_t tm, uint32_t ts, uint32_t a) {
    if (a != 255u) {
        tm = model_modulate(tm, a);
        ts = model_modulate(ts, a);
    }
    uint32_t out = 0;
    for (uint32_t k = 0; k < 3u; k++) {
        const uint32_t d1 = model_mul(model_ch(d, k), 255u - model_ch(tm, k));
        const uint32_t s = model_mul(model_ch(ts, k), 255u - d1) + model_mul(d1, 255u);
        out |= (s > 255u ? 255u : s) << (8u * k);
    }
    return out;
}

static void hard_light(const char *name, uint32_t level) {
    const uint32_t x0 = 200u;
    const uint32_t y0 = 100u;
    const uint32_t n = SMOKE_HL_SIDE;
    smoke_begin(false);
    smoke_draw(CONTENT_SCENE);
    const us_gpu_tex_t tm = smoke_hard_light_tex(false);
    const us_gpu_tex_t ts = smoke_hard_light_tex(true);
    const us_gpu_quad_t q = quad((int32_t)x0 * 16, (int32_t)y0 * 16, (int32_t)(x0 + n) * 16, (int32_t)(y0 + n) * 16, 0,
                                 0, (int32_t)n * 16, (int32_t)n * 16);
    us_fx_hard_light(&tm, &ts, US_GPU_ORIGIN_RAM, &q, NULL, level);
    smoke_end();
    model_img_t *want = smoke_want();
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            const uint32_t d = img(CONTENT_SCENE)->px[y][x];
            const bool in = x >= x0 && x < x0 + n && y >= y0 && y < y0 + n;
            want->px[y][x] = in ? hard_light_model(d, smoke_hard_light_texel(false, x - x0, y - y0),
                                                   smoke_hard_light_texel(true, x - x0, y - y0), level8(level))
                                : d;
        }
    }
    exact(name, smoke_bad(want, false));
}

void cases_hard_light(void) {
    hard_light("hard_light.full", US_FX_LEVEL_FULL);
    hard_light("hard_light.level", 128u);
}
