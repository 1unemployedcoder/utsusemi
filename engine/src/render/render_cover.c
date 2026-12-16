// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Behaviour: the GE's texture functions and blend factors as PSPSDK's pspgu.h states them (BSD; TFX_ADD gives the
// fragment's colour plus the texel's and the texel's alpha times the fragment's; the colour factors; REVERSE_SUBTRACT),
// as ruling W4-R23 reads them; the blend product ((2c + 1)(2f + 1)) >> 10 (provenance.md PF-13).
// The composites of pass 4 on the GE (render.md sections 5 and 9, ruling W4-R23): a cross-fade of class G in three
// passes over its pictures, (1) the frame times 1 - o a, (2) plus (1 - t) o O_p, (3) plus t o N_p (the weights as fixed
// blend factors); of class C the same outside its difference box and inside it the coverage band
// K = 1 - (1 - t) o a_O - t o a_N, the frame times K, then (2) and (3); a moving masked picture (straight alpha a,
// premultiplied P, opacity o, mask m fixed to the canvas) as B (1 - a m o) + P m o in six passes through the band:
// K = a o, K times m, the frame times 1 - K, K = P o, K times m, the frame plus K. The band is a grey picture of screen
// rows in R2, the blur's two bands back to back, which the frame's passes time-share (they run one after another:
// INV-MEM-2), band by band; no destination alpha is used (ADR-0012's one owner per frame untouched). Every draw into
// the band and from it covers the pixels the picture's own tile quads cover (the same quads, or the scissor), so no
// pixel of the band is read that this layer did not write.

#include "base/us_assert.h"
#include "render/render_int.h"
#include "vram/vram.h"

// A colour of every channel at full: white as a texel-add colour, one as a FIX factor ((2c + 1) x 511 >> 10 = c).
#define WHITE 0x00FFFFFFu
// The weight of a cross-fade at its end (US_SCENE_LEVEL_FULL, in 1/256).
#define WEIGHT_FULL US_SCENE_LEVEL_FULL

// frame + source.
static const us_gpu_blend_t k_sum = {
    .op = US_GPU_BLEND_ADD, .src = US_GPU_FACTOR_FIX, .dst = US_GPU_FACTOR_FIX, .src_fix = WHITE, .dst_fix = WHITE};
// band - source colour x source alpha (a white source: the coverage taken off).
static const us_gpu_blend_t k_less = {
    .op = US_GPU_BLEND_REVERSE_SUBTRACT, .src = US_GPU_FACTOR_SRC_ALPHA, .dst = US_GPU_FACTOR_FIX, .dst_fix = WHITE};
// target x source colour (the destination's factor is the source colour).
static const us_gpu_blend_t k_times = {.op = US_GPU_BLEND_ADD, .src = US_GPU_FACTOR_FIX, .dst = US_GPU_FACTOR_OTHER};
// target x (1 - source colour).
static const us_gpu_blend_t k_times_rest = {
    .op = US_GPU_BLEND_ADD, .src = US_GPU_FACTOR_FIX, .dst = US_GPU_FACTOR_ONE_MINUS_OTHER};
// source colour x source alpha, replacing (a white source: the coverage written).
static const us_gpu_blend_t k_coverage = {
    .op = US_GPU_BLEND_ADD, .src = US_GPU_FACTOR_SRC_ALPHA, .dst = US_GPU_FACTOR_FIX};

static struct {
    uint32_t grey_list;   // the list the mask palette was written into (0: none yet)
    const uint32_t *grey; // the mask palette in that list's memory
} s;

// ---- the band and the tiles ----------------------------------------------------------------------------------------

