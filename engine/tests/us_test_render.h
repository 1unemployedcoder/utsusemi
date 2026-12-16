// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The render module's host-test harness (T-RENDER-REC; C-TEST-1), shared by test_render.c and test_render_cover.c: a
// synthetic package of pictures (us_test_pack.h), the boot of sys, io, pack, the loader, diag, the cache, gpu and
// render over gpu's host recorder, frames of a scene built through scene's ops, and readers of the record.
// Synthetic pictures only.

#ifndef US_TEST_RENDER_H
#define US_TEST_RENDER_H

#include <stdint.h>
#include <stdio.h>

#include "base/us_assert.h"
#include "cache/cache.h"
#include "diag/diag.h"
#include "fx/fx.h"
#include "gen/us_budget.h"
#include "gen/us_ops.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "gpu/host/gpu_host.h"
#include "io/host/io_host.h"
#include "loader/loader.h"
#include "pack/pack.h"
#include "render/render.h"
#include "render/render_int.h" // us_render_newest_done, tested directly
#include "scene/scene.h"
#include "sys/host/sys_host.h"
#include "us_test.h"
#include "us_test_pack.h"

enum { ONE = 65536, FULL = 256, SUB = 16, POOL_BLOCKS = 56, BG_W = 504, BG_H = 378 };
static const uint64_t FRAME = 16680; // a vblank in the scene's microseconds

// The pictures: B1 an opaque background, B2 one with no opaque tile, O1 an opaque 2 x 2, O2 a 1 x 1, O3 hard light's
// two terms, O4 a 2 x 2 whose half is O5, O6 a 2 x 2 whose half is O7 (the cross-fades' partners), T1 and T2 two T8
// 1 x 1, O8 a 1 x 1 whose lattice is anchored 10 px (five eighths of a canvas pixel) down, O9 a T8 1 x 1 of two frames
// (hard light's terms with a palette, which the converter never stores), M an I8 mask of the canvas's size.
#define B1 US_PACK_ID(US_ASSET_CLASS_BG, 0u)
#define B2 US_PACK_ID(US_ASSET_CLASS_BG, 1u)
#define O1 US_PACK_ID(US_ASSET_CLASS_OBJ, 0u)
#define O2 US_PACK_ID(US_ASSET_CLASS_OBJ, 1u)
#define O3 US_PACK_ID(US_ASSET_CLASS_OBJ, 2u)
#define O4 US_PACK_ID(US_ASSET_CLASS_OBJ, 3u)
#define O5 US_PACK_ID(US_ASSET_CLASS_OBJ, 4u)
#define O6 US_PACK_ID(US_ASSET_CLASS_OBJ, 5u)
#define O7 US_PACK_ID(US_ASSET_CLASS_OBJ, 6u)
#define T1 US_PACK_ID(US_ASSET_CLASS_OBJ, 7u)
#define T2 US_PACK_ID(US_ASSET_CLASS_OBJ, 8u)
#define O8 US_PACK_ID(US_ASSET_CLASS_OBJ, 9u)
#define O9 US_PACK_ID(US_ASSET_CLASS_OBJ, 10u)
#define M  US_PACK_ID(US_ASSET_CLASS_FX, 0u)

static char s_dir[256];
static US_ALIGNED(64) uint8_t s_region[1u << 16u];
static US_ALIGNED(64) uint8_t s_cache_region[400u << 10u];
static US_ALIGNED(64) uint8_t s_diag_region[32u << 10u];
static US_ALIGNED(64) uint8_t s_gpu_region[US_BUDGET_GPU_BYTES];
static US_ALIGNED(64) uint8_t s_pool[POOL_BLOCKS * US_TEST_BLOCK];
static uint8_t s_pics[14][US_TEST_SECTOR + 12u * US_TEST_BLOCK];
static us_test_asset_t s_bg[2];
static us_test_asset_t s_obj[11];
static us_test_asset_t s_fx[1];
static us_test_package_t s_pkg;
static us_scene_t s_scene;
static us_text_t s_text; // no page shown: the text hook gets an empty frame
static uint64_t s_now;
static uint32_t s_n0; // the last frame's draw events [s_n0, s_n1)
static uint32_t s_n1;
static bool s_stalled;
static uint32_t s_text_at; // the event count at the hooks' calls
static uint32_t s_ui_at;
static int32_t s_text_x;
static bool s_fx_on; // fx's lights and rain run (phase 5 in frame(); test_render.c boots fx)

