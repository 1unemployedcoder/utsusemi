// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: analysis note A-2 section 3.5 (the cross-fade's mix is the premultiplied lerp, drawn over the scene) and
// A-5 section 3.3 (a mask scales the picture's alpha, colour unchanged), as render.md sections 5 and 9 and ruling
// W4-R23 state them; observed, no code.
// The render smoke's composites on the GE (ruling W4-R23): a cross-fade of class G and one of class C (pictures of
// identical and of different alpha, at different origins), the identical pair declared class C with a box of half its
// frame (G's passes and the band meet inside the picture), and a masked picture at two places and added, each drawn by
// render from the unit's pair table (a block built here) and the package's grey mask over a busy backdrop (the
// background picture scaled four times, so every pass that multiplies the frame shows; B is the frame the GE drew
// before the case), and compared on every pixel with the exact premultiplied mix computed here in whole numbers:
// B (1 - o a) + o P with a = (1 - t) a_O + t a_N, P = (1 - t) O + t N for a cross-fade, a = a_p m / 256,
// P = P_p m / 256 for a mask, rounded to the nearest. Each case reports the largest difference of any colour byte
// (its LSB) and fails beyond its bound: class G 2 [s:tests:check3.item2.class_g_error_lsb_max=2], class C and the
// mask 3 (ruling W4-R23's expectation).

#include <stdio.h>
#include <string.h>

#include "gen/us_vram.h"
#include "smoke.h"

#define OBJ       3u // the composites' object: the first scene's objects stay
#define SUB       16
#define FULL      256u
#define XFADE_MS  60u
#define G_LSB_MAX 2u
#define LSB_MAX   3u
#define DEN       (255u * 256u)
// The pair table's methods (formats.toml [unit.pair]) and the box's units (spec/modules.toml runtime.render.params).
#define METHOD_G 0u
#define METHOD_C 1u
#define BOX_W    4
#define BOX_H    8

#define BACKDROP     4u // a picture scaled four times beneath, so every pass that multiplies the frame shows
#define BACKDROP_KEY 8u // below the first scene's objects

static US_ALIGNED(64) uint8_t s_block[64u + 3u * 20u];
static model_img_t s_under; // the frame a case draws over, as the GE drew it
static int32_t s_camera;    // the camera's offset

// ---- the scene's ops ---------------------------------------------------------------------------------------------

// Object `obj` showing `p` at (x, y), its origin (ox, oy), at `scale` (Q16) with sort key `key` and `blend`.
static bool set_obj(uint32_t obj, const smoke_pic_t *p, int32_t x, int32_t y, int32_t ox, int32_t oy, uint32_t scale,
                    uint32_t key, uint32_t blend) {
    us_op_t op = {.code = US_OP_OBJ_SET};
    op.u.obj_set = (us_op_obj_set_t){.obj = obj,
                                     .asset = p->id,
                                     .x = x * SUB,
                                     .y = y * SUB,
                                     .scale = scale,
                                     .origin_x = ox * SUB,
                                     .origin_y = oy * SUB,
                                     .opacity = FULL,
                                     .key = key,
                                     .blend = blend};
    return smoke_apply(&op, NULL);
}

static bool set(const smoke_pic_t *p, int32_t x, int32_t y, int32_t ox, int32_t oy, uint32_t blend) {
    return set_obj(OBJ, p, x, y, ox, oy, 65536u, 16u + OBJ, blend);
}

static bool xfade(const smoke_pic_t *p, int32_t ox, int32_t oy) {
    us_op_t op = {.code = US_OP_OBJ_XFADE};
    op.u.obj_xfade =
        (us_op_obj_xfade_t){.obj = OBJ, .asset = p->id, .origin_x = ox * SUB, .origin_y = oy * SUB, .time = XFADE_MS};
    return smoke_apply(&op, NULL);
}

static bool masked(uint32_t mask) {
    us_op_t op = {.code = US_OP_OBJ_MASK};
    op.u.obj_mask = (us_op_obj_mask_t){.obj = OBJ, .mask = mask};
    return smoke_apply(&op, NULL);
}

static bool removed_obj(uint32_t obj) {
    us_op_t op = {.code = US_OP_OBJ_REMOVE};
    op.u.obj_remove = (us_op_obj_remove_t){.obj = obj};
    return smoke_apply(&op, NULL) && smoke_drawn();
}

static bool removed(void) {
    return removed_obj(OBJ);
}

// Keeps the last frame drawn as the frame the next case draws over.
static void under(void) {
    const uint32_t *fb = smoke_frame();
    for (uint32_t y = 0; y < MODEL_H; y++) {
        for (uint32_t x = 0; x < MODEL_W; x++) {
            s_under.px[y][x] = fb[y * US_VRAM_STRIDE_PX + x];
        }
    }
}

