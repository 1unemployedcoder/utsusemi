// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of render's composites on the GE (T-RENDER-REC; render.md sections 5 and 9, ruling W4-R23) over gpu's host
// recorder, synthetic scenes and unit pair tables: the pair looked up by (current picture, new picture); class G's
// two passes, the old picture once (the frame cut by its alpha and its colour added in one draw), the new once; class
// C's passes outside its box (the scissor around it), the coverage band in R2 inside it (white,
// less each picture's coverage by a reverse subtraction of the texel addition, the frame times it), the box placed by
// the pair's common frame and halved outward with the resampler's reach to the variants drawn, band by band; the listed
// approximation, a pair the table lacks and a pair off one scale lattice drawn as class X; a masked picture's six
// passes per band (coverage, times the mask through its grey palette, the frame times one less it, the colour, times
// the mask, the frame plus it), its mask fixed to the canvas, an added picture's three, a mask that is no I8 refused;
// no VRAM read that the list did not write (INV-GPU-8) and no pass sampling its own target (INV-GPU-7). Synthetic
// pictures only (us_test_render.h).

#include "gen/us_tests.h"
#include "gpu/gpu_port.h"
#include "us_test_render.h"

enum { METHOD_G = 0, METHOD_C = 1, METHOD_X = 2, METHOD_X_NEW = 3, BLOCK_HEADER = 64, PAIR_BYTES = 20, PAIRS_MAX = 4 };

// One pair-table entry (formats.toml [unit.pair]).
typedef struct pair_t {
    uint32_t from;
    uint32_t to;
    uint32_t method;
    uint32_t box[4];
} pair_t;

static US_ALIGNED(64) uint8_t s_block[BLOCK_HEADER + PAIRS_MAX * PAIR_BYTES];

// Gives the scene a unit block whose pair table holds `n` entries (sorted by the caller), every other section empty.
static void table(const pair_t *p, uint32_t n) {
    us_test_fill(s_block, 0, sizeof s_block);
    us_test_put32(s_block + 20, n); // [unit.block] pairs
    for (uint32_t i = 0; i < n; i++) {
        uint8_t *e = s_block + BLOCK_HEADER + (size_t)i * PAIR_BYTES;
        us_test_put32(e, p[i].from);
        us_test_put32(e + 4, p[i].to);
        e[8] = (uint8_t)p[i].method;
        for (uint32_t k = 0; k < 4u; k++) {
            us_test_put16(e + 10 + (size_t)2 * k, p[i].box[k]);
        }
    }
    US_TEST_CHECK(us_scene_unit(&s_scene, s_block, BLOCK_HEADER + n * PAIR_BYTES) == US_OK);
}

// Cross-fades object `idx` to `asset` with its origin (ox, oy) over `ms`.
static void xfade(uint32_t idx, uint32_t asset, int32_t ox, int32_t oy, uint32_t ms) {
    us_op_t op = {.code = US_OP_OBJ_XFADE};
    op.u.obj_xfade =
        (us_op_obj_xfade_t){.obj = idx, .asset = asset, .origin_x = ox * SUB, .origin_y = oy * SUB, .time = ms};
    apply(&op, NULL);
}

static void mask(uint32_t idx, uint32_t asset) {
    us_op_t op = {.code = US_OP_OBJ_MASK};
    op.u.obj_mask = (us_op_obj_mask_t){.obj = idx, .mask = asset};
    apply(&op, NULL);
}

// The first event in [from, s_n1) that is a blend equation of `op` with factors `src`, `dst` and the source's fixed
// colour `src_fix`; s_n1 when none.
static uint32_t blend_fix(uint32_t from, us_gpu_blend_op_t op, us_gpu_factor_t src, us_gpu_factor_t dst,
                          uint32_t src_fix) {
    for (uint32_t i = from; i < s_n1; i++) {
        const us_gpu_host_event_t *e = ev(i);
        if (e->kind == US_GPU_HOST_BLEND && e->blend.op == op && e->blend.src == src && e->blend.dst == dst &&
            e->blend.src_fix == src_fix) {
            return i;
        }
    }
    return s_n1;
}

// blend_fix of a source term without a fixed colour, or a fixed zero.
static uint32_t blend_of(uint32_t from, us_gpu_blend_op_t op, us_gpu_factor_t src, us_gpu_factor_t dst) {
    return blend_fix(from, op, src, dst, 0u);
}

// The blend that adds the source to the target: both factors fixed at one.
static uint32_t sum_of(uint32_t from) {
    return blend_fix(from, US_GPU_BLEND_ADD, US_GPU_FACTOR_FIX, US_GPU_FACTOR_FIX, 0xFFFFFFu);
}

// The blend that adds the source at the fixed factor `f` (a grey) to the target kept whole: a cross-fade's colour pass.
static uint32_t add_at(uint32_t from, uint32_t f) {
    const uint32_t i = blend_fix(from, US_GPU_BLEND_ADD, US_GPU_FACTOR_FIX, US_GPU_FACTOR_FIX, f * 0x010101u);
    return i < s_n1 && ev(i)->blend.dst_fix == 0xFFFFFFu ? i : s_n1;
}