// The coverage band: R2's two blur bands back to back as one surface of the screen's width (ruling W4-R23: 136 rows
// at stride 512 a band, two bands a screen).
static us_gpu_surface_t band_surface(void) {
    const us_vram_alloc_t a = us_vram_alloc(US_VRAM_BLUR_BAND_A);
    const us_vram_alloc_t b = us_vram_alloc(US_VRAM_BLUR_BAND_B);
    US_ASSERT(b.offset == a.offset + a.bytes); // spec/vram.toml R2: band B follows band A
    const uint32_t rows = (a.bytes + b.bytes) / (US_VRAM_STRIDE_PX * US_VRAM_PIXEL_BYTES);
    return (us_gpu_surface_t){.offset = a.offset,
                              .stride_px = US_VRAM_STRIDE_PX,
                              .w = US_VRAM_SCREEN_W,
                              .h = rows < US_VRAM_SCREEN_H ? rows : US_VRAM_SCREEN_H};
}

// The band as a texture the GE rendered: nearest, 1:1.
static void bind_band(const us_gpu_surface_t *band) {
    const us_gpu_tex_t tex = {.offset = band->offset,
                              .stride_px = band->stride_px,
                              .log2_w = 9u, // 512 texels: the stride
                              .log2_h = 8u, // 256 rows: the band's at most
                              .format = US_GPU_FORMAT_8888};
    _Static_assert(US_VRAM_STRIDE_PX == 512u && US_VRAM_SCREEN_H <= 512u, "the band texture's size");
    us_gpu_tex_bind(&tex, US_GPU_ORIGIN_VRAM_TARGET);
}

// A picture's tiles to draw: its frame, where it lands, the cells the layers above cover (NULL: none).
typedef struct tiles_t {
    const us_cache_pic_t *pic;
    uint32_t frame;
    const us_render_geo_t *geo;
    const uint32_t *cover;
} tiles_t;

// Whether the pixels [px[0], px[2]) x [px[1], px[3]) meet the rectangle `c`.
static bool meets(const int32_t px[4], const int32_t c[4]) {
    return px[0] < c[2] && c[0] < px[2] && px[1] < c[3] && c[1] < px[3];
}

// The rectangle c as gpu's, moved up by dy rows.
static us_gpu_rect_t rect_of(const int32_t c[4], int32_t dy) {
    return (us_gpu_rect_t){
        .x0 = (int16_t)c[0], .y0 = (int16_t)(c[1] - dy), .x1 = (int16_t)c[2], .y1 = (int16_t)(c[3] - dy)};
}

// Whether piece `p` of a tile of `t` is drawn within `clip` (some pixel on the screen and in it, not left out by the
// cells of the layers above).
static bool piece_drawn(const tiles_t *t, const us_render_piece_t *p, const int32_t clip[4]) {
    return meets(p->px, clip) && (t->cover == NULL || !us_render_covered(t->cover, p->px));
}

// The quad `q` cut to the whole pixels `clip` and given the band's texels under it, 1:1 (texel (x, y - dy) on pixel
// (x, y): exact at whole pixels).
static void band_quad(us_gpu_quad_t *q, const int32_t clip[4], int32_t dy) {
    const int32_t sub = US_GPU_SUB;
    q->x0 = q->x0 > clip[0] * sub ? q->x0 : clip[0] * sub;
    q->y0 = q->y0 > clip[1] * sub ? q->y0 : clip[1] * sub;
    q->x1 = q->x1 < clip[2] * sub ? q->x1 : clip[2] * sub;
    q->y1 = q->y1 < clip[3] * sub ? q->y1 : clip[3] * sub;
    q->u0 = q->x0;
    q->u1 = q->x1;
    q->v0 = q->y0 - dy * sub;
    q->v1 = q->y1 - dy * sub;
}

// Draws piece `p` with the texture bound: with `band` NULL its texels into the target moved up by `dy` rows; with
// `band` the band's texels under it onto the back buffer 1:1 (texel (x, y - dy) on pixel (x, y)), a quad cut to `clip`
// at whole pixels (exactly), a rotated quad cut by the scissor its caller set.
static void piece_into(us_render_piece_t *p, const int32_t clip[4], int32_t dy, const us_gpu_surface_t *band) {
    const int32_t sub = US_GPU_SUB;
    if (p->turned) {
        for (uint32_t k = 0; k < 4u; k++) {
            p->v[k].u = band != NULL ? p->v[k].x : p->v[k].u;
            p->v[k].v = band != NULL ? p->v[k].y - dy * sub : p->v[k].v;
            p->v[k].y = band != NULL ? p->v[k].y : p->v[k].y - dy * sub;
        }
        us_gpu_quad4(p->v);
        return;
    }
    if (band != NULL) {
        band_quad(&p->q, clip, dy);
    } else {
        p->q.y0 -= dy * sub;
        p->q.y1 -= dy * sub;
    }
    us_gpu_sprite_fine(&p->q, US_BUDGET_RENDER_STRIP_PX);
}

