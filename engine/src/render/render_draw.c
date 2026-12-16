// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Pictures on the screen (render.md sections 1 and 10, ADR-0005, ADR-0020): a picture's stored texels placed by
// the origin-anchored grid and the chain of transforms, its tiles (one block each, the payload from texel (1, 1)
// inside a one-texel gutter) as quads clipped to the screen, a sway's strips (their rows' skew render_sway.c's) and a
// rotated picture's quads (section 8), and the layers of the scene band drawn back to front in 32-pixel strips, a tile
// the opaque tiles above cover left out (opaque-cell culling, section 6).

#include "base/base.h"
#include "base/us_assert.h"
#include "fx/fx.h"
#include "render/render_int.h"

// The screen in sixteenths.
#define SCREEN_W_SUB ((int32_t)US_VRAM_SCREEN_W * US_GPU_SUB)
#define SCREEN_H_SUB ((int32_t)US_VRAM_SCREEN_H * US_GPU_SUB)
// One whole colour channel: the FIX factor that keeps a term as it is ((2c + 1) x 511 >> 10 = c).
#define FIX_ONE 0x00FFFFFFu

// a / d rounded down, d > 0.
static int64_t floor_div(int64_t a, int64_t d) {
    const int64_t q = a / d;
    return (a % d != 0 && a < 0) ? q - 1 : q;
}

// a / d rounded up, d > 0.
static int64_t ceil_div(int64_t a, int64_t d) {
    return -floor_div(-a, d);
}

int64_t us_render_map(int64_t c, const us_render_map_t *map) {
    return map->off + floor_div((c - map->from) * map->scale, US_RENDER_ONE);
}

us_render_axis_t us_render_axis_map(us_render_axis_t a, const us_render_map_t *map) {
    return (us_render_axis_t){.at = us_render_map(a.at, map), .step = floor_div(a.step * map->scale, US_RENDER_ONE)};
}

int64_t us_render_frame_col(int32_t anchor_px, uint32_t stored_scale) {
    // c: the ceiling of the anchor in canvas pixels times the stored scale, from the header's px and Q16 alike
    // (render.md section 10, Grid)
    return -ceil_div((int64_t)anchor_px * stored_scale, US_RENDER_PX);
}

us_render_axis_t us_render_axis(int32_t crop, int32_t anchor_px, int32_t origin_px, uint32_t stored_scale,
                                const us_render_map_t *map) {
    US_ASSERT(stored_scale > 0u);
    // a stored texel is 1 / stored scale canvas pixels: 2^36 / stored_scale in US_RENDER_PX
    const int64_t k = US_RENDER_PX * US_RENDER_ONE / (int64_t)stored_scale;
    const int64_t from_origin = ((int64_t)anchor_px - origin_px) * US_RENDER_SUB;
    const us_render_axis_t a = {.at = from_origin + ((int64_t)crop + us_render_frame_col(anchor_px, stored_scale)) * k,
                                .step = k};
    return us_render_axis_map(a, map);
}

int32_t us_render_sub(int64_t v) {
    return (int32_t)floor_div(v + US_RENDER_SUB / 2, US_RENDER_SUB);
}

uint32_t us_render_payload(const us_cache_pic_t *pic) {
    return pic->head.format == US_RENDER_FORMAT_8888 ? US_FORMATS_META_TILE_8888_PAYLOAD_PX
                                                     : US_FORMATS_META_TILE_T8_PAYLOAD_PX;
}

us_gpu_tex_t us_render_tile_tex(const us_cache_pic_t *pic, uint32_t k, bool linear, us_dma_buf_t *buf) {
    *buf = us_cache_tile(pic, k);
    const bool direct = pic->head.format == US_RENDER_FORMAT_8888;
    const uint32_t side = direct ? US_FORMATS_META_TILE_8888_BLOCK_PX : US_FORMATS_META_TILE_T8_BLOCK_PX;
    return (us_gpu_tex_t){.ram = buf,
                          .offset = 0,
                          .stride_px = side,
                          .log2_w = direct ? 7u : 8u,
                          .log2_h = direct ? 7u : 8u,
                          .format = direct ? US_GPU_FORMAT_8888 : US_GPU_FORMAT_T8,
                          .swizzled = true,
                          .linear = linear};
}

// The work counted (us_render_work).
static us_render_work_t s_work;

us_render_work_t us_render_work(void) {
    us_render_work_t w = s_work;
    w.waves = us_render_sway_waves();
    w.cells = us_render_cull_cells();
    return w;
}

