// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The fx smoke's blur cases (render.md section 7): every width path on noise, compared with the model of the
// draws on every pixel; and the distance of the result from the exact box of analysis note A-3 (the row's
// edge pixels repeated), within render.md's error: up to 7 at most 3 LSB on any content
// [s:cost-model:blur.narrow_error_lsb_max=3]; from 9, on a full-contrast edge at most full scale x f / (2w)
// [s:cost-model:blur.wide_error_lsb_max=32], plus the GE's rounding, which render.md does not count (every
// halving's sample rounds down by at most 1/2, every box product and the upsampling's sample by less than 1, and
// the 8-bit weights by at most 1); on a smooth gradient the rounding alone.

#include <stdio.h>

#include "fx/fx.h"
#include "gen/us_cost.h"
#include "smoke.h"

#define W MODEL_W
#define H MODEL_H

// The narrow path's error bound against the exact box.
#define NARROW_LSB_MAX US_COST_BLUR_NARROW_ERROR_LSB_MAX

static model_img_t s_box;

static uint32_t factor(uint32_t w) {
    uint32_t f = 1u;
    while (2u * f <= w / US_COST_BLUR_WIDE_FACTOR_DEN) {
        f *= 2u;
    }
    return f;
}

// The rounding the wide path may add, in LSB: log2(f) halvings at 1/2, the reduced box's 2m + 1 products, the
// upsampling's sample and the weights at 1 each.
static uint32_t rounding_lsb(uint32_t w) {
    const uint32_t f = factor(w);
    uint32_t halvings = 0;
    while ((1u << halvings) < f) {
        halvings++;
    }
    const uint32_t m = (w + f - 1u) / (2u * f);
    return (halvings + 1u) / 2u + (2u * m + 1u) + 2u;
}

// The exact box of content c into s_box.
static void exact_box(smoke_content_t c, uint32_t w) {
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            s_box.px[y][x] = model_box_exact(smoke_img(c), w, x, y);
        }
    }
}

static void blur_frame(smoke_content_t c, uint32_t w, int32_t shift) {
    smoke_begin(false);
    smoke_draw(c);
    us_fx_blur(w, shift);
    smoke_end();
}

// The model of width w under factor shift `shift` on noise into the smoke's wanted image.
static model_img_t *blur_want(uint32_t w, int32_t shift) {
    model_img_t *want = smoke_want();
    const uint32_t f = model_blur_factor(w, shift);
    if (f == 1u) {
        model_blur_narrow(smoke_img(CONTENT_SCENE), w, want);
    } else {
        model_blur_wide(smoke_img(CONTENT_SCENE), w, f, want);
    }
    return want;
}

// Width w on noise: the model's pixels exactly, and the distance from the exact box (narrow: within its bound).
static void blur_model(uint32_t w) {
    char k[64];
    blur_frame(CONTENT_SCENE, w, 0);
    model_img_t *want = blur_want(w, 0);
    const uint32_t bad = smoke_bad(want, false);
    (void)snprintf(k, sizeof k, "fx.blur.w%u.bad", (unsigned)w);
    smoke_put_u(k, bad);
    (void)snprintf(k, sizeof k, "fx.blur.w%u", (unsigned)w);
    smoke_verdict(k, bad == 0u);
    exact_box(CONTENT_SCENE, w);
    const uint32_t diff = smoke_max_diff(&s_box);
    (void)snprintf(k, sizeof k, "fx.blur.w%u.box_lsb", (unsigned)w);
    smoke_put_u(k, diff);
    if (w <= US_COST_BLUR_NARROW_TO_W) {
        (void)snprintf(k, sizeof k, "fx.blur.w%u.box", (unsigned)w);
        smoke_verdict(k, diff <= NARROW_LSB_MAX);
    }
}

// Width w (from 9) on the edges and the gradient: the distance from the exact box within the design's bound.
static void blur_bound(uint32_t w) {
    char k[64];
    const uint32_t f = factor(w);
    const uint32_t edge_max = (255u * f + 2u * w - 1u) / (2u * w) + rounding_lsb(w);
    blur_frame(CONTENT_EDGE, w, 0);
    exact_box(CONTENT_EDGE, w);
    const uint32_t edge = smoke_max_diff(&s_box);
    (void)snprintf(k, sizeof k, "fx.blur.w%u.edge_lsb", (unsigned)w);
    smoke_put_u(k, edge);
    (void)snprintf(k, sizeof k, "fx.blur.w%u.edge", (unsigned)w);
    smoke_verdict(k, edge <= edge_max);
    blur_frame(CONTENT_GRAD, w, 0);
    exact_box(CONTENT_GRAD, w);
    const uint32_t grad = smoke_max_diff(&s_box);
    (void)snprintf(k, sizeof k, "fx.blur.w%u.gradient_lsb", (unsigned)w);
    smoke_put_u(k, grad);
    (void)snprintf(k, sizeof k, "fx.blur.w%u.gradient", (unsigned)w);
    smoke_verdict(k, grad <= rounding_lsb(w));
}

// BLUR's factor_shift (render.md section 7) on noise, `name` its verdict: the model's pixels exactly at the shifted
// factor (a narrow width with one: the wide path at f = 2; a halved factor: the narrow path from 9, a smaller wide
// reduction above).
static void blur_shift(uint32_t w, int32_t shift, const char *name) {
    char k[64];
    blur_frame(CONTENT_SCENE, w, shift);
    const uint32_t bad = smoke_bad(blur_want(w, shift), false);
    (void)snprintf(k, sizeof k, "fx.blur.w%u.%s.bad", (unsigned)w, name);
    smoke_put_u(k, bad);
    (void)snprintf(k, sizeof k, "fx.blur.w%u.%s", (unsigned)w, name);
    smoke_verdict(k, bad == 0u);
}

void cases_blur(void) {
    static const uint32_t k_narrow[] = {3u, 5u, 7u};
    static const uint32_t k_wide[] = {9u, 31u, 75u, 193u};
    for (uint32_t i = 0; i < sizeof k_narrow / sizeof k_narrow[0]; i++) {
        blur_model(k_narrow[i]);
    }
    for (uint32_t i = 0; i < sizeof k_wide / sizeof k_wide[0]; i++) {
        blur_model(k_wide[i]);
        blur_bound(k_wide[i]);
    }
    blur_shift(5u, 1, "up");
    blur_shift(15u, -1, "down");
    blur_shift(75u, -1, "down");
}
