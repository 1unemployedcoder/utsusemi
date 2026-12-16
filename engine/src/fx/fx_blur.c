// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// fx's blur (ADR-0013, render.md section 7; the operator of analysis note A-3: a horizontal box, the row's edge
// pixels repeated beyond it), band by band through the two blur bands. The reduction factor f is the width's own
// (none up to 7, from 9 the largest power of two at most w / 4) shifted by BLUR's `factor_shift`. f = 1: the band
// copied into band A, then ceil(w / 2) taps back into place, each but the last sampling half a texel between two
// texel centres so that one bilinear sample averages two pixels, the last one pixel. f >= 2: the band halved
// log2(f) times over into the bands, each halving one bilinear sample of every two pixels, the last into band A; the
// reduced box (n = w / f taps, the end ones fractional) into band B; band B interpolated back into place. The edge
// pixels beyond the row are drawn into the bands as margins, so no tap reads past what the pass wrote. The GE rounds
// every blend product and bilinear sample down, so the passes keep their count low: the halvings take one sample
// each, and the products are the box's taps alone.
//
// Every sprite is drawn in strips at most PIECE_PX wide, for the GE's two rules that Check 3 item 1 measured on the
// PSP (render.md section 7):
// - the texture cache keeps the rows of a narrow strip only: the wide path's unstriped halvings and box taps cost
//   about five times their strips, the part of its cost no factor reduces;
// - a bilinear sample of a sprite whose width times height is not a power of two lands a hair below its
//   coordinate, so a sample meant on a texel centre or half-way between two takes the sixteenth below it (the
//   row above by a sixteenth, the pair by nine to seven sixteenths): that alone gives every test image's error at
//   every width. A sample on texel centres (the single taps, the box taps, the margins) is drawn nearest, exact
//   on any GE; the half-texel taps, the halvings and the interpolation back stay bilinear, in pieces PIECE_PX
//   wide and PIECE_ROWS or the band's last rows tall, the last piece of a row running on past the quad into the
//   target's scissor (the pixels past it are clipped or drawn over later).

#include <stdbool.h>
#include <stddef.h>

#include "base/us_assert.h"
#include "fx/fx.h"
#include "gen/us_budget.h"
#include "gen/us_cost.h"
#include "gen/us_vram.h"

// A width's own reduction factor is the largest power of two at most w / spec/cost-model.toml
// blur.wide_factor_den; a shifted one stays at most blur.f_max.
#define FACTOR_DEN US_COST_BLUR_WIDE_FACTOR_DEN
#define FACTOR_MAX US_COST_BLUR_F_MAX
// The taps of a reduced box at most: 2m + 1 at the smallest wide factor (2) and the widest box.
#define REDUCED_TAPS_MAX (2u * ((US_FX_BLUR_W_MAX + 1u) / 4u) + 1u)
// The widest box the narrow path draws: its margin of w / 2 edge pixels lies in band A's columns beyond the screen.
#define NARROW_W_MAX (2u * (US_VRAM_STRIDE_PX - US_VRAM_SCREEN_W) + 1u)
#define ROWS         US_BUDGET_RENDER_BLUR_BAND_ROWS
// A strip's width: Stage 0's strips from VRAM [r:bench:b1.333.sas.8888.vram.lin.w64.x1.bl1.ns_px=9.601] (fx.c's
// VRAM_STRIP_PX), within about a tenth of the narrowest [r:bench:b1.333.sas.8888.vram.lin.w32.x1.bl1.ns_px=8.617]
// and a fifth of one wide sprite's cost [r:bench:b1.333.sas.8888.vram.lin.w480.x1.bl1.ns_px=49.872]; the narrowest
// strips' pieces would overfill the display list's room beside render's heaviest frame (test_render_room).
#define PIECE_PX 64u
// A bilinear piece's rows at most: the largest power of two within a band; the band's other rows are a piece too.
#define PIECE_ROWS 64u
// The pieces of one row at most: a quad is at most a band texture's width and one pixel wide.
#define PIECES_MAX ((US_VRAM_STRIDE_PX + 1u + PIECE_PX - 1u) / PIECE_PX + 1u)

_Static_assert((PIECE_PX & (PIECE_PX - 1u)) == 0u, "pieces of power-of-two width");
_Static_assert((PIECE_ROWS & (PIECE_ROWS - 1u)) == 0u && PIECE_ROWS <= ROWS, "pieces of power-of-two rows");
_Static_assert(((ROWS - PIECE_ROWS) & (ROWS - PIECE_ROWS - 1u)) == 0u, "the band's other rows a power of two");

// A blend factor byte as a grey FIX colour.
static uint32_t grey(uint32_t f) {
    return f * 0x010101u;
}

