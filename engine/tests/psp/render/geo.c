// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Behaviour: analysis note A-9 section 3.7 (the sway's row skew), A-4 sections 3.1-3.3 (the diffusion's displacement
// and its level; observed, no code); the GE's sampling as ../fx/model.h states it.
// The render smoke's placements beyond the axis-aligned quad (render.md sections 2, 3.3 pass 4, 8, 8.1), each frame
// render draws compared with a CPU model computed from the design's words over the frame under it: an object turned by
// 30 degrees about its anchor, and by 150 across the screen's corner (gpu's rotated quad: each pixel the bilinear
// sample at its centre mapped back through the turn, within a sixteenth of a texel: PPSSPP's triangles interpolate the
// texture coordinate less exactly than its sprites, measured here as no constant bias; pixels whose centre lies within
// an eighth of a texel of the picture's edge are left out of the comparison and counted), a sway (each screen row the
// picture's row at its centre moved by -D(y), the sine in float: C-FLT-1), a scroll (wrapped by the picture's width
// less the canvas's), the diffusion at full level drawing a picture's variant fixed to the canvas, and its warp (every
// cell an exact copy of the pixels its displacement points at). Each records its largest colour-byte difference (.lsb),
// the pixels beyond its bound (.bad) and those it changes (.changed).

#include <math.h>
#include <stdio.h>
#include <string.h>

#include "gen/us_budget.h"
#include "gen/us_vram.h"
#include "smoke.h"

#define W         MODEL_W
#define H         MODEL_H
#define SUB       16
#define ONE       65536u
#define FULL      256u
#define OBJ       20u // the object slot the cases use (the first scene's are 0 and 1)
#define KEY       40u
#define STEP      3u
#define CELL      ((int32_t)US_BUDGET_RENDER_WARP_CELL_PX)
#define PI        3.14159265f
#define TURN_LSB  1u // the rotated quad's bound beyond the model's range of samples (measured: .lsb)
#define TURN_NEAR 2  // that range: the samples up to TURN_NEAR sixteenths of a texel about the exact one, each axis
#define SWAY_LSB  2u // a strip's edge one sixteenth off the float model moves its samples by a sixteenth of a texel

static int32_t s_camera;
static model_img_t s_under;  // the frame the case draws over
static model_img_t s_want;   // a case's expected frame
static model_img_t s_high;   // a rotated case's: the largest colour bytes the model allows (s_want the smallest)
static uint8_t s_skip[H][W]; // pixels left out of a comparison (a rotated picture's edge)
static uint8_t s_block[64 + 16];

// The frame drawn last, as the model's image.
static void capture(model_img_t *m) {
    const uint32_t *fb = smoke_frame();
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            m->px[y][x] = fb[y * US_VRAM_STRIDE_PX + x];
        }
    }
}

// Compares the last frame with `want`, pixels marked in s_skip left out (counted as .skipped); with `high` not NULL a
// colour byte between want's and high's is no difference.
static bool measure_range(const char *name, const model_img_t *want, const model_img_t *high, uint32_t bound) {
    const uint32_t *fb = smoke_frame();
    uint32_t lsb = 0;
    uint32_t bad = 0;
    uint32_t changed = 0;
    uint32_t skipped = 0;
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            if (s_skip[y][x] != 0u) {
                skipped++;
                continue;
            }
            const uint32_t got = fb[y * US_VRAM_STRIDE_PX + x];
            uint32_t d = 0;
            for (uint32_t k = 0; k < 3u; k++) {
                const uint32_t g = model_ch(got, k);
                const uint32_t e = model_ch(want->px[y][x], k);
                const uint32_t f = high != NULL ? model_ch(high->px[y][x], k) : e;
                const uint32_t dk = g < e ? e - g : (g > f ? g - f : 0u);
                d = dk > d ? dk : d;
            }
            lsb = d > lsb ? d : lsb;
            bad += d > bound ? 1u : 0u;
            changed += ((want->px[y][x] ^ s_under.px[y][x]) & 0x00FFFFFFu) != 0u ? 1u : 0u;
        }
    }
    char k[64];
    const char *what[4] = {"lsb", "bad", "changed", "skipped"};
    const uint32_t v[4] = {lsb, bad, changed, skipped};
    for (uint32_t i = 0; i < 4u; i++) {
        (void)snprintf(k, sizeof k, "render.%s.%s", name, what[i]);
        smoke_put_u(k, v[i]);
    }
    (void)snprintf(k, sizeof k, "render.%s", name);
    const bool ok = bad == 0u && changed > 0u;
    smoke_verdict(k, ok);
    memset(s_skip, 0, sizeof s_skip);
    return ok;
}