// The blend that cuts the target by the source's alpha and adds the source at the fixed factor `f` (a grey): class G's
// first pass, the old picture's (render.md section 9).
static uint32_t cut_at(uint32_t from, uint32_t f) {
    return blend_fix(from, US_GPU_BLEND_ADD, US_GPU_FACTOR_FIX, US_GPU_FACTOR_ONE_MINUS_SRC_ALPHA,
                     (f < 255u ? f : 255u) * 0x010101u);
}

// The first event in [from, s_n1) of `kind` whose colour is `a`; s_n1 when none.
static uint32_t colour_of(us_gpu_host_kind_t kind, uint32_t a, uint32_t from) {
    for (uint32_t i = from; i < s_n1; i++) {
        if (ev(i)->kind == kind && ev(i)->a == a) {
            return i;
        }
    }
    return s_n1;
}

// The first event in [from, s_n1) that makes the coverage band the target; s_n1 when none.
static uint32_t band_target(uint32_t from) {
    for (uint32_t i = from; i < s_n1; i++) {
        const us_gpu_host_event_t *e = ev(i);
        if (e->kind == US_GPU_HOST_TARGET && e->surface.offset == US_VRAM_BLUR_BAND_A_OFFSET) {
            return i;
        }
    }
    return s_n1;
}

// The first event in [from, s_n1) that binds the coverage band as a texture; s_n1 when none.
static uint32_t band_bind(uint32_t from) {
    for (uint32_t i = from; i < s_n1; i++) {
        if (ev(i)->kind == US_GPU_HOST_TEX && ev(i)->tex.ram == NULL &&
            ev(i)->tex.offset == US_VRAM_BLUR_BAND_A_OFFSET) {
            return i;
        }
    }
    return s_n1;
}

static bool is_rect(const us_gpu_rect_t *r, int32_t x0, int32_t y0, int32_t x1, int32_t y1) {
    return r->x0 == x0 && r->y0 == y0 && r->x1 == x1 && r->y1 == y1;
}

// A level times a weight as the composites' byte (render_cover.c): full opacity.
static uint32_t byte_at(uint32_t weight) {
    return (FULL * weight * 255u + FULL * FULL / 2u) / (FULL * FULL);
}

// The new picture's weight object `idx` cross-fades at (render_plan.c: the progress rounded up to 1/256).
static uint32_t weight_of(uint32_t idx) {
    us_scene_obj_view_t o;
    us_scene_obj_view(&s_scene, idx, &o);
    return (o.xfade_progress + 255u) >> 8u;
}

// A cross-fade from O1 to O6 at (100, 60), origins (10, 20), a frame into its second.
static void fade_o1_o6(const pair_t *p, int32_t y) {
    start();
    background(B2);
    object(0, O1, 100, y, 10, 20, ONE, US_BLEND_ALPHA);
    drawn();
    table(p, 1);
    xfade(0, O6, 10, 20, 1000);
    drawn();
    drawn();
}

// ---- the tests -----------------------------------------------------------------------------------------------------

// Class G (render.md section 9): the frame times 1 - o a and O added at its weight in one pass (O drawn, its alpha
// through the vertex alpha, its colour as it is: the source term at O's weight as a fixed factor, the destination one
// minus the source alpha), then N added with its texels as they are at its weight as a fixed factor (in 1/256 at full
// level); O drawn once; no band.
static void test_class_g(void) {
    const pair_t g = {.from = O1, .to = O6, .method = METHOD_G};
    fade_o1_o6(&g, 60);
    const uint32_t w = weight_of(0);
    const uint32_t cut = cut_at(s_n0, FULL - w);
    const uint32_t f_new = add_at(cut, w);
    US_TEST_CHECK(w > 0u && w < FULL && cut < s_n1 && f_new < s_n1);
    US_TEST_CHECK(bind_of(O1, 0, cut, f_new) < f_new && (ev(cut - 1u)->a & 0xFFFFFFu) == 0xFFFFFFu &&
                  ev(cut - 1u)->kind == US_GPU_HOST_MODULATE && ev(cut - 1u)->a >> 24u == byte_at(FULL));
    US_TEST_CHECK(colour_of(US_GPU_HOST_MODULATE, 0xFFFFFFFFu, cut) < bind_of(O6, 0, f_new, s_n1));
    US_TEST_CHECK(bind_of(O1, 0, f_new, s_n1) == s_n1); // O is not drawn again
    US_TEST_CHECK(f_new < bind_of(O6, 0, f_new, s_n1) && bind_of(O6, 0, f_new, s_n1) < s_n1);
    US_TEST_CHECK(band_target(s_n0) == s_n1 && find(US_GPU_HOST_TEX_ADD, s_n0, s_n1) == s_n1);
    US_TEST_CHECK(us_gpu_host_stale_reads() == 0u && us_gpu_host_self_reads() == 0u);
}