// The texture coordinate a quad has at screen coordinate x (sixteenths), rounded to the nearest, as gpu's strips
// take it.
static int32_t coord_at(int32_t x, int32_t x0, int32_t x1, int32_t u0, int32_t u1) {
    s_work.coords++;
    const int64_t num = ((int64_t)x - x0) * ((int64_t)u1 - u0);
    const int64_t den = (int64_t)x1 - x0;
    const int64_t a = 2 * num + den;
    const int64_t d = 2 * den;
    if (a >= INT32_MIN && a <= INT32_MAX && d <= INT32_MAX) {
        // the 32-bit division every tile's quad and strip needs: the PSP divides 64 bits in a library call (a sway's
        // strips take two each, lane HITCHGE)
        const int32_t a32 = (int32_t)a;
        const int32_t d32 = (int32_t)d;
        const int32_t q = a32 / d32;
        return u0 + ((a32 % d32 != 0 && a32 < 0) ? q - 1 : q);
    }
    return (int32_t)(u0 + floor_div(a, d));
}

typedef us_render_span_t span_t;

// a / d rounded up in 32 bits, d > 0.
static int32_t ceil_div32(int32_t a, int32_t d) {
    const int32_t q = a / d;
    return (a % d != 0 && a > 0) ? q + 1 : q;
}

// The span between the edges sx0, sx1 (sixteenths) whose texture coordinates are the payload's first texel's and `su1`,
// clipped to [0, limit) sixteenths; false when no pixel is left.
static inline bool clip_span(int32_t sx0, int32_t sx1, int32_t su1, int32_t limit, span_t *s) {
    const int32_t su0 = US_GPU_SUB; // texel 1: the payload's first
    if (sx1 <= 0 || sx0 >= limit || sx1 <= sx0) {
        return false;
    }
    s->x0 = sx0 < 0 ? 0 : sx0;
    s->x1 = sx1 > limit ? limit : sx1;
    s->u0 = sx0 < 0 ? coord_at(0, sx0, sx1, su0, su1) : su0;
    s->u1 = sx1 > limit ? coord_at(limit, sx0, sx1, su0, su1) : su1;
    // a pixel is drawn when its centre lies in [x0, x1) (x0 and x1 on the screen: 32 bits hold them)
    s->p0 = ceil_div32(s->x0 - US_GPU_SUB / 2, US_GPU_SUB);
    s->p1 = ceil_div32(s->x1 - US_GPU_SUB / 2, US_GPU_SUB);
    return s->p1 > s->p0;
}

// The span between the edges e0, e1 (US_RENDER_PX), rounded to sixteenths, as clip_span takes it.
static bool edge_span(int64_t e0, int64_t e1, int32_t su1, int32_t limit, span_t *s) {
    s_work.wide++;
    return clip_span(us_render_sub(e0), us_render_sub(e1), su1, limit, s);
}

// The payload texels [a, b) placed on `ax` and moved by `off` (US_RENDER_PX), clipped to [0, limit) sixteenths; false
// when no pixel is left.
static bool tile_axis(const us_render_axis_t *ax, int64_t a, int64_t b, int64_t off, int32_t limit, span_t *s) {
    s_work.axes++;
    return edge_span(ax->at + a * ax->step + off, ax->at + b * ax->step + off, US_GPU_SUB * (int32_t)(1 + b - a), limit,
                     s);
}

bool us_render_tile_quad(const us_cache_pic_t *pic, const us_render_axis_t ax[2], uint32_t tx, uint32_t ty,
                         us_gpu_quad_t *q, int32_t px[4]) {
    const int64_t n = us_render_payload(pic);
    const int64_t ax0 = (int64_t)tx * n;
    const int64_t ay0 = (int64_t)ty * n;
    const int64_t ax1 = ax0 + n < pic->head.w ? ax0 + n : pic->head.w;
    const int64_t ay1 = ay0 + n < pic->head.h ? ay0 + n : pic->head.h;
    span_t sx;
    span_t sy;
    if (!tile_axis(&ax[0], ax0, ax1, 0, SCREEN_W_SUB, &sx) || !tile_axis(&ax[1], ay0, ay1, 0, SCREEN_H_SUB, &sy)) {
        return false;
    }
    *q = (us_gpu_quad_t){
        .x0 = sx.x0, .y0 = sy.x0, .x1 = sx.x1, .y1 = sy.x1, .u0 = sx.u0, .v0 = sy.u0, .u1 = sx.u1, .v1 = sy.u1};
    px[0] = sx.p0;
    px[1] = sy.p0;
    px[2] = sx.p1;
    px[3] = sy.p1;
    return true;
}

bool us_render_unit(const us_render_axis_t ax[2]) {
    for (uint32_t i = 0; i < 2u; i++) {
        if (ax[i].step != US_RENDER_PX || ax[i].at % US_RENDER_PX != 0) {
            return false;
        }
    }
    return true;
}

bool us_render_geo_unit(const us_render_geo_t *geo) {
    return !geo->turned && geo->sway.amp == 0 && us_render_unit(geo->ax);
}

// ---- the pieces of a tile: a quad, a sway's strips, a rotated quad -------------------------------------------------

// The payload texels [a[0], b[0]) x [a[1], b[1]) tile (tx, ty) of `pic` holds.
static void tile_texels(const us_cache_pic_t *pic, uint32_t tx, uint32_t ty, int64_t a[2], int64_t b[2]) {
    const int64_t n = us_render_payload(pic);
    const int64_t size[2] = {pic->head.w, pic->head.h};
    const uint32_t t[2] = {tx, ty};
    for (uint32_t i = 0; i < 2u; i++) {
        a[i] = (int64_t)t[i] * n;
        b[i] = a[i] + n < size[i] ? a[i] + n : size[i];
    }
}

