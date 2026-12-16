// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: analysis note A-17 section 6 (the moving transitions; observed, no code); PPSSPP's sampling as
// model.h states it, nearest sampling taking the texel under the coordinate floored to sixteenths.
// The fx smoke's moving transitions: the slide, the zoom about a pixel's centre and the mosaic dissolve, each drawn
// by fx over the scene with SNAP holding the old one, compared on every pixel with the model of fx.h's statement;
// the mosaic also reports how many pixels differ from A-17's ideal block (the one whose corner its centre lies past).

#include <stdbool.h>
#include <stdio.h>

#include "fx/fx.h"
#include "smoke.h"

#define W MODEL_W
#define H MODEL_H
// A source pixel at canvas scale, in sixteenths of a screen pixel (3/8 x 16).
#define SRC_PX 6

static void verdict_exact(const char *name, uint32_t bad) {
    char k[64];
    (void)snprintf(k, sizeof k, "fx.%s.bad", name);
    smoke_put_u(k, bad);
    (void)snprintf(k, sizeof k, "fx.%s", name);
    smoke_verdict(k, bad == 0u);
}

static int32_t floor_div(int64_t a, int64_t d) {
    return (int32_t)(a >= 0 ? a / d : -((-a + d - 1) / d));
}

static int32_t round_div(int64_t a, int64_t d) {
    return (int32_t)(a >= 0 ? (a + d / 2) / d : -((-a + d / 2) / d));
}

static uint32_t clampu(int32_t v, uint32_t n) {
    return v < 0 ? 0u : ((uint32_t)v >= n ? n - 1u : (uint32_t)v);
}

// ---- the slide and the zoom ------------------------------------------------------------------------------

// A-17 section 6.2: SNAP pushed right by k; left of it the scene as the caller drew it.
static void slide(void) {
    const uint32_t k = 100u;
    smoke_begin(true);
    smoke_draw(CONTENT_SCENE);
    us_fx_slide(k);
    smoke_end();
    model_img_t *want = smoke_want();
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            want->px[y][x] = x >= k ? smoke_img(CONTENT_OLD)->px[y][x - k] : smoke_img(CONTENT_SCENE)->px[y][x];
        }
    }
    verdict_exact("move.slide", smoke_bad(want, false));
}

// A-17 section 6.3: screen point x shows SNAP at c + (x - c) / s, the screen's edges' coordinates rounded to
// sixteenths, sampled bilinearly (scale one: a copy). Exact at scales whose step is a whole number of sixteenths'
// fractions the stand-in's float interpolation keeps (`bound` 0); at any other scale the stand-in's per-pixel
// coordinate may round a sixteenth the other way, `bound` LSB on the noise content.
static void zoom(const char *name, int32_t cx, int32_t cy, uint32_t scale, uint32_t bound) {
    smoke_begin(true);
    smoke_draw(CONTENT_SCENE);
    us_fx_zoom(cx, cy, scale);
    smoke_end();
    const int32_t w = (int32_t)W * 16;
    const int32_t h = (int32_t)H * 16;
    const int32_t u0 = cx + round_div(((int64_t)0 - cx) * 65536, scale);
    const int32_t u1 = cx + round_div(((int64_t)w - cx) * 65536, scale);
    const int32_t v0 = cy + round_div(((int64_t)0 - cy) * 65536, scale);
    const int32_t v1 = cy + round_div(((int64_t)h - cy) * 65536, scale);
    const model_tex_t old = {.px = &smoke_img(CONTENT_OLD)->px[0][0], .w = W, .h = H, .stride = W};
    model_img_t *want = smoke_want();
    for (uint32_t y = 0; y < H; y++) {
        const int32_t v = model_coord((int32_t)y, 0, h, v0, v1);
        for (uint32_t x = 0; x < W; x++) {
            want->px[y][x] = model_bilinear(&old, model_coord((int32_t)x, 0, w, u0, u1), v);
        }
    }
    char k[64];
    (void)snprintf(k, sizeof k, "fx.%s.bad", name);
    smoke_put_u(k, smoke_bad(want, false));
    (void)snprintf(k, sizeof k, "fx.%s.max_diff", name);
    const uint32_t d = smoke_max_diff(want);
    smoke_put_u(k, d);
    (void)snprintf(k, sizeof k, "fx.%s", name);
    smoke_verdict(k, d <= bound);
}