// ---- the package ---------------------------------------------------------------------------------------------------

static inline us_test_asset_t picture(uint32_t slot, uint32_t format, uint32_t tx, uint32_t ty, uint32_t frames,
                                      bool opaque) {
    const uint32_t n = us_test_picture(s_pics[slot], sizeof s_pics[slot], format, tx, ty, frames, slot + 1u);
    if (opaque) {
        us_test_fill(s_pics[slot] + US_TEST_PICTURE, 0xFF, (tx * ty * frames + 7u) / 8u); // the opaque-tile mask
    }
    return (us_test_asset_t){.bytes = s_pics[slot], .size = n, .meta = us_test_picture_meta(s_pics[slot], 0)};
}

static inline bool write_package(void) {
    s_bg[0] = picture(0, 0, 4, 3, 1, true);
    s_bg[1] = picture(1, 0, 4, 3, 1, false);
    s_obj[0] = picture(2, 0, 2, 2, 1, true);
    s_obj[1] = picture(3, 0, 1, 1, 1, false);
    us_test_put16(s_pics[3] + 8, 3);  // crop_x: the stored rectangle starts 3 columns into the frame
    us_test_put16(s_pics[3] + 10, 5); // crop_y
    s_obj[2] = picture(4, 0, 1, 1, 2, false);
    s_obj[3] = picture(5, 0, 2, 2, 1, false);
    s_obj[3].meta = us_test_picture_meta(s_pics[5], 1); // its half O5 follows it
    s_obj[4] = picture(6, 0, 1, 1, 1, false);
    us_test_put32(s_pics[6] + 4, ONE / 2); // stored_scale: O4's half
    us_test_put16(s_pics[6] + 36, 672);    // src_w, src_h: O4's frame
    us_test_put16(s_pics[6] + 38, 672);
    s_obj[4].meta = us_test_picture_meta(s_pics[6], 0);
    s_obj[5] = picture(8, 0, 2, 2, 1, false);
    s_obj[5].meta = us_test_picture_meta(s_pics[8], 1); // its half O7 follows it
    s_obj[6] = picture(9, 0, 1, 1, 1, false);
    us_test_put32(s_pics[9] + 4, ONE / 2); // stored_scale: O6's half
    us_test_put16(s_pics[9] + 36, 672);
    us_test_put16(s_pics[9] + 38, 672);
    s_obj[6].meta = us_test_picture_meta(s_pics[9], 0);
    s_obj[7] = picture(10, 1, 1, 1, 1, false);
    s_obj[8] = picture(11, 1, 1, 1, 1, false);
    s_obj[9] = picture(12, 0, 1, 1, 1, false);
    us_test_put32(s_pics[12] + 44, 10); // anchor_y: 10 px
    s_obj[10] = picture(13, 1, 1, 1, 2, false);
    s_fx[0] = picture(7, 3, 2, 2, 1, false);
    const uint32_t wh[6] = {480, 360, 480, 360, 1280, 960}; // w, h, full_w, full_h, src_w, src_h of the mask
    const uint32_t at[6] = {0, 2, 12, 14, 36, 38};
    for (uint32_t i = 0; i < 6u; i++) {
        us_test_put16(s_pics[7] + at[i], wh[i]);
    }
    s_pkg = (us_test_package_t){0};
    us_test_fill(s_pkg.id, 0x3C, sizeof s_pkg.id);
    s_pkg.assets[US_ASSET_CLASS_BG] = s_bg;
    s_pkg.count[US_ASSET_CLASS_BG] = 2;
    s_pkg.assets[US_ASSET_CLASS_OBJ] = s_obj;
    s_pkg.count[US_ASSET_CLASS_OBJ] = 11;
    s_pkg.assets[US_ASSET_CLASS_FX] = s_fx;
    s_pkg.count[US_ASSET_CLASS_FX] = 1;
    return us_test_package_write(s_dir, &s_pkg);
}

static inline uint32_t events(void);

static inline void text_hook(const us_text_t *t, us_text_frame_t *f) {
    (void)t;
    s_text_at = events();
    s_text_x = f->x[1];
}

static inline void ui_hook(void) {
    s_ui_at = events();
}

static inline void pump(void) {
    for (uint32_t n = 0; us_loader_step() && n < 10000u; n++) {
    }
}