// The tap blend: src x FIX(weight) plus, after the first tap, the target (FIX one: exact).
static void tap_blend(uint32_t weight, bool first) {
    const us_gpu_blend_t b = {.op = US_GPU_BLEND_ADD,
                              .src = US_GPU_FACTOR_FIX,
                              .dst = US_GPU_FACTOR_FIX,
                              .src_fix = grey(weight),
                              .dst_fix = first ? 0u : grey(255u)};
    us_gpu_blend(&b);
}

// Blur band `id` as a surface of w pixels at x.
static us_gpu_surface_t band(us_vram_id_t id, uint32_t x, uint32_t w) {
    return (us_gpu_surface_t){.offset = us_vram_alloc(id).offset + x * US_VRAM_PIXEL_BYTES,
                              .stride_px = US_VRAM_STRIDE_PX,
                              .w = w,
                              .h = ROWS};
}

// A band of VRAM (stride US_VRAM_STRIDE_PX, ROWS rows) at `offset` as a texture, bilinear or nearest.
static us_gpu_tex_t band_tex(uint32_t offset, bool linear) {
    return (us_gpu_tex_t){
        .offset = offset, .stride_px = US_VRAM_STRIDE_PX, .log2_w = 9u, .log2_h = 7u, .linear = linear};
}

// The back buffer's band at row y as a texture.
static us_gpu_tex_t back_band_tex(const us_gpu_surface_t *back, uint32_t y, bool linear) {
    return band_tex(back->offset + y * back->stride_px * US_VRAM_PIXEL_BYTES, linear);
}

// The coordinate c0 + (x - x0) (c1 - c0) / (x1 - x0) of a piece's edge, which the blur's maps make exact
// (asserted: an inexact cut would move the samples).
static int32_t at(int32_t x, int32_t x0, int32_t x1, int32_t c0, int32_t c1) {
    const int64_t num = (int64_t)(x - x0) * (c1 - c0);
    US_ASSERT(num % (x1 - x0) == 0);
    return c0 + (int32_t)(num / (x1 - x0));
}

// Draws the bound texture over pixels [x0, x1) x [y, y + ROWS) (x in sixteenths, a whole number of pixels, starting
// at any sixteenth) sampling texel columns [u0, u1) (sixteenths) and the band's rows 1:1, in strips PIECE_PX wide
// from x0 on. `bilinear` (fx_blur.c's header): every piece PIECE_PX wide, the last running on past x1 with its texels
// (the target's scissor clips it, or a later draw covers it), and the band's rows as PIECE_ROWS and the rest;
// otherwise the last strip ends at x1 and each strip takes the band's rows whole.
static void draw(int32_t x0, int32_t x1, uint32_t y, int32_t u0, int32_t u1, bool bilinear) {
    const int32_t sub = US_GPU_SUB;
    const int32_t step = (int32_t)PIECE_PX * sub;
    US_ASSERT(x1 > x0 && (x1 - x0) % sub == 0);
    for (uint32_t r = 0; r < ROWS;) {
        const uint32_t rows = !bilinear ? ROWS : (r == 0u ? PIECE_ROWS : ROWS - PIECE_ROWS);
        us_gpu_quad_t pieces[PIECES_MAX];
        uint32_t n = 0;
        for (int32_t x = x0; x < x1; x += step) {
            const int32_t xe = bilinear || x + step < x1 ? x + step : x1;
            US_ASSERT(n < PIECES_MAX);
            pieces[n++] = (us_gpu_quad_t){.x0 = x,
                                          .y0 = (int32_t)(y + r) * sub,
                                          .x1 = xe,
                                          .y1 = (int32_t)(y + r + rows) * sub,
                                          .u0 = at(x, x0, x1, u0, u1),
                                          .v0 = (int32_t)r * sub,
                                          .u1 = at(xe, x0, x1, u0, u1),
                                          .v1 = (int32_t)(r + rows) * sub};
        }
        us_gpu_sprites_fine(pieces, n);
        r += rows;
    }
}

// Draws texel column `col` alone of the texture bound (nearest) into the target's columns [x0, x1): the row's edge
// pixel repeated beyond it (A-3's edge mode).
static void edge_margin(uint32_t col, uint32_t x0, uint32_t x1) {
    const int32_t sub = US_GPU_SUB;
    const int32_t centre = (int32_t)col * sub + sub / 2;
    draw((int32_t)x0 * sub, (int32_t)x1 * sub, 0u, centre, centre, false);
}

// ---- f = 1 (widths up to 7, and to NARROW_W_MAX under a negative shift): exact up to rounding ---------

