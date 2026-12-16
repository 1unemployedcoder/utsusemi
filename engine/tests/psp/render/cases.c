// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: analysis note A-17 (the slide's push, the order of the blur and the filter; observed, no code).
// The render smoke's cases: scenes built through scene's ops from the synthetic package's pictures, each frame render
// draws compared on every pixel with the frame computed on the CPU from the scene's definition alone (render.md
// sections 1-3 and 10: a background's centre at the canvas centre, an object's origin on its anchor, a picture's
// stored texels from its alpha crop, the camera's offset, premultiplied over; the commit protocol; A-17's slide and
// order of effects; the GE's arithmetic of ../fx/model.c): placement 1:1 and scaled, a cross-fade's snapshot and
// composite, a slide, and the blur before an additive filter.

#include <stdio.h>
#include <string.h>

#include "fx/fx.h"
#include "smoke.h"

#define W             MODEL_W
#define H             MODEL_H
#define SUB           16
#define ONE           65536u
#define FULL          256u
#define CAMERA_Y      30
#define BLUR_L        12u // a half-width of 12 source pixels: the box of 11 canvas pixels (render.md section 7)
#define BLUR_W        11u
#define BLUR_NARROW_L 8u // the box of 7 canvas pixels: a narrow width
#define BLUR_NARROW_W 7u
#define ADD_RGBA      0xFF643214u // the additive filter's colour, 0xAARRGGBB (the bytecode's)
#define ADD_ABGR      0xFF143264u // the same as the GE's bytes
#define MOVED_X       300         // object a's anchor in the second scene
#define MOVED_Y       150
#define FADE_MS       40u
#define SLIDE_MS      100u
#define FRAMES        32u

static model_img_t s_old;  // the first scene: bg, a, b through the camera
static model_img_t s_new;  // the second: bg, a moved, b
static model_img_t s_want; // a case's expected frame

// Records render.`name`.bad and the verdict render.`name`: no pixel's colour off.
static void exact(const char *name, const model_img_t *want) {
    const uint32_t bad = smoke_bad(want);
    char k[64];
    (void)snprintf(k, sizeof k, "render.%s.bad", name);
    smoke_put_u(k, bad);
    (void)snprintf(k, sizeof k, "render.%s", name);
    smoke_verdict(k, bad == 0u);
}

// ---- the model -------------------------------------------------------------------------------------------------

// A pixel of `p`'s stored texels drawn premultiplied over the model's pixel (x, y) (ONE, ONE_MINUS_SRC_ALPHA).
static void over_px(model_img_t *m, int32_t x, int32_t y, uint32_t s) {
    if (x >= 0 && y >= 0 && x < (int32_t)W && y < (int32_t)H) {
        m->px[y][x] = model_blend(s, 255u, m->px[y][x], 255u - (s >> 24), false);
    }
}

// Picture `p` drawn 1:1 with its stored texel (0, 0) at screen pixel (sx, sy).
static void over(model_img_t *m, const smoke_pic_t *p, int32_t sx, int32_t sy) {
    for (int32_t y = 0; y < (int32_t)p->head.h; y++) {
        for (int32_t x = 0; x < (int32_t)p->head.w; x++) {
            over_px(m, sx + x, sy + y, p->px[y * p->head.w + x]);
        }
    }
}

// A background's stored texel (0, 0) on the screen: its centre at the canvas centre, its alpha crop, the camera.
static void bg_at(const smoke_pic_t *p, int32_t *x, int32_t *y) {
    *x = (int32_t)(W / 2u) - (int32_t)p->head.full_w / 2 + p->head.crop_x;
    *y = 180 - (int32_t)p->head.full_h / 2 + p->head.crop_y - CAMERA_Y;
}

// A scene: the background and the objects a at (ax, ay) and b at (90, 60) with its origin at (6, 4).
static void model_scene(model_img_t *m, int32_t ax, int32_t ay) {
    const smoke_pics_t *p = smoke_pics();
    memset(m, 0, sizeof *m);
    int32_t x = 0;
    int32_t y = 0;
    bg_at(&p->bg, &x, &y);
    over(m, &p->bg, x, y);
    over(m, &p->a, ax + p->a.head.crop_x, ay + p->a.head.crop_y - CAMERA_Y);
    over(m, &p->b, 90 - 6 + p->b.head.crop_x, 60 - 4 + p->b.head.crop_y - CAMERA_Y);
}

// ---- the scene's ops -------------------------------------------------------------------------------------------

