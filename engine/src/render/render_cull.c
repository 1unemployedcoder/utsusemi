// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Opaque-cell culling (render.md section 6): the plan's layers walked front to back over a grid of cells of
// culling_cell_px square; a layer drawn over at full opacity marks the cells every pixel of which its opaque tiles draw
// (the head's opaque-tile mask), and each layer keeps the cells the layers above it cover, so render_draw.c leaves out
// a tile whose every pixel lies in them.

#include "base/us_assert.h"
#include "render/render_int.h"

// Whether tile k's payload is fully opaque (the head's opaque-tile mask, least significant bit first).
static bool tile_opaque(const us_cache_pic_t *pic, uint32_t k) {
    const uint32_t at = pic->head.opaque_mask_offset + k / 8u;
    if (pic->head.opaque_mask_offset == 0u || at >= pic->head_buf.bytes) {
        return false;
    }
    const uint32_t bits = ((const uint8_t *)pic->head_buf.ptr)[at];
    return ((bits >> (k % 8u)) & 1u) != 0u;
}

// Whether tile (tx, ty) of `l`'s frame exists and is opaque.
static bool opaque_at(const us_render_layer_t *l, int32_t tx, int32_t ty) {
    const us_asset_picture_t *h = &l->pic->head;
    if (tx < 0 || ty < 0 || tx >= (int32_t)h->tiles_x || ty >= (int32_t)h->tiles_y) {
        return false;
    }
    return tile_opaque(l->pic, l->frame * h->tiles_x * h->tiles_y + (uint32_t)ty * h->tiles_x + (uint32_t)tx);
}

// The pixels of each cell the layer's opaque tiles draw (main thread only; one layer at a time).
static uint16_t s_area[US_RENDER_CELL_ROWS][US_RENDER_CELL_COLS];

// Adds the pixels [px[0], px[2]) x [px[1], px[3]) to the cells they lie in.
static void add_area(const int32_t px[4]) {
    const int32_t cell = (int32_t)US_BUDGET_RENDER_CULLING_CELL_PX;
    for (int32_t r = px[1] / cell; r <= (px[3] - 1) / cell && px[3] > px[1]; r++) {
        const int32_t y0 = px[1] > r * cell ? px[1] : r * cell;
        const int32_t y1 = px[3] < (r + 1) * cell ? px[3] : (r + 1) * cell;
        for (int32_t c = px[0] / cell; c <= (px[2] - 1) / cell && px[2] > px[0]; c++) {
            const int32_t x0 = px[0] > c * cell ? px[0] : c * cell;
            const int32_t x1 = px[2] < (c + 1) * cell ? px[2] : (c + 1) * cell;
            s_area[r][c] = (uint16_t)(s_area[r][c] + (uint32_t)((x1 - x0) * (y1 - y0)));
        }
    }
}

// Keeps the edges of tile (x, y) of `l` (its pixels px) off a neighbour tile that is not opaque by half a texel and a
// pixel: sampled bilinearly, a pixel there mixes in that tile's gutter texels. Toward an opaque tile or the picture's
// border the gutter is opaque.
static void inset(const us_render_layer_t *l, int32_t x, int32_t y, int32_t px[4]) {
    const us_asset_picture_t *h = &l->pic->head;
    // the neighbours left, above, right, below, inside the picture
    const bool inner[4] = {x > 0, y > 0, x + 1 < (int32_t)h->tiles_x, y + 1 < (int32_t)h->tiles_y};
    const int32_t nx[4] = {x - 1, x, x + 1, x};
    const int32_t ny[4] = {y, y - 1, y, y + 1};
    for (uint32_t i = 0; i < 4u; i++) {
        if (inner[i] && !opaque_at(l, nx[i], ny[i])) {
            const int64_t step = l->geo.ax[i % 2u].step;
            const int32_t by = (int32_t)((step / 2 + US_RENDER_PX - 1) / US_RENDER_PX) + 1;
            px[i] += i < 2u ? by : -by;
        }
    }
}