// Draws the texture bound 1:1 onto the screen's row band at y (a tap of the box), every pixel x sampling texel
// coordinate x + 1/2 + d/16: the quad itself sits d to the left of the pixels with whole texel coordinates, its left
// edge at the screen's left edge or the sixteenths of d before it, which samples the same and reaches the stand-in's
// interpolating path (an unscaled sprite inside its texture at a fractional texel offset is sampled there without
// interpolation; PPSSPP, lane E3's probe). Texels left of the row repeat its first (the texture's clamp); the margin
// holds those right of it.
static void tap(uint32_t width, uint32_t y, int32_t d, bool bilinear) {
    const int32_t sub = US_GPU_SUB;
    const int32_t x0 = -(((d % sub) + sub) % sub);
    const int32_t x1 = x0 + ((int32_t)width + (x0 < 0 ? 1 : 0)) * sub;
    draw(x0, x1, y, x0 + d, x1 + d, bilinear);
}

static void narrow(const us_gpu_surface_t *back, uint32_t w) {
    const int32_t sub = US_GPU_SUB;
    const uint32_t k = w / 2u;
    US_ASSERT(back->w + k <= US_VRAM_STRIDE_PX);
    const us_gpu_surface_t a = band(US_VRAM_BLUR_BAND_A, 0u, back->w);
    const us_gpu_surface_t margin = band(US_VRAM_BLUR_BAND_A, back->w, k);
    const us_gpu_tex_t pairs = band_tex(a.offset, true);
    const us_gpu_tex_t single = band_tex(a.offset, false);
    for (uint32_t y = 0; y < back->h; y += ROWS) {
        const us_gpu_rect_t r = {.x0 = 0, .y0 = (int16_t)y, .x1 = (int16_t)back->w, .y1 = (int16_t)(y + ROWS)};
        us_gpu_copy(back, &r, &a, 0u, 0u);
        us_gpu_target(&margin);
        const us_gpu_tex_t row = back_band_tex(back, y, false);
        us_gpu_tex_bind(&row, US_GPU_ORIGIN_VRAM_TARGET);
        edge_margin(back->w - 1u, 0u, k);
        us_gpu_target(back);
        us_gpu_tex_bind(&pairs, US_GPU_ORIGIN_VRAM_COPY);
        // a pair tap at d = 2j + 1/2 - k averages texels x - k + 2j and the next one; the single tap at d = k is
        // texel x + k. Their weights, 2 / w each and 1 / w, as their cumulative sums rounded: they sum to 255
        uint32_t previous = 0;
        for (uint32_t j = 0; j <= k; j++) {
            if (j == k) {
                us_gpu_tex_bind(&single, US_GPU_ORIGIN_VRAM_TARGET);
            }
            const int32_t d = j < k ? (2 * (int32_t)j - (int32_t)k) * sub + sub / 2 : (int32_t)k * sub;
            const uint32_t cumulative = j < k ? (255u * 2u * (j + 1u) + w / 2u) / w : 255u;
            tap_blend(cumulative - previous, j == 0u);
            previous = cumulative;
            tap(back->w, y, d, j < k);
        }
        us_gpu_blend(NULL);
    }
}

// ---- f >= 2: reduced by f ---------------------------------------------------------------------------

// The 8-bit weights of the reduced box of width n = w / f: taps i = -m .. m, the inner ones 1 / n each, the two
// end ones the fraction of a tap the box covers there (m = 0, f >= w: the whole box within the one tap); their
// cumulative sums rounded, so they sum to 255. Its half-width in taps m.
static uint32_t reduced_weights(uint32_t w, uint32_t f, uint32_t weights[REDUCED_TAPS_MAX]) {
    const uint32_t m = (w + f - 1u) / (2u * f);
    US_ASSERT(2u * m + 1u <= REDUCED_TAPS_MAX);
    // in units of 1 / (2w): an inner tap 2f, an end tap w - 2fm + f
    const uint32_t end = m == 0u ? 2u * w : w + f - 2u * f * m;
    uint32_t sum = 0;
    uint32_t previous = 0;
    for (uint32_t i = 0; i <= 2u * m; i++) {
        sum += i == 0u || i == 2u * m ? end : 2u * f;
        const uint32_t cumulative = (255u * sum + w) / (2u * w);
        weights[i] = cumulative - previous;
        previous = cumulative;
    }
    US_ASSERT(sum == 2u * w && previous == 255u);
    return m;
}