// What a swaying picture's skew of a screen row depends on (us_render_sway_skew): its placement down and across the
// screen, its sway, and the head fields that put its rows on the canvas.
typedef struct sway_key_t {
    int64_t at;
    int64_t step;
    int64_t across;
    us_render_sway_t sway;
    uint32_t stored_scale;
    uint32_t src_w;
    int32_t crop_y;
    int32_t anchor_y;
} sway_key_t;

// The skew of every screen row the last swaying picture asked for covers (its rows [lo, hi)): each tile of that
// layer, and each pass of a composite over its tiles, reads it, so a frame works out each row of a swaying picture
// once, not once per tile and strip (lane HITCHGE: three full-screen sways took the PSP's CPU about 64 ms a frame).
static struct {
    sway_key_t key;
    bool valid;
    int32_t lo;
    int32_t hi;
    int64_t skew[US_VRAM_SCREEN_H];
    int32_t skew_w[US_VRAM_SCREEN_H]; // each row's skew in whole sixteenths (rounded down) and US_RENDER_PX past them
    uint32_t skew_f[US_VRAM_SCREEN_H];
} s_table;

static bool same_key(const sway_key_t *a, const sway_key_t *b) {
    return a->at == b->at && a->step == b->step && a->across == b->across && a->sway.phase == b->sway.phase &&
           a->sway.amp == b->sway.amp && a->sway.period == b->sway.period && a->sway.unit == b->sway.unit &&
           a->stored_scale == b->stored_scale && a->src_w == b->src_w && a->crop_y == b->crop_y &&
           a->anchor_y == b->anchor_y;
}

// Points the pieces `it` of a swaying picture at its table: the skew of screen row r at skew[r - skew_lo] over the
// rows its picture covers (worked out when another picture or placement asked last).
static void skew_of(us_render_pieces_t *it) {
    const us_render_geo_t *g = it->geo;
    const us_asset_picture_t *h = &it->pic->head;
    const sway_key_t key = {.at = g->ax[1].at,
                            .step = g->ax[1].step,
                            .across = g->ax[0].step,
                            .sway = g->sway,
                            .stored_scale = h->stored_scale,
                            .src_w = h->src_w,
                            .crop_y = h->crop_y,
                            .anchor_y = h->anchor_y};
    if (!s_table.valid || !same_key(&s_table.key, &key)) {
        span_t sy;
        const bool on = tile_axis(&g->ax[1], 0, h->h, 0, SCREEN_H_SUB, &sy);
        s_table.lo = on ? sy.p0 : 0;
        s_table.hi = on ? sy.p1 : 0;
        us_render_sway_skew(it->pic, g, s_table.lo, s_table.hi, s_table.skew);
        for (int32_t r = 0; r < s_table.hi - s_table.lo; r++) {
            us_render_split(s_table.skew[r], &s_table.skew_w[r], &s_table.skew_f[r]);
        }
        s_table.key = key;
        s_table.valid = true;
    }
    US_ASSERT(it->row >= s_table.lo && it->row_end <= s_table.hi);
    it->skew_w = s_table.skew_w;
    it->skew_f = s_table.skew_f;
    it->skew_lo = s_table.lo;
}

// A sway's strips of a tile: its edges unskewed (each row adds its skew), its right edge's texel coordinate, and the
// texel coordinate at the top of its first row as coord_at gives it, quotient and remainder, a row's step apart (the
// tile on the screen and in one payload: 32 bits hold them).
static void strips_begin(us_render_pieces_t *it) {
    const us_render_axis_t *ax = &it->geo->ax[0];
    it->edge[0] = ax->at + it->a[0] * ax->step;
    it->edge[1] = ax->at + it->b[0] * ax->step;
    for (uint32_t k = 0; k < 2u; k++) {
        us_render_split(it->edge[k] + US_RENDER_SUB / 2, &it->edge_w[k], &it->edge_f[k]);
    }
    it->u1 = US_GPU_SUB * (int32_t)(1 + it->b[0] - it->a[0]);
    const int32_t h = it->y[1] - it->y[0];
    const int32_t dv = it->y[3] - it->y[2];
    US_ASSERT(h > 0 && h <= SCREEN_H_SUB && dv >= 0 && dv <= INT16_MAX);
    // coord_at(16 row) = y[2] + floor(n / 2h), n = 2 (16 row - y[0]) dv + h; a row adds 32 dv to n
    const int32_t n = 2 * (it->row * US_GPU_SUB - it->y[0]) * dv + h;
    const int32_t q = n / (2 * h) - (n % (2 * h) != 0 && n < 0 ? 1 : 0);
    it->v = it->y[2] + q;
    it->v_rem = n - q * 2 * h;
    it->v_step = 2 * US_GPU_SUB * dv / (2 * h);
    it->v_step_rem = 2 * US_GPU_SUB * dv % (2 * h);
    it->v_row = it->row;
}