// Boots sys, io, pack, the loader, diag, the cache, gpu and render on the synthetic package.
static inline void boot(void) {
    us_sys_host_reset();
    us_io_host_reset();
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_region, sizeof s_region);
    char root[300];
    us_test_join(root, sizeof root, s_dir, "/");
    US_TEST_CHECK(us_pack_init(&a, root) == US_OK && us_loader_init(&a) == US_OK);
    us_mem_arena_t d;
    us_mem_arena_init(&d, s_diag_region, sizeof s_diag_region);
    US_TEST_CHECK(us_diag_init(&d, "/dev/null") == US_OK);
    us_mem_arena_t c;
    us_mem_arena_init(&c, s_cache_region, sizeof s_cache_region);
    US_TEST_CHECK(us_cache_init(&c, s_pool, sizeof s_pool, 0) == US_OK);
    us_gpu_host_reset();
    us_mem_arena_t g;
    us_mem_arena_init(&g, s_gpu_region, sizeof s_gpu_region);
    US_TEST_CHECK(us_gpu_init(&g) == US_OK);
    const us_render_hooks_t hooks = {.text_draw = text_hook, .ui_draw = ui_hook};
    us_render_init(&hooks);
}

// A test's start: an empty scene at a fresh time, the recorder emptied (gpu, the cache and render go on).
static inline void start(void) {
    US_TEST_CHECK(us_scene_init(&s_scene, NULL, 0) == US_OK);
    s_now = 100u * FRAME;
    us_gpu_host_reset();
    us_gpu_host_keep(US_VRAM_SNAP_OFFSET, US_VRAM_SNAP_BYTES);
}

// One frame at s_now (architecture.md section 6: phases 2, 4, 6, 7); the clocks are held on a stall.
static inline void frame(void) {
    US_TEST_CHECK(us_render_frame_begin() == US_OK);
    US_TEST_CHECK(us_scene_advance(&s_scene, s_now) == US_OK);
    if (s_fx_on) {
        us_fx_effects_update(&s_scene, s_now);
    }
    s_text_at = UINT32_MAX;
    s_ui_at = UINT32_MAX;
    s_n0 = events();
    US_TEST_CHECK(us_render_draw(&s_scene, &s_text, s_now) == US_OK);
    s_n1 = events();
    s_stalled = us_render_stalled();
    us_render_frame_end();
    pump();
    if (!s_stalled) {
        s_now += FRAME;
    }
}

// Frames until one draws (its pictures arrived).
static inline void drawn(void) {
    for (uint32_t i = 0; i < 4u; i++) {
        frame();
        if (!s_stalled) {
            return;
        }
    }
    US_TEST_CHECK(!s_stalled);
}

static inline void apply(const us_op_t *op, const us_scene_facts_t *facts) {
    US_TEST_CHECK(us_scene_apply(&s_scene, op, s_now, false, facts) == US_OK);
}

static const us_scene_facts_t k_bg_facts = {.w_px = BG_W * SUB, .h_px = BG_H * SUB};

// Shows background `asset` at once.
static inline void background(uint32_t asset) {
    us_op_t op = {.code = US_OP_BG_FADE};
    op.u.bg_fade = (us_op_bg_fade_t){.asset = asset};
    apply(&op, &k_bg_facts);
}

// Object `idx` showing `asset` at (x, y) canvas pixels, its origin (ox, oy), at `scale`, with `blend`.
static inline void object(uint32_t idx, uint32_t asset, int32_t x, int32_t y, int32_t ox, int32_t oy, uint32_t scale,
                          uint32_t blend) {
    us_op_t op = {.code = US_OP_OBJ_SET};
    op.u.obj_set = (us_op_obj_set_t){.obj = idx,
                                     .asset = asset,
                                     .x = x * SUB,
                                     .y = y * SUB,
                                     .scale = scale,
                                     .origin_x = ox * SUB,
                                     .origin_y = oy * SUB,
                                     .opacity = FULL,
                                     .key = 16u + idx,
                                     .blend = blend};
    apply(&op, NULL);
}

// Object `idx` showing `asset` at (x, y) with sort key `key`, `flags` and a fade of `fade` ms.
static inline void object_key(uint32_t idx, uint32_t asset, int32_t x, uint32_t key, uint32_t flags, uint32_t fade) {
    us_op_t op = {.code = US_OP_OBJ_SET};
    op.u.obj_set = (us_op_obj_set_t){.obj = idx,
                                     .asset = asset,
                                     .x = x * SUB,
                                     .scale = ONE,
                                     .opacity = FULL,
                                     .key = key,
                                     .flags = flags,
                                     .fade = fade};
    apply(&op, NULL);
}