static bool measure(const char *name, const model_img_t *want, uint32_t bound) {
    return measure_range(name, want, NULL, bound);
}

// Premultiplied s over d.
static uint32_t over(uint32_t s, uint32_t d) {
    return model_blend(s, 255u, d, 255u - (s >> 24), false);
}

static bool set_obj(const smoke_pic_t *p, int32_t x, int32_t y, int32_t ox, int32_t oy, int32_t angle) {
    us_op_t op = {.code = US_OP_OBJ_SET};
    op.u.obj_set = (us_op_obj_set_t){.obj = OBJ,
                                     .asset = p->id,
                                     .x = x * SUB,
                                     .y = y * SUB,
                                     .scale = ONE,
                                     .angle = angle,
                                     .origin_x = ox * SUB,
                                     .origin_y = oy * SUB,
                                     .opacity = FULL,
                                     .key = KEY};
    return smoke_apply(&op, NULL);
}

static bool removed(void) {
    us_op_t op = {.code = US_OP_OBJ_REMOVE};
    op.u.obj_remove = (us_op_obj_remove_t){.obj = OBJ};
    return smoke_apply(&op, NULL) && smoke_drawn();
}

static model_tex_t tex_of(const smoke_pic_t *p) {
    return (model_tex_t){.px = p->px, .w = p->head.w, .h = p->head.h, .stride = p->head.w};
}

// ---- a rotated object ----------------------------------------------------------------------------------------------

// The background picture with its origin at its centre turned `deg` degrees clockwise about (ax, ay): each screen
// pixel the sample at its centre mapped back through the turn onto the stored texels (texel coordinate in sixteenths
// rounded down, as the GE takes it), any of the samples TURN_NEAR sixteenths of a texel about it allowed.
static bool case_rotated(const char *name, int32_t ax, int32_t ay, int32_t deg) {
    const smoke_pic_t *p = &smoke_pics()->bg;
    const int32_t ox = (int32_t)p->head.full_w / 2;
    const int32_t oy = (int32_t)p->head.full_h / 2;
    const bool ok = set_obj(p, ax, ay, ox, oy, deg * 100) && smoke_drawn();
    s_want = s_under;
    s_high = s_under;
    const model_tex_t tex = tex_of(p);
    const float t = (float)deg * PI / 180.0f;
    const float edge = 1.0f / 8.0f;
    for (int32_t y = 0; y < (int32_t)H; y++) {
        for (int32_t x = 0; x < (int32_t)W; x++) {
            // the canvas point at the pixel's centre, from the anchor, turned back: the picture point from the origin
            const float dx = (float)x + 0.5f - (float)ax;
            const float dy = (float)y + 0.5f + (float)s_camera - (float)ay;
            const float px = cosf(t) * dx + sinf(t) * dy;
            const float py = -sinf(t) * dx + cosf(t) * dy;
            // stored texel coordinates (stored scale one: the frame's first texel at -origin, the crop inside it)
            const float u = px + (float)ox - (float)p->head.crop_x;
            const float v = py + (float)oy - (float)p->head.crop_y;
            const float wd = (float)p->head.w;
            const float hd = (float)p->head.h;
            const bool inside = u >= edge && v >= edge && u <= wd - edge && v <= hd - edge;
            const bool outside = u < -edge || v < -edge || u > wd + edge || v > hd + edge;
            if (!inside && !outside) {
                s_skip[y][x] = 1u;
            } else if (inside) {
                const int32_t su = (int32_t)floorf(u * (float)SUB);
                const int32_t sv = (int32_t)floorf(v * (float)SUB);
                uint32_t lo = 0x00FFFFFFu;
                uint32_t hi = 0;
                const int32_t side = 2 * TURN_NEAR + 1;
                for (int32_t k = 0; k < side * side; k++) {
                    const uint32_t c = over(model_bilinear(&tex, su + k % side - TURN_NEAR, sv + k / side - TURN_NEAR),
                                            s_under.px[y][x]);
                    for (uint32_t ch = 0; ch < 3u; ch++) {
                        const uint32_t m = 0xFFu << (8u * ch);
                        lo = (c & m) < (lo & m) ? (lo & ~m) | (c & m) : lo;
                        hi = (c & m) > (hi & m) ? (hi & ~m) | (c & m) : hi;
                    }
                }
                s_want.px[y][x] = lo;
                s_high.px[y][x] = hi;
            }
        }
    }
    const bool m = measure_range(name, &s_want, &s_high, TURN_LSB);
    return removed() && m && ok; // removed whatever the verdict: the next case draws over the first scene
}