// The edges of a sway's tile and its rows' skew as a row's span takes them (us_render_pieces_t: split into whole
// sixteenths and the US_RENDER_PX past them), copied out of the iterator for the loop over its rows.
typedef struct row_edges_t {
    int32_t edge_w[2];
    uint32_t edge_f[2];
    const int32_t *skew_w;
    const uint32_t *skew_f;
    int32_t skew_lo;
    int32_t u1;
    uint32_t recip_d; // the iterator's reciprocal, carried through the loop (us_render_pieces_t recip_*)
    uint32_t recip_m;
    uint32_t recip_k;
} row_edges_t;

// coord_at's value at the screen edge x of a sway's row [x0, x1) (x0 < x, u0 < u1): its floor division by d = 2 (x1 -
// x0) by d's reciprocal (us_render_recip_div), worked out again only when d changes (a row's width moves by a sixteenth
// at most from the tile's); a numerator too large for it divides as coord_at does.
static int32_t row_coord(row_edges_t *e, int32_t x, int32_t x0, int32_t x1, int32_t u0, int32_t u1) {
    const uint64_t num = 2u * (uint64_t)(uint32_t)(x - x0) * (uint64_t)(uint32_t)(u1 - u0) + (uint32_t)(x1 - x0);
    if (x <= x0 || u1 <= u0 || num >= ((uint64_t)1u << US_RENDER_RECIP_BITS)) {
        return coord_at(x, x0, x1, u0, u1);
    }
    const uint32_t d = 2u * (uint32_t)(x1 - x0);
    if (d != e->recip_d) {
        s_work.coords++; // the reciprocal's division, once while d stays
        us_render_recip(d, &e->recip_m, &e->recip_k);
        e->recip_d = d;
    }
    return u0 + (int32_t)us_render_recip_div((uint32_t)num, e->recip_m, e->recip_k);
}

// The span of screen row r of a sway's tile: its edges moved by the row's skew, clipped to the screen. Each edge is
// us_render_sub of the 64-bit sum of the tile's edge and the skew: (edge + half a sixteenth) = W1 sixteenths + F1 and
// skew = W2 + F2 (0 <= F1, F2 < a sixteenth) make floor((edge + skew + half) / sixteenth) W1 + W2 and one more when
// F1 + F2 reaches a sixteenth, in 32 bits.
static inline bool row_span(row_edges_t *e, int32_t r, span_t *s) {
    s_work.rows++;
    const uint32_t i = (uint32_t)(r - e->skew_lo);
    const int32_t w = e->skew_w[i];
    const uint32_t f = e->skew_f[i];
    const int32_t sx0 = us_render_split_sum(e->edge_w[0], e->edge_f[0], w, f);
    const int32_t sx1 = us_render_split_sum(e->edge_w[1], e->edge_f[1], w, f);
    const int32_t su0 = US_GPU_SUB; // as clip_span, its cut coordinates by row_coord
    if (sx1 <= 0 || sx0 >= SCREEN_W_SUB || sx1 <= sx0) {
        return false;
    }
    s->x0 = sx0 < 0 ? 0 : sx0;
    s->x1 = sx1 > SCREEN_W_SUB ? SCREEN_W_SUB : sx1;
    s->u0 = sx0 < 0 ? row_coord(e, 0, sx0, sx1, su0, e->u1) : su0;
    s->u1 = sx1 > SCREEN_W_SUB ? row_coord(e, SCREEN_W_SUB, sx0, sx1, su0, e->u1) : e->u1;
    s->p0 = ceil_div32(s->x0 - US_GPU_SUB / 2, US_GPU_SUB);
    s->p1 = ceil_div32(s->x1 - US_GPU_SUB / 2, US_GPU_SUB);
    return s->p1 > s->p0;
}

void us_render_pieces_begin(us_render_pieces_t *it, const us_cache_pic_t *pic, const us_render_geo_t *geo, uint32_t tx,
                            uint32_t ty) {
    *it = (us_render_pieces_t){.pic = pic, .geo = geo};
    tile_texels(pic, tx, ty, it->a, it->b);
    if (geo->turned) {
        it->once = true;
        return;
    }
    span_t sy;
    if (!tile_axis(&geo->ax[1], it->a[1], it->b[1], 0, SCREEN_H_SUB, &sy)) {
        return; // no row on the screen: no piece
    }
    it->y[0] = sy.x0;
    it->y[1] = sy.x1;
    it->y[2] = sy.u0;
    it->y[3] = sy.u1;
    it->row = sy.p0;
    it->row_end = sy.p1;
    it->once = geo->sway.amp == 0;
    if (!it->once) {
        skew_of(it);
        strips_begin(it);
    }
}

