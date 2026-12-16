// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// What render's files share (render.c the frame and its passes, render_plan.c the layers of the scene band and their
// residency, render_cull.c the culling grid over them, render_draw.c the tiles on the screen): the screen transform, a
// layer, the plan.

#ifndef US_RENDER_INT_H
#define US_RENDER_INT_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "cache/cache.h"
#include "gen/us_budget.h"
#include "gen/us_ops.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "render/render.h"
#include "scene/scene.h"

// Screen and canvas positions are kept in 2^-20 pixels (a sixteenth of a pixel, the bytecode's px and gpu's quad
// unit, in Q16), scales in Q16.
#define US_RENDER_PX 1048576LL
// A sixteenth of a pixel (px) in that unit.
#define US_RENDER_SUB 65536LL
// A scale of one.
#define US_RENDER_ONE 65536LL
// The culling grid (render.md section 6): cells of culling_cell_px square over the screen.
#define US_RENDER_CELL_COLS (US_VRAM_SCREEN_W / US_BUDGET_RENDER_CULLING_CELL_PX)
#define US_RENDER_CELL_ROWS (US_VRAM_SCREEN_H / US_BUDGET_RENDER_CULLING_CELL_PX)
// The layers of the scene band at most: two background pictures, per object its picture, the picture it cross-fades
// from and its outgoing layer, and fx's lights and rain.
#define US_RENDER_LAYERS_MAX (2u + 3u * US_LIMIT_OBJECTS + 2u)

// The picture formats render draws (formats.toml asset.picture format): 8888 premultiplied, T8 with an 8888
// premultiplied palette, I8 (rule masks).
enum { US_RENDER_FORMAT_8888 = 0, US_RENDER_FORMAT_T8 = 1, US_RENDER_FORMAT_I8 = 3 };

// One affine map of a coordinate (in US_RENDER_PX): out = off + (in - from) x scale (Q16). The screen transform
// is a chain of them (render.md section 1: a layer's transform, the scene band's, the camera's).
typedef struct us_render_map_t {
    int64_t off;
    int64_t from;
    int64_t scale;
} us_render_map_t;

// Where a picture's stored texels land on one screen axis: texel j's leading edge at at + j x step (US_RENDER_PX).
typedef struct us_render_axis_t {
    int64_t at;
    int64_t step;
} us_render_axis_t;

// A sway's skew of a picture's rows (SWAY's doc; analysis note A-9 section 3.7): row y of the picture (counted from its
// top in rows of `unit` px at canvas scale) moved horizontally by -D(y) rows before the picture is scaled and placed,
// D(y) = floor(trunc(sin(2 pi (y + floor(phase / 65536)) / period) x w x amp) / 2) in 16.16 rows, w the picture's width
// in rows. Zero `amp`: none.
typedef struct us_render_sway_t {
    uint32_t phase;  // 16.16 rows
    int32_t amp;     // 16.16
    uint32_t period; // rows per wave, at least one
    int32_t unit;    // px per row
} us_render_sway_t;

// Where a picture's stored texels land on the screen (render.md sections 1, 2, 10): texel (j, i)'s corner at
// x = ax[0].at + j ax[0].step + i cross[0], y = ax[1].at + i ax[1].step + j cross[1] (US_RENDER_PX); the cross terms
// are a rotation's (zero unrotated). A rotated picture (`turned`) is drawn as one rotated quad per tile (pass 4's
// rotated quad, gpu.h us_gpu_quad4); an unrotated one as quads in strips, a sway's rows each a strip of their own.
typedef struct us_render_geo_t {
    us_render_axis_t ax[2];
    int64_t cross[2];
    bool turned;
    us_render_sway_t sway;
} us_render_geo_t;

// How a layer's texels combine with the frame.
typedef enum us_render_blend_t {
    US_RENDER_OVER = 0,        // premultiplied over: ONE, ONE_MINUS_SRC_ALPHA (render.md section 10)
    US_RENDER_ADD = 1,         // added: ONE, ONE (blend.add)
    US_RENDER_HARD_LIGHT = 2,  // fx's two passes from the picture's two frames (blend.hard_light, render.md section 2)
    US_RENDER_UNDER_ALPHA = 3, // BG_RULE's old picture: itself x (1 - alpha) + frame x alpha, alpha pass 1's
} us_render_blend_t;