// ---- a sway --------------------------------------------------------------------------------------------------------

// SWAY's move of picture row y (A-9 section 3.7): -D(y) rows of `unit` px in sixteenths of a canvas pixel.
static float sway_move(int64_t y, uint32_t phase, int32_t amp, uint32_t period, int32_t unit, int64_t w) {
    const float s = sinf(2.0f * PI * (float)((y + (int64_t)(phase >> 16u)) % (int64_t)period) / (float)period);
    return -floorf(truncf(s * (float)(w * amp)) / 2.0f) * (float)unit / 65536.0f;
}

// The background picture at (100, 60) swaying with rows of one source pixel (6 px), period 30 rows, amplitude a
// quarter: each screen row shows the picture's row at its centre, moved by its skew, sampled at sub-pixel positions.
static bool case_sway(void) {
    const smoke_pic_t *p = &smoke_pics()->bg;
    us_op_t op = {.code = US_OP_SWAY};
    op.u.sway =
        (us_op_sway_t){.obj = OBJ, .period = 30, .amplitude = ONE / 4u, .speed = 3u * ONE, .tick = 4, .unit = 6};
    const bool ok = set_obj(p, 100, 60, 0, 0, 0) && smoke_apply(&op, NULL) && smoke_drawn();
    us_scene_obj_view_t o;
    us_scene_obj_view(smoke_scene(), OBJ, &o);
    s_want = s_under;
    const model_tex_t tex = tex_of(p);
    // the picture's width in rows, from its frame in source pixels at canvas scale (rounded), as render takes it
    const int64_t width_px = (int64_t)p->head.src_w * SUB * US_CANVAS_SCALE_NUM / US_CANVAS_SCALE_DEN;
    const int64_t w = (width_px + o.sway_unit / 2) / o.sway_unit;
    const int32_t top = 60 - s_camera; // the full picture's top on the screen
    for (int32_t y = 0; y < (int32_t)H; y++) {
        const int32_t vrow = y - top - p->head.crop_y; // the stored row at the pixel's centre
        if (vrow < 0 || vrow >= (int32_t)p->head.h || o.sway_amp == 0) {
            continue;
        }
        const int64_t row = ((int64_t)(y - top) * SUB + SUB / 2) / o.sway_unit;
        const float move = sway_move(row, o.sway_phase, o.sway_amp, o.sway_period, o.sway_unit, w);
        const int32_t x0 = (int32_t)lroundf((float)((100 + p->head.crop_x) * SUB) + move);
        const int32_t x1 = x0 + (int32_t)p->head.w * SUB;
        for (int32_t x = 0; x < (int32_t)W; x++) {
            const int32_t c = x * SUB + SUB / 2;
            if (c >= x0 && c < x1) {
                const int32_t u = model_coord(x, x0, x1, 0, (int32_t)p->head.w * SUB);
                s_want.px[y][x] = over(model_bilinear(&tex, u, vrow * SUB + SUB / 2), s_want.px[y][x]);
            }
        }
    }
    smoke_put_u("render.geo.sway.amp", (uint32_t)o.sway_amp);
    const bool m = measure("geo.sway", &s_want, SWAY_LSB);
    return removed() && m && ok;
}

// ---- a scroll ------------------------------------------------------------------------------------------------------