// Draws the pieces of tile (tx, ty) of `t` that meet `clip` (piece_into), the tile's texture bound once one does (not
// with `band`: the band is bound).
static void tile_into(const tiles_t *t, uint32_t tx, uint32_t ty, const int32_t clip[4], int32_t dy,
                      const us_gpu_surface_t *band) {
    const us_cache_pic_t *pic = t->pic;
    const uint32_t k = t->frame * (uint32_t)pic->head.tiles_x * pic->head.tiles_y + ty * pic->head.tiles_x + tx;
    us_render_pieces_t it;
    us_render_piece_t p;
    bool bound = band != NULL;
    us_render_pieces_begin(&it, pic, t->geo, tx, ty);
    while (us_render_pieces_next(&it, &p)) {
        if (!piece_drawn(t, &p, clip)) {
            continue;
        }
        if (!bound) {
            us_dma_buf_t buf;
            const us_gpu_tex_t tex = us_render_tile_tex(pic, k, !us_render_geo_unit(t->geo), &buf);
            us_gpu_tex_bind(&tex, US_GPU_ORIGIN_RAM);
            bound = true;
        }
        piece_into(&p, clip, dy, band);
    }
}

// Draws the tiles of `t` that meet `clip` (whole pixels of the screen) under the draw state set: with `band` NULL their
// texels into the target, moved up by `dy` rows (a band's top; a T8 picture's palette loaded first, an I8 mask's is the
// caller's); with `band` the band's texels under the same quads cut to `clip` onto the back buffer 1:1 (texel
// (x, y - dy) on pixel (x, y): cut at whole pixels, exactly), so exactly the pixels the tiles wrote into the band; a
// rotated picture's quads are cut to the band's rows by the scissor.
static void each_tile(const tiles_t *t, const int32_t clip[4], int32_t dy, const us_gpu_surface_t *band) {
    uint32_t r[4];
    us_render_geo_range(t->pic, t->geo, r);
    if (band != NULL) {
        bind_band(band);
        if (t->geo->turned) {
            const us_gpu_rect_t rows = rect_of(clip, 0);
            us_gpu_scissor(&rows);
        }
    } else if (t->pic->head.format == US_RENDER_FORMAT_T8) {
        us_render_palette(t->pic);
    }
    for (uint32_t ty = r[1]; ty < r[3]; ty++) {
        for (uint32_t tx = r[0]; tx < r[2]; tx++) {
            tile_into(t, tx, ty, clip, dy, band);
        }
    }
}

// The pixels the tiles of `t` cover on the screen, their bounding rectangle (empty: c[2] <= c[0]).
static void footprint(const tiles_t *t, int32_t c[4]) {
    uint32_t r[4];
    us_render_geo_range(t->pic, t->geo, r);
    c[0] = (int32_t)US_VRAM_SCREEN_W;
    c[1] = (int32_t)US_VRAM_SCREEN_H;
    c[2] = 0;
    c[3] = 0;
    for (uint32_t ty = r[1]; ty < r[3]; ty++) {
        for (uint32_t tx = r[0]; tx < r[2]; tx++) {
            us_render_pieces_t it;
            us_render_piece_t p;
            us_render_pieces_begin(&it, t->pic, t->geo, tx, ty);
            while (us_render_pieces_next(&it, &p)) {
                c[0] = p.px[0] < c[0] ? p.px[0] : c[0];
                c[1] = p.px[1] < c[1] ? p.px[1] : c[1];
                c[2] = p.px[2] > c[2] ? p.px[2] : c[2];
                c[3] = p.px[3] > c[3] ? p.px[3] : c[3];
            }
        }
    }
}