// ---- the mosaic dissolve ------------------------------------------------------------------------------------

// One side of a band's grid: blocks of n from o (sixteenths), the band's first block and their count.
typedef struct axis_t {
    int32_t o;
    int32_t n;
    int32_t first;
    int32_t count;
} axis_t;

static axis_t axis(int32_t o, int32_t n, uint32_t p0, uint32_t p1) {
    const int32_t first = floor_div((int64_t)p0 * 16 + 8 - o, n);
    const int32_t last = floor_div((int64_t)(p1 - 1u) * 16 + 8 - o, n);
    return (axis_t){.o = o, .n = n, .first = first, .count = last - first + 1};
}

// The source pixel reduced pixel j samples: one sixteenth (one and a half for odd n) past its block's corner,
// sampled nearest at the reduction's quad.
static uint32_t reduced_src(const axis_t *a, int32_t j, uint32_t size) {
    const int32_t u0 = a->o + a->first * a->n + 1 - a->n / 2;
    const int32_t u = model_coord(j, 0, a->count * 16, u0, u0 + a->count * a->n);
    return clampu(u >> 4, size);
}

// The reduced pixel screen pixel p takes: its block, from the band's first (the upscale draws whole blocks with
// whole texture coordinates, so a pixel takes the block its centre lies in); with `tie`, the block before when the
// centre lies exactly on a block's edge (where the interpolation's float rounding decides). *tied tells whether it
// does.
static int32_t upscaled(const axis_t *a, uint32_t p, bool tie, bool *tied) {
    const int64_t c = (int64_t)p * 16 + 8 - a->o;
    const bool edge = ((c % a->n) + a->n) % a->n == 0;
    *tied = *tied || edge;
    return floor_div(c, a->n) - a->first - (tie && edge ? 1 : 0);
}

// A picture's mosaic at pixel (x, y) of band [y0, y1), blocks of n from (0, 0); bit 0 of `tie` the horizontal tie
// choice, bit 1 the vertical (upscaled's).
static uint32_t mosaic_px(const model_img_t *pic, int32_t n, uint32_t x, uint32_t y, uint32_t y0, uint32_t y1,
                          uint32_t tie, bool *tied) {
    const axis_t ax = axis(0, n, 0u, W);
    const axis_t ay = axis(0, n, y0, y1);
    const int32_t i = upscaled(&ay, y, (tie & 2u) != 0u, tied);
    const int32_t j = upscaled(&ax, x, (tie & 1u) != 0u, tied);
    return pic->px[reduced_src(&ay, i, H)][reduced_src(&ax, j, W)];
}

// A-17's ideal block colour: the pixel under the corner of the block whose grid cell holds the pixel's centre.
static uint32_t ideal_px(const model_img_t *pic, int32_t n, uint32_t x, uint32_t y) {
    const int32_t bx = floor_div((int64_t)x * 16 + 8, n);
    const int32_t by = floor_div((int64_t)y * 16 + 8, n);
    return pic->px[clampu(floor_div((int64_t)by * n, 16), H)][clampu(floor_div((int64_t)bx * n, 16), W)];
}