static bool background(const smoke_pic_t *p) {
    const us_scene_facts_t f = {.w_px = (int32_t)p->head.full_w * SUB, .h_px = (int32_t)p->head.full_h * SUB};
    us_op_t op = {.code = US_OP_BG_FADE};
    op.u.bg_fade = (us_op_bg_fade_t){.asset = p->id};
    return smoke_apply(&op, &f);
}

// Object `idx` showing `p` at (x, y) with its origin (ox, oy) at `scale`; with `staged`, applied by the next commit.
static bool object_op(uint32_t idx, const smoke_pic_t *p, int32_t x, int32_t y, int32_t ox, int32_t oy, uint32_t scale,
                      bool staged) {
    us_op_t op = {.code = US_OP_OBJ_SET};
    op.u.obj_set = (us_op_obj_set_t){.obj = idx,
                                     .asset = p->id,
                                     .x = x * SUB,
                                     .y = y * SUB,
                                     .scale = scale,
                                     .origin_x = ox * SUB,
                                     .origin_y = oy * SUB,
                                     .opacity = FULL,
                                     .key = 16u + idx,
                                     .flags = staged ? (uint32_t)US_OBJ_FLAGS_STAGED : 0u};
    return smoke_apply(&op, NULL);
}

static bool object(uint32_t idx, const smoke_pic_t *p, int32_t x, int32_t y, int32_t ox, int32_t oy, uint32_t scale) {
    return object_op(idx, p, x, y, ox, oy, scale, false);
}

// Frames until the running transition has ended.
static bool settle(void) {
    for (uint32_t i = 0; i < FRAMES; i++) {
        us_scene_transition_view_t tr;
        us_scene_transition_view(smoke_scene(), &tr);
        if (tr.kind == 0u) {
            return true;
        }
        if (!smoke_drawn()) {
            return false;
        }
    }
    return false;
}

// ---- the cases -------------------------------------------------------------------------------------------------

// The first scene 1:1 through the camera's offset.
static bool case_place(void) {
    const smoke_pics_t *p = smoke_pics();
    us_op_t cam = {.code = US_OP_CAMERA};
    cam.u.camera = (us_op_camera_t){.y = CAMERA_Y * SUB, .scale = ONE};
    const bool ok = smoke_apply(&cam, NULL) && background(&p->bg) && object(0, &p->a, 60, 40, 0, 0, ONE) &&
                    object(1, &p->b, 90, 60, 6, 4, ONE) && smoke_drawn();
    model_scene(&s_old, 60, 40);
    exact("scene.place", &s_old);
    return ok;
}

// Object a at twice its size over the first scene: sampled bilinearly, each pixel at its centre mapped onto the
// texels (gpu.h's sprites; PPSSPP's sampling as ../fx/model.h states it).
static bool case_scaled(void) {
    const smoke_pics_t *p = smoke_pics();
    const smoke_pic_t *a = &p->a;
    const int32_t ax = 200;
    const int32_t ay = 100;
    const bool ok = object(2, a, ax, ay, 0, 0, 2u * ONE) && smoke_drawn();
    s_want = s_old;
    const model_tex_t tex = {.px = a->px, .w = a->head.w, .h = a->head.h, .stride = a->head.w};
    const int32_t x0 = (ax + 2 * a->head.crop_x) * SUB;
    const int32_t x1 = x0 + 2 * (int32_t)a->head.w * SUB;
    const int32_t y0 = (ay + 2 * a->head.crop_y - CAMERA_Y) * SUB;
    const int32_t y1 = y0 + 2 * (int32_t)a->head.h * SUB;
    const int32_t tw = (int32_t)a->head.w * SUB;
    const int32_t th = (int32_t)a->head.h * SUB;
    for (int32_t y = (y0 + 7) / SUB; y * SUB + 8 < y1; y++) {
        for (int32_t x = (x0 + 7) / SUB; x * SUB + 8 < x1; x++) {
            const int32_t u = model_coord(x, x0, x1, 0, tw);
            const int32_t v = model_coord(y, y0, y1, 0, th);
            over_px(&s_want, x, y, model_bilinear(&tex, u, v));
        }
    }
    exact("scene.scaled", &s_want);
    us_op_t off = {.code = US_OP_OBJ_REMOVE};
    off.u.obj_remove = (us_op_obj_remove_t){.obj = 2};
    return ok && smoke_apply(&off, NULL) && smoke_drawn();
}

