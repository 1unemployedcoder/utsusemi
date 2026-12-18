// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Behaviour: analysis note A-17 (the order of the effects, the rule level's progress, the moving transitions'
// geometry; observed, no code).
// A frame of render (render.md section 3; architecture.md section 6, phases 2, 6 and 7): the residency of what the
// scene's state draws, then the fixed pass order (INV-GPU-2: the rule alpha first, nothing writes alpha after it;
// INV-GPU-5: the snapshot after the scene band, before every effect and the window band), the commit protocol of
// section 3.1 (frame k copies the old scene band into SNAP; from k + 1 the transition composites the new one with it;
// from a zoom-through's turn the new scene band is drawn magnified, render.md section 3.3's table), the effects through
// fx and the window band through the hooks app registers.

#include "base/us_assert.h"
#include "fx/fx.h"
#include "render/render_int.h"
#include "vram/vram.h"

// What a frame does beside its scene band, from the scene's transition and background views.
typedef struct frame_t {
    bool snapshot;     // frame k of a commit: the scene band into SNAP after pass 4
    bool scene;        // passes 2-4 draw (not while a zoom-through's first half shows the old scene alone)
    bool zoomed;       // a zoom-through's turn or second half: the scene band drawn magnified by `scale`
    bool rule;         // pass 1: the destination-alpha owner's rule alpha
    uint32_t kind;     // the running transition's opcode (0: none): its composite, pass 6
    uint32_t mode;     // COMMIT_MOVE's mode
    uint32_t half;     // a two-half move's half (1, the turn 2, 3)
    uint32_t progress; // its progress, 0 .. US_SCENE_ONE
    uint32_t scale;    // a zoom-through's scale, Q16
    uint32_t mask;     // pass 1's mask, softness and A-17's P (0 .. 256)
    uint32_t soft;
    uint32_t p;
    uint32_t slide; // a slide's k: the old scene pushed right by k whole pixels (A-17 section 6.2)
    // the diffusion (render.md section 8.1): its level, the step of its variants (option A at full level) or the
    // strength its warp draws with (option B: at the warp sites, and while the level fades or stands below full)
    bool diffused;
    bool warp;
    uint32_t diffuse_level;
    uint32_t step;
    uint32_t strength;
} frame_t;

static struct {
    us_render_hooks_t hooks;
    bool begun;   // between us_render_frame_begin and us_render_frame_end
    bool drawn;   // us_render_draw ran in the frame
    bool stalled; // and found a picture missing
    bool held;    // or drew nothing on purpose (us_render_hold)
} s;

static us_render_plan_t s_plan; // the frame's scene band (main thread only; too large for a stack frame)

static int64_t px_of(int64_t v) {
    return v * US_RENDER_SUB;
}

// A position (US_RENDER_PX) as the nearest whole pixel.
static int32_t whole_px(int64_t v) {
    const int64_t a = v + US_RENDER_PX / 2;
    const int64_t q = a / US_RENDER_PX;
    return (int32_t)((a % US_RENDER_PX != 0 && a < 0) ? q - 1 : q);
}

// A-17's P of a level moving from 256 to 0 along progress F (Q16): ceil(F / 256) (sections 5.4 and 6.4).
static uint32_t progress_p(uint32_t progress) {
    return (progress + 255u) >> 8u;
}

void us_render_init(const us_render_hooks_t *hooks) {
    s.hooks = *hooks;
    s.begun = false;
}

uint32_t us_render_newest_done(uint32_t list) {
    return us_gpu_list_done(list - 1u) ? list - 1u : list - 2u;
}

us_err_t us_render_frame_begin(void) {
    US_ASSERT(!s.begun);
    us_gpu_frame_begin();
    s.begun = true;
    s.drawn = false;
    s.stalled = false;
    s.held = false;
    const uint32_t list = us_gpu_list_number();
    return us_cache_frame_begin(list, us_render_newest_done(list));
}

bool us_render_stalled(void) {
    return s.stalled;
}

void us_render_hold(void) {
    US_ASSERT(s.begun && !s.drawn);
    s.drawn = true;
    s.held = true;
}