// Class C at the pair's own scale: the box's blocks in the common frame (both pictures' crops at 0, origins 10, 20: its
// corner at (-10, -20) about the origin) land at (106, 56) .. (130, 88); outside it the frame times 1 - o a plus O at
// its weight through the four scissors around it; inside, the band white, less O's and N's coverage at their weights,
// then the frame times it, then O added at its weight within the box's scissor; N added after over the screen.
static void test_class_c(void) {
    const pair_t c = {.from = O1, .to = O6, .method = METHOD_C, .box = {4, 2, 10, 6}};
    fade_o1_o6(&c, 60);
    const uint32_t w = weight_of(0);
    const uint32_t cut = cut_at(s_n0, FULL - w);
    const uint32_t bt = band_target(cut);
    const int32_t around[4][4] = {{0, 0, 480, 56}, {0, 88, 480, 272}, {0, 56, 106, 88}, {130, 56, 480, 88}};
    uint32_t at = cut;
    for (uint32_t i = 0; i < 4u; i++) {
        at = find(US_GPU_HOST_SCISSOR, at + 1u, bt);
        US_TEST_CHECK(at < bt && is_rect(&ev(at)->r, around[i][0], around[i][1], around[i][2], around[i][3]));
        US_TEST_CHECK(i != 0u || bind_of(O1, 0, at, bt) < bt);
    }
    const uint32_t fill = find(US_GPU_HOST_FILL, bt, s_n1);
    US_TEST_CHECK(bt < s_n1 && ev(bt)->surface.h == 136u && fill < s_n1 && ev(fill)->a == 0xFFFFFFFFu);
    US_TEST_CHECK(is_rect(&ev(fill)->r, 106, 56, 130, 88));
    const uint32_t less = blend_of(fill, US_GPU_BLEND_REVERSE_SUBTRACT, US_GPU_FACTOR_SRC_ALPHA, US_GPU_FACTOR_FIX);
    const uint32_t t_old = colour_of(US_GPU_HOST_TEX_ADD, byte_at(FULL - w) << 24u | 0xFFFFFFu, less);
    const uint32_t t_new = colour_of(US_GPU_HOST_TEX_ADD, byte_at(w) << 24u | 0xFFFFFFu, t_old);
    US_TEST_CHECK(less < t_old && t_old < bind_of(O1, 0, t_old, t_new) && t_new < bind_of(O6, 0, t_new, s_n1));
    const uint32_t times = blend_of(t_new, US_GPU_BLEND_ADD, US_GPU_FACTOR_FIX, US_GPU_FACTOR_OTHER);
    const uint32_t kb = band_bind(times);
    const uint32_t q = find(US_GPU_HOST_SPRITE, kb, s_n1);
    US_TEST_CHECK(times < kb && kb < q && q < s_n1);
    US_TEST_CHECK(ev(q)->q.x0 == 106 * SUB && ev(q)->q.y0 == 56 * SUB && ev(q)->q.u0 == 106 * SUB &&
                  ev(q)->q.v0 == 56 * SUB);
    const uint32_t inside = add_at(q, FULL - w);
    const uint32_t box = find(US_GPU_HOST_SCISSOR, inside, s_n1);
    US_TEST_CHECK(inside < s_n1 && box < bind_of(O1, 0, inside, s_n1) && is_rect(&ev(box)->r, 106, 56, 130, 88));
    US_TEST_CHECK(add_at(inside, w) < s_n1);
    US_TEST_CHECK(us_gpu_host_stale_reads() == 0u && us_gpu_host_self_reads() == 0u);
}

// The same box across the bands' edge (rows 128 .. 160): a band each, the second's rows moved up by 136.
static void test_class_c_bands(void) {
    const pair_t c = {.from = O1, .to = O6, .method = METHOD_C, .box = {4, 2, 10, 6}};
    fade_o1_o6(&c, 132);
    const uint32_t b1 = band_target(s_n0);
    const uint32_t b2 = band_target(b1 + 1u);
    const uint32_t f2 = find(US_GPU_HOST_FILL, b2, s_n1);
    US_TEST_CHECK(b2 < s_n1 && is_rect(&ev(find(US_GPU_HOST_FILL, b1, b2))->r, 106, 128, 130, 136));
    US_TEST_CHECK(f2 < s_n1 && is_rect(&ev(f2)->r, 106, 0, 130, 24));
    const uint32_t q2 = find(US_GPU_HOST_SPRITE, band_bind(f2), s_n1);
    US_TEST_CHECK(q2 < s_n1 && ev(q2)->q.y0 == 136 * SUB && ev(q2)->q.v0 == 0 && ev(q2)->q.v1 == 24 * SUB);
    US_TEST_CHECK(us_gpu_host_stale_reads() == 0u && us_gpu_host_self_reads() == 0u);
}