// The wide picture at x 0 scrolling 30000 px a second: after three frames its offset passes the wrap, the picture's
// width less the canvas's, and it sits left by the offset modulo the wrap, sampled at sub-pixel positions.
static bool case_scroll(void) {
    smoke_pic_t p;
    if (!smoke_wide(&p)) {
        smoke_verdict("render.geo.scroll", false);
        return false;
    }
    us_op_t op = {.code = US_OP_OBJ_SCROLL};
    op.u.obj_scroll = (us_op_obj_scroll_t){.obj = OBJ, .speed = 30000};
    bool ok = set_obj(&p, 0, 40, 0, 0, 0) && smoke_apply(&op, NULL);
    for (uint32_t i = 0; i < 3u; i++) {
        ok = ok && smoke_drawn();
    }
    us_scene_obj_view_t o;
    us_scene_obj_view(smoke_scene(), OBJ, &o);
    // its width at canvas scale from its frame in source pixels, as render takes it
    const int32_t wrap =
        (int32_t)((int64_t)p.head.src_w * SUB * US_CANVAS_SCALE_NUM / US_CANVAS_SCALE_DEN) - (int32_t)W * SUB;
    const int32_t off = (o.scroll % wrap + wrap) % wrap;
    s_want = s_under;
    const model_tex_t tex = tex_of(&p);
    const int32_t x0 = p.head.crop_x * SUB - off;
    const int32_t x1 = x0 + (int32_t)p.head.w * SUB;
    const int32_t y0 = 40 - s_camera + p.head.crop_y;
    for (int32_t y = y0 < 0 ? 0 : y0; y < y0 + (int32_t)p.head.h && y < (int32_t)H; y++) {
        for (int32_t x = 0; x < (int32_t)W; x++) {
            const int32_t c = x * SUB + SUB / 2;
            if (c >= x0 && c < x1) {
                const int32_t u = model_coord(x, x0, x1, 0, (int32_t)p.head.w * SUB);
                s_want.px[y][x] = over(model_bilinear(&tex, u, (y - y0) * SUB + SUB / 2), s_want.px[y][x]);
            }
        }
    }
    smoke_put_u("render.geo.scroll.offset", (uint32_t)o.scroll);
    smoke_put_u("render.geo.scroll.wrapped", (uint32_t)off);
    const bool wrapped = o.scroll > wrap;
    op.u.obj_scroll.speed = 0;
    const bool m = measure("geo.scroll", &s_want, 0u);
    return smoke_apply(&op, NULL) && removed() && m && ok && wrapped;
}

// ---- the diffusion -------------------------------------------------------------------------------------------------

static void put32(uint8_t *p, uint32_t v) {
    for (uint32_t i = 0; i < 4u; i++) {
        p[i] = (uint8_t)(v >> (8u * i));
    }
}

static bool diffuse(uint32_t strength, uint32_t flags) {
    us_op_t op = {.code = US_OP_DIFFUSE};
    op.u.diffuse = (us_op_diffuse_t){.step = STEP, .level = FULL, .strength = strength, .flags = flags};
    return smoke_apply(&op, NULL);
}

static bool diffuse_off(void) {
    us_op_t op = {.code = US_OP_DIFFUSE_OFF};
    return smoke_apply(&op, NULL) && smoke_drawn();
}

// Object a's variant at the step is the background picture (the unit's variant table, render.md section 8.1): at full
// level the frame shows it fixed to the canvas, its stored texel (0, 0) at the canvas's (crop) seen through the camera,
// in a's place among the objects; the background and b have none and draw as they are.
static bool case_variant(void) {
    const smoke_pics_t *p = smoke_pics();
    memset(s_block, 0, sizeof s_block);
    put32(s_block + 24, 1u); // [unit.block] variants
    put32(s_block + 64, p->a.id);
    put32(s_block + 68, STEP);
    put32(s_block + 72, p->bg.id);
    bool ok = us_scene_unit(smoke_scene(), s_block, 64u + 12u) == US_OK && diffuse(100u, 0u) && smoke_drawn();
    // the first scene: the background at its centre, a's variant, b (cases.c's placements)
    memset(&s_want, 0, sizeof s_want);
    const smoke_pic_t *bg = &p->bg;
    const int32_t bx = (int32_t)(W / 2u) - (int32_t)bg->head.full_w / 2 + bg->head.crop_x;
    const int32_t by = 180 - (int32_t)bg->head.full_h / 2 + bg->head.crop_y - s_camera;
    const struct {
        const smoke_pic_t *pic;
        int32_t x;
        int32_t y;
    } layers[3] = {{bg, bx, by},
                   {bg, bg->head.crop_x, bg->head.crop_y - s_camera},
                   {&p->b, 90 - 6 + p->b.head.crop_x, 60 - 4 + p->b.head.crop_y - s_camera}};
    for (uint32_t l = 0; l < 3u; l++) {
        const smoke_pic_t *q = layers[l].pic;
        for (int32_t y = 0; y < (int32_t)q->head.h; y++) {
            for (int32_t x = 0; x < (int32_t)q->head.w; x++) {
                const int32_t sx = layers[l].x + x;
                const int32_t sy = layers[l].y + y;
                if (sx >= 0 && sy >= 0 && sx < (int32_t)W && sy < (int32_t)H) {
                    s_want.px[sy][sx] = over(q->px[y * (int32_t)q->head.w + x], s_want.px[sy][sx]);
                }
            }
        }
    }
    ok = measure("geo.variant", &s_want, 0u) && ok;
    return diffuse_off() && us_scene_unit(smoke_scene(), NULL, 0u) == US_OK && ok;
}

