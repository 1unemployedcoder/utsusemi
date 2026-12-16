// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of fx's rain (ADR-0065) against analysis notes A-14 section 3.6 and A-18 sections 3.7-3.9 (C-TEST-1): the
// depth fade, the drops alive after every stage, their 45 or 46 stages by the head offset, the 2 : 1 spawn density,
// an image every 50 ms of the session clock with each streak three or four stages on, the empty start filling over
// 0.75 s, the streaks on the canvas per image, deletion at once through the scene, and what the GE draw emits (a
// blended fill per streak at its depth's alpha times a source pixel's share of the screen, culled by the mask) over
// gpu's host recorder. Fixed seeds; synthetic data only.

#include <stdint.h>

#include "base/us_compiler.h"
#include "fx/fx.h"
#include "fx/fx_effects_int.h" // the simulation's laws, tested directly
#include "gen/us_budget.h"
#include "gen/us_ops.h"
#include "gpu/gpu.h"
#include "gpu/host/gpu_host.h"
#include "mem/mem.h"
#include "scene/scene.h"
#include "sys/host/sys_host.h"
#include "us_test.h"

#define FRAME_US 16683u
// The game's rain: white at alpha 55, 10 drops a stage, a stage every 16 ms, an image every 50 ms (A-14 section 3.3,
// A-18 section 3.9).
#define WHITE55 0x37FFFFFFu

static US_ALIGNED(64) uint8_t s_fx_mem[US_FX_EFFECTS_BYTES];
static US_ALIGNED(64) uint8_t s_gpu_mem[US_BUDGET_GPU_BYTES];
static us_scene_t s_scene;

// The depth fade: min(55, floor(55 x 600 / floor(z / 8))): 55 up to 4807, then 33 000 / floor(z / 8), 16 at the back
// (A-14 section 3.6's table).
static void test_depth_fade(void) {
    US_TEST_CHECK(us_fx_rain_alpha(55, 601) == 55u);
    US_TEST_CHECK(us_fx_rain_alpha(55, 4807) == 55u);
    US_TEST_CHECK(us_fx_rain_alpha(55, 4808) == 54u);
    US_TEST_CHECK(us_fx_rain_alpha(55, 8000) == 33u);
    US_TEST_CHECK(us_fx_rain_alpha(55, 15999) == 16u);
    for (int32_t z = 601; z < 16000; z++) {
        const uint32_t want = 33000u / ((uint32_t)z / 8u);
        US_TEST_CHECK(us_fx_rain_alpha(55, z) == (want < 55u ? want : 55u));
    }
}

// Counts the stage's newborns (the last ten drops) left of x 2767 and nearer than z 8767.
static void newborns(const us_fx_rain_t *r, uint32_t *left, uint32_t *near, uint32_t *seen) {
    for (uint32_t i = r->count - 10u; i < r->count; i++) {
        *left += r->drop[i].x <= 2767 ? 1u : 0u;
        *near += r->drop[i].z <= 8767 ? 1u : 0u;
        (*seen)++;
    }
}