void us_render_frame_end(void) {
    US_ASSERT(s.begun && s.drawn);
    s.begun = false;
    if (s.stalled || s.held) {
        us_gpu_frame_hold(); // script.md section 8: the last frame drawn whole stays on screen
    } else {
        us_gpu_frame_end();
    }
}

// ---- the frame's decisions ---------------------------------------------------------------------------------------

static void decide(const us_scene_t *sc, frame_t *f) {
    us_scene_transition_view_t tr;
    us_scene_transition_view(sc, &tr);
    *f = (frame_t){.snapshot = tr.snapshot_due != 0u, .scene = true};
    if (tr.snapshot_used != 0u) {
        f->kind = tr.kind;
        f->mode = tr.mode;
        f->half = tr.half;
        f->progress = tr.progress;
        f->scale = tr.scale;
    }
    uint32_t mask = 0;
    uint32_t soft = 0;
    const bool bg_rule = us_render_bg_rule(sc, &mask, &soft);
    // one destination-alpha owner per frame: a newer owner forces the older to its end (INV-GPU-1, scene's)
    US_ASSERT(!(bg_rule && f->kind == US_OP_COMMIT_RULE));
    if (f->kind == US_OP_COMMIT_RULE) {
        f->rule = true;
        f->mask = tr.mask;
        f->soft = tr.soft;
        f->p = progress_p(tr.progress);
    } else if (bg_rule) {
        us_scene_layer_view_t cur;
        f->rule = true;
        f->mask = mask;
        f->soft = soft;
        f->p = progress_p(us_scene_bg_view(sc, false, &cur));
    }
    bool shown = false;
    const uint32_t *p = NULL;
    const uint32_t level = us_scene_effect_view(sc, US_TARGET_DIFFUSION, &shown, &p);
    if (level > 0u) {
        const bool warp_site = (p[US_SCENE_DIFFUSE_FLAGS] & (uint32_t)US_DIFFUSE_FLAGS_WARP) != 0u;
        f->diffused = !warp_site && level >= US_SCENE_LEVEL_FULL;
        f->warp = !f->diffused;
        f->diffuse_level = level > US_SCENE_LEVEL_FULL ? US_SCENE_LEVEL_FULL : level;
        f->step = p[US_SCENE_DIFFUSE_STEP];
        f->strength = p[US_SCENE_DIFFUSE_STRENGTH];
    }
    if (f->kind == US_OP_COMMIT_MOVE && f->mode == US_MOVE_ZOOM_THROUGH) {
        f->scene = f->half != 1u; // the old scene's zoom covers the screen (A-17 section 6.3)
        f->zoomed = f->half != 1u;
    }
    if (f->kind == US_OP_COMMIT_MOVE && f->mode == US_MOVE_SLIDE_H) {
        // A-17 section 6.2: k = ceil(W x F / 65536) whole pixels; the new scene's columns [W - k, W) show at [0, k)
        f->slide = (uint32_t)(((uint64_t)US_VRAM_SCREEN_W * f->progress + US_SCENE_ONE - 1u) >> 16u);
    }
}

// The frame's screen transform (render.md section 1): the scene band's transform, then the camera (its y offset and
// scale about the canvas's horizontal centre and the camera's top edge), the screen quake and a slide's offset.
static void view_of(const us_scene_t *sc, const frame_t *f, us_render_view_t *v) {
    int32_t cam_y = 0;
    uint32_t cam_s = 0;
    us_scene_camera_view(sc, &cam_y, &cam_s);
    int32_t qx = 0;
    int32_t qy = 0;
    us_scene_quake_view(sc, &qx, &qy);
    us_scene_layer_view_t b;
    us_scene_band_view(sc, &b);
    const int64_t cx = px_of(US_SCENE_CANVAS_W_PX / 2);
    const int64_t cy = px_of(US_SCENE_CANVAS_H_PX / 2);
    v->band[0] = (us_render_map_t){.off = cx + px_of(b.shake_x), .from = px_of(b.x), .scale = b.scale_x};
    v->band[1] = (us_render_map_t){.off = cy + px_of(b.shake_y), .from = px_of(b.y), .scale = b.scale_y};
    v->band_tint = b.tint;
    v->quake[0] = px_of(qx) * cam_s / US_RENDER_ONE;
    v->quake[1] = px_of(qy) * cam_s / US_RENDER_ONE;
    // a slide draws the new scene shifted left by W - k: its columns [W - k, W) show at [0, k)
    const int64_t slide = f->kind == US_OP_COMMIT_MOVE && f->mode == US_MOVE_SLIDE_H
                              ? -px_of((int64_t)(US_VRAM_SCREEN_W - f->slide) * US_GPU_SUB)
                              : 0;
    v->camera[0] = (us_render_map_t){.off = cx + v->quake[0] + slide, .from = cx, .scale = cam_s};
    v->camera[1] = (us_render_map_t){.off = v->quake[1], .from = px_of(cam_y), .scale = cam_s};
    v->diffused = f->diffused;
    v->step = f->step;
}