// The box halved to the variants drawn (render.md section 9): O4 and O6 at their halves O5 and O7 (scale 1/2, the
// object at 1/2): the blocks (2, 1) .. (5, 3) at the pair's scale, corner 0, halved outward and widened by the reach
// (3 stored pixels) once: stored columns 1 .. 13 and rows 1 .. 15, one screen pixel each from the anchor (200, 100).
// A pair whose pictures draw at different scales (O2 has no half) is off one lattice: class X, O over N.
static void test_halved(void) {
    start();
    background(B2);
    object(0, O4, 200, 100, 0, 0, ONE / 2u, US_BLEND_ALPHA);
    drawn();
    const pair_t p[2] = {{.from = O4, .to = O2, .method = METHOD_C, .box = {2, 1, 5, 3}},
                         {.from = O4, .to = O6, .method = METHOD_C, .box = {2, 1, 5, 3}}};
    table(p, 2);
    xfade(0, O6, 0, 0, 1000);
    drawn();
    drawn();
    const uint32_t fill = find(US_GPU_HOST_FILL, band_target(s_n0), s_n1);
    US_TEST_CHECK(fill < s_n1 && is_rect(&ev(fill)->r, 201, 101, 213, 115));
    US_TEST_CHECK(bind_of(O5, 0, s_n0, s_n1) < s_n1 && bind_of(O7, 0, s_n0, s_n1) < s_n1);
    US_TEST_CHECK(bind_of(O4, 0, s_n0, s_n1) == s_n1 && bind_of(O6, 0, s_n0, s_n1) == s_n1);
    const us_cache_pic_t *first = NULL; // ruling LR-83: O4's first level, above the one drawn, was never read
    US_TEST_CHECK(us_cache_held(O4, &first) == US_CACHE_ABSENT);
    start();
    background(B2);
    object(0, O4, 200, 100, 0, 0, ONE / 2u, US_BLEND_ALPHA);
    drawn();
    table(p, 2);
    xfade(0, O2, 0, 0, 1000);
    drawn();
    drawn();
    US_TEST_CHECK(band_target(s_n0) == s_n1 && find(US_GPU_HOST_TEX_ADD, s_n0, s_n1) == s_n1);
    const uint32_t now = bind_of(O2, 0, s_n0, s_n1);
    US_TEST_CHECK(now < s_n1 && bind_of(O5, 0, now, s_n1) < s_n1);
}

// Class X (render.md section 9): the listed approximation, and a pair the table lacks (logged), draw the new picture
// and over it the old one at the share left, plain layers; a pair given the other order, the old one and over it the
// new one at its share.
static void test_class_x(void) {
    const pair_t x = {.from = O1, .to = O6, .method = METHOD_X};
    const pair_t other = {.from = O2, .to = O6, .method = METHOD_G};
    for (uint32_t k = 0; k < 2u; k++) {
        fade_o1_o6(k == 0u ? &x : &other, 60);
        const uint32_t now = bind_of(O6, 0, s_n0, s_n1);
        US_TEST_CHECK(now < bind_of(O1, 0, now, s_n1) && bind_of(O1, 0, now, s_n1) < s_n1);
        US_TEST_CHECK(sum_of(s_n0) == s_n1);
        US_TEST_CHECK(band_target(s_n0) == s_n1);
    }
    // the other order (method 3), which the converter gives a pair whose new picture covers more beyond the old one
    // than the old does beyond it: the old picture first, the new one over it at its share
    const pair_t flipped = {.from = O1, .to = O6, .method = METHOD_X_NEW};
    fade_o1_o6(&flipped, 60);
    const uint32_t old = bind_of(O1, 0, s_n0, s_n1);
    const bool new_over_old = old < bind_of(O6, 0, old, s_n1) && bind_of(O6, 0, old, s_n1) < s_n1;
    US_TEST_CHECK(new_over_old);
    US_TEST_CHECK(sum_of(s_n0) == s_n1 && band_target(s_n0) == s_n1);
}

// The six passes of one band of a masked picture (ruling W4-R23) from event `from`: into the band O1's coverage
// (texels added to white at full alpha, written by their alpha), times the mask through the grey palette within the
// band's rows of the picture `rows`, the frame times one less the band under the picture (cut to those rows), the
// colour into the band, times the mask, the frame plus the band; tile sprites into the band moved up by `dy` rows. The
// event after them.
static uint32_t masked_band(uint32_t from, const int32_t rows[4], int32_t dy) {
    const uint32_t bt = band_target(from);
    const uint32_t add = find(US_GPU_HOST_TEX_ADD, bt, s_n1);
    const uint32_t cov = blend_of(add, US_GPU_BLEND_ADD, US_GPU_FACTOR_SRC_ALPHA, US_GPU_FACTOR_FIX);
    const uint32_t b = bind_of(O1, 0, cov, s_n1);
    const uint32_t sp = find(US_GPU_HOST_SPRITE, b, s_n1);
    US_TEST_CHECK(bt < add && ev(add)->a == 0xFFFFFFFFu && cov < b && b < sp && sp < s_n1);
    US_TEST_CHECK(ev(sp)->q.y0 <= (rows[1] - dy) * SUB && ev(sp)->q.y0 > (rows[1] - dy - 2) * SUB - 126 * SUB);
    const uint32_t sc = find(US_GPU_HOST_SCISSOR, sp, s_n1);
    const uint32_t clut = find(US_GPU_HOST_CLUT, sc, s_n1);
    US_TEST_CHECK(sc < s_n1 && is_rect(&ev(sc)->r, rows[0], rows[1] - dy, rows[2], rows[3] - dy));
    US_TEST_CHECK(blend_of(sc, US_GPU_BLEND_ADD, US_GPU_FACTOR_FIX, US_GPU_FACTOR_OTHER) < clut && clut < s_n1);
    const uint32_t *grey = ev(clut)->ptr;
    US_TEST_CHECK(grey != NULL && ev(clut)->c == 256u);
    US_TEST_CHECK(grey == NULL || (grey[0] == 0xFF000000u && grey[1] == 0xFF000000u && grey[255] == 0xFFFEFEFEu));
    US_TEST_CHECK(bind_of(M, 0, clut, s_n1) < s_n1 || bind_of(M, 2, clut, s_n1) < s_n1);
    const uint32_t rest = blend_of(clut, US_GPU_BLEND_ADD, US_GPU_FACTOR_FIX, US_GPU_FACTOR_ONE_MINUS_OTHER);
    const uint32_t kb = band_bind(rest);
    const uint32_t ks = find(US_GPU_HOST_SPRITE, kb, s_n1);
    US_TEST_CHECK(rest < kb && ks < s_n1 && ev(ks)->q.u0 == ev(ks)->q.x0 && ev(ks)->q.v0 == ev(ks)->q.y0 - dy * SUB);
    US_TEST_CHECK(ev(ks)->q.y0 >= rows[1] * SUB && ev(ks)->q.y1 <= rows[3] * SUB && ev(ks)->q.x0 >= rows[0] * SUB);
    const uint32_t colour = colour_of(US_GPU_HOST_MODULATE, 0xFFFFFFFFu, band_target(ks));
    const uint32_t sum = sum_of(colour);
    US_TEST_CHECK(colour < bind_of(O1, 0, colour, s_n1) && find(US_GPU_HOST_CLUT, colour, sum) < sum && sum < s_n1);
    const uint32_t end = band_bind(sum);
    US_TEST_CHECK(end < s_n1 && find(US_GPU_HOST_SPRITE, end, s_n1) < s_n1);
    return end + 1u;
}

