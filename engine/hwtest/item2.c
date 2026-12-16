// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: analysis note A-2 section 3.5 (a cross-fade's mix is the premultiplied lerp drawn over the
// scene) and A-5 section 3.3 (a mask scales the picture's alpha, colour unchanged), as render.md sections 5 and 9
// and ruling W4-R23 state them; formats.toml [unit.pair] (the difference box in blocks of N's lattice, ruling LR-83).
// Check 3 item 2 (check3.md; ruling W4-R23): render's GE composites on the PSP against the exact model computed
// here, and their cost. The pictures are the converted package's: a pair of identical alpha (class G) and one whose
// alpha differs (class C), taken from the units' pair tables (else found by their shape), and a grey picture of the
// canvas's size as a soft mask fixed to the canvas. Over each of up to three backgrounds of the package (B, the frame
// as the GE drew it), render draws the pair's cross-fade mid-fade as class G, as class C through the coverage band,
// and as class X (the approximation, its error listed), and the picture under the mask at two places and added; every
// pixel is compared with B (1 - o a) + o P (a = (1 - t) a_O + t a_N, P = (1 - t) O + t N for a cross-fade; a = a_p m,
// P = P_p m for a mask, m / 256), rounded to the nearest. The cost (600 frames each, beside the real load): class C
// over its box against the same pair drawn as class G, the moving masked sprite over its footprint against the plain
// sprite, per covered pixel, against the cost model's rates.

#include <stddef.h>
#include <stdio.h>
#include <string.h>

#include "base/base.h"
#include "base/us_compiler.h"
#include "gen/us_budget.h"
#include "gen/us_ops.h"
#include "gen/us_tests.h"
#include "gen/us_vram.h"
#include "hw.h"
#include "pack/pack.h"

#define W        US_VRAM_SCREEN_W
#define H        US_VRAM_SCREEN_H
#define STRIDE   US_VRAM_STRIDE_PX
#define SUB      16
#define ONE      65536u
#define FULL     256u
#define OBJ      3u
#define KEY      20u
#define DEN      (255u * 256u)
#define FADE_MS  200u    // the error cases' fade: compared about halfway
#define LONG_MS  600000u // the cost frames' fade: it runs through every frame
#define HALF     6u      // frames into the fade at which the error cases compare (100 ms of 200)
#define METHOD_G 0u
#define METHOD_C 1u
#define METHOD_X 2u
#define BOX_W    US_BUDGET_RENDER_CROSSFADE_BOX_W_PX
#define BOX_H    US_BUDGET_RENDER_CROSSFADE_BOX_H_PX
#define SCAN_MAX 512u          // picture headers a search reads at most
#define TEXELS   (512u * 512u) // the largest picture the model reads
#define SHAPES   64u           // drawable pictures the shape search compares
#define BACKS    US_TESTS_CHECK3_ITEM2_BACKGROUNDS
#define MILLI    1000u

typedef uint32_t (*want_t)(uint32_t b, int32_t x, int32_t y);

static struct {
    hw_pic_t go, gn; // the class G pair
    hw_pic_t co, cn; // the class C pair
    int16_t box[4];  // the C pair's difference box (blocks of N's lattice, counted from N's anchor)
    bool g, c, m;    // found
    hw_pic_t mask;
    uint32_t back[BACKS];
    us_asset_picture_t back_head[BACKS];
    uint32_t back_crc[BACKS]; // the drawn frame's colour (0: not drawn)
    uint32_t backs;
    uint32_t *under;
    US_ALIGNED(64) uint8_t block[64u + 2u * 20u];
    // the case the model computes
    const hw_pic_t *o;
    const hw_pic_t *n;
    int32_t ax, ay;
    uint32_t w;
    bool add;
    uint32_t heads; // headers read by the searches
    uint32_t *t_base;
    uint32_t *t_comp;
} s;

static int32_t cam(void) {
    return hw_scene_camera_y();
}

// ---- the pictures ----------------------------------------------------------------------------------------

// A picture the model draws: one frame at canvas scale, 8888 or T8, its lattice anchored on the pixel grid (so drawn
// at origin 0 its stored pixel j lies at its crop plus j: render.md section 10, Grid).
static bool drawable(const us_asset_picture_t *h) {
    return (h->format == 0u || h->format == 1u) && h->stored_scale == ONE && h->frames == 1u && h->w > 0u &&
           h->h > 0u && (uint32_t)h->w * h->h <= TEXELS && h->anchor_x % SUB == 0 && h->anchor_y % SUB == 0;
}

// a / d rounded down, d > 0.
static int32_t floor_div(int32_t a, int32_t d) {
    return a >= 0 ? a / d : -((-a + d - 1) / d);
}