// The fixed point of a zoom-through on the screen (US_RENDER_PX): the centre of source pixel (640, 480), (W + 1) / 2
// source pixels across, in canvas sixteenths, through the camera (A-17 section 6.3).
static void zoom_point(const us_render_view_t *v, int64_t c[2]) {
    const int64_t per = (int64_t)US_CANVAS_SCALE_NUM * (int64_t)US_CANVAS_SUBPIXELS;
    const int64_t den = 2 * (int64_t)US_CANVAS_SCALE_DEN;
    const int64_t src[2] = {((int64_t)US_CANVAS_SOURCE_WIDTH + 1) * per / den,
                            ((int64_t)US_CANVAS_SOURCE_HEIGHT + 1) * per / den};
    for (uint32_t i = 0; i < 2u; i++) {
        c[i] = us_render_map(px_of(src[i]), &v->camera[i]);
    }
}

// The scene band's view from a zoom-through's turn (render.md section 3.3's table: the new scene drawn transformed,
// ruling LR-109): the camera followed by the magnification by `scale` (Q16) about the fixed point, so each picture is
// placed, and its variant chosen (render_plan.c), at its magnified scale: screen point x of the scene drawn at its
// own scale lands at c + (x - c) x scale, as A-17 section 6.3 places the new scene's snapshot.
static us_render_view_t zoom_view(const us_render_view_t *v, uint32_t scale) {
    us_render_view_t z = *v;
    int64_t c[2];
    zoom_point(v, c);
    for (uint32_t i = 0; i < 2u; i++) {
        const us_render_map_t m = {.off = c[i], .from = c[i], .scale = scale};
        const us_render_map_t times = {.off = 0, .from = 0, .scale = scale};
        z.camera[i] = (us_render_map_t){.off = us_render_map(v->camera[i].off, &m),
                                        .from = v->camera[i].from,
                                        .scale = us_render_map(v->camera[i].scale, &times)};
    }
    return z;
}

// ---- the passes ----------------------------------------------------------------------------------------------------

// Pass 1: the rule mask, fixed to the canvas and seen through the camera (render.md section 3.1: the new shot's), into
// the alpha byte through the ramp.
static void rule_alpha(const frame_t *f, const us_cache_pic_t *mask, const us_render_view_t *v) {
    us_render_axis_t ax[2];
    const int32_t crop[2] = {mask->head.crop_x, mask->head.crop_y};
    const int32_t anchor[2] = {mask->head.anchor_x, mask->head.anchor_y};
    for (uint32_t i = 0; i < 2u; i++) {
        ax[i] = us_render_axis(crop[i], anchor[i], 0, mask->head.stored_scale, &v->camera[i]);
    }
    uint32_t r[4];
    us_render_tile_range(mask, ax, r);
    us_fx_rule_alpha_begin(f->p, f->soft);
    for (uint32_t ty = r[1]; ty < r[3]; ty++) {
        for (uint32_t tx = r[0]; tx < r[2]; tx++) {
            us_gpu_quad_t q;
            int32_t px[4];
            if (!us_render_tile_quad(mask, ax, tx, ty, &q, px)) {
                continue;
            }
            us_dma_buf_t buf;
            const us_gpu_tex_t tex = us_render_tile_tex(mask, ty * mask->head.tiles_x + tx, false, &buf);
            us_fx_rule_alpha_draw(&tex, US_GPU_ORIGIN_RAM, &q);
        }
    }
    us_fx_rule_alpha_end();
}

