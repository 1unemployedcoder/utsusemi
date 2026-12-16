// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: analysis note A-17 (the filters' arithmetic, the rule ramp, the moving transitions; observed, no code).
// fx's passes but the blur (fx_blur.c): the rule alpha through the 16-bit alias with A-17's ramp palette, the
// transition composites and moving transitions (slide, zoom, the mosaic dissolve), the colour filter's four kinds
// (a quad, an XOR, or palette passes in either Check 3 branch), the magnify and hard light. Every pass draws through
// gpu.h only and leaves gpu's base draw state behind it.

#include "fx/fx.h"

#include <stdbool.h>
#include <stddef.h>

#include "base/us_assert.h"
#include "gen/us_budget.h"
#include "gen/us_vram.h"

// The strip width of full-screen draws from VRAM: the snapshot composite [r:bench:b4.333.composite.us.p99=1267],
// the palette filter [r:bench:b9.333.grey.depal3.us.p99=3688] and the alias pass
// [r:bench:b3.333.d.strip64.us.p99=813] were measured in strips of 64 pixels.
#define VRAM_STRIP_PX 64u
// The magnify allocation's row length in pixels (spec/vram.toml meta.magnify_stride_px, ruling LR-85).
#define MAGNIFY_STRIDE_PX US_VRAM_MAGNIFY_STRIDE_PX
// A-17 section 4.3: the 7-bit luminance's weights of R, G, B (out of 512) and its tint's cap.
#define LUMA_R   77
#define LUMA_G   151
#define LUMA_B   28
#define LUMA_CAP 32767
// The mosaic's output rows per band: a band's block rows (blocks over one pixel: at most 64 x 16 / 17 + 2) and
// columns (at most 480 x 16 / 17 + 2) fit a blur band.
#define MOSAIC_BAND_ROWS 64u

static struct {
    bool rule; // between us_fx_rule_alpha_begin and us_fx_rule_alpha_end
} s;

// ---- helpers ---------------------------------------------------------------------------------------

// A level (0 .. US_FX_LEVEL_FULL) as a blend factor byte, rounded.
static uint32_t level8(uint32_t level) {
    US_ASSERT(level <= US_FX_LEVEL_FULL);
    return (level * 255u + US_FX_LEVEL_FULL / 2u) / US_FX_LEVEL_FULL;
}

// A grey FIX colour of byte f.
static uint32_t grey(uint32_t f) {
    return f * 0x010101u;
}

// A quad that draws w x h texels 1:1 onto w x h pixels at (x, y).
static us_gpu_quad_t one_to_one(uint32_t x, uint32_t y, uint32_t w, uint32_t h) {
    const int32_t sub = US_GPU_SUB;
    return (us_gpu_quad_t){.x0 = (int32_t)x * sub,
                           .y0 = (int32_t)y * sub,
                           .x1 = (int32_t)(x + w) * sub,
                           .y1 = (int32_t)(y + h) * sub,
                           .u0 = 0,
                           .v0 = 0,
                           .u1 = (int32_t)w * sub,
                           .v1 = (int32_t)h * sub};
}

// The smallest n with 2^n >= v (v >= 1).
static uint8_t log2_up(uint32_t v) {
    uint8_t n = 0;
    while ((1u << n) < v) {
        n++;
    }
    return n;
}

// A VRAM surface as a texture of `format`.
static us_gpu_tex_t vram_tex(const us_gpu_surface_t *sf, us_gpu_format_t format, bool linear) {
    return (us_gpu_tex_t){.offset = sf->offset,
                          .stride_px = sf->stride_px,
                          .log2_w = log2_up(sf->w),
                          .log2_h = log2_up(sf->h),
                          .format = format,
                          .linear = linear};
}

static us_gpu_surface_t snap_surface(void) {
    return (us_gpu_surface_t){.offset = us_vram_alloc(US_VRAM_SNAP).offset,
                              .stride_px = US_VRAM_STRIDE_PX,
                              .w = US_VRAM_SCREEN_W,
                              .h = US_VRAM_SCREEN_H};
}

// a / d rounded down, also for negative a (d > 0).
static int64_t floor_div(int64_t a, int64_t d) {
    return a >= 0 ? a / d : -((-a + d - 1) / d);
}

// a / d rounded to the nearest, halves away from zero (d > 0).
static int64_t round_div(int64_t a, int64_t d) {
    return a >= 0 ? (a + d / 2) / d : -((-a + d / 2) / d);
}