// The band at row y halved f times over, the last halving into band A between margins of `pad` pixels (p_0, the
// reduced band, p_last; the margins after it); the halvings before it alternate between the bands back from it, so
// no draw reads its own target.
static void reduce(const us_gpu_surface_t *back, uint32_t y, uint32_t f, uint32_t pad) {
    const int32_t sub = US_GPU_SUB;
    uint32_t halvings = 0;
    while ((1u << halvings) < f) {
        halvings++;
    }
    const us_gpu_tex_t edges = back_band_tex(back, y, false);
    uint32_t width = back->w;
    us_gpu_tex_t src = back_band_tex(back, y, true);
    for (uint32_t l = 1; l <= halvings; l++) {
        const us_vram_id_t id = (halvings - l) % 2u == 0u ? US_VRAM_BLUR_BAND_A : US_VRAM_BLUR_BAND_B;
        const bool last = l == halvings;
        const uint32_t x0 = last ? pad : 0u;
        const us_gpu_surface_t dst = band(id, 0u, x0 + width / 2u + x0);
        us_gpu_target(&dst);
        // pixel x samples texel coordinate 2x + 1: the average of texels 2x and 2x + 1; the last piece's pixels past
        // the reduced band are the right margin's, drawn after it
        us_gpu_tex_bind(&src, US_GPU_ORIGIN_VRAM_TARGET);
        draw((int32_t)x0 * sub, (int32_t)(x0 + width / 2u) * sub, 0u, 0, (int32_t)width * sub, true);
        if (last) {
            us_gpu_tex_bind(&edges, US_GPU_ORIGIN_VRAM_TARGET);
            edge_margin(0u, 0u, pad);
            edge_margin(back->w - 1u, pad + width / 2u, pad + width / 2u + pad);
        }
        width /= 2u;
        src = band_tex(dst.offset, true);
    }
}

static void wide(const us_gpu_surface_t *back, uint32_t w, uint32_t f) {
    const int32_t sub = US_GPU_SUB;
    const uint32_t rw = back->w / f;
    uint32_t weights[REDUCED_TAPS_MAX];
    const uint32_t m = reduced_weights(w, f, weights);
    // band B holds the box at reduced pixels -1 .. rw (its column c is pixel c - 1), which reads band A's reduced
    // pixels -1 - m .. rw + m: margins of m + 1
    const uint32_t pad = m + 1u;
    const us_gpu_surface_t b = band(US_VRAM_BLUR_BAND_B, 0u, rw + 2u);
    const us_gpu_tex_t a_tex = band_tex(us_vram_alloc(US_VRAM_BLUR_BAND_A).offset, false);
    const us_gpu_tex_t b_tex = band_tex(b.offset, true);
    for (uint32_t y = 0; y < back->h; y += ROWS) {
        reduce(back, y, f, pad);
        us_gpu_target(&b);
        us_gpu_tex_bind(&a_tex, US_GPU_ORIGIN_VRAM_TARGET);
        for (uint32_t i = 0; i <= 2u * m; i++) {
            tap_blend(weights[i], i == 0u);
            // band B's column c samples band A's column c - 1 + pad + (i - m) = c + i (its centre: nearest)
            const int32_t u0 = (int32_t)i * sub;
            draw(0, (int32_t)b.w * sub, 0u, u0, u0 + (int32_t)b.w * sub, false);
        }
        us_gpu_blend(NULL);
        // pixel x of the row is reduced position (x + 1/2) / f, band B's texel coordinate one more
        us_gpu_target(back);
        us_gpu_tex_bind(&b_tex, US_GPU_ORIGIN_VRAM_TARGET);
        draw(0, (int32_t)back->w * sub, y, sub, (int32_t)(rw + 1u) * sub, true);
    }
}

// The reduction factor of a box of width w (render.md section 7): its own times two to `shift`, between one and
// FACTOR_MAX; two where one would reach past the narrow path's margin.
static uint32_t factor_of(uint32_t w, int32_t shift) {
    uint32_t f = 1u;
    while (2u * f <= w / FACTOR_DEN) {
        f *= 2u;
    }
    for (int32_t i = 0; i < shift && f < FACTOR_MAX; i++) {
        f *= 2u;
    }
    for (int32_t i = 0; i > shift && f > 1u; i--) {
        f /= 2u;
    }
    return f == 1u && w > NARROW_W_MAX ? 2u : f;
}

void us_fx_blur(uint32_t w, int32_t factor_shift) {
    US_ASSERT(w % 2u == 1u && w <= US_FX_BLUR_W_MAX);
    if (w == 1u) {
        return; // a copy
    }
    const us_gpu_surface_t back = us_gpu_back_buffer();
    US_ASSERT(back.h % ROWS == 0u);
    const uint32_t f = factor_of(w, factor_shift);
    if (f == 1u) {
        narrow(&back, w);
    } else {
        US_ASSERT(back.w % f == 0u);
        wide(&back, w, f);
    }
}