// A masked picture (OBJ_MASK; render.md section 5, ruling W4-R23): O1 at (100, 50) through the camera's offset 8
// covers the screen's rows 42 .. 272, so two bands, each with the six passes; an added picture draws only the last
// three; a mask that is no I8 picture is refused.
static void test_masked(void) {
    start();
    background(B2);
    camera(8, ONE);
    object(0, O1, 100, 50, 0, 0, ONE, US_BLEND_ALPHA);
    mask(0, M);
    drawn();
    drawn();
    const int32_t rows0[4] = {100, 42, 352, 136};
    const int32_t rows1[4] = {100, 136, 352, 272};
    const uint32_t next = masked_band(s_n0, rows0, 0);
    (void)masked_band(next, rows1, 136);
    US_TEST_CHECK(us_gpu_host_stale_reads() == 0u && us_gpu_host_self_reads() == 0u);
    object(0, O1, 100, 50, 0, 0, ONE, US_BLEND_ADD);
    mask(0, M);
    drawn();
    US_TEST_CHECK(band_target(s_n0) < s_n1 && find(US_GPU_HOST_TEX_ADD, s_n0, s_n1) == s_n1);
    US_TEST_CHECK(blend_of(s_n0, US_GPU_BLEND_ADD, US_GPU_FACTOR_FIX, US_GPU_FACTOR_ONE_MINUS_OTHER) == s_n1);
    object(0, O1, 100, 50, 0, 0, ONE, US_BLEND_ALPHA);
    mask(0, O2);
    us_err_t err = US_OK;
    for (uint32_t i = 0; i < 4u && err == US_OK; i++) {
        US_TEST_CHECK(us_render_frame_begin() == US_OK && us_scene_advance(&s_scene, s_now) == US_OK);
        err = us_render_draw(&s_scene, &s_text, s_now);
        us_render_frame_end();
        pump();
    }
    US_TEST_CHECK(err == US_E_PACK_ASSET);
}

// T8 pictures in a composite (render.md section 10): each picture's palette is copied into the list once, however
// many passes draw it (a list holds few spans of its memory), and loaded before each pass that draws it.
static void test_t8_palettes(void) {
    start();
    object(0, T1, 100, 60, 0, 0, ONE, US_BLEND_ALPHA);
    drawn();
    const pair_t g = {.from = T1, .to = T2, .method = METHOD_G};
    table(&g, 1);
    xfade(0, T2, 0, 0, 1000);
    drawn();
    drawn();
    uint32_t copies = 0;
    uint32_t loads = 0;
    for (uint32_t i = s_n0; i < s_n1; i++) {
        copies += ev(i)->kind == US_GPU_HOST_LIST_MEMORY && ev(i)->a == 1024u ? 1u : 0u;
        loads += ev(i)->kind == US_GPU_HOST_CLUT ? 1u : 0u;
    }
    US_TEST_CHECK(copies == 2u && loads == 2u); // a pass of each picture
}

// ---- class G's error bound (render.md section 9) -------------------------------------------------------------------

// The GE's arithmetic on colour bytes: the blend product of a byte and a factor byte, saturated sums (provenance.md
// PF-13; the PSP confirmed it on every pixel), and a texel byte modulated by a vertex byte as PPSSPP's software
// renderer does it, measured as a black box (engine/tests/psp/fx/model.h; Check 3's T-HW-REG probe asks the PSP).
static uint32_t ge_mul(uint32_t c, uint32_t f) {
    return ((2u * c + 1u) * (2u * f + 1u)) >> 10u;
}

static uint32_t ge_mod(uint32_t t, uint32_t c) {
    return t * (c + 1u) >> 8u;
}