// The new picture's weight x / 256 (0 .. 256) as the GE's blend factor byte a, the old picture's 255 - a: x - 1,
// which keeps old (255 - a) + new a under PF-13 within 1 LSB of old + floor((new - old) x / 256) over every pair
// of bytes, exact at x = 0 and 256.
static uint32_t weight_factor(uint32_t x) {
    return x == 0u ? 0u : x - 1u;
}

// The blend of a draw at weight x / 256 over the target.
static us_gpu_blend_t weight_blend(uint32_t x) {
    const uint32_t a = weight_factor(x);
    return (us_gpu_blend_t){.op = US_GPU_BLEND_ADD,
                            .src = US_GPU_FACTOR_FIX,
                            .dst = US_GPU_FACTOR_FIX,
                            .src_fix = grey(a),
                            .dst_fix = grey(255u - a)};
}

// Fills the whole back buffer with `abgr` under the draw state set.
static void fill_screen(uint32_t abgr) {
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const us_gpu_rect_t r = {.x0 = 0, .y0 = 0, .x1 = (int16_t)back.w, .y1 = (int16_t)back.h};
    us_gpu_fill(&r, abgr);
}

// ---- pass 1: the rule alpha ------------------------------------------------------------------------

// A-17 section 5.3: the new picture's weight in 1/256 that mask level m has at progress p with softness soft.
static uint32_t ramp(uint32_t m, uint32_t p, uint32_t soft) {
    if (soft <= 7u) {
        // threshold ramps: w = clamp(floor(((2^soft + 1) p - 2^soft (m + 1)) / 2), 0, 128) in 1/128
        const int64_t e = (int64_t)((uint64_t)1 << soft);
        const int64_t w = floor_div((e + 1) * (int64_t)p - e * ((int64_t)m + 1), 2);
        return 2u * (uint32_t)(w < 0 ? 0 : (w > 128 ? 128 : w));
    }
    // banded ramps: the index i = 2p - 1 - m through a triangle wave of 2k + 1 segments, k = soft - 8; with
    // q = i (2k + 1), the segment is floor(q / 256) and 256 f / sigma = q mod 256 (whole numbers: exact)
    const int64_t i = 2 * (int64_t)p - 1 - (int64_t)m;
    if (i <= 0) {
        return 0u;
    }
    if (i >= 256) {
        return 256u;
    }
    const int64_t q = i * (2 * (int64_t)(soft - 8u) + 1);
    const int64_t f = q % 256;
    return (uint32_t)((q / 256) % 2 == 0 ? f : 256 - f);
}

void us_fx_rule_alpha_begin(uint32_t progress, uint32_t soft) {
    US_ASSERT(!s.rule && progress <= US_FX_LEVEL_FULL && soft <= US_FX_SOFT_MAX);
    uint16_t *pal = us_gpu_list_memory(US_GPU_CLUT_ENTRIES * 2u);
    for (uint32_t m = 0; m < US_GPU_CLUT_ENTRIES; m++) {
        // a 5650 entry whose high byte is the alpha: drawn through the alias it lands in the 8888 alpha byte,
        // and in the green byte (ADR-0011)
        pal[m] = (uint16_t)(weight_factor(ramp(m, progress, soft)) << 8u);
    }
    us_gpu_clut(pal, US_GPU_CLUT_5650, US_GPU_CLUT_ENTRIES, 0u);
    const us_gpu_surface_t back = us_gpu_back_buffer();
    us_gpu_target_alias16(&back);
    s.rule = true;
}

void us_fx_rule_alpha_draw(const us_gpu_tex_t *mask, us_gpu_origin_t origin, const us_gpu_quad_t *q) {
    US_ASSERT(s.rule && mask->format == US_GPU_FORMAT_T8 && !mask->linear);
    us_gpu_tex_bind(mask, origin);
    // two 16-bit pixels per 8888 pixel: the columns double, the texels stay, so each texel covers both halves
    const us_gpu_quad_t a = {
        .x0 = 2 * q->x0, .y0 = q->y0, .x1 = 2 * q->x1, .y1 = q->y1, .u0 = q->u0, .v0 = q->v0, .u1 = q->u1, .v1 = q->v1};
    us_gpu_sprite_fine(&a, VRAM_STRIP_PX);
}

void us_fx_rule_alpha_end(void) {
    US_ASSERT(s.rule);
    const us_gpu_surface_t back = us_gpu_back_buffer();
    us_gpu_target(&back);
    s.rule = false;
}

// ---- pass 6: the transition composites --------------------------------------------------------------