// The pixels a rotated quad whose corners lie within [lo[k], hi[k]] on each axis k (sixteenths) may draw (their
// bounding box, within the screen); false when it misses it.
static bool corners_box(const int32_t lo[2], const int32_t hi[2], int32_t px[4]) {
    const int32_t limit[2] = {(int32_t)US_VRAM_SCREEN_W, (int32_t)US_VRAM_SCREEN_H};
    for (uint32_t k = 0; k < 2u; k++) {
        const int32_t p0 = (int32_t)floor_div(lo[k], US_GPU_SUB);
        const int32_t p1 = (int32_t)ceil_div(hi[k], US_GPU_SUB);
        px[k] = p0 < 0 ? 0 : p0;
        px[k + 2u] = p1 > limit[k] ? limit[k] : p1;
        if (px[k + 2u] <= px[k]) {
            return false;
        }
    }
    return true;
}

// The rotated quad of the tile's texels: texel (j, i)'s corner through the geometry, its texture coordinates the
// payload's from (1, 1) of the block; the corners' bounds taken as they are made (the static analysers then see no
// corner read before it is written).
static bool turned_piece(const us_render_pieces_t *it, us_render_piece_t *p) {
    const us_render_geo_t *g = it->geo;
    const int64_t j[4] = {it->a[0], it->b[0], it->b[0], it->a[0]};
    const int64_t i[4] = {it->a[1], it->a[1], it->b[1], it->b[1]};
    int32_t lo[2] = {INT32_MAX, INT32_MAX};
    int32_t hi[2] = {INT32_MIN, INT32_MIN};
    for (uint32_t k = 0; k < 4u; k++) {
        const us_gpu_vertex_t v = {.x = us_render_sub(g->ax[0].at + j[k] * g->ax[0].step + i[k] * g->cross[0]),
                                   .y = us_render_sub(g->ax[1].at + i[k] * g->ax[1].step + j[k] * g->cross[1]),
                                   .u = US_GPU_SUB * (int32_t)(1 + j[k] - it->a[0]),
                                   .v = US_GPU_SUB * (int32_t)(1 + i[k] - it->a[1])};
        p->v[k] = v;
        lo[0] = v.x < lo[0] ? v.x : lo[0];
        lo[1] = v.y < lo[1] ? v.y : lo[1];
        hi[0] = v.x > hi[0] ? v.x : hi[0];
        hi[1] = v.y > hi[1] ? v.y : hi[1];
    }
    p->turned = true;
    return corners_box(lo, hi, p->px);
}

// The texture coordinate at the top of a sway's tile's screen rows as us_render_pieces_t keeps it (v, v_rem at v_row,
// a row's step v_step, v_step_rem, the remainder's divisor den), held in locals while a run of strips is made.
typedef struct v_steps_t {
    int32_t v;
    int32_t rem;
    int32_t row;
    int32_t step;
    int32_t step_rem;
    int32_t den;
} v_steps_t;

// The texture coordinate at the top of screen row r (r at or past the row stepped to): stepped on a row at a time.
static inline int32_t v_step_to(v_steps_t *vs, int32_t r) {
    for (; vs->row < r; vs->row++) {
        vs->v += vs->step;
        vs->rem += vs->step_rem;
        if (vs->rem >= vs->den) {
            vs->rem -= vs->den;
            vs->v++;
        }
    }
    return vs->v;
}

// Whether two rows' spans draw alike (their pixels then follow from their edges).
static inline bool same_span(const span_t *a, const span_t *b) {
    return a->x0 == b->x0 && a->x1 == b->x1 && a->u0 == b->u0 && a->u1 == b->u1;
}

// The strip of the screen rows [r0, r1) of span `run` of a sway's tile whose rows' edges and texture coordinates are
// y[0], y[1] and y[2], y[3] (sixteenths) into *q and px[]: its top and bottom the rows' edges within the tile's (their
// coordinates stepped, the top's first), else the tile's own (coord_at there is the tile's coordinate).
static inline void strip_of(v_steps_t *vs, const int32_t y[4], int32_t r0, int32_t r1, const span_t *run,
                            us_gpu_quad_t *q, int32_t px[4]) {
    const bool top = r0 * US_GPU_SUB > y[0];
    const bool bottom = r1 * US_GPU_SUB < y[1];
    const int32_t v0 = top ? v_step_to(vs, r0) : y[2];
    const int32_t v1 = bottom ? v_step_to(vs, r1) : y[3];
    *q = (us_gpu_quad_t){.x0 = run->x0,
                         .y0 = top ? r0 * US_GPU_SUB : y[0],
                         .x1 = run->x1,
                         .y1 = bottom ? r1 * US_GPU_SUB : y[1],
                         .u0 = run->u0,
                         .v0 = v0,
                         .u1 = run->u1,
                         .v1 = v1};
    px[0] = run->p0;
    px[1] = r0;
    px[2] = run->p1;
    px[3] = r1;
}