// Sets the cells every pixel of which the opaque tiles of `l` draw. The tiles of a layer never overlap, so a cell is
// covered when their pixels in it add up to the cell.
static void mark(const us_render_layer_t *l, uint32_t grid[US_RENDER_CELL_ROWS]) {
    const int32_t cell = (int32_t)US_BUDGET_RENDER_CULLING_CELL_PX;
    const bool unit = us_render_unit(l->geo.ax);
    uint32_t range[4];
    us_render_tile_range(l->pic, l->geo.ax, range);
    for (uint32_t ty = range[1]; ty < range[3]; ty++) {
        for (uint32_t tx = range[0]; tx < range[2]; tx++) {
            us_gpu_quad_t q;
            int32_t px[4];
            if (!opaque_at(l, (int32_t)tx, (int32_t)ty) || !us_render_tile_quad(l->pic, l->geo.ax, tx, ty, &q, px)) {
                continue;
            }
            if (!unit) {
                inset(l, (int32_t)tx, (int32_t)ty, px);
            }
            add_area(px);
        }
    }
    for (uint32_t r = 0; r < US_RENDER_CELL_ROWS; r++) {
        for (uint32_t c = 0; c < US_RENDER_CELL_COLS; c++) {
            if (s_area[r][c] == (uint16_t)(cell * cell)) {
                grid[r] |= 1u << c;
            }
            s_area[r][c] = 0; // ready for the next layer
        }
    }
}

void us_render_cull(us_render_plan_t *p) {
    uint32_t grid[US_RENDER_CELL_ROWS] = {0};
    for (uint32_t i = p->count; i-- > 0;) {
        us_render_layer_t *l = &p->layer[i];
        for (uint32_t r = 0; r < US_RENDER_CELL_ROWS; r++) {
            l->cover[r] = grid[r];
        }
        // a rotated or swaying picture's tiles cover no cell whole that its unmoved quads would (render.md section 6);
        // fx's layers cover nothing
        if (l->effect == 0u && l->kind == US_RENDER_PLAIN && l->blend == US_RENDER_OVER &&
            l->level == US_SCENE_LEVEL_FULL && !l->geo.turned && l->geo.sway.amp == 0) {
            mark(l, grid);
        }
    }
    for (uint32_t r = 0; r < US_RENDER_CELL_ROWS; r++) {
        p->cover[r] = grid[r];
    }
}

// The words of a culling grid us_render_covered read (us_render_cull_cells).
static uint32_t s_cells;

uint32_t us_render_cull_cells(void) {
    return s_cells;
}

bool us_render_rows_cover(const uint32_t cover[US_RENDER_CELL_ROWS], int32_t r0, int32_t r1) {
    const int32_t cell = (int32_t)US_BUDGET_RENDER_CULLING_CELL_PX;
    uint32_t any = 0;
    for (int32_t r = r0 / cell; r1 > r0 && r <= (r1 - 1) / cell; r++) {
        any |= cover[r];
    }
    return any != 0u;
}

bool us_render_covered(const uint32_t cover[US_RENDER_CELL_ROWS], const int32_t px[4]) {
    _Static_assert(US_RENDER_CELL_COLS <= 32u, "a row of cells in a word");
    const int32_t cell = (int32_t)US_BUDGET_RENDER_CULLING_CELL_PX;
    const int32_t c0 = px[0] / cell;
    const int32_t c1 = (px[2] - 1) / cell;
    US_ASSERT(c0 >= 0);
    // the cells c0 .. c1 of a row (none when c1 < c0); a strip of one row reads one word (lane HWRUN3)
    const uint32_t cells = c1 < c0 ? 0u : ((2u << (uint32_t)c1) - 1u) & ~((1u << (uint32_t)c0) - 1u);
    for (int32_t r = px[1] / cell; r <= (px[3] - 1) / cell; r++) {
        s_cells++;
        if ((cover[r] & cells) != cells) {
            return false;
        }
    }
    return true;
}