static inline void camera(int32_t y, uint32_t scale) {
    us_op_t op = {.code = US_OP_CAMERA};
    op.u.camera = (us_op_camera_t){.y = y * SUB, .scale = scale};
    apply(&op, NULL);
}

// ---- the record ----------------------------------------------------------------------------------------------------

static inline const us_gpu_host_event_t *ev(uint32_t i) {
    static const us_gpu_host_event_t none = {.kind = US_GPU_HOST_NONE};
    uint32_t n = 0;
    const us_gpu_host_event_t *e = us_gpu_host_events(&n);
    return i < n ? &e[i] : &none;
}

static inline uint32_t events(void) {
    uint32_t n = 0;
    (void)us_gpu_host_events(&n);
    return n;
}

// The first event of `kind` in [from, to), or `to`.
static inline uint32_t find(us_gpu_host_kind_t kind, uint32_t from, uint32_t to) {
    for (uint32_t i = from; i < to; i++) {
        if (ev(i)->kind == kind) {
            return i;
        }
    }
    return to;
}

// The texels of tile k of a resident picture; NULL when the picture is not resident (nothing it holds was drawn: the
// look changes nothing the cache holds).
static inline const void *tile_of(uint32_t asset, uint32_t k) {
    const us_cache_pic_t *pic = NULL;
    return us_cache_held(asset, &pic) == US_CACHE_RESIDENT ? us_cache_tile(pic, k).ptr : NULL;
}

// The event that binds tile k of `asset` in [from, to), or `to` (a picture not resident binds none).
static inline uint32_t bind_of(uint32_t asset, uint32_t k, uint32_t from, uint32_t to) {
    const void *p = tile_of(asset, k);
    if (p == NULL) {
        return to;
    }
    for (uint32_t i = from; i < to; i++) {
        if (ev(i)->kind == US_GPU_HOST_TEX && ev(i)->ptr == p) {
            return i;
        }
    }
    return to;
}

// The event that binds SNAP in [from, to), or `to`.
static inline uint32_t snap_bind(uint32_t from, uint32_t to) {
    for (uint32_t i = from; i < to; i++) {
        if (ev(i)->kind == US_GPU_HOST_TEX && ev(i)->tex.ram == NULL && ev(i)->tex.offset == US_VRAM_SNAP_OFFSET) {
            return i;
        }
    }
    return to;
}

// The colour draws (sprites, fills, clears) in [from, to).
static inline uint32_t draws(uint32_t from, uint32_t to) {
    uint32_t n = 0;
    for (uint32_t i = from; i < to; i++) {
        const us_gpu_host_kind_t k = ev(i)->kind;
        n += k == US_GPU_HOST_SPRITE || k == US_GPU_HOST_FILL || k == US_GPU_HOST_CLEAR ? 1u : 0u;
    }
    return n;
}

// Whether event i belongs to a tile's draw after its bind: its flush, a state set, a sprite.
static inline bool tile_event(uint32_t i) {
    const us_gpu_host_kind_t k = ev(i)->kind;
    return k == US_GPU_HOST_SPRITE || k == US_GPU_HOST_SET || k == US_GPU_HOST_TEX_FLUSH;
}

// The sprite events right after event `bind` (a tile's strips), into *first and *last (an event of no kind when
// none); their count.
static inline uint32_t strips(uint32_t bind, const us_gpu_host_event_t **first, const us_gpu_host_event_t **last) {
    uint32_t n = 0;
    *first = ev(UINT32_MAX);
    *last = ev(UINT32_MAX);
    for (uint32_t i = bind + 1u; tile_event(i); i++) {
        if (ev(i)->kind == US_GPU_HOST_SPRITE) {
            *first = n == 0u ? ev(i) : *first;
            *last = ev(i);
            n++;
        }
    }
    return n;
}

// The blend event in force at event i (the last before it).
static inline const us_gpu_host_event_t *blend_at(uint32_t i) {
    for (uint32_t k = i; k-- > 0;) {
        if (ev(k)->kind == US_GPU_HOST_BLEND) {
            return ev(k);
        }
    }
    return ev(UINT32_MAX);
}

#endif // US_TEST_RENDER_H