// Draws SNAP over the whole back buffer with `blend`.
static void snap_over(const us_gpu_blend_t *blend) {
    const us_gpu_surface_t snap = snap_surface();
    const us_gpu_tex_t tex = vram_tex(&snap, US_GPU_FORMAT_8888, false);
    // SNAP is pass 5's copy (render.md section 11: the GE waits for the copy, then flushes its texture cache)
    us_gpu_tex_bind(&tex, US_GPU_ORIGIN_VRAM_COPY);
    us_gpu_blend(blend);
    const us_gpu_quad_t q = one_to_one(0u, 0u, snap.w, snap.h);
    us_gpu_sprite_fine(&q, VRAM_STRIP_PX);
    us_gpu_blend(NULL);
}

void us_fx_composite_fade(uint32_t t) {
    US_ASSERT(t <= US_FX_T_ONE);
    const uint32_t a = (t * 255u + US_FX_T_ONE / 2u) / US_FX_T_ONE;
    if (a == 255u) {
        return; // the new scene alone
    }
    const us_gpu_blend_t b = {.op = US_GPU_BLEND_ADD,
                              .src = US_GPU_FACTOR_FIX,
                              .dst = US_GPU_FACTOR_FIX,
                              .src_fix = grey(255u - a),
                              .dst_fix = grey(a)};
    snap_over(&b);
}

void us_fx_composite_rule(void) {
    static const us_gpu_blend_t k_rule = {
        .op = US_GPU_BLEND_ADD, .src = US_GPU_FACTOR_ONE_MINUS_DST_ALPHA, .dst = US_GPU_FACTOR_DST_ALPHA};
    snap_over(&k_rule);
}

// Draws SNAP's texels q->u/v onto the back buffer's pixels q->x/y, replacing them, sampled bilinearly when scaled.
static void snap_draw(const us_gpu_quad_t *q) {
    const us_gpu_surface_t snap = snap_surface();
    const us_gpu_tex_t tex = vram_tex(&snap, US_GPU_FORMAT_8888, true);
    us_gpu_tex_bind(&tex, US_GPU_ORIGIN_VRAM_COPY);
    // strips only at 1:1, where their texel bounds are exact; a zoom draws one sprite
    const bool unit = q->x1 - q->x0 == q->u1 - q->u0 && q->y1 - q->y0 == q->v1 - q->v0;
    us_gpu_sprite_fine(q, unit ? VRAM_STRIP_PX : 0u);
}

// ---- the moving transitions -------------------------------------------------------------------------

void us_fx_slide(uint32_t k) {
    const us_gpu_surface_t back = us_gpu_back_buffer();
    US_ASSERT(k <= back.w);
    if (k == back.w) {
        return; // the new scene alone
    }
    const int32_t sub = US_GPU_SUB;
    const us_gpu_quad_t q = {.x0 = (int32_t)k * sub,
                             .y0 = 0,
                             .x1 = (int32_t)back.w * sub,
                             .y1 = (int32_t)back.h * sub,
                             .u0 = 0,
                             .v0 = 0,
                             .u1 = (int32_t)(back.w - k) * sub,
                             .v1 = (int32_t)back.h * sub};
    snap_draw(&q);
}

// The texture coordinate of screen coordinate x (both sixteenths) in a zoom by `scale` (Q16) about c, rounded.
static int32_t zoom_at(int32_t c, int32_t x, uint32_t scale) {
    return (int32_t)(c + round_div(((int64_t)x - c) * 65536, scale));
}

void us_fx_zoom(int32_t cx, int32_t cy, uint32_t scale) {
    US_ASSERT(scale >= 65536u);
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const int32_t w = (int32_t)back.w * US_GPU_SUB;
    const int32_t h = (int32_t)back.h * US_GPU_SUB;
    const us_gpu_quad_t q = {.x0 = 0,
                             .y0 = 0,
                             .x1 = w,
                             .y1 = h,
                             .u0 = zoom_at(cx, 0, scale),
                             .v0 = zoom_at(cy, 0, scale),
                             .u1 = zoom_at(cx, w, scale),
                             .v1 = zoom_at(cy, h, scale)};
    snap_draw(&q);
}

// One side of a mosaic's grid: blocks of `n` from `o` (sixteenths of a pixel); a band's blocks from `first`.
typedef struct mosaic_axis_t {
    int32_t o;
    uint32_t n;
    int32_t first;
    uint32_t count;
} mosaic_axis_t;

// The block on a grid of `n` from `o` that holds the point c (all sixteenths).
static int32_t block_of(int32_t c, int32_t o, uint32_t n) {
    return (int32_t)floor_div((int64_t)c - o, n);
}