// The rows of `c` within the band at row y0 of `band` into *out; false when none.
static bool in_band(const int32_t c[4], int32_t y0, const us_gpu_surface_t *band, int32_t out[4]) {
    const int32_t y1 = y0 + (int32_t)band->h;
    out[0] = c[0];
    out[1] = c[1] > y0 ? c[1] : y0;
    out[2] = c[2];
    out[3] = c[3] < y1 ? c[3] : y1;
    return out[3] > out[1] && out[2] > out[0];
}

// ---- levels --------------------------------------------------------------------------------------------------------

// A level (0 .. US_SCENE_LEVEL_FULL) times a weight (0 .. WEIGHT_FULL) as a byte, rounded.
static uint32_t byte_of(uint32_t level, uint32_t weight) {
    const uint32_t full = US_SCENE_LEVEL_FULL * WEIGHT_FULL;
    return (level * weight * 255u + full / 2u) / full;
}

// A vertex colour of colour byte `c` darkened by `tint` (render.md section 10's layer colour) and alpha byte `a`.
static uint32_t colour(uint32_t c, uint32_t a, uint32_t tint) {
    const uint32_t d = (c * (US_SCENE_LEVEL_FULL - tint) + US_SCENE_LEVEL_FULL / 2u) / US_SCENE_LEVEL_FULL;
    return a << 24u | d * 0x010101u;
}

// ---- cross-fades (render.md section 9) -----------------------------------------------------------------------------

// A fixed factor's largest byte: one.
#define FIX_MAX 255u

// A cross-fading picture's share `weight` (1/256) at `level` (1/256), darkened by `tint`, as the fixed factor its
// colour pass adds it with: floor(level weight (256 - tint) / 2^16), at most 255. Under the GE's blend product
// ((2c + 1)(2f + 1)) >> 10 (provenance.md PF-13) colour c at factor f gives
// floor(c f / 256 + (c + f) / 512 + 1 / 1024): the two pictures' factors sum to 256 at full level, so their products
// carry half an LSB between them above c f / 256 and their two round-downs centre on the exact mix; with pass 1's one
// rounding class G stays within 2 LSB of it on every input (render.md section 9; test_render_cover.c enumerates every
// input).
static uint32_t share(uint32_t level, uint32_t weight, uint32_t tint) {
    const uint32_t full = US_SCENE_LEVEL_FULL;
    const uint32_t f = level * weight * (full - tint) / (full * full);
    return f < FIX_MAX ? f : FIX_MAX;
}

// The blend that adds the source times the fixed factor `f` (a grey) to the frame.
static us_gpu_blend_t add_at(uint32_t f) {
    return (us_gpu_blend_t){.op = US_GPU_BLEND_ADD,
                            .src = US_GPU_FACTOR_FIX,
                            .dst = US_GPU_FACTOR_FIX,
                            .src_fix = f * 0x010101u,
                            .dst_fix = WHITE};
}

// Inside class C's box: the band K = 1 - (1 - t) o a_O - t o a_N, band by band (white, less each picture's coverage at
// its weight through the texel addition), then the frame times K.
static void cover_box(const us_render_layer_t *l, const tiles_t *old, const tiles_t *now, uint32_t a_old,
                      uint32_t a_new) {
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const us_gpu_surface_t band = band_surface();
    for (int32_t y0 = 0; y0 < l->box[3]; y0 += (int32_t)band.h) {
        int32_t c[4];
        if (!in_band(l->box, y0, &band, c)) {
            continue;
        }
        const us_gpu_rect_t r = rect_of(c, y0);
        us_gpu_target(&band);
        us_gpu_blend(NULL);
        us_gpu_fill(&r, 0xFFFFFFFFu);
        us_gpu_scissor(&r);
        us_gpu_blend(&k_less);
        us_gpu_tex_add(a_old << 24u | WHITE);
        each_tile(old, c, y0, NULL);
        us_gpu_tex_add(a_new << 24u | WHITE);
        each_tile(now, c, y0, NULL);
        us_gpu_target(&back);
        us_gpu_modulate(0xFFFFFFFFu);
        us_gpu_blend(&k_times);
        bind_band(&band);
        const int32_t sub = US_GPU_SUB;
        const us_gpu_quad_t q = {.x0 = c[0] * sub,
                                 .y0 = c[1] * sub,
                                 .x1 = c[2] * sub,
                                 .y1 = c[3] * sub,
                                 .u0 = c[0] * sub,
                                 .v0 = (c[1] - y0) * sub,
                                 .u1 = c[2] * sub,
                                 .v1 = (c[3] - y0) * sub};
        us_gpu_sprite_fine(&q, US_BUDGET_RENDER_STRIP_PX);
    }
}