uint32_t us_render_strips_next(us_render_pieces_t *it, us_gpu_quad_t *q, int32_t (*px)[4], uint32_t max) {
    US_ASSERT(!it->once && !it->geo->turned && max > 0u);
    row_edges_t e = {.edge_w = {it->edge_w[0], it->edge_w[1]},
                     .edge_f = {it->edge_f[0], it->edge_f[1]},
                     .skew_w = it->skew_w,
                     .skew_f = it->skew_f,
                     .skew_lo = it->skew_lo,
                     .u1 = it->u1,
                     .recip_d = it->recip_d,
                     .recip_m = it->recip_m,
                     .recip_k = it->recip_k};
    v_steps_t vs = {.v = it->v,
                    .rem = it->v_rem,
                    .row = it->v_row,
                    .step = it->v_step,
                    .step_rem = it->v_step_rem,
                    .den = 2 * (it->y[1] - it->y[0])};
    const int32_t y[4] = {it->y[0], it->y[1], it->y[2], it->y[3]};
    const int32_t end = it->row_end;
    int32_t row = it->row;
    bool held = it->held;
    bool run_on = it->next_on;
    span_t run = it->next;
    uint32_t n = 0;
    // the run of rows from `row` whose span is `run` (on the screen: `run_on`) once `held`: each row's span worked out
    // once, the row that ends a run starting the next; a run on the screen is a strip, its top and bottom the rows'
    // edges within the tile's (their coordinates stepped, the top's first), else the tile's own (coord_at there is the
    // tile's coordinate)
    for (int32_t r = row + (held ? 1 : 0); n < max && row < end; r++) {
        const bool more = r < end;
        span_t sx = {0};
        const bool on = more && row_span(&e, r, &sx);
        if (!held) {
            run = sx;
            run_on = on;
            held = true;
            continue;
        }
        if (more && on == run_on && (!on || same_span(&sx, &run))) {
            continue;
        }
        if (run_on) {
            strip_of(&vs, y, row, r, &run, &q[n], px[n]);
            n++;
        }
        row = r;
        run = sx;
        run_on = on;
        held = more;
    }
    it->row = row;
    it->held = held;
    it->next_on = run_on;
    it->next = run;
    it->v = vs.v;
    it->v_rem = vs.rem;
    it->v_row = vs.row;
    it->recip_d = e.recip_d;
    it->recip_m = e.recip_m;
    it->recip_k = e.recip_k;
    return n;
}

bool us_render_pieces_next(us_render_pieces_t *it, us_render_piece_t *p) {
    const us_render_geo_t *g = it->geo;
    if (g->turned) {
        const bool first = it->once;
        it->once = false;
        return first && turned_piece(it, p);
    }
    span_t sx;
    if (it->once) {
        it->once = false;
        it->row = it->row_end;
        if (!tile_axis(&g->ax[0], it->a[0], it->b[0], 0, SCREEN_W_SUB, &sx)) {
            return false;
        }
        p->turned = false;
        p->q = (us_gpu_quad_t){.x0 = sx.x0,
                               .y0 = it->y[0],
                               .x1 = sx.x1,
                               .y1 = it->y[1],
                               .u0 = sx.u0,
                               .v0 = it->y[2],
                               .u1 = sx.u1,
                               .v1 = it->y[3]};
        p->px[0] = sx.p0;
        p->px[2] = sx.p1;
        p->px[1] = (int32_t)ceil_div((int64_t)it->y[0] - US_GPU_SUB / 2, US_GPU_SUB);
        p->px[3] = (int32_t)ceil_div((int64_t)it->y[1] - US_GPU_SUB / 2, US_GPU_SUB);
        return true;
    }
    p->turned = false;
    return us_render_strips_next(it, &p->q, &p->px, 1u) > 0u;
}

void us_render_piece_draw(const us_render_piece_t *p) {
    if (p->turned) {
        us_gpu_quad4(p->v);
    } else {
        us_gpu_sprite_fine(&p->q, US_BUDGET_RENDER_STRIP_PX);
    }
}

// ---- the layers --------------------------------------------------------------------------------------------------

// A level as the vertex colour's byte, rounded (fx's rule for its passes).
static uint32_t level8(uint32_t level) {
    return (level * 255u + US_SCENE_LEVEL_FULL / 2u) / US_SCENE_LEVEL_FULL;
}

// The vertex colour of a layer: its opacity in all four channels, its darkness on the colour (render.md section
// 10: premultiplied texels, an opacity modulates every channel; TINT darkens the colour, ADR-0078).
static uint32_t layer_colour(const us_render_layer_t *l) {
    const uint32_t a = level8(l->level);
    const uint32_t c = (a * (US_SCENE_LEVEL_FULL - l->tint) + US_SCENE_LEVEL_FULL / 2u) / US_SCENE_LEVEL_FULL;
    return a << 24u | c * 0x010101u;
}

static const us_gpu_blend_t k_over = {
    .op = US_GPU_BLEND_ADD, .src = US_GPU_FACTOR_FIX, .dst = US_GPU_FACTOR_ONE_MINUS_SRC_ALPHA, .src_fix = FIX_ONE};