// What a layer draws: one picture, or a composite of render.md section 9 and ruling W4-R23.
typedef enum us_render_kind_t {
    US_RENDER_PLAIN = 0,   // its picture with its blend
    US_RENDER_XFADE_G = 1, // a cross-fade of identical alpha (class G): two passes over the pictures
    US_RENDER_XFADE_C = 2, // a cross-fade whose alpha differs in a box (class C): G's first pass outside it, the
                           // coverage band inside
    US_RENDER_MASKED = 3, // a picture under a mask fixed to the canvas (OBJ_MASK): six passes through the coverage band
} us_render_kind_t;

// One picture of the scene band as this frame draws it, or one of fx's layers (`effect`: the lights or the rain,
// ADR-0065) at its place in the sort order.
typedef struct us_render_layer_t {
    const us_cache_pic_t *pic;   // the resident variant drawn (a cross-fade's new picture N); an effect: the light's
                                 // picture, the rain's mask
    uint32_t effect;             // 0: a picture; US_TARGET_PARTICLES or US_TARGET_RAIN: fx's layer, its geo's axes the
                                 // place of the original's source pixels (texel j: source pixel j)
    uint32_t frame;              // its frame (a flipbook's, a sequence's; hard light: 0)
    us_render_geo_t geo;         // where its texels land
    uint32_t level;              // opacity, 0 .. US_SCENE_LEVEL_FULL
    uint32_t tint;               // darkness, 0 .. US_SCENE_LEVEL_FULL
    us_render_blend_t blend;     // how it combines (a composite: US_RENDER_OVER or US_RENDER_ADD)
    us_render_kind_t kind;       // what it draws
    const us_cache_pic_t *other; // a cross-fade's old picture O (its variant); a masked picture's mask (I8)
    us_render_geo_t other_geo;   // where those texels land (a mask: fixed to the canvas, seen through the camera)
    uint32_t weight;             // a cross-fade: the new picture's weight, 0 .. US_SCENE_LEVEL_FULL
    int32_t box[4];              // class C: the difference box's screen pixels [box[0], box[2]) x [box[1], box[3])
    uint32_t cover[US_RENDER_CELL_ROWS]; // the cells opaque layers above it cover (bit c of row r)
} us_render_layer_t;

// The scene band of a frame, back to front, and the cells its opaque tiles cover; `missing` when a picture it
// draws is not resident (nothing of the frame is drawn then).
typedef struct us_render_plan_t {
    us_render_layer_t layer[US_RENDER_LAYERS_MAX];
    uint32_t count;
    uint32_t cover[US_RENDER_CELL_ROWS];
    bool missing;
} us_render_plan_t;

// The screen transform of a frame: canvas to screen for the scene band (the band's transform, then the camera with
// the quake and a slide's offset), and canvas to screen for what is fixed to the canvas (the rule mask, the
// magnify's rectangle: the camera alone).
typedef struct us_render_view_t {
    us_render_map_t band[2];   // x, y: the scene band's transform (XFORM, SHAKE on the scene target)
    us_render_map_t camera[2]; // x, y: the camera, its quake and a slide's offset folded in
    int64_t quake[2];          // the screen quake's offset on the screen (both bands), US_RENDER_PX
    uint32_t band_tint;        // the scene band's darkness
    bool diffused;             // a diffusion at full level with variants (option A, render.md section 8.1): every
                               // picture is drawn as its diffused variant of step `step`, fixed to the canvas
    uint32_t step;
} us_render_view_t;

// The newest display list the GE has completed while list `list` is being built: the one before it when done, else
// the one before that, which the previous frame's end completed (ruling LR-14).
US_THREADS(main)
uint32_t us_render_newest_done(uint32_t list);

// A picture's stored texel axis as `map` places it: texel j at the picture point anchor + (crop + j - c) / stored
// scale canvas pixels (render.md section 10, Grid: its lattice anchored at `anchor_px`, the header's, c from it), taken
// from the picture point `origin_px` (px) that `map` takes as its input origin: exact whatever origin a draw gives.
US_THREADS(main)
us_render_axis_t us_render_axis(int32_t crop, int32_t anchor_px, int32_t origin_px, uint32_t stored_scale,
                                const us_render_map_t *map);

