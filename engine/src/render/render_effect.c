// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// fx's layers in the scene band (ADR-0065, render.md section 8): the lights or the rain at their place in the sort
// order, their picture resident (the light's picture as one 8888 tile, the rain's mask as I8), their level, and where
// the original's source pixels land through the band and the camera; fx draws them, their pixels placed by the layer's
// axes (us_render_effect_draw, from render_draw.c's layers).

#include "base/us_assert.h"
#include "fx/fx.h"
#include "render/render_int.h"

// Where RAIN keeps its mask among its parameters (scene.h us_scene_layer_fx_t p[]); PARTICLES' light's picture is
// p[US_SCENE_P_PICTURE] (its `picture` operand, A-18 section 3.5; 0: the lights draw nothing).
#define FX_RAIN_MASK 0u

// a / d rounded down, d > 0.
static int64_t floor_div(int64_t a, int64_t d) {
    const int64_t q = a / d;
    return (a % d != 0 && a < 0) ? q - 1 : q;
}

us_err_t us_render_effect_layer(const us_scene_t *s, const us_render_view_t *v, us_render_plan_t *p, uint32_t target) {
    bool shown = false;
    const uint32_t *prm = NULL;
    const uint32_t level = us_scene_effect_view(s, target, &shown, &prm);
    const bool lights = target == (uint32_t)US_TARGET_PARTICLES;
    const uint32_t asset = prm[lights ? US_SCENE_P_PICTURE : FX_RAIN_MASK];
    if (level == 0u || (lights && asset == 0u)) {
        return US_OK;
    }
    US_ASSERT(p->count < US_RENDER_LAYERS_MAX);
    const us_cache_pic_t *pic = NULL;
    const us_render_map_t unit[2] = {{.scale = US_RENDER_ONE}, {.scale = US_RENDER_ONE}};
    if (asset != 0u) {
        const us_err_t err = us_render_need(asset, us_render_drawn_scale(v, unit), &pic, &p->missing);
        if (err != US_OK || pic == NULL) {
            return err;
        }
        const us_asset_picture_t *h = &pic->head;
        const bool one_tile = h->format == US_RENDER_FORMAT_8888 && h->tiles_x == 1u && h->tiles_y == 1u;
        if (lights ? !one_tile : h->format != US_RENDER_FORMAT_I8) {
            return US_E_PACK_ASSET;
        }
    }
    us_render_layer_t *l = &p->layer[p->count++];
    *l = (us_render_layer_t){.pic = pic, .effect = target, .level = level};
    // a source pixel is 3 / 8 of a canvas pixel (spec/bytecode.toml [canvas] scale)
    const us_render_axis_t src = {.at = 0, .step = US_RENDER_PX * US_CANVAS_SCALE_NUM / US_CANVAS_SCALE_DEN};
    for (uint32_t i = 0; i < 2u; i++) {
        l->geo.ax[i] = us_render_axis_map(us_render_axis_map(src, &v->band[i]), &v->camera[i]);
    }
    return US_OK;
}

// The rain mask's value at canvas pixel (x, y) for fx (fx.h us_fx_mask_t): the I8 picture fixed at the canvas origin
// (render.md section 5), its stored texel under the pixel's centre read on the CPU from its tile (one block, the
// payload from texel (1, 1), swizzled in blocks of 16 bytes by 8 rows: gpu.h); 0 outside the stored rectangle.
static uint32_t mask_at(const void *ctx, int32_t x, int32_t y) {
    const us_cache_pic_t *pic = ctx;
    const us_asset_picture_t *h = &pic->head;
    const int64_t u = floor_div((2 * (int64_t)x + 1) * h->stored_scale, 2 * US_RENDER_ONE) - h->crop_x;
    const int64_t v = floor_div((2 * (int64_t)y + 1) * h->stored_scale, 2 * US_RENDER_ONE) - h->crop_y;
    if (u < 0 || v < 0 || u >= h->w || v >= h->h) {
        return 0u;
    }
    const uint32_t n = US_FORMATS_META_TILE_T8_PAYLOAD_PX;
    const uint32_t tu = (uint32_t)u;
    const uint32_t tv = (uint32_t)v;
    const us_dma_buf_t buf = us_cache_tile(pic, tv / n * h->tiles_x + tu / n);
    const uint32_t bx = tu % n + 1u;
    const uint32_t by = tv % n + 1u;
    const uint32_t row_blocks = US_FORMATS_META_TILE_T8_BLOCK_PX / 16u;
    const uint32_t at = (by / 8u * row_blocks + bx / 16u) * 128u + by % 8u * 16u + bx % 16u;
    return ((const uint8_t *)buf.ptr)[at];
}

void us_render_effect_draw(const us_render_layer_t *l) {
    const us_fx_place_t place = {.off = {(int32_t)floor_div(l->geo.ax[0].at, US_RENDER_PX / US_RENDER_ONE),
                                         (int32_t)floor_div(l->geo.ax[1].at, US_RENDER_PX / US_RENDER_ONE)},
                                 .scale = {(int32_t)(l->geo.ax[0].step / (US_RENDER_PX / US_RENDER_ONE)),
                                           (int32_t)(l->geo.ax[1].step / (US_RENDER_PX / US_RENDER_ONE))}};
    if (l->effect == (uint32_t)US_TARGET_PARTICLES) {
        const us_asset_picture_t *h = &l->pic->head;
        us_dma_buf_t buf;
        const us_fx_light_pic_t pic = {.tex = us_render_tile_tex(l->pic, 0u, true, &buf),
                                       .w = h->w,
                                       .h = h->h,
                                       .src_w = h->src_w,
                                       .src_h = h->src_h};
        us_fx_lights_draw(&place, &pic, l->level);
        return;
    }
    const us_fx_mask_t mask = {.at = mask_at, .ctx = l->pic};
    us_fx_rain_draw(&place, l->level, l->pic != NULL ? &mask : NULL);
}
