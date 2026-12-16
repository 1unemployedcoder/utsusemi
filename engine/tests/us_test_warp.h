// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Behaviour: analysis note A-4 sections 3.1-3.3 (the diffusion's displacement and its level; observed, no code).
// The model of the diffusion's warp (render.md section 8.1, fx.h us_fx_warp) the host tests check a recorded frame
// against, from the design's words alone: the field's cells of runtime.render.params.warp_cell_px from the canvas's
// origin on the screen, each component of a cell's displacement our splitmix64 at the strength (uniform in [-A, A]),
// A-4 section 3.3 at the level, a source pixel 3/8 of a canvas pixel at the camera's scale, rounded half up, the cell
// kept inside the screen; every cell one sprite reading the copy of its band in a blur band, whose rows the last copy
// into that blur band holds; no copy made of rows already drawn over.

#ifndef US_TEST_WARP_H
#define US_TEST_WARP_H

#include <stdbool.h>
#include <stdint.h>

#include "gen/us_budget.h"
#include "gen/us_vram.h"
#include "gpu/host/gpu_host.h"
#include "us_test.h"

// A warp as the model takes it (fx.h us_fx_warp_t's fields that decide the field).
typedef struct us_test_warp_t {
    uint32_t strength;
    uint32_t level;
    uint32_t scale; // Q16 screen pixels per canvas pixel
    int32_t ox;     // the screen pixel of the canvas's origin
    int32_t oy;
} us_test_warp_t;

// The displacement in whole screen pixels of cell (row, col) on `axis`.
static inline int32_t us_test_warp_field(const us_test_warp_t *w, int32_t row, int32_t col, uint32_t axis) {
    const uint64_t a = w->strength;
    const uint64_t n = 2u * ((uint64_t)(uint32_t)row << 24u | ((uint32_t)col & 0xFFFFFFu)) + axis;
    uint64_t z = a + (n + 1u) * 0x9E3779B97F4A7C15ull;
    z = (z ^ (z >> 30u)) * 0xBF58476D1CE4E5B9ull;
    z = (z ^ (z >> 27u)) * 0x94D049BB133111EBull;
    z ^= z >> 31u;
    const int64_t v = (int64_t)a - (int64_t)((z >> 32u) % (2u * a + 1u));
    // eighths of a source pixel (A-4 section 3.3), then h / 8 x 3 / 8 canvas pixels x scale, rounded half up
    const int64_t vl = v * (int64_t)w->level;
    const int64_t h = vl >= 0 ? vl / 512 : -((-vl + 511) / 512);
    const int64_t num = 2 * h * 3 * (int64_t)w->scale + 64LL * 65536LL;
    const int64_t den = 2LL * 64LL * 65536LL;
    return (int32_t)(num >= 0 ? num / den : -((-num + den - 1) / den));
}

static inline int32_t us_test_warp_clamp(int32_t a, int32_t lo, int32_t hi) {
    return a < lo ? lo : (a > hi ? hi : a);
}

// a / d rounded down, d > 0.
static inline int32_t us_test_warp_floor(int32_t a, int32_t d) {
    return a >= 0 ? a / d : -((-a + d - 1) / d);
}

enum {
    US_TEST_WARP_CELL = US_BUDGET_RENDER_WARP_CELL_PX,
    US_TEST_WARP_ROWS = US_VRAM_SCREEN_H / US_TEST_WARP_CELL + 2,
    US_TEST_WARP_COLS = US_VRAM_SCREEN_W / US_TEST_WARP_CELL + 2
};

// What the checker has seen so far: the first row of the last copy into blur band A and B, the rows drawn over, the
// blur band the bound texture is (-1: another texture), the cells drawn.
typedef struct us_test_warp_seen_t {
    int32_t copied[2];
    int32_t drawn_to;
    int32_t band;
    uint32_t cells;
    uint8_t cell[US_TEST_WARP_ROWS][US_TEST_WARP_COLS];
} us_test_warp_seen_t;

// Whether sprite `q` (sixteenths), read from the copy in blur band `band`, is a cell the model draws there, the first
// time.
static inline bool us_test_warp_cell(const us_test_warp_t *w, us_test_warp_seen_t *s, const us_gpu_quad_t *q) {
    const int32_t c = US_TEST_WARP_CELL;
    const int32_t x0 = q->x0 / 16;
    const int32_t y0 = q->y0 / 16;
    const int32_t x1 = q->x1 / 16;
    const int32_t y1 = q->y1 / 16;
    const int32_t row = us_test_warp_floor(y0 - w->oy, c);
    const int32_t col = us_test_warp_floor(x0 - w->ox, c);
    const int32_t dx = us_test_warp_clamp(us_test_warp_field(w, row, col, 0u), -x0, (int32_t)US_VRAM_SCREEN_W - x1);
    const int32_t dy = us_test_warp_clamp(us_test_warp_field(w, row, col, 1u), -y0, (int32_t)US_VRAM_SCREEN_H - y1);
    const int32_t r = row - us_test_warp_floor(-w->oy, c);
    const int32_t k = col - us_test_warp_floor(-w->ox, c);
    if (r < 0 || k < 0 || r >= US_TEST_WARP_ROWS || k >= US_TEST_WARP_COLS || s->cell[r][k] != 0u) {
        return false;
    }
    s->cell[r][k] = 1u;
    s->drawn_to = y1 > s->drawn_to ? y1 : s->drawn_to;
    s->cells++;
    return q->u0 == (x0 + dx) * 16 && q->v0 == (y0 + dy - s->copied[s->band]) * 16;
}

// The blur band at VRAM offset `offset` (0 A, 1 B), -1 for anything else.
static inline int32_t us_test_warp_band(uint32_t offset) {
    return offset == US_VRAM_BLUR_BAND_A_OFFSET ? 0 : (offset == US_VRAM_BLUR_BAND_B_OFFSET ? 1 : -1);
}

// Checks the warp drawn by events [from, to) of `e` against the model: every cell of the screen at most once, from the
// band copy the last copy into its blur band made, displaced by the model's field; no copy of rows already drawn
// over. Returns the cells (0 when any check failed).
static inline uint32_t us_test_warp_cells(const us_gpu_host_event_t *e, uint32_t from, uint32_t to,
                                          const us_test_warp_t *w) {
    static us_test_warp_seen_t s;
    s = (us_test_warp_seen_t){.copied = {-1, -1}, .band = -1};
    bool ok = true;
    for (uint32_t i = from; i < to; i++) {
        const us_gpu_host_event_t *ev = &e[i];
        if (ev->kind == US_GPU_HOST_COPY && us_test_warp_band(ev->dst.offset) >= 0) {
            ok = ok && ev->r.y0 >= s.drawn_to;
            s.copied[us_test_warp_band(ev->dst.offset)] = ev->r.y0;
        } else if (ev->kind == US_GPU_HOST_TEX) {
            s.band = us_test_warp_band(ev->tex.offset);
        } else if (ev->kind == US_GPU_HOST_SPRITE && s.band >= 0) {
            ok = us_test_warp_cell(w, &s, &ev->q) && ok;
        }
    }
    US_TEST_CHECK(ok);
    return ok ? s.cells : 0u;
}

#endif // US_TEST_WARP_H