// The blocks of a grid that hold the pixels [p0, p1) (by their centres).
static mosaic_axis_t mosaic_axis(int32_t o, uint32_t n, uint32_t p0, uint32_t p1) {
    const int32_t sub = US_GPU_SUB;
    const int32_t first = block_of((int32_t)p0 * sub + sub / 2, o, n);
    const int32_t last = block_of((int32_t)(p1 - 1u) * sub + sub / 2, o, n);
    return (mosaic_axis_t){.o = o, .n = n, .first = first, .count = (uint32_t)(last - first + 1)};
}

// Where reduced pixel 0's edge samples: reduced pixel j's centre samples one sixteenth (one and a half for odd n)
// past its block's corner o + (first + j) n, so a corner on a pixel's edge never rounds to the pixel before it and
// the sample stays inside the block (a block is over one pixel).
static int32_t reduce_from(const mosaic_axis_t *a) {
    return a->o + a->first * (int32_t)a->n + 1 - (int32_t)(a->n / 2u);
}

// Reduces the blocks `cx` x `cy` of `src` into `dst`: each reduced pixel the source pixel at its block's corner,
// sampled nearest.
static void mosaic_reduce(const us_gpu_tex_t *src, us_gpu_origin_t origin, const us_gpu_surface_t *dst,
                          const mosaic_axis_t *cx, const mosaic_axis_t *cy) {
    us_gpu_target(dst);
    us_gpu_tex_bind(src, origin);
    const int32_t sub = US_GPU_SUB;
    const us_gpu_quad_t q = {.x0 = 0,
                             .y0 = 0,
                             .x1 = (int32_t)cx->count * sub,
                             .y1 = (int32_t)cy->count * sub,
                             .u0 = reduce_from(cx),
                             .v0 = reduce_from(cy),
                             .u1 = reduce_from(cx) + (int32_t)(cx->count * cx->n),
                             .v1 = reduce_from(cy) + (int32_t)(cy->count * cy->n)};
    us_gpu_sprite_fine(&q, 0u);
}

// Draws the reduced blocks in `band` onto the back buffer's rows [y0, y1), each block over exactly its cell of the
// grid, sampled nearest, with `blend` (NULL: replacing): one sprite over the band's whole blocks, its texture
// coordinates whole (0 .. 16 count, no rounding to move a block's edge), into the band's rows as a target of their
// own so that the scissor clips the blocks' parts outside them.
static void mosaic_upscale(const us_gpu_surface_t *band, const mosaic_axis_t *cx, const mosaic_axis_t *cy, uint32_t y0,
                           uint32_t y1, const us_gpu_blend_t *blend) {
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const us_gpu_surface_t rows = {.offset = back.offset + y0 * back.stride_px * US_VRAM_PIXEL_BYTES,
                                   .stride_px = back.stride_px,
                                   .w = back.w,
                                   .h = y1 - y0};
    const us_gpu_surface_t reduced = {
        .offset = band->offset, .stride_px = band->stride_px, .w = cx->count, .h = cy->count};
    const us_gpu_tex_t tex = vram_tex(&reduced, US_GPU_FORMAT_8888, false);
    us_gpu_tex_bind(&tex, US_GPU_ORIGIN_VRAM_TARGET);
    us_gpu_target(&rows);
    const int32_t top = cy->o + cy->first * (int32_t)cy->n - (int32_t)y0 * US_GPU_SUB;
    const us_gpu_quad_t q = {.x0 = cx->o + cx->first * (int32_t)cx->n,
                             .y0 = top,
                             .x1 = cx->o + (cx->first + (int32_t)cx->count) * (int32_t)cx->n,
                             .y1 = top + (int32_t)(cy->count * cy->n),
                             .u0 = 0,
                             .v0 = 0,
                             .u1 = (int32_t)cx->count * US_GPU_SUB,
                             .v1 = (int32_t)cy->count * US_GPU_SUB};
    us_gpu_blend(blend);
    us_gpu_sprite_fine(&q, 0u);
    us_gpu_blend(NULL);
    us_gpu_target(&back);
}

// SNAP's rows [y0, y1) 1:1 onto the back buffer with `blend` (NULL: replacing).
static void snap_rows(uint32_t y0, uint32_t y1, const us_gpu_blend_t *blend) {
    const us_gpu_surface_t back = us_gpu_back_buffer();
    us_gpu_quad_t q = one_to_one(0u, y0, back.w, y1 - y0);
    q.v0 = (int32_t)y0 * US_GPU_SUB;
    q.v1 = (int32_t)y1 * US_GPU_SUB;
    us_gpu_blend(blend);
    snap_draw(&q);
    us_gpu_blend(NULL);
}

