// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Behaviour: analysis note A-4 sections 3.1-3.3 (the diffusion's displacement: its distribution, its amplitude, the
// level that scales it; observed, no code).
// fx's warp, the diffusion's option B (render.md section 8.1, ADR-0013): the drawn scene band displaced cell by cell,
// each cell of the field moved by its own random displacement in whole screen pixels (the noise mesh-cell-sized, not
// per pixel: render.md section 8.1 lists the look for the owner), the displacement scaled by the level. The band is
// read from copies in the two blur bands (no pass samples the buffer it draws into, INV-GPU-7): band by band, each
// band's rows with the margin its cells reach copied before the band above it is drawn over, alternating the two.

#include <stdbool.h>
#include <stddef.h>

#include "base/us_assert.h"
#include "fx/fx.h"
#include "gen/us_budget.h"
#include "gen/us_vram.h"

// A copy of one band: the blur band's rows.
#define HALF_ROWS US_BUDGET_RENDER_BLUR_BAND_ROWS
// splitmix64's increment (the converter's diffusion map uses the same generator, ir.prerender).
#define GOLDEN 0x9E3779B97F4A7C15ull

// a / d rounded down, d > 0.
static int64_t floor_div(int64_t a, int64_t d) {
    const int64_t q = a / d;
    return (a % d != 0 && a < 0) ? q - 1 : q;
}

// splitmix64's output function.
static uint64_t mix64(uint64_t z) {
    z = (z ^ (z >> 30u)) * 0xBF58476D1CE4E5B9ull;
    z = (z ^ (z >> 27u)) * 0x94D049BB133111EBull;
    return z ^ (z >> 31u);
}

// A displacement component of the cell at (row, col) on `axis` in 1/16 source pixel: uniform in [-a, a] (A-4 section
// 3.1's distribution; our generator seeded by the strength).
static int32_t component(uint32_t a, int32_t row, int32_t col, uint32_t axis) {
    const uint64_t n = 2u * ((uint64_t)(uint32_t)row << 24u | ((uint32_t)col & 0xFFFFFFu)) + axis;
    const uint64_t z = mix64((uint64_t)a + (n + 1u) * GOLDEN);
    return (int32_t)a - (int32_t)((z >> 32u) % (2u * (uint64_t)a + 1u));
}

// A component applied at level `level` (A-4 section 3.3: floor(v level / 512) eighths of a source pixel) as whole
// screen pixels at `scale` screen pixels per canvas pixel (Q16; a source pixel is 3/8 of a canvas pixel), rounded half
// up.
static int32_t on_screen(int32_t v, uint32_t level, uint32_t scale) {
    const int64_t h = floor_div((int64_t)v * level, 512);
    const int64_t den = 64LL * 65536LL;
    return (int32_t)floor_div(2 * h * 3 * (int64_t)scale + den, 2 * den);
}

// A band: its rows on the screen and the rows copied for it.
typedef struct band_t {
    int32_t y0; // rows [y0, y1) drawn
    int32_t y1;
    int32_t c0; // rows [c0, c1) copied (its margin within the screen)
    int32_t c1;
} band_t;

static band_t band_of(int32_t top, int32_t rows, int32_t margin) {
    const int32_t h = (int32_t)US_VRAM_SCREEN_H;
    band_t b = {.y0 = top < 0 ? 0 : top, .y1 = top + rows > h ? h : top + rows};
    b.c0 = b.y0 - margin < 0 ? 0 : b.y0 - margin;
    b.c1 = b.y1 + margin > h ? h : b.y1 + margin;
    return b;
}

static us_gpu_surface_t half(uint32_t k) {
    const us_vram_alloc_t a = us_vram_alloc(k == 0u ? US_VRAM_BLUR_BAND_A : US_VRAM_BLUR_BAND_B);
    US_ASSERT(a.bytes >= HALF_ROWS * US_VRAM_STRIDE_PX * US_VRAM_PIXEL_BYTES);
    return (us_gpu_surface_t){
        .offset = a.offset, .stride_px = US_VRAM_STRIDE_PX, .w = US_VRAM_SCREEN_W, .h = HALF_ROWS};
}

static void copy_band(const us_gpu_surface_t *back, const band_t *b, uint32_t k) {
    const us_gpu_surface_t to = half(k);
    const us_gpu_rect_t r = {0, (int16_t)b->c0, (int16_t)US_VRAM_SCREEN_W, (int16_t)b->c1};
    us_gpu_copy(back, &r, &to, 0u, 0u);
}

// a clamped into [lo, hi].
static int32_t clamp(int32_t a, int32_t lo, int32_t hi) {
    return a < lo ? lo : (a > hi ? hi : a);
}