// Whether the opaque tiles of the plan cover every cell of the screen (pass 2 is then not needed).
static bool covered(const us_render_plan_t *p) {
    const uint32_t row = (1u << US_RENDER_CELL_COLS) - 1u;
    for (uint32_t r = 0; r < US_RENDER_CELL_ROWS; r++) {
        if (p->cover[r] != row) {
            return false;
        }
    }
    return true;
}

// Pass 5: the back buffer as it is into SNAP (render.md section 3.1; fx binds SNAP as a copy: TEXSYNC).
static void snapshot(void) {
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const us_gpu_surface_t snap = {
        .offset = us_vram_alloc(US_VRAM_SNAP).offset, .stride_px = US_VRAM_STRIDE_PX, .w = back.w, .h = back.h};
    const us_gpu_rect_t r = {0, 0, (int16_t)back.w, (int16_t)back.h};
    us_gpu_copy(&back, &r, &snap, 0, 0);
}

// The screen point (sixteenths) of canvas point (x, y) (sixteenths) through the camera.
static void screen_of(const us_render_view_t *v, int64_t x, int64_t y, int32_t *sx, int32_t *sy) {
    *sx = us_render_sub(us_render_map(px_of(x), &v->camera[0]));
    *sy = us_render_sub(us_render_map(px_of(y), &v->camera[1]));
}

// A length of `sub` sixteenths of the canvas on the screen, rounded.
static uint32_t screen_len(const us_render_view_t *v, uint32_t sub) {
    return (uint32_t)(((int64_t)sub * v->camera[0].scale + US_RENDER_ONE / 2) / US_RENDER_ONE);
}

// Pass 6 for COMMIT_MOVE (A-17 section 6; ADR-0080).
static void move(const frame_t *f, const us_render_view_t *v) {
    if (f->mode == US_MOVE_SLIDE_H) {
        us_fx_slide(f->slide);
        return;
    }
    if (f->mode == US_MOVE_ZOOM_THROUGH) {
        if (!f->zoomed) { // the first half magnifies the old scene's SNAP; from the turn the scene band is magnified
            int64_t c[2];
            zoom_point(v, c);
            us_fx_zoom(us_render_sub(c[0]), us_render_sub(c[1]), f->scale < US_SCENE_ONE ? US_SCENE_ONE : f->scale);
        }
        return;
    }
    // the mosaic dissolve (page_flip): one tween of the level L from 256 to 0 over the first half; the scene still
    // gives this mode two halves (spec/bytecode.toml COMMIT_MOVE until ruling LR-19's correction): after the first
    // the new scene shows as it is
    const uint32_t level = f->half == 1u ? US_FX_LEVEL_FULL - progress_p(f->progress) : 0u;
    // blocks of n source pixels: 6 n sixteenths of the canvas (canvas scale 3 / 8)
    const uint32_t per = US_CANVAS_SCALE_NUM * US_CANVAS_SUBPIXELS / US_CANVAS_SCALE_DEN;
    us_fx_mosaic_t m = {.level = level,
                        .old_block = screen_len(v, per * (US_FX_LEVEL_FULL + 1u - level)),
                        .new_block = screen_len(v, per * (level + 1u))};
    screen_of(v, 0, 0, &m.ox, &m.oy);
    us_fx_mosaic(&m);
}

static void composite(const frame_t *f, const us_render_view_t *v) {
    if (f->kind == US_OP_COMMIT_FADE) {
        us_fx_composite_fade(f->progress);
    } else if (f->kind == US_OP_COMMIT_RULE) {
        us_fx_composite_rule();
    } else if (f->kind == US_OP_COMMIT_MOVE) {
        move(f, v);
    }
}