// Where N's lattice's column 0 lies from its picture's corner (canvas pixels; its anchor on the pixel grid).
static int32_t lattice_at(const hw_pic_t *n, uint32_t axis) {
    return (axis == 0u ? n->head.anchor_x : n->head.anchor_y) / SUB;
}

static bool head(uint32_t id, us_asset_picture_t *h) {
    if (s.heads >= SCAN_MAX) {
        return false;
    }
    s.heads++;
    return hw_pic_head(id, h);
}

static bool same_frame(const us_asset_picture_t *a, const us_asset_picture_t *b) {
    return a->w == b->w && a->h == b->h && a->crop_x == b->crop_x && a->crop_y == b->crop_y && a->full_w == b->full_w &&
           a->full_h == b->full_h;
}

// The pairs of the units' tables: the first class G pair and the first class C pair whose pictures the model can
// draw 1:1 (8888 or T8, stored scale one, one frame).
static void table_pairs(void) {
    const uint32_t units = hw_pkg_units();
    uint32_t scanned = 0;
    for (uint32_t u = 0; u < units && (!s.g || !s.c) && s.heads < SCAN_MAX; u++) {
        const uint8_t *b = NULL;
        uint32_t bytes = 0;
        if (!hw_pkg_unit(u, &b, &bytes)) {
            break;
        }
        scanned++;
        uint32_t n = 0;
        const uint8_t *p = hw_pkg_unit_pairs(b, bytes, &n);
        for (uint32_t i = 0; i < n && (!s.g || !s.c) && s.heads < SCAN_MAX; i++) {
            us_unit_pair_t e;
            us_unit_pair_read(p + (size_t)i * sizeof(us_unit_pair_t), &e);
            const bool want = (e.method == METHOD_G && !s.g) || (e.method == METHOD_C && !s.c);
            us_asset_picture_t ho;
            us_asset_picture_t hn;
            if (!want || !head(e.from, &ho) || !drawable(&ho) || !head(e.to, &hn) || !drawable(&hn)) {
                continue;
            }
            hw_pic_t *po = e.method == METHOD_G ? &s.go : &s.co;
            hw_pic_t *pn = e.method == METHOD_G ? &s.gn : &s.cn;
            if (hw_pic_read(e.from, po) && hw_pic_read(e.to, pn)) {
                s.g = s.g || e.method == METHOD_G;
                if (e.method == METHOD_C) {
                    s.c = true;
                    s.box[0] = e.box_x0;
                    s.box[1] = e.box_y0;
                    s.box[2] = e.box_x1;
                    s.box[3] = e.box_y1;
                }
            }
        }
    }
    hw_put_u("c3.item2.units_scanned", scanned);
}

static bool alpha_equal(const hw_pic_t *a, const hw_pic_t *b) {
    const uint32_t n = (uint32_t)a->head.w * a->head.h;
    for (uint32_t i = 0; i < n; i++) {
        if ((a->px[i] ^ b->px[i]) >> 24 != 0u) {
            return false;
        }
    }
    return true;
}

// The alpha of `p` (drawn at origin 0) at lattice point (lx, ly): 0 outside its stored rectangle.
static uint32_t alpha_at(const hw_pic_t *p, int32_t lx, int32_t ly) {
    const int32_t x = lx - p->head.crop_x;
    const int32_t y = ly - p->head.crop_y;
    if (x < 0 || y < 0 || x >= (int32_t)p->head.w || y >= (int32_t)p->head.h) {
        return 0u;
    }
    return p->px[y * (int32_t)p->head.w + x] >> 24;
}

// The common frame of a pair drawn at one origin: the union of the stored rectangles, [lo, hi).
static void common_frame(const hw_pic_t *o, const hw_pic_t *n, int32_t lo[2], int32_t hi[2]) {
    const int32_t o1[2] = {o->head.crop_x + (int32_t)o->head.w, o->head.crop_y + (int32_t)o->head.h};
    const int32_t n1[2] = {n->head.crop_x + (int32_t)n->head.w, n->head.crop_y + (int32_t)n->head.h};
    lo[0] = o->head.crop_x < n->head.crop_x ? o->head.crop_x : n->head.crop_x;
    lo[1] = o->head.crop_y < n->head.crop_y ? o->head.crop_y : n->head.crop_y;
    hi[0] = o1[0] > n1[0] ? o1[0] : n1[0];
    hi[1] = o1[1] > n1[1] ? o1[1] : n1[1];
}