// Draws band `b` from its copy in half `k`: one sprite per cell, its pixels from the copy at its displacement.
static void draw_band(const us_fx_warp_t *w, const band_t *b, uint32_t k) {
    const int32_t c = (int32_t)w->cell_px;
    const int32_t sw = (int32_t)US_VRAM_SCREEN_W;
    const int32_t sh = (int32_t)US_VRAM_SCREEN_H;
    const int32_t col0 = (int32_t)floor_div(0 - w->ox, c);
    const int32_t col1 = (int32_t)floor_div(sw - 1 - w->ox, c) + 1;
    const int32_t row0 = (int32_t)floor_div(b->y0 - w->oy, c);
    const int32_t row1 = (int32_t)floor_div(b->y1 - 1 - w->oy, c) + 1;
    const us_gpu_surface_t from = half(k);
    const us_gpu_tex_t tex = {.offset = from.offset, .stride_px = US_VRAM_STRIDE_PX, .log2_w = 9u, .log2_h = 7u};
    _Static_assert(US_VRAM_STRIDE_PX == 512u && HALF_ROWS <= 128u, "a band copy's texture size");
    us_gpu_tex_bind(&tex, US_GPU_ORIGIN_VRAM_COPY);
    const us_gpu_batch_t batch = us_gpu_batch((uint32_t)((row1 - row0) * (col1 - col0)));
    uint32_t n = 0;
    for (int32_t row = row0; row < row1; row++) {
        for (int32_t col = col0; col < col1; col++) {
            const int32_t x0 = clamp(w->ox + col * c, 0, sw);
            const int32_t x1 = clamp(w->ox + (col + 1) * c, 0, sw);
            const int32_t y0 = clamp(w->oy + row * c, b->y0, b->y1);
            const int32_t y1 = clamp(w->oy + (row + 1) * c, b->y0, b->y1);
            const int32_t dx = clamp(on_screen(component(w->strength, row, col, 0u), w->level, w->scale), -x0, sw - x1);
            const int32_t dy = clamp(on_screen(component(w->strength, row, col, 1u), w->level, w->scale), -y0, sh - y1);
            US_ASSERT(y0 + dy >= b->c0 && y1 + dy <= b->c1); // the margin holds every cell's reach
            const us_gpu_rect_t r = {(int16_t)x0, (int16_t)y0, (int16_t)x1, (int16_t)y1};
            const us_gpu_rect_t uv = {(int16_t)(x0 + dx), (int16_t)(y0 + dy - b->c0), (int16_t)(x1 + dx),
                                      (int16_t)(y1 + dy - b->c0)};
            us_gpu_batch_set(&batch, n++, &r, &uv);
        }
    }
    us_gpu_batch_draw(&batch, 0u, n);
}

void us_fx_warp(const us_fx_warp_t *w) {
    US_ASSERT(w->strength <= US_FX_LEVEL_FULL && w->level <= US_FX_LEVEL_FULL && w->cell_px > 0u);
    if (w->strength == 0u || w->level == 0u) {
        return;
    }
    // the reach of a cell: the largest displacement the field can give at this level
    const int32_t reach_hi = on_screen((int32_t)w->strength, w->level, w->scale);
    const int32_t reach_lo = -on_screen(-(int32_t)w->strength, w->level, w->scale);
    const int32_t margin = reach_hi > reach_lo ? reach_hi : reach_lo;
    const int32_t c = (int32_t)w->cell_px;
    // bands of whole cell rows whose copy with its margins fits a blur band
    const int32_t rows = ((int32_t)HALF_ROWS - 2 * margin) / c * c;
    US_ASSERT(rows >= c && rows >= margin); // the band above a copy is drawn only after it
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const int32_t first = w->oy + (int32_t)floor_div(0 - w->oy, c) * c; // the top of the cell row holding row 0
    const int32_t count = (int32_t)floor_div((int32_t)US_VRAM_SCREEN_H - first + rows - 1, rows);
    band_t next[2] = {band_of(first, rows, margin), band_of(first + rows, rows, margin)};
    copy_band(&back, &next[0], 0u);
    if (count > 1) {
        copy_band(&back, &next[1], 1u);
    }
    for (int32_t k = 0; k < count; k++) {
        const uint32_t h = (uint32_t)k & 1u;
        const band_t b = next[h];
        draw_band(w, &b, h);
        if (k + 2 < count) {
            // the band after the next one, copied before the next one draws over the rows it shares with it
            next[h] = band_of(first + (k + 2) * rows, rows, margin);
            copy_band(&back, &next[h], h);
        }
    }
}