// The lattice column of a picture's full frame's first column, -c (render.md section 10, Grid): c the ceiling of the
// anchor `anchor_px` (px, the header's) times the stored scale (Q16), in stored pixels; stored texel j lies at column
// crop - c + j.
US_THREADS(main)
int64_t us_render_frame_col(int32_t anchor_px, uint32_t stored_scale);

// `a` carried through `map`.
US_THREADS(main)
us_render_axis_t us_render_axis_map(us_render_axis_t a, const us_render_map_t *map);

// The point `c` carried through `map`.
US_THREADS(main)
int64_t us_render_map(int64_t c, const us_render_map_t *map);

// A position in US_RENDER_PX as a quad coordinate (sixteenths), rounded to the nearest.
US_THREADS(main)
int32_t us_render_sub(int64_t v);

// `v` (US_RENDER_PX) as whole sixteenths, rounded down, into *w and the US_RENDER_PX past them into *f (0 <= *f <
// US_RENDER_SUB): a sway's row skew and a tile's edge, kept so (lane CPUFRAME). Pure; any thread.
static inline void us_render_split(int64_t v, int32_t *w, uint32_t *f) {
    const int64_t whole = v >= 0 ? v / US_RENDER_SUB : -((-v + US_RENDER_SUB - 1) / US_RENDER_SUB);
    *w = (int32_t)whole;
    *f = (uint32_t)(v - whole * US_RENDER_SUB);
}

// The numerators below 2^US_RENDER_RECIP_BITS us_render_recip_div divides exactly.
#define US_RENDER_RECIP_BITS 30u

// The reciprocal of `d` (1 <= d < 2^31) for us_render_recip_div into *m and *k: m / 2^k with m = ceil(2^k / d) and k
// = US_RENDER_RECIP_BITS + ceil(log2 d) (m then below 2^32). Pure; any thread.
static inline void us_render_recip(uint32_t d, uint32_t *m, uint32_t *k) {
    uint32_t l = 0;
    while (((uint64_t)1u << l) < d) {
        l++;
    }
    *k = US_RENDER_RECIP_BITS + l;
    *m = (uint32_t)((((uint64_t)1u << *k) + d - 1u) / d);
}

// floor(a / d) for a < 2^US_RENDER_RECIP_BITS by d's reciprocal m, k (us_render_recip), one 32 x 32-bit product: with
// e = m d - 2^k (0 <= e < d <= 2^ceil(log2 d)), a m / 2^k = a / d + a e / (d 2^k), the last term below 1 / d, so its
// floor is a / d's (lane CPUFRAME: a sway row's cut texture coordinate without a division a row). Pure; any thread.
static inline uint32_t us_render_recip_div(uint32_t a, uint32_t m, uint32_t k) {
    return (uint32_t)(((uint64_t)a * m) >> k);
}

// The whole sixteenths, rounded down, of the sum of two values split by us_render_split (w1, f1 and w2, f2): w1 + w2
// and one more when f1 + f2 reaches a sixteenth; with a tile's edge plus half a sixteenth and a row's skew, that is
// us_render_sub of their sum, in 32 bits. Pure; any thread.
static inline int32_t us_render_split_sum(int32_t w1, uint32_t f1, int32_t w2, uint32_t f2) {
    return w1 + w2 + (f1 + f2 >= (uint32_t)US_RENDER_SUB ? 1 : 0);
}

// The layers of the scene band of `s` through `v`, back to front, each picture made resident (us_cache_need; a
// missing one sets p->missing and leaves its layer out), then the culling grid front to back. Errors: as
// us_render_draw's.
US_THREADS(main)
US_MUST_CHECK us_err_t us_render_plan(const us_scene_t *s, const us_render_view_t *v, us_render_plan_t *p);

// The culling grid of a plan's layers (render.md section 6; render_cull.c): front to back, each layer's `cover` the
// cells the opaque tiles of the layers above it draw whole, the plan's `cover` those of all its layers.
US_THREADS(main)
void us_render_cull(us_render_plan_t *p);