// Class C's box of a pair found by its shape (formats.toml [unit.pair]): the blocks of N's lattice holding every pixel
// of the common frame whose alpha differs. False when none differs.
static bool box_of(const hw_pic_t *o, const hw_pic_t *n, int16_t box[4]) {
    int32_t lo[2];
    int32_t hi[2];
    common_frame(o, n, lo, hi);
    int32_t d[4] = {hi[0], hi[1], lo[0], lo[1]};
    for (int32_t y = lo[1]; y < hi[1]; y++) {
        for (int32_t x = lo[0]; x < hi[0]; x++) {
            if (alpha_at(o, x, y) != alpha_at(n, x, y)) {
                d[0] = x < d[0] ? x : d[0];
                d[1] = y < d[1] ? y : d[1];
                d[2] = x + 1 > d[2] ? x + 1 : d[2];
                d[3] = y + 1 > d[3] ? y + 1 : d[3];
            }
        }
    }
    const int32_t at[2] = {lattice_at(n, 0u), lattice_at(n, 1u)};
    box[0] = (int16_t)floor_div(d[0] - at[0], (int32_t)BOX_W);
    box[1] = (int16_t)floor_div(d[1] - at[1], (int32_t)BOX_H);
    box[2] = (int16_t)-floor_div(at[0] - d[2], (int32_t)BOX_W);
    box[3] = (int16_t)-floor_div(at[1] - d[3], (int32_t)BOX_H);
    return d[2] > d[0];
}

// Pairs by their shape, where no unit table gives one (the synthetic package): of the object and CG pictures' first
// drawable ones, two of one frame and identical alpha (class G), and two whose alpha differs (class C).
static void shape_pairs(void) {
    static uint32_t ids[SHAPES];
    static us_asset_picture_t heads[SHAPES];
    uint32_t n = 0;
    const uint32_t classes[2] = {US_ASSET_CLASS_OBJ, US_ASSET_CLASS_CG};
    for (uint32_t c = 0; c < 2u; c++) {
        for (uint32_t i = 0; i < us_pack_count(classes[c]) && n < SHAPES && s.heads < SCAN_MAX;
             i += hw_pic_step(US_PACK_ID(classes[c], i))) {
            const uint32_t id = US_PACK_ID(classes[c], i);
            if (head(id, &heads[n]) && drawable(&heads[n])) {
                ids[n++] = id;
            }
        }
    }
    for (uint32_t i = 0; i < n && !s.g; i++) {
        for (uint32_t j = i + 1u; j < n && !s.g; j++) {
            if (!same_frame(&heads[i], &heads[j])) {
                continue;
            }
            const uint32_t mark = hw_mark();
            if (hw_pic_read(ids[i], &s.go) && hw_pic_read(ids[j], &s.gn) && alpha_equal(&s.go, &s.gn)) {
                s.g = true;
            } else {
                hw_release(mark);
            }
        }
    }
    for (uint32_t i = 0; i < n && !s.c; i++) {
        for (uint32_t j = i + 1u; j < n && !s.c; j++) {
            const uint32_t mark = hw_mark();
            if (hw_pic_read(ids[i], &s.co) && hw_pic_read(ids[j], &s.cn) && box_of(&s.co, &s.cn, s.box)) {
                s.c = true;
            } else {
                hw_release(mark);
            }
        }
    }
}

// The grey picture of the canvas's size: the soft mask, fixed to the canvas.
static void find_mask(void) {
    const uint32_t id = hw_pkg_canvas_mask(SCAN_MAX);
    s.m = id != 0u && hw_pic_read(id, &s.mask);
}

// Up to three backgrounds of the package (any 8888 or T8 picture of the bg class, one per variant chain: a chain's
// smaller levels are the same picture, which the runtime may draw from the very level the next id holds).
static void find_backs(void) {
    for (uint32_t i = 0; i < us_pack_count(US_ASSET_CLASS_BG) && s.backs < BACKS && s.heads < SCAN_MAX;
         i += hw_pic_step(US_PACK_ID(US_ASSET_CLASS_BG, i))) {
        const uint32_t id = US_PACK_ID(US_ASSET_CLASS_BG, i);
        us_asset_picture_t h;
        if (head(id, &h) && (h.format == 0u || h.format == 1u)) {
            s.back_head[s.backs] = h;
            s.back[s.backs++] = id;
        }
    }
}

// ---- the scene's ops -------------------------------------------------------------------------------------

static bool obj_set(const hw_pic_t *p, int32_t ax, int32_t ay, uint32_t blend) {
    us_op_t op = {.code = US_OP_OBJ_SET};
    op.u.obj_set = (us_op_obj_set_t){.obj = OBJ,
                                     .asset = p->id,
                                     .x = ax * SUB,
                                     .y = ay * SUB,
                                     .scale = ONE,
                                     .opacity = FULL,
                                     .key = KEY,
                                     .blend = blend};
    return hw_scene_op(&op);
}