// The drops after every steady stage: 450 ... 460, mean 455.0 (A-14; A-18 section 3.7: 454.99); each lives 45 stages
// or 46 by its head offset (46 for 49 or less: half of them, 0.4989 measured); x <= 2767 and z <= 8767 hold 77.9 % of
// the drops each (the 2 : 1 step, A-18 section 3.8: 0.7792 and 0.7785).
static void test_stages(void) {
    us_fx_rain_t *r = us_fx_effects_rain();
    us_fx_rain_start(r, 10, 16, 16, WHITE55, 0x4a1u, 0); // an image every stage: every count is seen
    uint64_t now = 0;
    uint32_t lo = 999;
    uint32_t hi = 0;
    uint64_t sum = 0;
    uint32_t n = 0;
    uint32_t left = 0;
    uint32_t near = 0;
    uint32_t seen = 0;
    for (uint32_t k = 1; k <= 20000u; k++) {
        now = (uint64_t)k * 16000u;
        us_fx_rain_advance(r, now);
        if (k > 60u) {
            lo = r->count < lo ? r->count : lo;
            hi = r->count > hi ? r->count : hi;
            sum += r->count;
            n++;
            newborns(r, &left, &near, &seen);
        }
    }
    const uint64_t late = r->n.removed_late * 10000u / r->n.removed; // per ten thousand
    const uint64_t mean = sum * 100u / n;                            // hundredths
    const uint32_t l10k = (uint32_t)((uint64_t)left * 10000u / seen);
    const uint32_t n10k = (uint32_t)((uint64_t)near * 10000u / seen);
    (void)printf("rain: alive %u ... %u mean %u.%02u; 46-stage share %u; left %u near %u (per ten thousand)\n", lo, hi,
                 (uint32_t)mean / 100u, (uint32_t)mean % 100u, (uint32_t)late, l10k, n10k);
    US_TEST_CHECK(lo >= 450u && hi <= 460u);
    US_TEST_CHECK(mean > 45450u && mean < 45550u);
    US_TEST_CHECK(late > 4900u && late < 5100u);
    US_TEST_CHECK(l10k > 7700u && l10k < 7900u);
    US_TEST_CHECK(n10k > 7700u && n10k < 7900u);
}

// A new image only at the multiples of 50 ms of the session clock; between two images 3 or 4 stages run (A-18 section
// 3.9); the image moves only then.
static void test_redraw_grid(void) {
    us_fx_rain_t *r = us_fx_effects_rain();
    uint64_t now = 309602000ull; // the rain site's creation (A-18 section 3.1's window, ms)
    us_fx_rain_start(r, 10, 16, 50, WHITE55, 0x3d0u, now);
    uint32_t images = r->n.images;
    uint64_t stages = r->stages;
    uint32_t three = 0;
    uint32_t four = 0;
    uint32_t other = 0;
    uint64_t at = 0;
    for (uint32_t f = 0; f < 3600u; f++) {
        now += FRAME_US;
        us_fx_rain_advance(r, now);
        if (r->n.images != images) {
            US_TEST_CHECK(r->image_ms % 50u == 0u && r->image_ms > at);
            const uint64_t d = r->stages - stages;
            three += d == 3u ? 1u : 0u;
            four += d == 4u ? 1u : 0u;
            other += d != 3u && d != 4u && f > 2u ? 1u : 0u;
            images = r->n.images;
            stages = r->stages;
            at = r->image_ms;
        }
    }
    const uint64_t per_ks = (uint64_t)r->n.images * 1000000000u / (3600u * (uint64_t)FRAME_US); // per 1000 s
    (void)printf("rain: %u images in 1000 s, %u of 3 stages, %u of 4\n", (uint32_t)per_ks, three, four);
    US_TEST_CHECK(per_ks > 19800u && per_ks < 20200u);
    US_TEST_CHECK(other == 0u && three > 4u * four && four > 0u);
}

// The empty start (A-14 section 3.6: no drops, 450 after 720 ms; A-18 section 3.9: 30, 60, ... 454 at the 15th image
// 748 ms after the creation), the far streaks on the canvas first.
static void test_fill(void) {
    us_fx_rain_t *r = us_fx_effects_rain();
    uint64_t now = 309602000ull; // 48 ms before the next multiple of 50 ms
    us_fx_rain_start(r, 10, 16, 50, WHITE55, 0x5eedu, now);
    us_fx_rain_advance(r, now);
    US_TEST_CHECK(r->count == 0u && r->streaks == 0u);
    uint32_t first_streaks = 999;
    uint32_t images = 0;
    while (r->n.images < 16u) {
        now += FRAME_US;
        us_fx_rain_advance(r, now);
        if (r->n.images != images) {
            images = r->n.images;
            if (images == 2u) {
                first_streaks = r->streaks;
                US_TEST_CHECK(r->count == 30u);
            }
        }
    }
    US_TEST_CHECK(first_streaks <= 8u);
    US_TEST_CHECK(r->count >= 450u && r->count <= 460u);
}