// The magnify, the blur, the colour filter, in that order (A-17 section 3.1: the magnify and diffusion effector at
// priority 64, the blur at 74, the filter at 76; ruling LR-19).
static void effects(const us_scene_t *sc, const us_render_view_t *v) {
    bool shown = false;
    const uint32_t *p = NULL;
    const uint32_t mag = us_scene_effect_view(sc, US_TARGET_MAGNIFY, &shown, &p);
    if (mag > 0u) {
        us_fx_rect_t r;
        screen_of(v, (int32_t)p[0], (int32_t)p[1], &r.x0, &r.y0);
        screen_of(v, (int64_t)(int32_t)p[0] + (int32_t)p[2], (int64_t)(int32_t)p[1] + (int32_t)p[3], &r.x1, &r.y1);
        r.x0 = r.x0 < 0 ? 0 : r.x0;
        r.y0 = r.y0 < 0 ? 0 : r.y0;
        r.x1 = r.x1 > (int32_t)US_VRAM_SCREEN_W * US_GPU_SUB ? (int32_t)US_VRAM_SCREEN_W * US_GPU_SUB : r.x1;
        r.y1 = r.y1 > (int32_t)US_VRAM_SCREEN_H * US_GPU_SUB ? (int32_t)US_VRAM_SCREEN_H * US_GPU_SUB : r.y1;
        if (r.x1 > r.x0 && r.y1 > r.y0) {
            us_fx_magnify(&r, mag);
        }
    }
    // the blur's half-width L in source pixels: a box of 2 round(L x 3 / 8) + 1 canvas pixels, half up, reduced by
    // its width's factor shifted by BLUR's factor_shift, which the layer holds through BLUR_OFF's fade (render.md
    // section 7)
    const uint32_t l = us_scene_effect_view(sc, US_TARGET_BLUR, &shown, &p);
    const uint32_t w = 2u * ((2u * l * US_CANVAS_SCALE_NUM + US_CANVAS_SCALE_DEN) / (2u * US_CANVAS_SCALE_DEN)) + 1u;
    if (w > 1u) {
        us_fx_blur(w, (int32_t)p[US_SCENE_BLUR_SHIFT]);
    }
    const uint32_t level = us_scene_effect_view(sc, US_TARGET_FILTER, &shown, &p);
    if (level > 0u) {
        // the bytecode's colour is 0xAARRGGBB, the GE's 0xAABBGGRR
        const uint32_t c = p[1];
        const uint32_t abgr = (c & 0xFF00FF00u) | (c & 0xFFu) << 16u | (c >> 16u & 0xFFu);
        us_fx_filter((us_filter_t)p[0], abgr, level, us_vram_filter_branch());
    }
}

// Pass 10: the window band, displaced by the screen quake (QUAKE's doc: both bands).
static void window(const us_scene_t *sc, const us_text_t *t, uint64_t now_us, const us_render_view_t *v) {
    if (s.hooks.text_draw != NULL && t != NULL) {
        us_text_frame_t tf;
        us_text_frame(t, sc, now_us, &tf);
        const int32_t qx = (int32_t)((v->quake[0] + US_RENDER_PX / 2) / US_RENDER_PX);
        const int32_t qy = (int32_t)((v->quake[1] + US_RENDER_PX / 2) / US_RENDER_PX);
        for (uint32_t i = 0; i < 2u; i++) {
            tf.x[i] += qx;
            tf.y[i] += qy;
        }
        s.hooks.text_draw(t, &tf);
    }
    if (s.hooks.ui_draw != NULL) {
        s.hooks.ui_draw();
    }
}

// floor(sqrt(v)).
static uint64_t isqrt(uint64_t v) {
    uint64_t r = 0;
    for (uint64_t bit = (uint64_t)1 << 62u; bit != 0u; bit >>= 2u) {
        if (v >= r + bit) {
            v -= r + bit;
            r = (r >> 1u) + bit;
        } else {
            r >>= 1u;
        }
    }
    return r;
}

// The texel density of `g` on the screen (16.16 texels per screen pixel) along its denser texel axis: one texel's
// step is (ax[0].step, cross[1]) along j and (cross[0], ax[1].step) along i (render_int.h us_render_geo_t).
static uint32_t density(const us_render_geo_t *g) {
    uint64_t shortest = UINT64_MAX;
    for (uint32_t i = 0; i < 2u; i++) {
        const uint64_t a = (uint64_t)(g->ax[i].step < 0 ? -g->ax[i].step : g->ax[i].step);
        const uint64_t b = (uint64_t)(g->cross[1u - i] < 0 ? -g->cross[1u - i] : g->cross[1u - i]);
        const uint64_t step = isqrt(a * a + b * b);
        shortest = step < shortest ? step : shortest;
    }
    const uint64_t q16 = shortest == 0u ? UINT32_MAX : ((uint64_t)US_RENDER_PX << 16u) / shortest;
    return q16 > UINT32_MAX ? UINT32_MAX : (uint32_t)q16;
}