enum { PASSES_MAX = 4, LONG_MS = 25600, STEP_US = 100000, DEN = 255 * 256 };

// One pass of a composite as the record holds it: the picture it draws, the texture function (the texel addition, or
// a modulation by `colour`: 0xFFFFFFFF the texels as they are), whether it blends and how.
typedef struct pass_t {
    uint32_t asset;
    uint32_t colour;
    bool add;
    bool blended;
    us_gpu_blend_t blend;
} pass_t;

// Whether event i binds a tile of `asset`.
static bool binds(uint32_t i, uint32_t asset) {
    const us_cache_pic_t *pic = NULL;
    US_TEST_CHECK(us_cache_need(asset, &pic) == US_OK && pic != NULL);
    const uint32_t tiles = pic != NULL ? (uint32_t)pic->head.tiles_x * pic->head.tiles_y : 0u;
    for (uint32_t k = 0; k < tiles; k++) {
        if (ev(i)->ptr == us_cache_tile(pic, k).ptr) {
            return true;
        }
    }
    return false;
}

static bool same_pass(const pass_t *a, const pass_t *b) {
    return a->asset == b->asset && a->colour == b->colour && a->add == b->add && a->blended == b->blended &&
           a->blend.op == b->blend.op && a->blend.src == b->blend.src && a->blend.dst == b->blend.dst &&
           a->blend.src_fix == b->blend.src_fix && a->blend.dst_fix == b->blend.dst_fix;
}

// The passes of the last frame that draw O1 or O6 (sprites of one picture under one state are one pass) into `out`,
// from the base state of a list (the texels as they are, no blending); their count.
static uint32_t passes_of(pass_t out[PASSES_MAX]) {
    pass_t now = {.colour = 0xFFFFFFFFu};
    uint32_t n = 0;
    for (uint32_t i = s_n0; i < s_n1; i++) {
        const us_gpu_host_event_t *e = ev(i);
        if (e->kind == US_GPU_HOST_MODULATE || e->kind == US_GPU_HOST_TEX_ADD) {
            now.colour = e->a;
            now.add = e->kind == US_GPU_HOST_TEX_ADD;
        } else if (e->kind == US_GPU_HOST_BLEND) {
            now.blend = e->blend;
        } else if (e->kind == US_GPU_HOST_SET && e->a == US_GPU_PORT_CAP_BLEND) {
            now.blended = e->b != 0u;
        } else if (e->kind == US_GPU_HOST_TEX) {
            now.asset = binds(i, O1) ? O1 : (binds(i, O6) ? O6 : 0u);
        } else if (e->kind == US_GPU_HOST_SPRITE && now.asset != 0u && (n == 0u || !same_pass(&out[n - 1u], &now))) {
            US_TEST_CHECK(n < PASSES_MAX);
            if (n < PASSES_MAX) {
                out[n++] = now;
            }
        }
    }
    return n;
}

// The pixels of O1 the last frame drew on the frame buffer (the coverage band's draws left out), each sprite cut by
// the scissor in force (a target resets it to the target).
static uint32_t o1_px_on_frame(void) {
    uint32_t px = 0;
    bool o1 = false;
    bool band = false;
    int32_t cut[4] = {0, 0, (int32_t)US_VRAM_SCREEN_W, (int32_t)US_VRAM_SCREEN_H};
    for (uint32_t i = s_n0; i < s_n1; i++) {
        const us_gpu_host_event_t *e = ev(i);
        if (e->kind == US_GPU_HOST_TARGET) {
            band = e->surface.offset == US_VRAM_BLUR_BAND_A_OFFSET;
            cut[0] = cut[1] = 0;
            cut[2] = (int32_t)e->surface.w;
            cut[3] = (int32_t)e->surface.h;
        } else if (e->kind == US_GPU_HOST_SCISSOR) {
            cut[0] = e->r.x0;
            cut[1] = e->r.y0;
            cut[2] = e->r.x1;
            cut[3] = e->r.y1;
        } else if (e->kind == US_GPU_HOST_TEX) {
            o1 = binds(i, O1);
        } else if (e->kind == US_GPU_HOST_SPRITE && o1 && !band) {
            const int32_t x0 = e->q.x0 > cut[0] * SUB ? e->q.x0 : cut[0] * SUB;
            const int32_t y0 = e->q.y0 > cut[1] * SUB ? e->q.y0 : cut[1] * SUB;
            const int32_t x1 = e->q.x1 < cut[2] * SUB ? e->q.x1 : cut[2] * SUB;
            const int32_t y1 = e->q.y1 < cut[3] * SUB ? e->q.y1 : cut[3] * SUB;
            px += x1 > x0 && y1 > y0 ? (uint32_t)(((x1 - x0) * (y1 - y0)) / (SUB * SUB)) : 0u;
        }
    }
    return px;
}