static const us_gpu_blend_t k_add = {
    .op = US_GPU_BLEND_ADD, .src = US_GPU_FACTOR_FIX, .dst = US_GPU_FACTOR_FIX, .src_fix = FIX_ONE, .dst_fix = FIX_ONE};
static const us_gpu_blend_t k_under_alpha = {
    .op = US_GPU_BLEND_ADD, .src = US_GPU_FACTOR_ONE_MINUS_DST_ALPHA, .dst = US_GPU_FACTOR_DST_ALPHA};

// The T8 palettes copied into the list being built (main thread only): a picture drawn in several passes (a
// composite's) loads its own copy again instead of another, so the list holds one copy per picture.
#define PALETTES_MAX 16u
static struct {
    uint32_t list; // the list the copies are in (0: none yet)
    uint32_t count;
    const us_cache_pic_t *pic[PALETTES_MAX];
    const uint8_t *mem[PALETTES_MAX];
} s_pal;

void us_render_palette(const us_cache_pic_t *pic) {
    const uint32_t list = us_gpu_list_number();
    if (s_pal.list != list) {
        s_pal.list = list;
        s_pal.count = 0;
    }
    for (uint32_t i = 0; i < s_pal.count; i++) {
        if (s_pal.pic[i] == pic) {
            us_gpu_clut(s_pal.mem[i], US_GPU_CLUT_8888, US_GPU_CLUT_ENTRIES, 0u);
            return;
        }
    }
    const uint32_t bytes = US_GPU_CLUT_ENTRIES * 4u;
    US_ASSERT(pic->head.palette_offset + bytes <= pic->head_buf.bytes);
    uint8_t *mem = us_gpu_list_memory(bytes);
    const uint8_t *from = (const uint8_t *)pic->head_buf.ptr + pic->head.palette_offset;
    for (uint32_t i = 0; i < bytes; i++) {
        mem[i] = from[i];
    }
    if (s_pal.count < PALETTES_MAX) {
        s_pal.pic[s_pal.count] = pic;
        s_pal.mem[s_pal.count] = mem;
        s_pal.count++;
    }
    us_gpu_clut(mem, US_GPU_CLUT_8888, US_GPU_CLUT_ENTRIES, 0u);
}

// The range of tiles [*t0, *t1) of `count` whose payloads of `n` texels may reach the screen's [0, limit) px on `ax`.
static void axis_range(const us_render_axis_t *ax, uint32_t n, uint32_t count, int32_t limit, uint32_t *t0,
                       uint32_t *t1) {
    const int64_t span = ax->step * (int64_t)n;
    int64_t lo = span > 0 ? floor_div(-ax->at, span) - 1 : 0;
    int64_t hi = span > 0 ? floor_div((int64_t)limit * US_RENDER_PX - ax->at, span) + 2 : (int64_t)count;
    lo = lo < 0 ? 0 : lo;
    hi = hi > (int64_t)count ? (int64_t)count : hi;
    *t0 = (uint32_t)lo;
    *t1 = hi > lo ? (uint32_t)hi : (uint32_t)lo;
}

void us_render_tile_range(const us_cache_pic_t *pic, const us_render_axis_t ax[2], uint32_t r[4]) {
    const uint32_t n = us_render_payload(pic);
    axis_range(&ax[0], n, pic->head.tiles_x, (int32_t)US_VRAM_SCREEN_W, &r[0], &r[2]);
    axis_range(&ax[1], n, pic->head.tiles_y, (int32_t)US_VRAM_SCREEN_H, &r[1], &r[3]);
}

void us_render_geo_range(const us_cache_pic_t *pic, const us_render_geo_t *geo, uint32_t r[4]) {
    if (geo->turned) {
        r[0] = 0;
        r[1] = 0;
        r[2] = pic->head.tiles_x;
        r[3] = pic->head.tiles_y;
        return;
    }
    us_render_tile_range(pic, geo->ax, r);
    if (geo->sway.amp != 0) {
        // a skewed row reaches columns of tiles beside the screen's
        r[0] = 0;
        r[2] = pic->head.tiles_x;
    }
}

// A sway's row strips gathered before they are drawn: one draw of many sprites (gpu.h us_gpu_sprites_fine).
#define SWAY_RUN 16u

// Keeps, of the strips run[from .. from + count) whose pixels are px[from ..], those the layers above do not cover, in
// their order from run[from]; one past the last kept.
static uint32_t uncovered(const uint32_t cover[US_RENDER_CELL_ROWS], us_gpu_quad_t *run, int32_t (*px)[4],
                          uint32_t from, uint32_t count) {
    uint32_t kept = from;
    for (uint32_t i = from; i < from + count; i++) {
        if (!us_render_covered(cover, px[i])) {
            run[kept++] = run[i];
        }
    }
    return kept;
}