// A blur band as a mosaic's reduced picture.
static us_gpu_surface_t mosaic_band(us_vram_id_t id, const mosaic_axis_t *cx, const mosaic_axis_t *cy) {
    US_ASSERT(cx->count <= US_VRAM_SCREEN_W && cy->count <= US_BUDGET_RENDER_BLUR_BAND_ROWS);
    return (us_gpu_surface_t){
        .offset = us_vram_alloc(id).offset, .stride_px = US_VRAM_STRIDE_PX, .w = cx->count, .h = cy->count};
}

void us_fx_mosaic(const us_fx_mosaic_t *m) {
    US_ASSERT(m->level <= US_FX_LEVEL_FULL && m->old_block > 0u && m->new_block > 0u);
    if (m->level == 0u) {
        return; // the new scene alone, at blocks of one source pixel
    }
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const us_gpu_surface_t snap = snap_surface();
    const bool old_mosaic = m->old_block > (uint32_t)US_GPU_SUB;
    // the new scene is drawn over the old at weight (256 - L) / 256: not at all at L = 256
    const bool new_shown = m->level < US_FX_LEVEL_FULL;
    const bool new_mosaic = new_shown && m->new_block > (uint32_t)US_GPU_SUB;
    const us_gpu_tex_t snap_tex = vram_tex(&snap, US_GPU_FORMAT_8888, false);
    const us_gpu_tex_t back_tex = vram_tex(&back, US_GPU_FORMAT_8888, false);
    const us_gpu_blend_t new_over = weight_blend(US_FX_LEVEL_FULL - m->level);
    const us_gpu_blend_t old_over = weight_blend(m->level);
    // the old scene replaces a band when the new one is drawn over it (or not at all); over a new scene left as it
    // is (blocks of one pixel) it is drawn at its own weight L / 256
    const us_gpu_blend_t *old_blend = new_mosaic || !new_shown ? NULL : &old_over;
    // from the bottom up: a block's corner lies in or above its rows, so the new scene's pixels a band reduces are
    // still the new scene's when it reads them
    for (uint32_t y1 = back.h; y1 > 0u;) {
        const uint32_t y0 = y1 > MOSAIC_BAND_ROWS ? y1 - MOSAIC_BAND_ROWS : 0u;
        const mosaic_axis_t ox = mosaic_axis(m->ox, m->old_block, 0u, back.w);
        const mosaic_axis_t oy = mosaic_axis(m->oy, m->old_block, y0, y1);
        const mosaic_axis_t nx = mosaic_axis(m->ox, m->new_block, 0u, back.w);
        const mosaic_axis_t ny = mosaic_axis(m->oy, m->new_block, y0, y1);
        us_gpu_surface_t band_new = {0};
        us_gpu_surface_t band_old = {0};
        if (new_mosaic) {
            band_new = mosaic_band(US_VRAM_BLUR_BAND_B, &nx, &ny);
            mosaic_reduce(&back_tex, US_GPU_ORIGIN_VRAM_TARGET, &band_new, &nx, &ny);
        }
        if (old_mosaic) {
            band_old = mosaic_band(US_VRAM_BLUR_BAND_A, &ox, &oy);
            mosaic_reduce(&snap_tex, US_GPU_ORIGIN_VRAM_COPY, &band_old, &ox, &oy);
        }
        us_gpu_target(&back);
        if (old_mosaic) {
            mosaic_upscale(&band_old, &ox, &oy, y0, y1, old_blend);
        } else {
            snap_rows(y0, y1, old_blend);
        }
        if (new_mosaic) {
            mosaic_upscale(&band_new, &nx, &ny, y0, y1, &new_over);
        }
        y1 = y0;
    }
}

// ---- the colour filter ------------------------------------------------------------------------------

// Byte k (0 R, 1 G, 2 B) of a colour.
static uint32_t byte_of(uint32_t abgr, uint32_t k) {
    return (abgr >> (8u * k)) & 0xFFu;
}