uint32_t us_render_minified(uint32_t *assets, uint32_t *densities, uint32_t max) {
    uint32_t n = 0;
    for (uint32_t i = 0; i < s_plan.count; i++) {
        const us_render_layer_t *l = &s_plan.layer[i];
        const bool pair = l->kind == US_RENDER_XFADE_G || l->kind == US_RENDER_XFADE_C;
        const us_cache_pic_t *pic[2] = {l->effect == 0u ? l->pic : NULL, pair ? l->other : NULL};
        const us_render_geo_t *geo[2] = {&l->geo, &l->other_geo};
        for (uint32_t k = 0; k < 2u; k++) {
            const uint32_t d = pic[k] != NULL ? density(geo[k]) : 0u;
            if (d > (uint32_t)US_RENDER_ONE) {
                if (n < max) {
                    assets[n] = pic[k]->asset;
                    densities[n] = d;
                }
                n++;
            }
        }
    }
    return n;
}

// A test build's clock told the end of part `k` of the draw (us_render_hooks_t part); nothing in the product.
static void part_end(us_render_part_t k) {
    if (s.hooks.part != NULL) {
        s.hooks.part((uint32_t)k);
    }
}

us_err_t us_render_draw(const us_scene_t *sc, const us_text_t *t, uint64_t now_us) {
    US_ASSERT(s.begun && !s.drawn);
    s.drawn = true;
    frame_t f;
    decide(sc, &f);
    us_render_view_t v;
    view_of(sc, &f, &v);
    // the scene band's view: magnified from a zoom-through's turn; the effects and the window band keep the frame's
    const us_render_view_t sv = f.zoomed ? zoom_view(&v, f.scale) : v;
    // residency first (resources.md section 4): the whole state's pictures, the rule mask included
    us_err_t err = us_render_plan(sc, &sv, &s_plan);
    const us_cache_pic_t *mask = NULL;
    if (err == US_OK && f.rule) { // at the camera's scale, as an object's mask (render.md section 5)
        const int64_t camera = sv.camera[0].scale;
        err = us_render_need(f.mask, camera > (int64_t)UINT32_MAX ? UINT32_MAX : (uint32_t)camera, &mask,
                             &s_plan.missing);
        if (err == US_OK && mask != NULL && mask->head.format != US_RENDER_FORMAT_I8) {
            err = US_E_PACK_ASSET;
        }
    }
    if (err != US_OK) {
        return err;
    }
    if (s_plan.missing) {
        s.stalled = true; // nothing is ever drawn from a missing picture (script.md section 8)
        return US_OK;
    }
    if (mask != NULL) { // the owner's mask, resident: pass 1
        rule_alpha(&f, mask, &sv);
    }
    part_end(US_RENDER_PART_PLAN);
    if (f.scene) {
        if (!covered(&s_plan)) {
            us_gpu_clear(0u);
        }
        us_render_layers(&s_plan);
        if (f.warp) {
            // option B: the drawn scene band warped, its displacement scaled by the level (render.md section 8.1)
            // the field fixed to the canvas: its cells from the screen pixel of the canvas's origin, rounded
            const us_fx_warp_t w = {.strength = f.strength,
                                    .level = f.diffuse_level,
                                    .scale = (uint32_t)sv.camera[0].scale,
                                    .cell_px = US_BUDGET_RENDER_WARP_CELL_PX,
                                    .ox = whole_px(us_render_map(0, &sv.camera[0])),
                                    .oy = whole_px(us_render_map(0, &sv.camera[1]))};
            us_fx_warp(&w);
        }
    }
    part_end(US_RENDER_PART_LAYERS);
    if (f.snapshot) {
        snapshot();
    }
    composite(&f, &v);
    part_end(US_RENDER_PART_COMPOSITE);
    effects(sc, &v);
    part_end(US_RENDER_PART_EFFECTS);
    window(sc, t, now_us, &v);
    part_end(US_RENDER_PART_WINDOW);
    return US_OK;
}