// The GE work of a cross-fade (hitch B of the PSP's opening run, lane HITCHGE: frames of two bust-shot fades took the
// GE about 16 ms against 6.5 ms without them): class G draws the old picture once, the frame cut by its alpha and its
// colour added at its weight in one pass; class C draws it once too, outside its box in that pass and inside it after
// the band, its colour alone; either way as many of its pixels as the frame without the fade draws.
static void test_old_drawn_once(void) {
    const pair_t pairs[2] = {{.from = O1, .to = O6, .method = METHOD_G},
                             {.from = O1, .to = O6, .method = METHOD_C, .box = {4, 2, 10, 6}}};
    for (uint32_t k = 0; k < 2u; k++) {
        start();
        background(B2);
        object(0, O1, 100, 60, 10, 20, ONE, US_BLEND_ALPHA);
        drawn();
        const uint32_t still = o1_px_on_frame();
        table(&pairs[k], 1);
        xfade(0, O6, 10, 20, 1000);
        drawn();
        drawn();
        const uint32_t fading = o1_px_on_frame();
        (void)printf("test_render_cover: class %c draws %u of O1's pixels, %u without the fade\n", k == 0u ? 'G' : 'C',
                     fading, still);
        US_TEST_CHECK(still > 0u && fading == still);
    }
}

// A blend factor's byte: `other` the other term's colour, `as` the source's alpha (the target's alpha: none here).
static uint32_t factor(us_gpu_factor_t f, uint32_t fix, uint32_t other, uint32_t as) {
    switch (f) {
    case US_GPU_FACTOR_OTHER:
        return other;
    case US_GPU_FACTOR_ONE_MINUS_OTHER:
        return 255u - other;
    case US_GPU_FACTOR_SRC_ALPHA:
        return as;
    case US_GPU_FACTOR_ONE_MINUS_SRC_ALPHA:
        return 255u - as;
    case US_GPU_FACTOR_FIX:
        return fix & 0xFFu;
    case US_GPU_FACTOR_DST_ALPHA:
    case US_GPU_FACTOR_ONE_MINUS_DST_ALPHA:
        break;
    }
    US_TEST_CHECK(f == US_GPU_FACTOR_FIX); // a composite pass reads no target alpha (ADR-0012)
    return 0u;
}

// The red byte pass `p` writes over target byte d where it draws a texel of red byte t and alpha at (grey vertex
// colours and factors: every colour byte alike).
static uint32_t pass_px(const pass_t *p, uint32_t d, uint32_t t, uint32_t at) {
    const uint32_t vc = p->colour & 0xFFu;
    const bool plain = !p->add && p->colour == 0xFFFFFFFFu;
    const uint32_t cs = p->add ? (t + vc > 255u ? 255u : t + vc) : (plain ? t : ge_mod(t, vc));
    const uint32_t as = plain ? at : ge_mod(at, p->colour >> 24u);
    if (!p->blended) {
        return cs;
    }
    const int32_t a = (int32_t)ge_mul(cs, factor(p->blend.src, p->blend.src_fix, d, as));
    const int32_t b = (int32_t)ge_mul(d, factor(p->blend.dst, p->blend.dst_fix, cs, as));
    const int32_t v = p->blend.op == US_GPU_BLEND_ADD ? a + b : (p->blend.op == US_GPU_BLEND_SUBTRACT ? a - b : b - a);
    return v < 0 ? 0u : (v > 255 ? 255u : (uint32_t)v);
}

// floor(x / DEN).
static int64_t floor_den(int64_t x) {
    return x >= 0 ? x / DEN : -((-x + DEN - 1) / DEN);
}

// Whether the passes have the shape class_g_range reads: pass 1 scales the frame by the picture's alpha alone (a
// destination factor of the source's alpha or a fixed one) and adds a source term that does not read the frame (none,
// or O's colour at its weight), pass 2 adds a source term that does not read the frame to the frame kept whole.
static void check_shape(const pass_t ps[2]) {
    US_TEST_CHECK(ps[0].blended && ps[0].blend.op == US_GPU_BLEND_ADD && ps[0].blend.src != US_GPU_FACTOR_OTHER &&
                  ps[0].blend.src != US_GPU_FACTOR_ONE_MINUS_OTHER && ps[0].blend.dst != US_GPU_FACTOR_OTHER &&
                  ps[0].blend.dst != US_GPU_FACTOR_ONE_MINUS_OTHER);
    US_TEST_CHECK(ps[1].blended && ps[1].blend.op == US_GPU_BLEND_ADD && ps[1].blend.dst == US_GPU_FACTOR_FIX &&
                  (ps[1].blend.dst_fix & 0xFFu) == 255u && ps[1].blend.src != US_GPU_FACTOR_OTHER &&
                  ps[1].blend.src != US_GPU_FACTOR_ONE_MINUS_OTHER);
}

// The least and the largest p = G1 DEN - B (DEN - 256 a) of pass 1 over the background bytes B at alpha a, into r.
static void frame_extremes(const pass_t *p, int64_t a, int64_t r[2]) {
    r[0] = INT64_MAX;
    r[1] = INT64_MIN;
    for (int64_t b = 0; b < 256; b++) {
        const int64_t v = (int64_t)pass_px(p, (uint32_t)b, 0u, (uint32_t)a) * DEN - b * (DEN - 256 * a);
        r[0] = v < r[0] ? v : r[0];
        r[1] = v > r[1] ? v : r[1];
    }
}