// Draws the strips of swaying tile `it` (begun; block k of layer `l`'s picture) a run at a time, made straight into the
// run the GE takes (lane CPUFRAME: a strip per call cost the PSP's main thread most of a sway's draw), those the layers
// above cover left out when any may (`may_cover`); its texture is bound once a strip of it draws.
static void draw_sway_tile(const us_render_layer_t *l, us_render_pieces_t *it, uint32_t k, bool linear,
                           bool may_cover) {
    us_gpu_quad_t run[SWAY_RUN];
    int32_t px[SWAY_RUN][4];
    uint32_t n = 0;
    bool bound = false;
    us_dma_buf_t buf;
    for (uint32_t got; (got = us_render_strips_next(it, &run[n], &px[n], SWAY_RUN - n)) > 0u;) {
        const uint32_t kept = may_cover ? uncovered(l->cover, run, px, n, got) : n + got;
        if (!bound && kept > n) {
            const us_gpu_tex_t tex = us_render_tile_tex(l->pic, k, linear, &buf);
            us_gpu_tex_bind(&tex, US_GPU_ORIGIN_RAM);
            bound = true;
        }
        n = kept;
        if (n == SWAY_RUN) {
            us_gpu_sprites_fine(run, n);
            n = 0;
        }
    }
    if (n > 0u) {
        us_gpu_sprites_fine(run, n);
    }
}

// Draws tile (tx, ty) of layer `l`'s frame, its pieces the layers above cover left out; its texture is bound once a
// piece of it draws (a hard-light tile's two terms: frame 0 the multiply term, frame 1 the screen term, formats.toml
// asset.picture). A sway's row strips, a few rows tall, go to the GE in runs, a sprite each: the 32-px strips keep a
// tall quad's texture rows in the cache, which a strip of a few rows does not need, and a strip per row and tile in a
// call of its own made the display list grow with every row a sway moves (render.md section 8).
static void draw_tile(const us_render_layer_t *l, uint32_t tx, uint32_t ty, bool linear) {
    const us_cache_pic_t *pic = l->pic;
    const uint32_t per_frame = (uint32_t)pic->head.tiles_x * pic->head.tiles_y;
    const uint32_t k = l->frame * per_frame + ty * pic->head.tiles_x + tx;
    const bool hard = l->blend == US_RENDER_HARD_LIGHT;
    us_render_pieces_t it;
    us_render_pieces_begin(&it, pic, &l->geo, tx, ty);
    // a rotated quad's rows are known only as it comes; a tile's quad or strips lie within its rows
    const bool may_cover = l->geo.turned || us_render_rows_cover(l->cover, it.row, it.row_end);
    if (!l->geo.turned && l->geo.sway.amp != 0 && !hard) {
        draw_sway_tile(l, &it, k, linear, may_cover);
        return;
    }
    us_render_piece_t p;
    bool bound = false;
    us_dma_buf_t buf;
    us_dma_buf_t buf_s;
    us_gpu_tex_t tex = {0};
    us_gpu_tex_t screen = {0};
    while (us_render_pieces_next(&it, &p)) {
        if (may_cover && us_render_covered(l->cover, p.px)) {
            continue;
        }
        if (!bound) {
            tex = us_render_tile_tex(pic, k, linear, &buf);
            if (hard) {
                screen = us_render_tile_tex(pic, per_frame + k, linear, &buf_s);
            } else {
                us_gpu_tex_bind(&tex, US_GPU_ORIGIN_RAM);
            }
            bound = true;
        }
        if (hard) {
            us_fx_hard_light(&tex, &screen, US_GPU_ORIGIN_RAM, &p.q, p.turned ? p.v : NULL, l->level);
        } else {
            us_render_piece_draw(&p);
        }
    }
}

// Draws one layer's tiles of its frame, those the layers above cover left out.
static void draw_layer(const us_render_layer_t *l) {
    if (l->effect != 0u) {
        us_render_effect_draw(l);
        return;
    }
    const us_cache_pic_t *pic = l->pic;
    const bool linear = !us_render_geo_unit(&l->geo);
    uint32_t r[4];
    us_render_geo_range(pic, &l->geo, r);
    if (l->blend != US_RENDER_HARD_LIGHT) {
        us_gpu_modulate(layer_colour(l));
        us_gpu_blend(l->blend == US_RENDER_ADD ? &k_add : (l->blend == US_RENDER_OVER ? &k_over : &k_under_alpha));
        if (pic->head.format == US_RENDER_FORMAT_T8) {
            us_render_palette(pic);
        }
    }
    for (uint32_t ty = r[1]; ty < r[3]; ty++) {
        for (uint32_t tx = r[0]; tx < r[2]; tx++) {
            draw_tile(l, tx, ty, linear);
        }
    }
    us_gpu_blend(NULL);
    us_gpu_modulate(0xFFFFFFFFu);
}

void us_render_layers(const us_render_plan_t *p) {
    for (uint32_t i = 0; i < p->count; i++) {
        const us_render_layer_t *l = &p->layer[i];
        if (l->kind == US_RENDER_MASKED) {
            us_render_masked(l);
        } else if (l->kind != US_RENDER_PLAIN) {
            us_render_xfade(l);
        } else {
            draw_layer(l);
        }
    }
}