// Kinds blend and add: the colour term floor(c L / 256) per channel at factor one (exact under PF-13) added to the
// pixels at the factor `keep`.
static void quad_filter(uint32_t abgr, uint32_t level, uint32_t keep) {
    uint32_t term = 0xFF000000u;
    for (uint32_t k = 0; k < 3u; k++) {
        term |= (byte_of(abgr, k) * level / US_FX_LEVEL_FULL) << (8u * k);
    }
    const us_gpu_blend_t b = {.op = US_GPU_BLEND_ADD,
                              .src = US_GPU_FACTOR_FIX,
                              .dst = US_GPU_FACTOR_FIX,
                              .src_fix = 0x00FFFFFFu,
                              .dst_fix = grey(keep)};
    us_gpu_blend(&b);
    fill_screen(term);
    us_gpu_blend(NULL);
}

// The palettes of kind negative below full strength (A-17 section 4.4): palette c maps channel c's byte s to
// s + floor(((s XOR c) - s) h / 128), h = floor(L / 2), in channel c alone.
static void negative_luts(uint32_t abgr, uint32_t level, uint32_t *lut) {
    const int64_t h = level / 2u;
    for (uint32_t c = 0; c < 3u; c++) {
        for (uint32_t v = 0; v < US_GPU_CLUT_ENTRIES; v++) {
            const int64_t x = (int64_t)(v ^ byte_of(abgr, c));
            const int64_t out = (int64_t)v + floor_div((x - (int64_t)v) * h, 128);
            lut[c * US_GPU_CLUT_ENTRIES + v] = 0xFF000000u | ((uint32_t)out << (8u * c));
        }
    }
}

// The palettes of kind luma (A-17 section 4.3), each pass's contributions summed by the GE: palette c gives
// channel c its own floor(s (256 - L) / 256) and every channel k the tint's share of channel c's luminance weight,
// rounded, with the luminance's + 1 (less one where it reaches a whole step, which offsets the reference's floors)
// in palette R. Within 4 LSB of A-17 over the game's colours and strengths.
static void luma_luts(uint32_t abgr, uint32_t level, uint32_t *lut) {
    static const int64_t k_weight[3] = {LUMA_R, LUMA_G, LUMA_B};
    const int64_t l = level;
    const int64_t step = LUMA_CAP + 1;
    const int64_t den = 512 * step;
    for (uint32_t c = 0; c < 3u; c++) {
        for (uint32_t v = 0; v < US_GPU_CLUT_ENTRIES; v++) {
            uint32_t e = 0xFF000000u;
            for (uint32_t k = 0; k < 3u; k++) {
                const int64_t ck = byte_of(abgr, k);
                int64_t out = (2 * (int64_t)v * k_weight[c] * l * ck + den) / (2 * den);
                if (k == c) {
                    out += (int64_t)v * (256 - l) / 256;
                }
                if (c == 0u) {
                    out += (l * ck + step / 2) / step - (l * ck >= step ? 1 : 0);
                }
                e |= (uint32_t)(out > 255 ? 255 : out) << (8u * k);
            }
            lut[c * US_GPU_CLUT_ENTRIES + v] = e;
        }
    }
}

// The three palette passes over q from the T32 texture bound: pass c reads byte c of each texel (shift 8c) as
// its palette's index; the first replaces the target's colour, the others add to it (FIX one: exact).
static void palette_passes(const uint32_t *lut, const us_gpu_quad_t *q, uint32_t strip_px) {
    static const us_gpu_blend_t k_sum = {.op = US_GPU_BLEND_ADD,
                                         .src = US_GPU_FACTOR_FIX,
                                         .dst = US_GPU_FACTOR_FIX,
                                         .src_fix = 0x00FFFFFFu,
                                         .dst_fix = 0x00FFFFFFu};
    for (uint32_t c = 0; c < 3u; c++) {
        us_gpu_clut(lut + (size_t)c * US_GPU_CLUT_ENTRIES, US_GPU_CLUT_8888, US_GPU_CLUT_ENTRIES, 8u * c);
        us_gpu_blend(c == 0u ? NULL : &k_sum);
        us_gpu_sprite_fine(q, strip_px);
    }
    us_gpu_blend(NULL);
}

// Branch 4A: tile by tile in place, the tile both the texture and the target.
static void filter_in_place(const uint32_t *lut) {
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const uint32_t tw = US_BUDGET_FX_FILTER_TILE_W;
    const uint32_t th = US_BUDGET_FX_FILTER_TILE_H;
    for (uint32_t ty = 0; ty < back.h; ty += th) {
        const uint32_t h = ty + th <= back.h ? th : back.h - ty;
        for (uint32_t tx = 0; tx < back.w; tx += tw) {
            const uint32_t w = tx + tw <= back.w ? tw : back.w - tx;
            const us_gpu_tex_t tex = {.offset = back.offset + (ty * back.stride_px + tx) * US_VRAM_PIXEL_BYTES,
                                      .stride_px = back.stride_px,
                                      .log2_w = log2_up(tw),
                                      .log2_h = log2_up(th),
                                      .format = US_GPU_FORMAT_T32};
            us_gpu_tex_bind(&tex, US_GPU_ORIGIN_VRAM_TARGET);
            us_gpu_quad_t q = one_to_one(tx, ty, w, h);
            palette_passes(lut, &q, 0u);
        }
    }
}