// The least and the largest S DEN - 255 s t of a colour pass's source term S over its texel's colour bytes t <= a at
// alpha a, its share s (1/256), into r.
static void term_extremes(const pass_t *p, int64_t a, int64_t s, int64_t r[2]) {
    r[0] = INT64_MAX;
    r[1] = INT64_MIN;
    for (int64_t t = 0; t <= a; t++) {
        const int64_t v = (int64_t)pass_px(p, 0u, (uint32_t)t, (uint32_t)a) * DEN - 255 * s * t;
        r[0] = v < r[0] ? v : r[0];
        r[1] = v > r[1] ? v : r[1];
    }
}

// Class G's composite at weight w (1/256) from its two recorded passes, against the exact premultiplied mix rounded to
// the nearest, round((B (DEN - 256 a) + 255 ((256 - w) O + w N)) / DEN), over every input: background byte B, common
// alpha a, premultiplied colour bytes O, N <= a. Pass 1 scales the frame by the picture's alpha alone and adds O's
// source term, each product rounded alone (a texel of colour 0 gives its frame term, a frame of 0 its source term),
// pass 2 adds N's to the frame kept whole; then G - M = -floor((DEN / 2 - p - q) / DEN) with p = F1 DEN - B (DEN - 256
// a) of pass 1's frame term and q = (S1 + S2) DEN - 255 ((256 - w) O + w N) of the source terms, monotone in p + q: per
// alpha the extremes of p over B and of each term over its texel give the range exactly (saturation ignored: it only
// lowers an error above the mix). The range into lo, hi.
static void class_g_range(const pass_t ps[2], uint32_t w, int32_t *lo, int32_t *hi) {
    check_shape(ps);
    const int64_t share[2] = {(int64_t)(FULL - w), (int64_t)w};
    *lo = INT32_MAX;
    *hi = INT32_MIN;
    for (int64_t a = 0; a < 256; a++) {
        int64_t p[2];
        frame_extremes(&ps[0], a, p);
        int64_t q[2] = {0, 0};
        for (uint32_t k = 0; k < 2u; k++) {
            int64_t r[2];
            term_extremes(&ps[k], a, share[k], r);
            q[0] += r[0];
            q[1] += r[1];
        }
        const int32_t l = (int32_t)-floor_den(DEN / 2 - p[0] - q[0]);
        const int32_t h = (int32_t)-floor_den(DEN / 2 - p[1] - q[1]);
        *lo = l < *lo ? l : *lo;
        *hi = h > *hi ? h : *hi;
    }
}

// Class G's error bound (render.md section 9; check3.item2.class_g_error_lsb_max): a fade drawn at every weight from
// 1/256 to 255/256, each frame's recorded passes run through the GE's arithmetic over every input; the largest error
// is the bound, reached (each product a round-down after its blend product's lift: the two colour terms' factors sum to
// 256 and carry half an LSB between them).
static void test_class_g_bound(void) {
    const pair_t g = {.from = O1, .to = O6, .method = METHOD_G};
    start();
    background(B2);
    object(0, O1, 100, 60, 10, 20, ONE, US_BLEND_ALPHA);
    drawn();
    table(&g, 1);
    const uint64_t t0 = s_now;
    xfade(0, O6, 10, 20, LONG_MS);
    drawn();
    drawn();
    int32_t below = 0;
    int32_t above = 0;
    uint32_t weights = 0;
    for (uint32_t k = 1; k < FULL; k++) {
        s_now = t0 + (uint64_t)k * STEP_US;
        us_gpu_host_forget(); // a frame's events at a time
        frame();
        pass_t ps[PASSES_MAX];
        const uint32_t n = passes_of(ps);
        const uint32_t w = weight_of(0);
        if (s_stalled || w != k || n != 2u || ps[0].asset != O1 || ps[1].asset != O6) {
            continue;
        }
        weights++;
        int32_t lo = 0;
        int32_t hi = 0;
        class_g_range(ps, w, &lo, &hi);
        below = -lo > below ? -lo : below;
        above = hi > above ? hi : above;
    }
    const uint32_t class_g_worst_lsb = (uint32_t)(below > above ? below : above);
    if (class_g_worst_lsb != US_TESTS_CHECK3_ITEM2_CLASS_G_ERROR_LSB_MAX) {
        (void)printf("test_render_cover: class G %d LSB below and %d above the exact mix\n", (int)below, (int)above);
    }
    US_TEST_CHECK(weights == FULL - 1u);
    US_TEST_CHECK(class_g_worst_lsb == US_TESTS_CHECK3_ITEM2_CLASS_G_ERROR_LSB_MAX);
}

// A stop outside a death test names its place before the trap.
static void report_panic(const us_panic_t *p) {
    (void)printf("test_render_cover: stopped at %s:%u (%s)\n", p->file, (unsigned)p->line, us_err_name(p->err));
    (void)fflush(stdout);
}

int main(void) {
    us_panic_set_hook(report_panic);
    if (!us_test_tmpdir(s_dir, sizeof s_dir, "render_cover") || !write_package()) {
        (void)printf("test_render_cover: no synthetic package\n");
        return 1;
    }
    boot();
    test_class_g();
    test_old_drawn_once();
    test_class_g_bound();
    test_class_c();
    test_class_c_bands();
    test_halved();
    test_class_x();
    test_masked();
    test_t8_palettes();
    return us_test_result("test_render_cover");
}