// ---- the pair table ----------------------------------------------------------------------------------------------

static void put16(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

static void put32(uint8_t *p, uint32_t v) {
    put16(p, v);
    put16(p + 2, v >> 16);
}

// A [unit.pair] entry at `e`.
static void pair_at(uint8_t *e, uint32_t from, uint32_t to, uint32_t method, const int32_t box[4]) {
    put32(e, from);
    put32(e + 4, to);
    e[8] = (uint8_t)method;
    for (uint32_t k = 0; k < 4u; k++) {
        put16(e + 10 + 2 * k, (uint32_t)box[k]);
    }
}

// The alpha of picture `p` at lattice point (lx, ly) about its origin (ox, oy) (canvas pixels: c is the origin at
// stored scale one); 0 outside its stored rectangle.
static uint32_t alpha_at(const smoke_pic_t *p, int32_t ox, int32_t oy, int32_t lx, int32_t ly) {
    const int32_t x = lx - (p->head.crop_x - ox);
    const int32_t y = ly - (p->head.crop_y - oy);
    if (x < 0 || y < 0 || x >= (int32_t)p->head.w || y >= (int32_t)p->head.h) {
        return 0u;
    }
    return p->px[y * (int32_t)p->head.w + x] >> 24;
}

// a / d rounded down, d > 0.
static int32_t floor_div(int32_t a, int32_t d) {
    return a >= 0 ? a / d : -((-a + d - 1) / d);
}

// Class C's box of the pair (o at origin oo, n at origin on): the blocks of N's lattice (its column 0 at N's anchor,
// the picture's corner here: stored scale one) holding every pixel of the common frame (the union of both stored
// rectangles about the origin) whose alpha differs (formats.toml [unit.pair]).
static void box_of(const smoke_pic_t *o, const int32_t oo[2], const smoke_pic_t *n, const int32_t on[2],
                   int32_t box[4]) {
    const int32_t o0[2] = {o->head.crop_x - oo[0], o->head.crop_y - oo[1]};
    const int32_t n0[2] = {n->head.crop_x - on[0], n->head.crop_y - on[1]};
    const int32_t o1[2] = {o0[0] + (int32_t)o->head.w, o0[1] + (int32_t)o->head.h};
    const int32_t n1[2] = {n0[0] + (int32_t)n->head.w, n0[1] + (int32_t)n->head.h};
    const int32_t lo[2] = {o0[0] < n0[0] ? o0[0] : n0[0], o0[1] < n0[1] ? o0[1] : n0[1]};
    const int32_t hi[2] = {o1[0] > n1[0] ? o1[0] : n1[0], o1[1] > n1[1] ? o1[1] : n1[1]};
    int32_t d[4] = {hi[0], hi[1], lo[0], lo[1]};
    for (int32_t y = lo[1]; y < hi[1]; y++) {
        for (int32_t x = lo[0]; x < hi[0]; x++) {
            if (alpha_at(o, oo[0], oo[1], x, y) != alpha_at(n, on[0], on[1], x, y)) {
                d[0] = x < d[0] ? x : d[0];
                d[1] = y < d[1] ? y : d[1];
                d[2] = x + 1 > d[2] ? x + 1 : d[2];
                d[3] = y + 1 > d[3] ? y + 1 : d[3];
            }
        }
    }
    // a point x about the origin lies at column x + on of N's lattice
    box[0] = floor_div(d[0] + on[0], BOX_W);
    box[1] = floor_div(d[1] + on[1], BOX_H);
    box[2] = -floor_div(-(d[2] + on[0]), BOX_W);
    box[3] = -floor_div(-(d[3] + on[1]), BOX_H);
}

// ---- the exact model ---------------------------------------------------------------------------------------------

// The texel of `p` (its origin (ox, oy) on the anchor (ax, ay)) that screen pixel (x, y) shows 1:1; 0 outside it.
static uint32_t texel(const smoke_pic_t *p, int32_t ax, int32_t ay, int32_t ox, int32_t oy, int32_t x, int32_t y) {
    const int32_t u = x - (ax - ox + p->head.crop_x);
    const int32_t v = y - (ay - oy + p->head.crop_y - s_camera);
    if (u < 0 || v < 0 || u >= (int32_t)p->head.w || v >= (int32_t)p->head.h) {
        return 0u;
    }
    return p->px[v * (int32_t)p->head.w + u];
}

// round((b (DEN - a) + 255 s) / DEN) per channel, saturated: b (1 - a / DEN) + s / 256.
static uint32_t mix(uint32_t b, uint32_t a, const uint32_t s[3]) {
    uint32_t out = 0;
    for (uint32_t k = 0; k < 3u; k++) {
        uint64_t v = ((uint64_t)model_ch(b, k) * (DEN - a) + 255u * (uint64_t)s[k] + DEN / 2u) / DEN;
        v = v > 255u ? 255u : v;
        out |= (uint32_t)v << (8u * k);
    }
    return out;
}

// What a case's frame should be at pixel (x, y) over the pixel b it draws over.
typedef uint32_t (*want_fn)(uint32_t b, int32_t x, int32_t y);

// A cross-fade's pictures, placement and weight (in 1/256) for the model.
static struct {
    const smoke_pic_t *o;
    const smoke_pic_t *n;
    int32_t ax, ay, oo[2], on[2];
    uint32_t w;
    const uint8_t *mask;
    bool add;
} s_case;

static uint32_t want_xfade(uint32_t b, int32_t x, int32_t y) {
    const uint32_t o = texel(s_case.o, s_case.ax, s_case.ay, s_case.oo[0], s_case.oo[1], x, y);
    const uint32_t n = texel(s_case.n, s_case.ax, s_case.ay, s_case.on[0], s_case.on[1], x, y);
    const uint32_t w = s_case.w;
    uint32_t s[3];
    for (uint32_t k = 0; k < 3u; k++) {
        s[k] = (FULL - w) * model_ch(o, k) + w * model_ch(n, k);
    }
    return mix(b, (FULL - w) * (o >> 24) + w * (n >> 24), s);
}

static uint32_t want_mask(uint32_t b, int32_t x, int32_t y) {
    const uint32_t p = texel(s_case.o, s_case.ax, s_case.ay, 0, 0, x, y);
    const uint32_t m = s_case.mask[(uint32_t)(y + s_camera) * SMOKE_MASK_W + (uint32_t)x]; // fixed to the canvas
    uint32_t s[3];
    for (uint32_t k = 0; k < 3u; k++) {
        s[k] = model_ch(p, k) * m;
    }
    return mix(b, s_case.add ? 0u : (p >> 24) * m, s);
}

// Compares the last frame drawn with `want` over the frame the case draws over: records render.`name`.lsb (the largest
// difference of a colour byte), .bad (pixels beyond `bound`) and .changed (pixels the composite changes), and the
// verdict.
static bool compare(const char *name, want_fn want, uint32_t bound) {
    const uint32_t *fb = smoke_frame();
    uint32_t lsb = 0;
    uint32_t bad = 0;
    uint32_t changed = 0;
    for (int32_t y = 0; y < (int32_t)MODEL_H; y++) {
        for (int32_t x = 0; x < (int32_t)MODEL_W; x++) {
            const uint32_t b = s_under.px[y][x];
            const uint32_t w = want(b, x, y);
            const uint32_t got = fb[(uint32_t)y * US_VRAM_STRIDE_PX + (uint32_t)x];
            uint32_t d = 0;
            for (uint32_t k = 0; k < 3u; k++) {
                const uint32_t g = model_ch(got, k);
                const uint32_t e = model_ch(w, k);
                d = g > e ? (g - e > d ? g - e : d) : (e - g > d ? e - g : d);
            }
            lsb = d > lsb ? d : lsb;
            bad += d > bound ? 1u : 0u;
            changed += ((w ^ b) & 0x00FFFFFFu) != 0u ? 1u : 0u;
        }
    }
    char k[64];
    (void)snprintf(k, sizeof k, "render.%s.lsb", name);
    smoke_put_u(k, lsb);
    (void)snprintf(k, sizeof k, "render.%s.bad", name);
    smoke_put_u(k, bad);
    (void)snprintf(k, sizeof k, "render.%s.changed", name);
    smoke_put_u(k, changed);
    (void)snprintf(k, sizeof k, "render.%s", name);
    const bool ok = bad == 0u && changed > 0u;
    smoke_verdict(k, ok);
    return ok;
}

// ---- the cases ---------------------------------------------------------------------------------------------------

// The new picture's weight object OBJ cross-fades at in the frame drawn last (render_plan.c's 1/256).
static uint32_t weight(void) {
    us_scene_obj_view_t v;
    us_scene_obj_view(smoke_scene(), OBJ, &v);
    return (v.xfade_progress + 255u) >> 8u;
}

// A cross-fade of object OBJ from `o` (origin oo) to `n` (origin on) at the anchor (ax, ay), compared mid-fade.
static bool case_xfade(const char *name, const smoke_pic_t *o, const int32_t oo[2], const smoke_pic_t *n,
                       const int32_t on[2], int32_t ax, int32_t ay, uint32_t bound) {
    bool ok = set(o, ax, ay, oo[0], oo[1], US_BLEND_ALPHA) && smoke_drawn() && xfade(n, on[0], on[1]) &&
              smoke_drawn() && smoke_drawn();
    s_case.o = o;
    s_case.n = n;
    s_case.ax = ax;
    s_case.ay = ay;
    s_case.oo[0] = oo[0];
    s_case.oo[1] = oo[1];
    s_case.on[0] = on[0];
    s_case.on[1] = on[1];
    s_case.w = weight();
    char k[64];
    (void)snprintf(k, sizeof k, "render.%s.weight", name);
    smoke_put_u(k, s_case.w);
    ok = compare(name, want_xfade, bound) && ok && s_case.w > 0u && s_case.w < FULL;
    return removed() && ok;
}

// A masked picture `p` at (x, y) with `blend`, compared.
static bool case_mask(const char *name, const smoke_pic_t *p, uint32_t mask, int32_t x, int32_t y, uint32_t blend) {
    const bool ok = set(p, x, y, 0, 0, blend) && masked(mask) && smoke_drawn();
    s_case.o = p;
    s_case.ax = x;
    s_case.ay = y;
    s_case.add = blend == US_BLEND_ADD;
    return compare(name, want_mask, LSB_MAX) && ok;
}

bool composite_run(int32_t camera_y) {
    s_camera = camera_y;
    const smoke_pics_t *p = smoke_pics();
    smoke_pic_t c;
    uint32_t mask_id = 0;
    s_case.mask = smoke_mask(&mask_id);
    const bool found = smoke_other_alpha(&p->a, p->b.id, &c) && s_case.mask != NULL;
    smoke_verdict("render.composites.found", found);
    if (!found) {
        return false;
    }
    // the unit's pair table, sorted by (from, to): a -> b of identical alpha (class G), a -> c with its box (class C),
    // and b -> a declared class C with a box of the left half of its frame (both paths exact there: their seam shows)
    const int32_t oo[2] = {4, 6};
    const int32_t on[2] = {20, 9};
    int32_t box[4];
    box_of(&p->a, oo, &c, on, box);
    const int32_t none[4] = {0, 0, 0, 0};
    // the left half of a's stored rectangle, which starts at its lattice's column crop_x
    const int32_t ax0 = p->a.head.crop_x;
    const int32_t ay0 = p->a.head.crop_y;
    const int32_t half[4] = {floor_div(ax0, BOX_W), floor_div(ay0, BOX_H),
                             floor_div(ax0 + (int32_t)p->a.head.w / 2, BOX_W),
                             -floor_div(-(ay0 + (int32_t)p->a.head.h), BOX_H)};
    memset(s_block, 0, sizeof s_block);
    put32(s_block + 20, 3u); // [unit.block] pairs
    const bool b_first = p->b.id < c.id;
    const bool a_first = p->a.id < p->b.id;
    uint8_t *e = s_block + 64;
    uint8_t *split = a_first ? e + 40 : e;
    e += a_first ? 0 : 20;
    pair_at(e, p->a.id, b_first ? p->b.id : c.id, b_first ? METHOD_G : METHOD_C, b_first ? none : box);
    pair_at(e + 20, p->a.id, b_first ? c.id : p->b.id, b_first ? METHOD_C : METHOD_G, b_first ? box : none);
    pair_at(split, p->b.id, p->a.id, METHOD_C, half);
    if (us_scene_unit(smoke_scene(), s_block, sizeof s_block) != US_OK) {
        return false;
    }
    char v[48];
    (void)snprintf(v, sizeof v, "%d,%d,%d,%d", (int)box[0], (int)box[1], (int)box[2], (int)box[3]);
    smoke_put("render.xfade.c.box", v);
    // the backdrop: the background picture at four times its size (sampled bilinearly) over most of the screen
    const bool back =
        set_obj(BACKDROP, &p->bg, 16, 60, 0, 0, 4u * 65536u, BACKDROP_KEY, US_BLEND_ALPHA) && smoke_drawn();
    under();
    const bool g = back && case_xfade("xfade.g", &p->a, oo, &p->b, oo, 250, 120, G_LSB_MAX);
    const bool cc = back && case_xfade("xfade.c", &p->a, oo, &c, on, 240, 130, LSB_MAX);
    const bool cs = back && case_xfade("xfade.split", &p->b, oo, &p->a, oo, 260, 110, LSB_MAX);
    // the mask fixed to the canvas: the picture across the bands' edge, moved, then added
    const bool m1 = back && case_mask("mask.place", &p->bg, mask_id, 200, 140, US_BLEND_ALPHA);
    const bool m2 = back && case_mask("mask.moved", &p->bg, mask_id, 130, 100, US_BLEND_ALPHA);
    const bool m3 = back && case_mask("mask.add", &p->bg, mask_id, 170, 120, US_BLEND_ADD);
    const bool ok = removed() && removed_obj(BACKDROP) && g && cc && cs && m1 && m2 && m3;
    smoke_verdict("render.composites", ok);
    return ok;
}