// The scale a picture placed through `pm`, the band and the camera is drawn at on each axis (Q16 of canvas scale):
// the larger.
US_THREADS(main)
uint32_t us_render_drawn_scale(const us_render_view_t *v, const us_render_map_t pm[2]);

// Appends fx's layer of `target` (US_TARGET_PARTICLES or US_TARGET_RAIN) to `p` when it is shown with a picture:
// the picture resident, the level, where the original's source pixels land (render_effect.c). A picture not resident
// sets p->missing; one of another format is US_E_PACK_ASSET; else us_render_need's errors.
US_THREADS(main)
US_MUST_CHECK us_err_t us_render_effect_layer(const us_scene_t *s, const us_render_view_t *v, us_render_plan_t *p,
                                              uint32_t target);

// Draws fx's layer `l` (the lights or the rain; us_render_effect_layer) through fx at its level, the original's source
// pixels placed by its axes. Main.
US_THREADS(main)
void us_render_effect_draw(const us_render_layer_t *l);

// Needs picture `asset` and walks its variant chain to the smallest variant whose stored scale is at least
// `drawn` (Q16 of canvas scale; render.md section 10) into *out; NULL and *missing set when one is not resident.
// Errors: us_cache_need's.
US_THREADS(main)
US_MUST_CHECK us_err_t us_render_need(uint32_t asset, uint32_t drawn, const us_cache_pic_t **out, bool *missing);

// The tile geometry of picture `pic` (8888, T8 or I8): the payload side and the texture of its tile `k`
// (swizzled blocks, the payload from texel (1, 1)), sampled linearly when `linear`; `buf` holds the tile's block
// for the texture's lifetime.
US_THREADS(main)
uint32_t us_render_payload(const us_cache_pic_t *pic);
US_THREADS(main)
us_gpu_tex_t us_render_tile_tex(const us_cache_pic_t *pic, uint32_t k, bool linear, us_dma_buf_t *buf);

// The quad of tile (tx, ty) of a picture placed on `ax`, clipped to the screen; false when nothing of it is on the
// screen. `px` receives the pixels it draws: [px[0], px[2]) x [px[1], px[3]).
US_THREADS(main)
bool us_render_tile_quad(const us_cache_pic_t *pic, const us_render_axis_t ax[2], uint32_t tx, uint32_t ty,
                         us_gpu_quad_t *q, int32_t px[4]);

// The tiles [r[0], r[2]) x [r[1], r[3]) of picture `pic` placed on `ax` that may reach the screen.
US_THREADS(main)
void us_render_tile_range(const us_cache_pic_t *pic, const us_render_axis_t ax[2], uint32_t r[4]);

// The tiles of picture `pic` placed by `geo` that may reach the screen (us_render_tile_range; every tile of a rotated
// picture, whose pieces tell).
US_THREADS(main)
void us_render_geo_range(const us_cache_pic_t *pic, const us_render_geo_t *geo, uint32_t r[4]);

// One piece of a tile as drawn: a quad clipped to the screen, or a rotated quad's corners (`turned`; gpu clips it),
// and the pixels [px[0], px[2]) x [px[1], px[3]) it may draw (a rotated quad's bounding box).
typedef struct us_render_piece_t {
    bool turned;
    us_gpu_quad_t q;
    us_gpu_vertex_t v[4];
    int32_t px[4];
} us_render_piece_t;

// One axis of a tile's quad: its edges and texture coordinates (sixteenths) and the pixels whose centres it covers.
typedef struct us_render_span_t {
    int32_t x0;
    int32_t x1;
    int32_t u0;
    int32_t u1;
    int32_t p0;
    int32_t p1;
} us_render_span_t;