static bool obj_xfade(const hw_pic_t *p, uint32_t ms) {
    us_op_t op = {.code = US_OP_OBJ_XFADE};
    op.u.obj_xfade = (us_op_obj_xfade_t){.obj = OBJ, .asset = p->id, .time = ms};
    return hw_scene_op(&op);
}

static bool obj_mask(void) {
    us_op_t op = {.code = US_OP_OBJ_MASK};
    op.u.obj_mask = (us_op_obj_mask_t){.obj = OBJ, .mask = s.mask.id};
    return hw_scene_op(&op);
}

static bool obj_remove(void) {
    us_op_t op = {.code = US_OP_OBJ_REMOVE};
    op.u.obj_remove = (us_op_obj_remove_t){.obj = OBJ};
    return hw_scene_op(&op) && hw_scene_drawn();
}

static void put16(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

static void put32(uint8_t *p, uint32_t v) {
    put16(p, v);
    put16(p + 2, v >> 16);
}

// The unit's pair table the scene draws from: one pair (o -> n) with `method` and the C pair's box.
static bool table(const hw_pic_t *o, const hw_pic_t *n, uint32_t method) {
    memset(s.block, 0, sizeof s.block);
    put32(s.block + 20, 1u); // [unit.block] pairs
    uint8_t *e = s.block + 64;
    put32(e, o->id);
    put32(e + 4, n->id);
    e[8] = (uint8_t)method;
    for (uint32_t k = 0; k < 4u; k++) {
        put16(e + 10 + 2 * k, method == METHOD_C ? (uint16_t)s.box[k] : 0u);
    }
    return us_scene_unit(hw_scene(), s.block, 64u + 20u) == US_OK;
}

// The anchor that centres a pair's common frame (or a picture's stored rectangle) on the screen.
static void centre(const hw_pic_t *o, const hw_pic_t *n, int32_t *ax, int32_t *ay) {
    int32_t lo[2];
    int32_t hi[2];
    common_frame(o, n, lo, hi);
    *ax = ((int32_t)W - (hi[0] - lo[0])) / 2 - lo[0];
    *ay = cam() + ((int32_t)H - (hi[1] - lo[1])) / 2 - lo[1];
}

// ---- the exact model -------------------------------------------------------------------------------------

static uint32_t ch(uint32_t c, uint32_t k) {
    return (c >> (8u * k)) & 0xFFu;
}

// The texel of `p` (anchored at (ax, ay), origin 0) screen pixel (x, y) shows 1:1; 0 outside it.
static uint32_t texel(const hw_pic_t *p, int32_t x, int32_t y) {
    const int32_t u = x - (s.ax + p->head.crop_x);
    const int32_t v = y - (s.ay + p->head.crop_y - cam());
    if (u < 0 || v < 0 || u >= (int32_t)p->head.w || v >= (int32_t)p->head.h) {
        return 0u;
    }
    return p->px[v * (int32_t)p->head.w + u];
}

// round((b (DEN - a) + 255 s) / DEN) per channel, saturated: b (1 - a / DEN) + s / 256.
static uint32_t mix(uint32_t b, uint32_t a, const uint32_t sum[3]) {
    uint32_t out = 0;
    for (uint32_t k = 0; k < 3u; k++) {
        uint64_t v = ((uint64_t)ch(b, k) * (DEN - a) + 255u * (uint64_t)sum[k] + DEN / 2u) / DEN;
        v = v > 255u ? 255u : v;
        out |= (uint32_t)v << (8u * k);
    }
    return out;
}

static uint32_t want_xfade(uint32_t b, int32_t x, int32_t y) {
    const uint32_t o = texel(s.o, x, y);
    const uint32_t n = texel(s.n, x, y);
    uint32_t sum[3];
    for (uint32_t k = 0; k < 3u; k++) {
        sum[k] = (FULL - s.w) * ch(o, k) + s.w * ch(n, k);
    }
    return mix(b, (FULL - s.w) * (o >> 24) + s.w * (n >> 24), sum);
}

static uint32_t want_mask(uint32_t b, int32_t x, int32_t y) {
    const uint32_t p = texel(s.o, x, y);
    const uint32_t m = s.mask.grey[(uint32_t)(y + cam()) * US_CANVAS_WIDTH + (uint32_t)x]; // fixed to the canvas
    uint32_t sum[3];
    for (uint32_t k = 0; k < 3u; k++) {
        sum[k] = ch(p, k) * m;
    }
    return mix(b, s.add ? 0u : (p >> 24) * m, sum);
}

typedef struct diff_t {
    uint32_t lsb;     // the largest difference of a colour byte
    uint32_t changed; // pixels the composite changes in the model
    uint64_t sum;     // the differences summed over the changed pixels (their mean: sum / changed)
} diff_t;

// The last frame drawn against `want` over the backdrop.
static diff_t compare(want_t want) {
    const uint32_t *fb = hw_scene_px();
    diff_t d = {0, 0, 0};
    for (int32_t y = 0; y < (int32_t)H; y++) {
        for (int32_t x = 0; x < (int32_t)W; x++) {
            const uint32_t b = s.under[(uint32_t)y * W + (uint32_t)x];
            const uint32_t e = want(b, x, y);
            const uint32_t got = fb[(uint32_t)y * STRIDE + (uint32_t)x];
            uint32_t m = 0;
            for (uint32_t k = 0; k < 3u; k++) {
                const uint32_t g = ch(got, k);
                const uint32_t v = ch(e, k);
                const uint32_t dd = g > v ? g - v : v - g;
                m = dd > m ? dd : m;
            }
            d.lsb = m > d.lsb ? m : d.lsb;
            if (((e ^ b) & 0x00FFFFFFu) != 0u) {
                d.changed++;
                d.sum += m;
            }
        }
    }
    return d;
}

static void put_diff(const char *name, uint32_t back, const diff_t *d) {
    char k[64];
    (void)snprintf(k, sizeof k, "c3.item2.%s.b%lu.lsb", name, (unsigned long)back);
    hw_put_u(k, d->lsb);
    (void)snprintf(k, sizeof k, "c3.item2.%s.b%lu.changed", name, (unsigned long)back);
    hw_put_u(k, d->changed);
    (void)snprintf(k, sizeof k, "c3.item2.%s.b%lu.mean_milli", name, (unsigned long)back);
    hw_put_u(k, d->changed != 0u ? (uint32_t)(d->sum * MILLI / d->changed) : 0u);
}

// The new picture's weight object OBJ cross-fades at in the frame drawn last (render_plan.c's 1/256).
static uint32_t weight(void) {
    us_scene_obj_view_t v;
    us_scene_obj_view(hw_scene(), OBJ, &v);
    return (v.xfade_progress + 255u) >> 8u;
}

// A cross-fade of the pair (o -> n) declared `method`, compared about halfway: its difference.
static diff_t case_xfade(const char *name, uint32_t back, const hw_pic_t *o, const hw_pic_t *n, uint32_t method) {
    diff_t d = {UINT32_MAX, 0, 0};
    centre(o, n, &s.ax, &s.ay);
    if (!table(o, n, method) || !obj_set(o, s.ax, s.ay, US_BLEND_ALPHA) || !hw_scene_drawn() ||
        !obj_xfade(n, FADE_MS)) {
        return d;
    }
    for (uint32_t f = 0; f < HALF; f++) {
        if (!hw_scene_drawn()) {
            return d;
        }
    }
    s.o = o;
    s.n = n;
    s.w = weight();
    d = s.w > 0u && s.w < FULL ? compare(want_xfade) : d;
    char k[64];
    (void)snprintf(k, sizeof k, "c3.item2.%s.b%lu.weight", name, (unsigned long)back);
    hw_put_u(k, s.w);
    put_diff(name, back, &d);
    (void)obj_remove();
    return d;
}

// The picture `p` under the mask at (ax, ay) with `blend`: its difference.
static diff_t case_mask(const char *name, uint32_t back, const hw_pic_t *p, int32_t ax, int32_t ay, uint32_t blend) {
    diff_t d = {UINT32_MAX, 0, 0};
    s.o = p;
    s.ax = ax;
    s.ay = ay;
    s.add = blend == US_BLEND_ADD;
    if (obj_set(p, ax, ay, blend) && obj_mask() && hw_scene_drawn()) {
        d = compare(want_mask);
    }
    put_diff(name, back, &d);
    (void)obj_remove();
    return d;
}

// ---- the cost --------------------------------------------------------------------------------------------

// The screen pixels of [x0, x1) x [y0, y1) on the screen.
static uint32_t on_screen(int32_t x0, int32_t y0, int32_t x1, int32_t y1) {
    x0 = x0 < 0 ? 0 : x0;
    y0 = y0 < 0 ? 0 : y0;
    x1 = x1 > (int32_t)W ? (int32_t)W : x1;
    y1 = y1 > (int32_t)H ? (int32_t)H : y1;
    return x1 > x0 && y1 > y0 ? (uint32_t)((x1 - x0) * (y1 - y0)) : 0u;
}

// A picture's footprint at (ax, ay) and the C pair's box, on the screen.
static uint32_t footprint(const hw_pic_t *p, int32_t ax, int32_t ay) {
    const int32_t x = ax + p->head.crop_x;
    const int32_t y = ay + p->head.crop_y - cam();
    return on_screen(x, y, x + (int32_t)p->head.w, y + (int32_t)p->head.h);
}

static uint32_t box_px(int32_t ax, int32_t ay) {
    int32_t lo[2];
    int32_t hi[2];
    common_frame(&s.co, &s.cn, lo, hi);
    const int32_t at[2] = {ax + lattice_at(&s.cn, 0u), ay + lattice_at(&s.cn, 1u)}; // N's lattice's column 0
    const int32_t x0 = at[0] + (int32_t)s.box[0] * (int32_t)BOX_W;
    const int32_t y0 = at[1] + (int32_t)s.box[1] * (int32_t)BOX_H - cam();
    const int32_t x1 = at[0] + (int32_t)s.box[2] * (int32_t)BOX_W;
    const int32_t y1 = at[1] + (int32_t)s.box[3] * (int32_t)BOX_H - cam();
    return on_screen(x0, y0, x1 < ax + hi[0] ? x1 : ax + hi[0], y1 < ay + hi[1] - cam() ? y1 : ay + hi[1] - cam());
}

// Frames of a moving masked sprite (`masked`) or of the plain one, each moved one pixel: their GE times into `t`.
static void frames_moving(const hw_pic_t *p, bool masked, uint32_t *t, uint32_t n) {
    int32_t ax = 0;
    int32_t ay = 0;
    centre(p, p, &ax, &ay);
    for (uint32_t f = 0, tries = 0; f < n && tries < 4u * n; tries++) {
        const int32_t dx = (int32_t)(f % 16u) - 8;
        (void)obj_set(p, ax + dx, ay, US_BLEND_ALPHA);
        if (masked) {
            (void)obj_mask();
        }
        const uint32_t ge = hw_scene_frame(true);
        if (!hw_scene_stalled()) { // a stalled frame is drawn again
            t[f++] = ge;
        }
    }
}

// Frames of the C pair's cross-fade declared `method` (a long one, running through them): their GE times.
static void frames_xfade(uint32_t method, uint32_t *t, uint32_t n) {
    int32_t ax = 0;
    int32_t ay = 0;
    centre(&s.co, &s.cn, &ax, &ay);
    if (!table(&s.co, &s.cn, method) || !obj_set(&s.co, ax, ay, US_BLEND_ALPHA) || !hw_scene_drawn() ||
        !obj_xfade(&s.cn, LONG_MS)) {
        return;
    }
    for (uint32_t f = 0, tries = 0; f < n && tries < 4u * n; tries++) {
        const uint32_t ge = hw_scene_frame(true);
        if (!hw_scene_stalled()) {
            t[f++] = ge;
        }
    }
    (void)obj_remove();
}

// The added cost per covered pixel (ns, in thousandths) of the composite frames over the baseline's median.
static uint32_t ns_px_milli(const char *name, uint32_t *comp, uint32_t *base, uint32_t n, uint32_t px) {
    char k[64];
    const hw_stats_t c = hw_stats(comp, n);
    const hw_stats_t b = hw_stats(base, n);
    (void)snprintf(k, sizeof k, "c3.item2.%s.frame_us", name);
    hw_put_stats(k, &c);
    (void)snprintf(k, sizeof k, "c3.item2.%s.base_us", name);
    hw_put_stats(k, &b);
    (void)snprintf(k, sizeof k, "c3.item2.%s.px", name);
    hw_put_u(k, px);
    const uint32_t added = c.p99 > b.p50 ? c.p99 - b.p50 : 0u;
    (void)snprintf(k, sizeof k, "c3.item2.%s.ns_px_milli", name);
    return hw_measure(k, px != 0u ? (uint32_t)((uint64_t)added * 1000000u / px) : 0u);
}

// ---- the item --------------------------------------------------------------------------------------------

static void find(void) {
    hw_stage("item2 find");
    table_pairs();
    if (!s.g || !s.c) {
        shape_pairs();
    }
    find_mask();
    find_backs();
    hw_put_u("c3.item2.headers_read", s.heads);
    hw_put("c3.item2.pairs", s.g && s.c ? "both" : (s.g ? "class G only" : (s.c ? "class C only" : "none")));
    hw_put("c3.item2.mask", s.m ? "found" : "none of the canvas's size");
    hw_put_u("c3.item2.backgrounds", s.backs);
    char v[48];
    (void)snprintf(v, sizeof v, "%d,%d,%d,%d", (int)s.box[0], (int)s.box[1], (int)s.box[2], (int)s.box[3]);
    hw_put("c3.item2.c.box", v);
    hw_flush();
}

// Worst of the backdrops for one case.
static void worst(diff_t *acc, const diff_t *d) {
    acc->lsb = d->lsb > acc->lsb ? d->lsb : acc->lsb;
    acc->changed = d->changed < acc->changed ? d->changed : acc->changed;
}

static bool error_verdict(const char *name, const diff_t *d, uint32_t bound, const char *what) {
    char k[48];
    (void)snprintf(k, sizeof k, "c3.item2.%s.lsb", name);
    const uint32_t lsb = hw_measure(k, d->lsb);
    char why[96];
    (void)snprintf(why, sizeof why, "%s %lu LSB from the exact model > %lu (or nothing drawn)", what,
                   (unsigned long)lsb, (unsigned long)bound);
    (void)snprintf(k, sizeof k, "c3.item2.%s.error", name);
    const bool ok = lsb <= bound && d->changed > 0u;
    hw_verdict(k, ok, why);
    return ok;
}

// The CRC of a backdrop frame's colour (W x H pixels of 8888, alpha masked to zero): the frame's alpha byte is
// undefined by design (gpu's clear is colour only; an earlier probe writing alpha through the 16-bit alias leaves it:
// ruling LR-58), and the display ignores it, so the backdrop's key is its RGB alone.
static uint32_t rgb_crc(const uint32_t *px) {
    static uint32_t row[W];
    uint32_t crc = 0;
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            row[x] = px[y * W + x] & 0x00FFFFFFu;
        }
        crc = us_base_crc32(crc, row, W * 4u);
    }
    return crc;
}