// Branch 4B: band by band, each band copied into the filter band and filtered from there back into place.
static void filter_banded(const uint32_t *lut) {
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const uint32_t rows = US_BUDGET_RENDER_FILTER_BAND_ROWS;
    US_ASSERT(back.h % rows == 0u);
    const us_gpu_surface_t band = {
        .offset = us_vram_alloc(US_VRAM_FILTER_BAND).offset, .stride_px = US_VRAM_STRIDE_PX, .w = back.w, .h = rows};
    const us_gpu_tex_t tex = vram_tex(&band, US_GPU_FORMAT_T32, false);
    for (uint32_t y = 0; y < back.h; y += rows) {
        const us_gpu_rect_t r = {.x0 = 0, .y0 = (int16_t)y, .x1 = (int16_t)back.w, .y1 = (int16_t)(y + rows)};
        us_gpu_copy(&back, &r, &band, 0u, 0u);
        us_gpu_tex_bind(&tex, US_GPU_ORIGIN_VRAM_COPY);
        us_gpu_quad_t q = one_to_one(0u, y, back.w, rows);
        palette_passes(lut, &q, VRAM_STRIP_PX);
    }
}

// Three palette passes of `lut` over the back buffer in `branch`.
static void palette_filter(const uint32_t *lut, us_vram_filter_t branch) {
    if (branch == US_VRAM_FILTER_IN_PLACE) {
        filter_in_place(lut);
    } else {
        filter_banded(lut);
    }
}

void us_fx_filter(us_filter_t kind, uint32_t abgr, uint32_t level, us_vram_filter_t branch) {
    US_ASSERT(kind <= US_FILTER_NEGATIVE && level <= US_FX_LEVEL_FULL);
    US_ASSERT(branch == US_VRAM_FILTER_IN_PLACE || branch == US_VRAM_FILTER_BANDED);
    if (level == 0u) {
        return;
    }
    switch (kind) {
    case US_FILTER_BLEND:
        // floor(s g / 256) with g = 256 - L as the factor g - 1: within 1 LSB, exact at both ends
        quad_filter(abgr, level, level >= 255u ? 0u : 255u - level);
        return;
    case US_FILTER_ADD:
        quad_filter(abgr, level, 255u);
        return;
    case US_FILTER_NEGATIVE:
        if (level / 2u == 0u) {
            return; // h = 0: unchanged
        }
        if (level == US_FX_LEVEL_FULL) {
            // h = 128: s XOR c, a logic draw that keeps the alpha byte
            us_gpu_logic(US_GPU_LOGIC_XOR);
            fill_screen(0xFF000000u | abgr);
            us_gpu_logic(US_GPU_LOGIC_OFF);
            return;
        }
        break;
    case US_FILTER_LUMA:
        break;
    }
    uint32_t *lut = us_gpu_list_memory(3u * US_GPU_CLUT_ENTRIES * 4u);
    if (kind == US_FILTER_LUMA) {
        luma_luts(abgr, level, lut);
    } else {
        negative_luts(abgr, level, lut);
    }
    palette_filter(lut, branch);
}

// ---- the magnify ----------------------------------------------------------------------------

// The texel range [*t0, *t1] (sixteenths) a side of the magnify samples, relative to the copy's first pixel `b0`
// of `copied` pixels: never past the centre of the copy's last texel, so a bilinear sample reads nothing beyond.
static void magnify_range(int32_t c0, int32_t c1, uint32_t b0, uint32_t copied, int32_t *t0, int32_t *t1) {
    const int32_t sub = US_GPU_SUB;
    const int32_t last_centre = (int32_t)copied * sub - sub / 2;
    *t0 = c0 - (int32_t)b0 * sub;
    *t1 = c1 - (int32_t)b0 * sub;
    *t1 = *t1 < last_centre ? *t1 : last_centre;
}