// The pieces of one tile, one after another (us_render_pieces_begin, us_render_pieces_next): the tile's quad, or a
// sway's strips (the screen rows whose skew is the same as one strip). Its fields are render_draw.c's.
typedef struct us_render_pieces_t {
    const us_cache_pic_t *pic;
    const us_render_geo_t *geo;
    int64_t a[2]; // the tile's payload texels [a[0], b[0]) x [a[1], b[1]) of the picture
    int64_t b[2];
    int64_t edge[2]; // a sway: the tile's left and right edges unskewed, ax[0].at + a[0] ax[0].step and b[0]'s
    int32_t y[4];    // the tile's rows on the screen: edges y[0], y[1] (sixteenths), texel coordinates y[2], y[3]
    int32_t row;     // the next screen row (a sway's strips); past y's rows: done
    int32_t row_end; // one past the last row whose centre the tile covers
    int32_t u1;      // a sway: the texel coordinate of the tile's right edge (its left edge's is the payload's first)
    // a sway: the texel coordinate at the top of screen row v_row, y[2] + floor(n / (2 (y[1] - y[0]))) with
    // n = 2 (16 v_row - y[0]) (y[3] - y[2]) + y[1] - y[0], as v (the quotient's sum) and v_rem (the remainder); a row
    // down adds v_step and v_step_rem (render_draw.c: a strip's top and bottom coordinates without a division)
    int32_t v;
    int32_t v_rem;
    int32_t v_step;
    int32_t v_step_rem;
    int32_t v_row;
    bool once; // no strips: the single piece is still to come
    bool held; // a sway: the run of rows from `row` has the span `next` (on the screen: `next_on`), worked out already
    bool next_on;
    // a sway: the skew of screen row r (US_RENDER_PX) is skew_w[r - skew_lo] whole sixteenths and skew_f[r - skew_lo]
    // US_RENDER_PX past them (render_draw.c's table), the tile's edges plus half a sixteenth edge_w[k] whole sixteenths
    // and edge_f[k] past them: a row's edge in sixteenths is edge_w + skew_w and a carry when edge_f + skew_f reaches a
    // sixteenth, as us_render_sub of the 64-bit sum gives it (lane CPUFRAME: 32-bit sums a row, not 64-bit ones)
    int32_t skew_lo;
    const int32_t *skew_w;
    const uint32_t *skew_f;
    int32_t edge_w[2];
    uint32_t edge_f[2];
    // a sway: the divisor of the last texture coordinate a screen edge cut from a row (2 (x1 - x0); 0: none yet) and
    // its reciprocal, recip_m / 2^recip_k rounded up: the next row's coordinate by a product while the divisor stays
    // (render_draw.c row_coord; lane CPUFRAME)
    uint32_t recip_d;
    uint32_t recip_m;
    uint32_t recip_k;
    us_render_span_t next;
} us_render_pieces_t;

// The skew of the screen rows [lo, hi) of picture `pic` swaying as `geo` says (SWAY's doc, analysis note A-9 section
// 3.7: the picture row at each row's centre moved by -D(y) rows of the sway's unit at canvas scale, through the
// picture's drawn scale) into skew[0 .. hi - lo), US_RENDER_PX: the rows stepped one after another, each row's picture
// row and wave row moved on from the last's without a division, each wave row's skew from the picture's table of
// them (its sine and its division worked out once while the wave, the picture's width and its drawn scale across stay:
// the phase moving each frame only shifts the wave rows the screen rows read), exactly as each row worked out alone
// (test_render_geo.c). Its rows count in us_render_sway_rows, the wave rows worked out in us_render_work. Main.
US_THREADS(main)
void us_render_sway_skew(const us_cache_pic_t *pic, const us_render_geo_t *geo, int32_t lo, int32_t hi, int64_t *skew);

// Starts the pieces of tile (tx, ty) of `pic` placed by `geo`. Main.
US_THREADS(main)
void us_render_pieces_begin(us_render_pieces_t *it, const us_cache_pic_t *pic, const us_render_geo_t *geo, uint32_t tx,
                            uint32_t ty);

// The next piece into *p that reaches the screen; false when there is none left. Main.
US_THREADS(main)
bool us_render_pieces_next(us_render_pieces_t *it, us_render_piece_t *p);

// A sway's next strips of the tile `it` began (not rotated, swaying: us_render_pieces_next's strips, in their order)
// into q[0 .. n) and their pixels into px[0 .. n) (as us_render_piece_t px), at most `max` (at least 1); the count n, 0
// when none is left. A run of strips at a time for the GE (lane CPUFRAME: a strip per call cost the PSP's main thread
// most of a sway's draw). Main.
US_THREADS(main)
uint32_t us_render_strips_next(us_render_pieces_t *it, us_gpu_quad_t *q, int32_t (*px)[4], uint32_t max);