static void test_canvas(void) {
    us_fx_rain_t *r = us_fx_effects_rain();
    uint64_t now = 309602000ull;
    us_fx_rain_start(r, 10, 16, 50, WHITE55, 0x5eedu, now);
    for (uint32_t f = 0; f < 60u; f++) { // a second: steady from 736 ms on
        now += FRAME_US;
        us_fx_rain_advance(r, now);
    }
    uint32_t lo = 999;
    uint32_t hi = 0;
    uint64_t sum = 0;
    uint64_t pixels = 0;
    uint32_t full = 0;
    uint32_t streaks = 0;
    for (uint32_t i = 0; i < 2000u; i++) { // about 166 streaks on the canvas per image (131 ... 209 measured,
        now += 50000u;                     // A-14's arithmetic 166, at most 199 in 2000 frames)
        us_fx_rain_advance(r, now);
        lo = r->streaks < lo ? r->streaks : lo;
        hi = r->streaks > hi ? r->streaks : hi;
        sum += r->streaks;
        for (uint32_t k = 0; k < r->streaks; k++) {
            pixels += (uint32_t)(r->streak[k].y1 - r->streak[k].y0 + 1);
            full += r->streak[k].alpha == 55u ? 1u : 0u;
        }
        streaks += r->streaks;
    }
    const uint32_t mean10 = (uint32_t)(sum * 10u / 2000u);
    const uint32_t px = (uint32_t)(pixels / 2000u);
    const uint32_t full_pm = full * 1000u / (streaks > 0u ? streaks : 1u); // per mille
    (void)printf("rain: %u ... %u on the canvas, mean %u.%u, %u pixels, %u per mille at alpha 55\n", lo, hi,
                 mean10 / 10u, mean10 % 10u, px, full_pm);
    US_TEST_CHECK(mean10 > 1580u && mean10 < 1750u);
    US_TEST_CHECK(lo >= 120u && hi <= 215u);
    US_TEST_CHECK(px > 5200u && px < 5950u);
    US_TEST_CHECK(full_pm > 60u && full_pm < 120u);
}

// ---- through the scene and the GE draw ----------------------------------------------------------------------------

static us_op_t rain_op(uint32_t on, uint32_t mask) {
    us_op_t op = {.code = US_OP_RAIN};
    op.u.rain = (us_op_rain_t){
        .on = on, .mask = mask, .color = WHITE55, .amount = 10, .stage = 16, .redraw = 50, .key = 0x2e50000, .time = 0};
    return op;
}

static void gpu_boot(void) {
    us_sys_host_reset();
    us_gpu_host_reset();
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_gpu_mem, sizeof s_gpu_mem);
    US_TEST_CHECK(us_gpu_init(&a) == US_OK);
}

// A mask that lets rain through on the canvas's right half only (canvas pixels: 240 of 480 across).
static uint32_t right_half(const void *ctx, int32_t x, int32_t y) {
    (void)ctx;
    (void)y;
    return x >= 240 ? 255u : 0u;
}

// The draws of one frame: the fills' count, their leftmost column and their largest alpha.
static void draw_frame(const us_fx_place_t *pl, uint32_t level, const us_fx_mask_t *mask, uint32_t *fills,
                       int32_t *left, uint32_t *alpha) {
    us_gpu_frame_begin();
    uint32_t n0 = 0;
    (void)us_gpu_host_events(&n0);
    us_fx_rain_draw(pl, level, mask);
    uint32_t n = 0;
    const us_gpu_host_event_t *e = us_gpu_host_events(&n);
    *fills = 0;
    *left = 9999;
    *alpha = 0;
    for (uint32_t i = n0; i < n; i++) {
        if (e[i].kind == US_GPU_HOST_FILL) {
            (*fills)++;
            *left = e[i].r.x0 < *left ? e[i].r.x0 : *left;
            *alpha = e[i].a >> 24u > *alpha ? e[i].a >> 24u : *alpha;
            US_TEST_CHECK((e[i].a & 0xFFFFFFu) == 0xFFFFFFu && e[i].r.x1 - e[i].r.x0 == 1);
        }
        if (e[i].kind == US_GPU_HOST_BLEND && e[i].blend.src != US_GPU_FACTOR_FIX) {
            US_TEST_CHECK(e[i].blend.src == US_GPU_FACTOR_SRC_ALPHA &&
                          e[i].blend.dst == US_GPU_FACTOR_ONE_MINUS_SRC_ALPHA);
        }
    }
    us_gpu_frame_end();
}