// The backdrops are different pictures: none is a level of another's variant chain, no two drew the same frame.
static void distinct(void) {
    uint32_t same = 0;
    for (uint32_t i = 0; i < s.backs; i++) {
        for (uint32_t j = i + 1u; j < s.backs; j++) {
            const bool chain = s.back[j] - s.back[i] < hw_pic_levels(s.back[i]);
            same += chain || (s.back_crc[i] != 0u && s.back_crc[i] == s.back_crc[j]) ? 1u : 0u;
        }
    }
    const uint32_t m = hw_measure("c3.item2.backdrops.same_pairs", same);
    hw_verdict("c3.item2.backdrops.distinct", m == 0u,
               "two backdrops are one picture (levels of one variant chain, or the same frame drawn)");
}

static bool cost_verdict(const char *name, uint32_t milli, float rate, const char *what) {
    const uint32_t max = (uint32_t)(rate * (float)MILLI + 0.5f);
    char why[96];
    (void)snprintf(why, sizeof why, "%s %lu.%03lu ns/px > %lu.%03lu", what, (unsigned long)(milli / MILLI),
                   (unsigned long)(milli % MILLI), (unsigned long)(max / MILLI), (unsigned long)(max % MILLI));
    char k[48];
    (void)snprintf(k, sizeof k, "c3.item2.%s.cost", name);
    hw_verdict(k, milli <= max, why);
    return milli <= max;
}