// COMMIT_FADE to the second scene (object a moved, staged): frame k shows the old scene (and copies it), the next one
// SNAP over the new scene at the transition's progress (fx.h us_fx_composite_fade).
static bool case_fade(void) {
    const smoke_pics_t *p = smoke_pics();
    us_op_t fade = {.code = US_OP_COMMIT_FADE};
    fade.u.commit_fade = (us_op_commit_fade_t){.time = FADE_MS};
    bool ok = object_op(0, &p->a, MOVED_X, MOVED_Y, 0, 0, ONE, true) && smoke_apply(&fade, NULL) && smoke_drawn();
    exact("commit.snapshot", &s_old);
    ok = ok && smoke_drawn();
    us_scene_transition_view_t tr;
    us_scene_transition_view(smoke_scene(), &tr);
    model_scene(&s_new, MOVED_X, MOVED_Y);
    const uint32_t a = (tr.progress * 255u + ONE / 2u) / ONE;
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            s_want.px[y][x] = model_blend(s_old.px[y][x], 255u - a, s_new.px[y][x], a, false);
        }
    }
    smoke_put_u("render.commit.fade.weight", a);
    exact("commit.fade", &s_want);
    return ok && tr.kind == US_OP_COMMIT_FADE && a > 0u && a < 255u && settle();
}

// COMMIT_MOVE slide_h back to the first scene (A-17 section 6.2): the old scene pushed right by k whole pixels, the
// new one's columns [W - k, W) at [0, k).
static bool case_slide(void) {
    const smoke_pics_t *p = smoke_pics();
    us_op_t move = {.code = US_OP_COMMIT_MOVE};
    move.u.commit_move = (us_op_commit_move_t){.mode = US_MOVE_SLIDE_H, .time = SLIDE_MS};
    bool ok =
        object_op(0, &p->a, 60, 40, 0, 0, ONE, true) && smoke_apply(&move, NULL) && smoke_drawn() && smoke_drawn();
    us_scene_transition_view_t tr;
    us_scene_transition_view(smoke_scene(), &tr);
    const uint32_t k = (uint32_t)(((uint64_t)W * tr.progress + ONE - 1u) >> 16);
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            s_want.px[y][x] = x < k ? s_old.px[y][x + W - k] : s_new.px[y][x - k];
        }
    }
    smoke_put_u("render.move.slide.k", k);
    exact("move.slide", &s_want);
    return ok && tr.kind == US_OP_COMMIT_MOVE && k > 0u && k < W && settle();
}

// The blur, then an additive colour filter (A-17 section 3.1): saturating additions do not commute with the box, so
// the other order differs wherever the scene is bright.
static bool case_effects(void) {
    us_op_t blur = {.code = US_OP_BLUR};
    blur.u.blur = (us_op_blur_t){.level = BLUR_L};
    us_op_t add = {.code = US_OP_FILTER};
    add.u.filter = (us_op_filter_t){.kind = US_FILTER_ADD, .color = ADD_RGBA, .strength = FULL};
    const bool ok = smoke_apply(&blur, NULL) && smoke_apply(&add, NULL) && smoke_drawn();
    model_blur_wide(&s_old, BLUR_W, model_blur_factor(BLUR_W, 0), &s_want);
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            s_want.px[y][x] = model_filter(1u, ADD_ABGR, FULL, s_want.px[y][x]);
        }
    }
    exact("effects.order", &s_want);
    return ok;
}

// BLUR's factor_shift through the scene (render.md section 7): the filter deleted, the blur re-levelled to a narrow
// width (W 7) with a shift of one draws the wide path at f = 2, which the model computes.
static bool case_blur_shift(void) {
    us_op_t off = {.code = US_OP_FILTER_OFF};
    us_op_t blur = {.code = US_OP_BLUR};
    blur.u.blur = (us_op_blur_t){.level = BLUR_NARROW_L, .factor_shift = 1};
    const bool ok = smoke_apply(&off, NULL) && smoke_apply(&blur, NULL) && smoke_drawn();
    model_blur_wide(&s_old, BLUR_NARROW_W, model_blur_factor(BLUR_NARROW_W, 1), &s_want);
    exact("effects.blur_shift", &s_want);
    return ok;
}

void cases_run(void) {
    const smoke_pics_t *p = smoke_pics();
    smoke_put_u("render.bg.w", p->bg.head.w);
    smoke_put_u("render.a.w", p->a.head.w);
    const bool ok = case_place() && case_scaled() && case_fade() && case_slide() && composite_run(CAMERA_Y) &&
                    geo_run(CAMERA_Y) && case_effects() && case_blur_shift();
    smoke_verdict("render.cases", ok);
}