// The screen rows of swaying pictures whose skew render has worked out since boot: the CPU work a sway's strips cost
// beside drawing them (render.md section 8), for tests and the frame-counter build. Main.
US_THREADS(main)
uint32_t us_render_sway_rows(void);

// The CPU work of the tiles' pieces since boot (render.md section 8: a sway's strips, a strip per screen row and tile
// column, cost the CPU beside drawing them), for tests and the frame-counter build.
typedef struct us_render_work_t {
    uint32_t waves;  // wave rows whose skew a sway worked out from the sine (a sine and a 64-bit division each)
    uint32_t axes;   // spans worked out from a picture's axis (a tile's edges: two 64-bit products each)
    uint32_t coords; // texture coordinates worked out by a division (a clipped edge's, a strip's top or bottom)
    uint32_t cells;  // words of a culling grid a cover test read (us_render_covered)
    uint32_t rows;   // a sway's row spans: a tile's edges moved by a row's skew (one per screen row and tile column)
    uint32_t wide;   // spans whose edges were rounded from 64-bit sums (a tile's axis; lane CPUFRAME: not a row's)
} us_render_work_t;

// The work counted since boot (us_render_work_t). Main.
US_THREADS(main)
us_render_work_t us_render_work(void);

// The wave rows whose skew us_render_sway_skew has worked out from the sine since boot (us_render_work_t waves). Main.
US_THREADS(main)
uint32_t us_render_sway_waves(void);

// Draws piece `p` of a tile with the texture bound: a quad in strip_px strips, or the rotated quad. Main.
US_THREADS(main)
void us_render_piece_draw(const us_render_piece_t *p);

// Loads a T8 picture's palette for the tiles that follow: from its head into this list's memory (gpu.h us_gpu_clut),
// once a list for each picture (a composite's passes load the same copy again).
US_THREADS(main)
void us_render_palette(const us_cache_pic_t *pic);

// Whether a BG_RULE change runs on the background of `s`, with its rule mask and softness in *mask, *soft.
US_THREADS(main)
bool us_render_bg_rule(const us_scene_t *s, uint32_t *mask, uint32_t *soft);

// Whether a picture placed on `ax` samples its texels 1:1 at whole pixels (nearest sampling is then exact).
US_THREADS(main)
bool us_render_unit(const us_render_axis_t ax[2]);

// Whether a picture placed by `geo` samples its texels 1:1 at whole pixels: unrotated, unswayed and us_render_unit.
US_THREADS(main)
bool us_render_geo_unit(const us_render_geo_t *geo);

// Whether every cell holding a pixel of `px` (as us_render_tile_quad gives it: within the screen) is set in `cover`: a
// word of the grid read per row of cells the pixels reach, its cells tested at once.
US_THREADS(main)
bool us_render_covered(const uint32_t cover[US_RENDER_CELL_ROWS], const int32_t px[4]);

// Whether any cell of the screen rows [r0, r1) is covered (render_cull.c): when none is, no piece within those rows is
// (us_render_covered needs every cell of a piece's rows), so a tile reads its words once, not once a strip (lane
// CPUFRAME). Main.
US_THREADS(main)
bool us_render_rows_cover(const uint32_t cover[US_RENDER_CELL_ROWS], int32_t r0, int32_t r1);

// The words of a culling grid us_render_covered has read since boot (us_render_work_t cells). Main.
US_THREADS(main)
uint32_t us_render_cull_cells(void);

// Draws the plan's layers back to front (passes 3 and 4), each tile in 32-pixel strips, those the cells of the
// layers above cover left out. Main.
US_THREADS(main)
void us_render_layers(const us_render_plan_t *p);

// Draws a cross-fade layer of class G or C (render.md section 9, ruling W4-R23; render_cover.c). Main.
US_THREADS(main)
void us_render_xfade(const us_render_layer_t *l);

// Draws a masked layer: its picture through its mask in the coverage band (ruling W4-R23; render_cover.c). Main.
US_THREADS(main)
void us_render_masked(const us_render_layer_t *l);

#endif // US_RENDER_INT_H