void us_fx_magnify(const us_fx_rect_t *src, uint32_t level) {
    const uint32_t a = level8(level);
    if (a == 0u) {
        return;
    }
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const int32_t sub = US_GPU_SUB;
    US_ASSERT(src->x0 >= 0 && src->x0 < src->x1 && src->x1 <= (int32_t)back.w * sub);
    US_ASSERT(src->y0 >= 0 && src->y0 < src->y1 && src->y1 <= (int32_t)back.h * sub);
    const uint32_t rows_max = US_VRAM_MAGNIFY_ROWS;
    const uint32_t bx0 = (uint32_t)(src->x0 / sub);
    const uint32_t by0 = (uint32_t)(src->y0 / sub);
    const uint32_t bx1 = (uint32_t)((src->x1 + sub - 1) / sub);
    const uint32_t by1 = (uint32_t)((src->y1 + sub - 1) / sub);
    US_ASSERT(bx1 - bx0 <= MAGNIFY_STRIDE_PX && by1 - by0 <= rows_max);
    // one pixel more on the far sides where the screen and the allocation have it: what a bilinear sample near
    // the rectangle's far edges reads
    const uint32_t ex1 = bx1 < back.w && bx1 - bx0 < MAGNIFY_STRIDE_PX ? bx1 + 1u : bx1;
    const uint32_t ey1 = by1 < back.h && by1 - by0 < rows_max ? by1 + 1u : by1;
    const us_gpu_surface_t box = {.offset = us_vram_alloc(US_VRAM_MAGNIFY).offset,
                                  .stride_px = MAGNIFY_STRIDE_PX,
                                  .w = ex1 - bx0,
                                  .h = ey1 - by0};
    const us_gpu_rect_t r = {.x0 = (int16_t)bx0, .y0 = (int16_t)by0, .x1 = (int16_t)ex1, .y1 = (int16_t)ey1};
    us_gpu_copy(&back, &r, &box, 0u, 0u);
    us_gpu_quad_t q = one_to_one(0u, 0u, back.w, back.h);
    magnify_range(src->x0, src->x1, bx0, box.w, &q.u0, &q.u1);
    magnify_range(src->y0, src->y1, by0, box.h, &q.v0, &q.v1);
    const us_gpu_tex_t tex = vram_tex(&box, US_GPU_FORMAT_8888, true);
    us_gpu_tex_bind(&tex, US_GPU_ORIGIN_VRAM_COPY);
    const us_gpu_blend_t b = {.op = US_GPU_BLEND_ADD,
                              .src = US_GPU_FACTOR_FIX,
                              .dst = US_GPU_FACTOR_FIX,
                              .src_fix = grey(a),
                              .dst_fix = grey(255u - a)};
    us_gpu_blend(a == 255u ? NULL : &b);
    us_gpu_sprite_fine(&q, 0u);
    us_gpu_blend(NULL);
}

// ---- pass 4: hard light -----------------------------------------------------------------------------

// The hard-light piece: the quad in strips, or the rotated quad.
static void hard_light_piece(const us_gpu_quad_t *q, const us_gpu_vertex_t *corners) {
    if (corners != NULL) {
        us_gpu_quad4(corners);
    } else {
        us_gpu_sprite_fine(q, US_BUDGET_RENDER_STRIP_PX);
    }
}

void us_fx_hard_light(const us_gpu_tex_t *multiply, const us_gpu_tex_t *screen, us_gpu_origin_t origin,
                      const us_gpu_quad_t *q, const us_gpu_vertex_t *corners, uint32_t level) {
    // (a) target x (1 - T_m): the source term's factor zero, the target's one minus the source colour;
    // (b) T_s x (1 - target) + target: the source term's factor one minus the target colour, the target's one
    static const us_gpu_blend_t k_multiply = {
        .op = US_GPU_BLEND_ADD, .src = US_GPU_FACTOR_FIX, .dst = US_GPU_FACTOR_ONE_MINUS_OTHER};
    static const us_gpu_blend_t k_screen = {
        .op = US_GPU_BLEND_ADD, .src = US_GPU_FACTOR_ONE_MINUS_OTHER, .dst = US_GPU_FACTOR_FIX, .dst_fix = 0x00FFFFFFu};
    const uint32_t a = level8(level);
    if (a == 0u) {
        return;
    }
    us_gpu_modulate(a == 255u ? 0xFFFFFFFFu : a * 0x01010101u);
    us_gpu_tex_bind(multiply, origin);
    us_gpu_blend(&k_multiply);
    hard_light_piece(q, corners);
    us_gpu_tex_bind(screen, origin);
    us_gpu_blend(&k_screen);
    hard_light_piece(q, corners);
    us_gpu_blend(NULL);
    us_gpu_modulate(0xFFFFFFFFu);
}