static void test_scene_and_draw(void) {
    gpu_boot();
    US_TEST_CHECK(us_scene_init(&s_scene, NULL, 0) == US_OK);
    uint64_t now = 309602000ull;
    const us_op_t on = rain_op(1, 0);
    US_TEST_CHECK(us_scene_apply(&s_scene, &on, now, false, NULL) == US_OK);
    const us_fx_rain_t *r = us_fx_effects_rain();
    for (uint32_t f = 0; f < 120u; f++) {
        now += FRAME_US;
        US_TEST_CHECK(us_scene_advance(&s_scene, now) == US_OK);
        us_fx_effects_update(&s_scene, now);
    }
    US_TEST_CHECK(r->running && r->count >= 450u && r->streaks > 100u);
    // the canvas at its scale, the screen on its lowest 272 rows: a source pixel covers 3 / 8 of a screen pixel, so a
    // streak of alpha 55 moves the frame by floor(55 / 2) x 2 x 3 / 8 / 256
    const us_fx_place_t pl = {.off = {0, -88 * 65536}, .scale = {24576, 24576}};
    uint32_t fills = 0;
    int32_t left = 0;
    uint32_t alpha = 0;
    draw_frame(&pl, US_FX_LEVEL_FULL, NULL, &fills, &left, &alpha);
    US_TEST_CHECK(fills > 60u && alpha == 54u * 3u / 8u && left < 200);
    const us_fx_mask_t mask = {.at = right_half, .ctx = NULL};
    uint32_t masked = 0;
    draw_frame(&pl, US_FX_LEVEL_FULL, &mask, &masked, &left, &alpha);
    US_TEST_CHECK(masked > 0u && masked < fills && left >= 240); // culled on the CPU: nothing left of the mask's edge
    draw_frame(&pl, US_FX_LEVEL_FULL / 2u, NULL, &fills, &left, &alpha);
    US_TEST_CHECK(alpha == 54u * 3u / 8u / 2u); // the layer's level
    // the save section restarts it empty from its parameters
    uint8_t rec[64];
    us_serial_t w;
    us_serial_writer(&w, rec, sizeof rec);
    us_fx_effects_write(&w, NULL);
    us_serial_t rd;
    us_serial_reader(&rd, rec, w.pos);
    US_TEST_CHECK(us_fx_effects_read(&rd, true, NULL) == US_OK);
    now += FRAME_US;
    us_fx_effects_update(&s_scene, now);
    US_TEST_CHECK(r->running && r->count == 0u && r->amount == 10u && r->redraw == 50u);
    for (uint32_t i = 13u + 17u; i < 13u + 21u; i++) {
        rec[i] = 0; // the redraw time: a running rain without one
    }
    us_serial_reader(&rd, rec, w.pos);
    US_TEST_CHECK(us_fx_effects_read(&rd, false, NULL) == US_E_SAVE_CORRUPT);
    // RAIN off with no time: gone at once (A-14 section 3.4's instant removal)
    const us_op_t off = rain_op(0, 0);
    US_TEST_CHECK(us_scene_apply(&s_scene, &off, now, false, NULL) == US_OK);
    now += FRAME_US;
    us_fx_effects_update(&s_scene, now);
    US_TEST_CHECK(!r->running && r->streaks == 0u);
    draw_frame(&pl, US_FX_LEVEL_FULL, NULL, &fills, &left, &alpha);
    US_TEST_CHECK(fills == 0u);
}

int main(void) {
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_fx_mem, sizeof s_fx_mem);
    US_TEST_CHECK(us_fx_effects_init(&a) == US_OK);
    test_depth_fade();
    test_stages();
    test_redraw_grid();
    test_fill();
    test_canvas();
    test_scene_and_draw();
    return us_test_result("test_fx_rain");
}