void us_render_xfade(const us_render_layer_t *l) {
    US_ASSERT(l->kind == US_RENDER_XFADE_G || l->kind == US_RENDER_XFADE_C);
    const tiles_t old = {.pic = l->other, .frame = 0u, .geo = &l->other_geo, .cover = l->cover};
    const tiles_t now = {.pic = l->pic, .frame = l->frame, .geo = &l->geo, .cover = l->cover};
    const uint32_t a_old = byte_of(l->level, WEIGHT_FULL - l->weight);
    const uint32_t a_new = byte_of(l->level, l->weight);
    const int32_t screen[4] = {0, 0, (int32_t)US_VRAM_SCREEN_W, (int32_t)US_VRAM_SCREEN_H};
    // the pictures' colours at their weights: their texels as they are, each times its share as a fixed factor (the
    // design's FIX(1 - t), FIX(t))
    const uint32_t f_old = share(l->level, WEIGHT_FULL - l->weight, l->tint);
    const uint32_t f_new = share(l->level, l->weight, l->tint);
    if (l->blend == US_RENDER_OVER) {
        // (1) the frame times 1 - o a (a the pictures' common alpha, O's) and (2) plus (1 - t) o O_p in one pass
        // outside the box: the two blend products of the passes, each rounded down, summed as the two passes summed
        // them (the first's source term is zero, the second keeps the frame whole), so the frame is exactly theirs
        // (lane HITCHGE: a pass of the old picture less a fade)
        const uint32_t o = byte_of(l->level, WEIGHT_FULL);
        us_gpu_modulate(o << 24u | WHITE);
        const us_gpu_blend_t cut = {.op = US_GPU_BLEND_ADD,
                                    .src = US_GPU_FACTOR_FIX,
                                    .dst = US_GPU_FACTOR_ONE_MINUS_SRC_ALPHA,
                                    .src_fix = f_old * 0x010101u};
        us_gpu_blend(&cut);
        if (l->kind == US_RENDER_XFADE_G) {
            each_tile(&old, screen, 0, NULL);
        } else {
            const int32_t *b = l->box;
            const int32_t w = screen[2];
            const int32_t h = screen[3];
            const int32_t around[4][4] = {
                {0, 0, w, b[1]}, {0, b[3], w, h}, {0, b[1], b[0], b[3]}, {b[2], b[1], w, b[3]}};
            for (uint32_t i = 0; i < 4u; i++) {
                if (around[i][2] > around[i][0] && around[i][3] > around[i][1]) {
                    const us_gpu_rect_t r = rect_of(around[i], 0);
                    us_gpu_scissor(&r);
                    each_tile(&old, around[i], 0, NULL);
                }
            }
            const us_gpu_surface_t back = us_gpu_back_buffer();
            us_gpu_target(&back); // the whole screen the scissor again
            cover_box(l, &old, &now, a_old, a_new);
            // (2) inside the box, over the frame the band scaled
            if (f_old > 0u && b[2] > b[0] && b[3] > b[1]) {
                us_gpu_modulate(0xFFFFFFFFu);
                const us_gpu_blend_t add = add_at(f_old);
                us_gpu_blend(&add);
                const us_gpu_rect_t r = rect_of(b, 0);
                us_gpu_scissor(&r);
                each_tile(&old, b, 0, NULL);
                us_gpu_target(&back);
            }
        }
    } else if (f_old > 0u) {
        // (2) over the screen
        us_gpu_modulate(0xFFFFFFFFu);
        const us_gpu_blend_t add = add_at(f_old);
        us_gpu_blend(&add);
        each_tile(&old, screen, 0, NULL);
    }
    // (3) plus t o N_p over the screen
    if (f_new > 0u) {
        us_gpu_modulate(0xFFFFFFFFu);
        const us_gpu_blend_t add = add_at(f_new);
        us_gpu_blend(&add);
        each_tile(&now, screen, 0, NULL);
    }
    us_gpu_blend(NULL);
}