// The field's displacement in whole screen pixels of cell (row, col) on `axis` (fx.h us_fx_warp's words: our
// splitmix64 at the strength, A-4 section 3.3 at the level, a source pixel 3/8 of a canvas pixel, rounded).
static int32_t field(uint32_t a, uint32_t level, int32_t row, int32_t col, uint32_t axis) {
    const uint64_t n = 2u * ((uint64_t)(uint32_t)row << 24u | ((uint32_t)col & 0xFFFFFFu)) + axis;
    uint64_t z = (uint64_t)a + (n + 1u) * 0x9E3779B97F4A7C15ull;
    z = (z ^ (z >> 30u)) * 0xBF58476D1CE4E5B9ull;
    z = (z ^ (z >> 27u)) * 0x94D049BB133111EBull;
    z ^= z >> 31u;
    const int64_t v = (int64_t)a - (int64_t)((z >> 32u) % (2u * (uint64_t)a + 1u));
    const int64_t vl = v * (int64_t)level;
    const int64_t h = vl >= 0 ? vl / 512 : -((-vl + 511) / 512); // eighths of a source pixel, rounded down
    const int64_t num = 2 * h * 3 + 64;                          // h x 3 / 64 canvas pixels (the camera at rest)
    return (int32_t)(num >= 0 ? num / 128 : -((-num + 127) / 128));
}

static int32_t clampi(int32_t a, int32_t lo, int32_t hi) {
    return a < lo ? lo : (a > hi ? hi : a);
}

// A warp site at full strength over the first scene: every pixel the pixel of the unwarped frame its cell's
// displacement points at (the cells from the canvas origin on, seen through the camera; kept inside the screen).
static bool case_warp(void) {
    const bool ok = diffuse(FULL, US_DIFFUSE_FLAGS_WARP) && smoke_drawn();
    const int32_t oy = -s_camera;
    for (int32_t y = 0; y < (int32_t)H; y++) {
        const int32_t row = y - oy >= 0 ? (y - oy) / CELL : -((oy - y + CELL - 1) / CELL);
        const int32_t y0 = clampi(oy + row * CELL, 0, (int32_t)H);
        const int32_t y1 = clampi(oy + (row + 1) * CELL, 0, (int32_t)H);
        for (int32_t x = 0; x < (int32_t)W; x++) {
            const int32_t col = x / CELL;
            const int32_t x0 = col * CELL;
            const int32_t x1 = x0 + CELL < (int32_t)W ? x0 + CELL : (int32_t)W;
            const int32_t dx = clampi(field(FULL, FULL, row, col, 0u), -x0, (int32_t)W - x1);
            const int32_t dy = clampi(field(FULL, FULL, row, col, 1u), -y0, (int32_t)H - y1);
            s_want.px[y][x] = s_under.px[y + dy][x + dx];
        }
    }
    const bool m = measure("geo.warp", &s_want, 0u);
    return diffuse_off() && m && ok;
}

bool geo_run(int32_t camera_y) {
    s_camera = camera_y;
    capture(&s_under); // the first scene, drawn last
    // turned by 30 degrees inside the screen; by 150 degrees across its top-left corner (a quad cut to a fan of more
    // corners, gpu.h us_gpu_quad4)
    const bool r = case_rotated("geo.rotated", 240, 150, 30) && case_rotated("geo.rotated.cut", 12, 40, 150);
    const bool s = case_sway();
    const bool c = case_scroll();
    const bool v = case_variant();
    const bool w = case_warp();
    const bool ok = r && s && c && v && w;
    smoke_verdict("render.geo", ok);
    return ok;
}