// A mosaic frame at level L with A-17's blocks (257 - L and L + 1 source pixels) from the screen's origin, against
// fx.h's statement: a pixel is off when it matches neither block at a centre exactly on a block's edge (counted as
// .ties) nor its block elsewhere; the pixels whose block colour differs from A-17's ideal are reported.
static void mosaic(const char *name, uint32_t level) {
    const int32_t n_old = (int32_t)(257u - level) * SRC_PX;
    const int32_t n_new = (int32_t)(level + 1u) * SRC_PX;
    smoke_begin(true);
    smoke_draw(CONTENT_SCENE);
    const us_fx_mosaic_t m = {
        .level = level, .old_block = (uint32_t)n_old, .new_block = (uint32_t)n_new, .ox = 0, .oy = 0};
    us_fx_mosaic(&m);
    smoke_end();
    const model_img_t *old = smoke_img(CONTENT_OLD);
    const model_img_t *scene = smoke_img(CONTENT_SCENE);
    const uint32_t *fb = smoke_frame();
    const bool old_mosaic = n_old > 16;
    const bool new_shown = level < US_FX_LEVEL_FULL;
    const bool new_mosaic = new_shown && n_new > 16;
    const uint32_t a_new = model_weight_factor(256u - level);
    const uint32_t a_old = model_weight_factor(level);
    uint32_t off = 0;
    uint32_t bad = 0;
    uint32_t ties = 0;
    for (uint32_t y1 = H; y1 > 0u;) {
        const uint32_t y0 = y1 > 64u ? y1 - 64u : 0u;
        for (uint32_t y = y0; y < y1; y++) {
            for (uint32_t x = 0; x < W; x++) {
                bool tied = false;
                bool match = false;
                for (uint32_t k = 0; k < 16u && !match; k++) {
                    const uint32_t tie_old = k & 3u;
                    const uint32_t tie_new = k >> 2;
                    const uint32_t o = old_mosaic ? mosaic_px(old, n_old, x, y, y0, y1, tie_old, &tied) : old->px[y][x];
                    uint32_t out = o;
                    if (new_mosaic) {
                        const uint32_t n = mosaic_px(scene, n_new, x, y, y0, y1, tie_new, &tied);
                        out = model_blend(n, a_new, o, 255u - a_new, false);
                    } else if (new_shown) {
                        out = model_blend(o, a_old, scene->px[y][x], 255u - a_old, false);
                    }
                    match = ((fb[y * 512u + x] ^ out) & 0x00FFFFFFu) == 0u;
                    if (k == 0u) {
                        bool unused = false;
                        const uint32_t io = old_mosaic ? ideal_px(old, n_old, x, y) : old->px[y][x];
                        const uint32_t in = new_mosaic ? ideal_px(scene, n_new, x, y) : scene->px[y][x];
                        const uint32_t mo = old_mosaic ? mosaic_px(old, n_old, x, y, y0, y1, 0u, &unused) : io;
                        const uint32_t mn = new_mosaic ? mosaic_px(scene, n_new, x, y, y0, y1, 0u, &unused) : in;
                        off += io != mo || in != mn ? 1u : 0u;
                    }
                    if (!tied) {
                        break;
                    }
                }
                ties += tied ? 1u : 0u;
                bad += match ? 0u : 1u;
            }
        }
        y1 = y0;
    }
    char k[64];
    (void)snprintf(k, sizeof k, "fx.%s.a17_off", name);
    smoke_put_u(k, off);
    (void)snprintf(k, sizeof k, "fx.%s.ties", name);
    smoke_put_u(k, ties);
    verdict_exact(name, bad);
}

void cases_move(void) {
    slide();
    zoom("move.zoom", 240 * 16 + 8, 136 * 16 + 8, 222822u, 16u); // scale 3.4 about a pixel's centre
    zoom("move.zoom_four", 240 * 16 + 8, 136 * 16 + 8, 4u * 65536u, 0u);
    zoom("move.zoom_one", 3843, 2883, 65536u, 0u);
    mosaic("move.mosaic_start", 256u);
    mosaic("move.mosaic_early", 230u);
    mosaic("move.mosaic_mid", 128u);
    mosaic("move.mosaic_late", 1u);
}