void hw_item2(void) {
    if (!hw_load_can_mix(2u)) {
        return;
    }
    if (!hw_pkg_need("c3.item2")) {
        hw_branch(2, "open", "no converted package on the card: nothing measured");
        return;
    }
    const uint32_t mark = hw_mark();
    memset(&s, 0, offsetof(__typeof__(s), block));
    hw_scene_reset();
    find();
    s.under = hw_take(W * H * 4u).ptr;
    const uint32_t frames = hw_frames();
    s.t_base = hw_take(frames * 4u).ptr;
    s.t_comp = hw_take(frames * 4u).ptr;
    hw_load_start(true, true);
    diff_t g = {0, UINT32_MAX, 0};
    diff_t c = {0, UINT32_MAX, 0};
    diff_t m = {0, UINT32_MAX, 0};
    diff_t x = {0, UINT32_MAX, 0};
    for (uint32_t k = 0; k < s.backs; k++) {
        hw_stage("item2 backdrop");
        hw_scene_reset();
        if (!hw_scene_background(s.back[k]) || !hw_scene_drawn()) {
            continue;
        }
        const uint32_t *fb = hw_scene_px();
        for (uint32_t y = 0; y < H; y++) {
            memcpy(&s.under[y * W], &fb[y * STRIDE], W * 4u);
        }
        char key[40];
        (void)snprintf(key, sizeof key, "c3.item2.b%lu.crc", (unsigned long)k);
        s.back_crc[k] = rgb_crc(s.under);
        hw_put_x(key, s.back_crc[k]);
        (void)snprintf(key, sizeof key, "c3.item2.b%lu", (unsigned long)k);
        hw_rect_t r;
        (void)hw_scene_bg_rect(&s.back_head[k], &r);
        (void)hw_eye(key, fb, &r); // drawn at all, in its place
        (void)snprintf(key, sizeof key, "c3.item2.b%lu.id", (unsigned long)k);
        hw_put_x(key, s.back[k]);
        if (s.g) {
            const diff_t d = case_xfade("g", k, &s.go, &s.gn, METHOD_G);
            worst(&g, &d);
        }
        if (s.c) {
            const diff_t d = case_xfade("c", k, &s.co, &s.cn, METHOD_C);
            worst(&c, &d);
            const diff_t dx = case_xfade("x", k, &s.co, &s.cn, METHOD_X);
            worst(&x, &dx);
        }
        if (s.m && s.c) {
            int32_t ax = 0;
            int32_t ay = 0;
            centre(&s.cn, &s.cn, &ax, &ay);
            const diff_t d1 = case_mask("mask_place", k, &s.cn, ax, ay, US_BLEND_ALPHA);
            const diff_t d2 = case_mask("mask_moved", k, &s.cn, ax - 37, ay + 21, US_BLEND_ALPHA);
            const diff_t d3 = case_mask("mask_add", k, &s.cn, ax + 29, ay - 13, US_BLEND_ADD);
            worst(&m, &d1);
            worst(&m, &d2);
            worst(&m, &d3);
        }
    }
    distinct();
    bool ok = true;
    const char *why = "";
    if (s.g) {
        const bool e = error_verdict("g", &g, US_TESTS_CHECK3_ITEM2_CLASS_G_ERROR_LSB_MAX, "class G");
        why = e ? why : "(b) class G beyond its bound: identical-alpha pairs go to class C";
        ok = ok && e;
    } else {
        hw_skip("c3.item2.g", "no pair of identical alpha the model can draw 1:1");
    }
    uint32_t c_milli = 0;
    uint32_t m_milli = 0;
    hw_stage("item2 cost");
    if (s.c) {
        const bool e = error_verdict("c", &c, US_TESTS_CHECK3_ITEM2_COVERAGE_ERROR_LSB_MAX, "class C");
        why = e || why[0] != '\0' ? why : "(a) an error beyond its bound: the measured error is listed per site";
        ok = ok && e;
        hw_put_u("c3.item2.x.lsb", x.lsb); // the approximation's error, listed (check3.md item 2 (c))
        int32_t ax = 0;
        int32_t ay = 0;
        centre(&s.co, &s.cn, &ax, &ay);
        frames_xfade(METHOD_G, s.t_base, frames);
        frames_xfade(METHOD_C, s.t_comp, frames);
        c_milli = ns_px_milli("c", s.t_comp, s.t_base, frames, box_px(ax, ay));
        const bool k = cost_verdict("c", c_milli, US_TESTS_CHECK3_ITEM2_CLASS_C_NS_PX, "class C over its box");
        why = k || why[0] != '\0' ? why : "(a) a cost over the model's rate: the measured rates enter ir.cost";
        ok = ok && k;
    } else {
        hw_skip("c3.item2.c", "no pair of differing alpha the model can draw 1:1");
    }
    if (s.m && s.c) {
        const bool e = error_verdict("masked", &m, US_TESTS_CHECK3_ITEM2_COVERAGE_ERROR_LSB_MAX, "the mask");
        why = e || why[0] != '\0' ? why : "(a) an error beyond its bound: the measured error is listed per site";
        ok = ok && e;
        int32_t ax = 0;
        int32_t ay = 0;
        centre(&s.cn, &s.cn, &ax, &ay);
        frames_moving(&s.cn, false, s.t_base, frames);
        frames_moving(&s.cn, true, s.t_comp, frames);
        (void)obj_remove();
        m_milli = ns_px_milli("masked", s.t_comp, s.t_base, frames, footprint(&s.cn, ax, ay));
        const bool k = cost_verdict("masked", m_milli, US_TESTS_CHECK3_ITEM2_MASKED_NS_PX, "the masked sprite");
        why = k || why[0] != '\0' ? why : "(a) a cost over the model's rate: the measured rates enter ir.cost";
        ok = ok && k;
    } else {
        hw_skip("c3.item2.masked", s.m ? "no picture to mask" : "no grey picture of the canvas's size");
    }
    if (!s.g || !s.c || !s.m) {
        hw_branch(2, "open", "a part did not run (its pictures are not in the package): see c3.item2.*=skipped");
    } else if (ok) {
        hw_branch(2, "2A", "composites within their bounds and the model's rates: the measured rates enter ir.cost");
    } else {
        hw_branch(2, "2B", why);
    }
    hw_scene_reset();
    (void)hw_scene_drawn();
    hw_release(mark);
}