// ---- masks (render.md section 5) -----------------------------------------------------------------------------------

// Loads the mask's palette: entry m the grey m - 1 (0 at 0), so the band times it is within one LSB of A-5's
// floor(a m / 256) (analysis note A-5 section 3.3); written once a list.
static void grey_clut(void) {
    const uint32_t list = us_gpu_list_number();
    if (s.grey_list != list) {
        uint32_t *pal = us_gpu_list_memory(US_GPU_CLUT_ENTRIES * 4u);
        for (uint32_t m = 0; m < US_GPU_CLUT_ENTRIES; m++) {
            pal[m] = 0xFF000000u | (m == 0u ? 0u : m - 1u) * 0x010101u;
        }
        s.grey = pal;
        s.grey_list = list;
    }
    us_gpu_clut(s.grey, US_GPU_CLUT_8888, US_GPU_CLUT_ENTRIES, 0u);
}

// The band's rows `c` (screen pixels, the band at row y0) times the mask, which is fixed to the canvas.
static void times_mask(const us_render_layer_t *l, const int32_t c[4], int32_t y0) {
    const tiles_t mask = {.pic = l->other, .frame = 0u, .geo = &l->other_geo, .cover = NULL};
    const us_gpu_rect_t r = rect_of(c, y0);
    us_gpu_scissor(&r);
    us_gpu_modulate(0xFFFFFFFFu);
    us_gpu_blend(&k_times);
    grey_clut();
    each_tile(&mask, c, y0, NULL);
}

void us_render_masked(const us_render_layer_t *l) {
    US_ASSERT(l->kind == US_RENDER_MASKED && l->other != NULL);
    const tiles_t pic = {.pic = l->pic, .frame = l->frame, .geo = &l->geo, .cover = l->cover};
    int32_t f[4];
    footprint(&pic, f);
    const uint32_t o = byte_of(l->level, WEIGHT_FULL);
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const us_gpu_surface_t band = band_surface();
    for (int32_t y0 = 0; y0 < f[3]; y0 += (int32_t)band.h) {
        int32_t c[4];
        if (!in_band(f, y0, &band, c)) {
            continue;
        }
        us_gpu_target(&band);
        if (l->blend == US_RENDER_OVER) {
            // (1) K = a o: white through the texel addition, alpha a o
            us_gpu_tex_add(o << 24u | WHITE);
            us_gpu_blend(&k_coverage);
            each_tile(&pic, c, y0, NULL);
            times_mask(l, c, y0); // (2)
            // (3) the frame times 1 - K under the picture
            us_gpu_target(&back);
            us_gpu_modulate(0xFFFFFFFFu);
            us_gpu_blend(&k_times_rest);
            each_tile(&pic, c, y0, &band);
            us_gpu_target(&band);
        }
        // (4) K = P o
        us_gpu_modulate(colour(o, o, l->tint));
        us_gpu_blend(NULL);
        each_tile(&pic, c, y0, NULL);
        times_mask(l, c, y0); // (5)
        // (6) the frame plus K under the picture
        us_gpu_target(&back);
        us_gpu_modulate(0xFFFFFFFFu);
        us_gpu_blend(&k_sum);
        each_tile(&pic, c, y0, &band);
    }
    us_gpu_target(&back);
    us_gpu_blend(NULL);
    us_gpu_modulate(0xFFFFFFFFu);
}
