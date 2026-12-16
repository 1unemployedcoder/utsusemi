// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module scene, second part (C-TEST-1): the motion manager's shakes on their tick grid (the
// generator, segments, decay, the depth projection, the settle, the outgoing layer's shake), sways, the screen
// quake, the effect layers' fades and deletion, and the window band. Expected values are worked by hand from
// the bytecode spec's SHAKE, SHAKE_STOP, SWAY and QUAKE docs. Synthetic ops only.

#include <stdint.h>

#include "gen/us_ops.h"
#include "scene/scene.h"
#include "us_test.h"

enum { ONE = 65536, FULL = 256 };

static const uint64_t MS = 1000; // a millisecond in the scene's microseconds

static us_scene_t s_scene;

static void reset(void) {
    US_TEST_CHECK(us_scene_init(&s_scene, NULL, 0) == US_OK);
}

static us_err_t apply(const us_op_t *op, uint64_t t) {
    return us_scene_apply(&s_scene, op, t, false, NULL);
}

static void advance(uint64_t t) {
    US_TEST_CHECK(us_scene_advance(&s_scene, t) == US_OK);
}

static void show(uint32_t obj, int32_t x, uint32_t flags) {
    us_op_t op = {.code = US_OP_OBJ_SET};
    op.u.obj_set = (us_op_obj_set_t){.obj = obj,
                                     .asset = 5 + flags,
                                     .x = x,
                                     .y = x,
                                     .scale = ONE,
                                     .opacity = FULL,
                                     .fade = flags != 0 ? 1000 : 0,
                                     .flags = flags};
    US_TEST_CHECK(apply(&op, s_scene.now_us) == US_OK);
}

// SHAKE with a segment of `segment` ticks of 10 ms, `count` segments, amplitude 10 units of 16 px.
static us_op_t shake(uint32_t target, uint32_t segment, uint32_t count, uint32_t decay, int32_t spread) {
    us_op_t op = {.code = US_OP_SHAKE};
    op.u.shake = (us_op_shake_t){.target = target,
                                 .amplitude = 10,
                                 .segment = segment,
                                 .tick = 10,
                                 .decay = decay,
                                 .angle = 0,
                                 .spread = spread,
                                 .count = count,
                                 .unit = 16,
                                 .seed = 1};
    return op;
}

static int32_t obj_x(uint32_t obj) {
    us_scene_obj_view_t v;
    us_scene_obj_view(&s_scene, obj, &v);
    return v.x;
}

static void test_shake(void) {
    reset();
    show(2, 1000, 0);
    // spread 0: each segment turns 180 degrees, from direction 0 to 180 first; two ticks per segment, three
    // segments, the last back to rest: x = -5, -10, 0, 10, 5, 0 units, then the shake ends
    us_op_t k = shake(2, 2, 3, 0, 0);
    US_TEST_CHECK(apply(&k, 0) == US_OK);
    const int32_t want[6] = {-5, -10, 0, 10, 5, 0};
    for (uint32_t i = 0; i < 6; i++) {
        advance((uint64_t)(i + 1) * 10 * MS); // one tick of the 10 ms grid per pass
        US_TEST_CHECK(obj_x(2) == 1000 + want[i] * 16);
        US_TEST_CHECK(us_scene_busy(&s_scene, 2, s_scene.now_us));
    }
    advance(70 * MS);
    US_TEST_CHECK(!us_scene_busy(&s_scene, 2, 70 * MS) && obj_x(2) == 1000);
    // a pass applies every tick due since the previous one (here three at once)
    US_TEST_CHECK(apply(&k, 75 * MS) == US_OK);
    advance(100 * MS);
    US_TEST_CHECK(obj_x(2) == 1000);
    // the generator: seed 1 gives 41, 18467, 6334, so with spread 10 the turn is r = 4 of 0 ... 20: direction
    // 174 degrees, end point (floor(100 cos), floor(100 sin)) = (-100, 10) for amplitude 100
    us_op_t g = shake(2, 1, 0, 0, 1000);
    g.u.shake.amplitude = 100;
    US_TEST_CHECK(apply(&g, 100 * MS) == US_OK);
    advance(110 * MS);
    us_scene_obj_view_t v;
    us_scene_obj_view(&s_scene, 2, &v);
    US_TEST_CHECK(v.x == 1000 - 100 * 16 && v.y == 1000 + 10 * 16);
    // decay: 50 per cent per segment ends the shake when the amplitude's whole part reaches zero
    us_op_t d = shake(2, 1, 0, 50, 0);
    d.u.shake.amplitude = 4; // 4, then 2, then 1: the third segment's decay to zero ends it at once
    advance(200 * MS);
    US_TEST_CHECK(apply(&d, 200 * MS) == US_OK);
    advance(210 * MS);
    advance(220 * MS);
    US_TEST_CHECK(us_scene_busy(&s_scene, 2, 220 * MS));
    advance(230 * MS);
    US_TEST_CHECK(!us_scene_busy(&s_scene, 2, 230 * MS) && obj_x(2) == 1000);
    // an object that shows no picture is not shaken
    us_op_t none = shake(30, 2, 3, 0, 0);
    US_TEST_CHECK(apply(&none, 230 * MS) == US_OK && !us_scene_busy(&s_scene, 30, 230 * MS));
    // a target a shake does not take
    none.u.shake.target = US_TARGET_FILTER;
    US_TEST_CHECK(apply(&none, 230 * MS) == US_E_VM_BAD_OP);
}

static void test_settle(void) {
    reset();
    show(1, 0, 0);
    us_op_t k = shake(1, 4, 0, 0, 0); // endless, x = -2.5 ... per tick: -2, -5, -7, -10, then back
    US_TEST_CHECK(apply(&k, 0) == US_OK);
    advance(20 * MS);
    US_TEST_CHECK(obj_x(1) == -5 * 16);
    // the settle: from the first tick after the stop the offset is scaled by 256 - floor(256 k / n), n = 4
    us_op_t stop = {.code = US_OP_SHAKE_STOP};
    stop.u.shake_stop = (us_op_shake_stop_t){.target = 1, .settle = 40};
    US_TEST_CHECK(apply(&stop, 20 * MS) == US_OK);
    advance(30 * MS); // tick 3: -7 x 192 / 256 = -5.25, floored to -6
    US_TEST_CHECK(obj_x(1) == -6 * 16);
    advance(60 * MS); // tick 6 is the fourth after the stop: e reaches zero, the shake ends at rest
    US_TEST_CHECK(obj_x(1) == 0 && !us_scene_busy(&s_scene, 1, 60 * MS));
    // skip mode and the effect gate settle at once
    US_TEST_CHECK(apply(&k, 60 * MS) == US_OK);
    US_TEST_CHECK(us_scene_apply(&s_scene, &stop, 60 * MS, true, NULL) == US_OK);
    US_TEST_CHECK(!us_scene_busy(&s_scene, 1, 60 * MS));
}

static void test_depth_and_outgoing(void) {
    reset();
    show(3, 240 * 16, 0); // at the canvas centre's x
    us_op_t k = shake(3, 1, 0, 0, 0);
    k.u.shake.flags = US_SHAKE_FLAGS_DEPTH;
    k.u.shake.distance = 640;
    US_TEST_CHECK(apply(&k, 0) == US_OK);
    advance(10 * MS);
    // the first segment goes to x -10 and depth floor(-a / 65536) = -10: scale (640 + 10) / 640, x moved by
    // -10 units of 16 px at that scale
    us_scene_obj_view_t v;
    us_scene_obj_view(&s_scene, 3, &v);
    uint32_t s1 = (uint32_t)((uint64_t)650 * ONE / 640);
    US_TEST_CHECK(v.scale == s1 && v.x == 240 * 16 + (int32_t)((-160LL * (int64_t)s1) / ONE));
    // a picture change with fade_out_shown leaves the shake on the outgoing layer; the new picture is at rest
    show(3, 240 * 16, US_OBJ_FLAGS_FADE_OUT_SHOWN);
    advance(20 * MS);
    us_scene_obj_view(&s_scene, 3, &v);
    US_TEST_CHECK(v.x == 240 * 16 && v.scale == ONE && v.out_asset == 5 && v.out_x != 240 * 16);
    // a SHAKE meanwhile drives the new picture and leaves the outgoing layer at its last offset
    int32_t last = v.out_x;
    us_op_t k2 = shake(3, 1, 0, 0, 0);
    US_TEST_CHECK(apply(&k2, 20 * MS) == US_OK);
    advance(30 * MS);
    us_scene_obj_view(&s_scene, 3, &v);
    US_TEST_CHECK(v.out_x == last && v.x == 240 * 16 - 160);
    // when the outgoing layer is freed the object's shake ends
    advance(1100 * MS);
    us_scene_obj_view(&s_scene, 3, &v);
    US_TEST_CHECK(v.out_asset == 0 && v.x == 240 * 16 && !us_scene_busy(&s_scene, 3, 1100 * MS));
}

static void test_sway(void) {
    reset();
    show(4, 0, 0);
    us_op_t w = {.code = US_OP_SWAY};
    w.u.sway =
        (us_op_sway_t){.obj = 4, .period = 8, .amplitude = 4 * ONE, .speed = ONE, .tick = 10, .ramp = 40, .unit = 16};
    US_TEST_CHECK(apply(&w, 0) == US_OK);
    advance(20 * MS); // two of four ramp ticks: amplitude 2, speed 0.5, phase 0.25 + 0.5 rows
    us_scene_obj_view_t v;
    us_scene_obj_view(&s_scene, 4, &v);
    US_TEST_CHECK(v.sway_amp == 2 * ONE && v.sway_phase == 3 * ONE / 4 && v.sway_period == 8);
    advance(100 * MS); // ramped: speed one row per tick, the phase modulo eight rows
    us_scene_obj_view(&s_scene, 4, &v);
    US_TEST_CHECK(v.sway_amp == 4 * ONE && v.sway_phase == ONE / 2); // 0.75 + 0.75 + 1 + 6, modulo 8
    // a ramp to zero ends the sway after its ticks
    w.u.sway.amplitude = 0;
    US_TEST_CHECK(apply(&w, 100 * MS) == US_OK);
    advance(140 * MS);
    US_TEST_CHECK(!s_scene.obj[4].sway.on);
}

static void test_quake(void) {
    reset();
    // a horizontal wave of amplitude 4 units, four steps per cycle: 4, 0, -4, 0; the second cycle at half
    us_op_t q = {.code = US_OP_QUAKE};
    q.u.quake = (us_op_quake_t){.pattern = US_QUAKE_HORIZONTAL,
                                .amplitude = 4 * 4096,
                                .frames = 4,
                                .cycles = 2,
                                .decay = 50,
                                .step = 10,
                                .unit = 16,
                                .seed = 7};
    US_TEST_CHECK(apply(&q, 0) == US_OK);
    const int32_t want[8] = {4, 0, -4, 0, 2, 0, -2, 0};
    for (uint32_t i = 0; i < 8; i++) {
        advance((uint64_t)i * 10 * MS);
        int32_t x = 0;
        int32_t y = 0;
        us_scene_quake_view(&s_scene, &x, &y);
        US_TEST_CHECK(x == want[i] * 16 && y == 0);
        US_TEST_CHECK(us_scene_busy(&s_scene, US_TARGET_SCREEN, (uint64_t)i * 10 * MS));
    }
    US_TEST_CHECK(us_scene_busy_until(&s_scene, US_TARGET_SCREEN) == 80 * MS);
    advance(80 * MS);
    US_TEST_CHECK(!us_scene_busy(&s_scene, US_TARGET_SCREEN, 80 * MS));
    // corner: the path stays within the amplitude and the quake ends undisplaced
    q.u.quake.pattern = US_QUAKE_CORNER;
    US_TEST_CHECK(apply(&q, 100 * MS) == US_OK);
    bool inside = true;
    for (uint64_t t = 100 * MS; t < 180 * MS; t += 10 * MS) {
        advance(t);
        int32_t x = 0;
        int32_t y = 0;
        us_scene_quake_view(&s_scene, &x, &y);
        inside = inside && x >= -4 * 16 && x <= 4 * 16 && y >= -4 * 16 && y <= 4 * 16;
    }
    US_TEST_CHECK(inside);
    // skip mode and the effect gate: no quake
    US_TEST_CHECK(us_scene_apply(&s_scene, &q, 200 * MS, true, NULL) == US_OK);
    US_TEST_CHECK(!us_scene_busy(&s_scene, US_TARGET_SCREEN, 200 * MS));
}

static void test_effects(void) {
    reset();
    bool shown = false;
    us_op_t f = {.code = US_OP_FILTER};
    f.u.filter = (us_op_filter_t){.kind = US_FILTER_ADD, .color = 0xff102030u, .strength = 200, .time = 1000};
    US_TEST_CHECK(apply(&f, 0) == US_OK);
    advance(500 * MS);
    const uint32_t *p = NULL;
    US_TEST_CHECK(us_scene_effect_view(&s_scene, US_TARGET_FILTER, &shown, &p) == 100 && shown);
    US_TEST_CHECK(p[0] == US_FILTER_ADD && p[1] == 0xff102030u);
    US_TEST_CHECK(us_scene_busy_until(&s_scene, US_TARGET_FILTER) == 1000 * MS);
    // a click ends the wait with the fade at its end
    us_scene_finish(&s_scene, US_TARGET_FILTER, 500 * MS);
    US_TEST_CHECK(us_scene_effect_view(&s_scene, US_TARGET_FILTER, &shown, NULL) == 200);
    // FILTER_OFF fades out and deletes the layer; on a layer not shown it does nothing
    us_op_t off = {.code = US_OP_FILTER_OFF};
    off.u.filter_off.time = 400;
    US_TEST_CHECK(apply(&off, 600 * MS) == US_OK);
    advance(800 * MS);
    US_TEST_CHECK(us_scene_effect_view(&s_scene, US_TARGET_FILTER, &shown, NULL) == 100 && shown);
    advance(1000 * MS);
    US_TEST_CHECK(us_scene_effect_view(&s_scene, US_TARGET_FILTER, &shown, NULL) == 0 && !shown);
    US_TEST_CHECK(apply(&off, 1000 * MS) == US_OK && !us_scene_busy(&s_scene, US_TARGET_FILTER, 1000 * MS));
    // BLUR fades its half-width from the current one
    us_op_t b = {.code = US_OP_BLUR};
    b.u.blur = (us_op_blur_t){.level = 8, .time = 0};
    US_TEST_CHECK(apply(&b, 1000 * MS) == US_OK);
    b.u.blur = (us_op_blur_t){.level = 4, .time = 1000};
    US_TEST_CHECK(apply(&b, 1000 * MS) == US_OK);
    advance(1500 * MS);
    US_TEST_CHECK(us_scene_effect_view(&s_scene, US_TARGET_BLUR, &shown, NULL) == 6);
}

// BLUR's factor_shift holds through BLUR_OFF's fade (render.md section 7) and the next BLUR replaces it.
static void test_blur_shift(void) {
    reset();
    bool shown = false;
    const uint32_t *p = NULL;
    us_op_t b = {.code = US_OP_BLUR};
    b.u.blur = (us_op_blur_t){.level = 8, .time = 0, .factor_shift = -1};
    US_TEST_CHECK(apply(&b, 2000 * MS) == US_OK);
    us_op_t boff = {.code = US_OP_BLUR_OFF};
    boff.u.blur_off.time = 400;
    US_TEST_CHECK(apply(&boff, 2000 * MS) == US_OK);
    advance(2200 * MS);
    US_TEST_CHECK(us_scene_effect_view(&s_scene, US_TARGET_BLUR, &shown, &p) == 4 && shown);
    US_TEST_CHECK((int32_t)p[US_SCENE_BLUR_SHIFT] == -1);
    advance(2400 * MS);
    US_TEST_CHECK(us_scene_effect_view(&s_scene, US_TARGET_BLUR, &shown, NULL) == 0 && !shown);
    b.u.blur = (us_op_blur_t){.level = 8, .time = 0, .factor_shift = 1};
    US_TEST_CHECK(apply(&b, 2400 * MS) == US_OK);
    US_TEST_CHECK(us_scene_effect_view(&s_scene, US_TARGET_BLUR, &shown, &p) == 8 && p[US_SCENE_BLUR_SHIFT] == 1u);
}

static void test_emitters(void) {
    bool shown = false;
    const uint32_t *p = NULL;
    // RAIN acts only on a change; a staged stop goes with the batch
    us_op_t r = {.code = US_OP_RAIN};
    r.u.rain = (us_op_rain_t){.on = 1, .mask = 4, .redraw = 50, .key = 0x300, .time = 0};
    US_TEST_CHECK(apply(&r, 1500 * MS) == US_OK && apply(&r, 1500 * MS) == US_OK);
    US_TEST_CHECK(us_scene_effect_view(&s_scene, US_TARGET_RAIN, &shown, &p) == FULL && p[4] == 50);
    r.u.rain = (us_op_rain_t){.on = 0, .time = 0, .flags = US_OBJ_FLAGS_STAGED};
    US_TEST_CHECK(apply(&r, 1500 * MS) == US_OK);
    US_TEST_CHECK(us_scene_effect_view(&s_scene, US_TARGET_RAIN, &shown, NULL) == FULL && shown);
    us_op_t now = {.code = US_OP_COMMIT_NOW};
    US_TEST_CHECK(apply(&now, 1500 * MS) == US_OK);
    US_TEST_CHECK(us_scene_effect_view(&s_scene, US_TARGET_RAIN, &shown, NULL) == 0 && !shown);
    // PARTICLES while running reconfigures at once
    us_op_t pa = {.code = US_OP_PARTICLES};
    pa.u.particles = (us_op_particles_t){.interval = 8, .key = 0x300, .time = 1000};
    US_TEST_CHECK(apply(&pa, 2000 * MS) == US_OK);
    pa.u.particles.interval = 16;
    US_TEST_CHECK(apply(&pa, 2500 * MS) == US_OK);
    advance(2500 * MS);
    US_TEST_CHECK(us_scene_effect_view(&s_scene, US_TARGET_PARTICLES, &shown, &p) == FULL / 2 && p[1] == 16);
}

static void test_window(void) {
    reset();
    int32_t sx = 0;
    int32_t sy = 0;
    US_TEST_CHECK(us_scene_window_view(&s_scene, &sx, &sy) == 0 && s_scene.window.bar == 1);
    us_scene_window_set(&s_scene, true, US_WINDOW_ADV);
    us_scene_window_fade(&s_scene, FULL, 0, 200 * MS);
    advance(100 * MS);
    US_TEST_CHECK(us_scene_window_view(&s_scene, &sx, &sy) == FULL / 2);
    US_TEST_CHECK(us_scene_busy_until(&s_scene, US_TARGET_WINDOW) == 200 * MS);
    us_op_t k = shake(US_TARGET_WINDOW, 1, 1, 0, 0);
    US_TEST_CHECK(apply(&k, 100 * MS) == US_OK);
    advance(110 * MS);
    US_TEST_CHECK(us_scene_window_view(&s_scene, &sx, &sy) == FULL * 11 / 20 && sx == 0 && sy == 0);
    US_TEST_CHECK(us_scene_busy_until(&s_scene, US_TARGET_WINDOW) == US_SCENE_END_OPEN);
    us_scene_window_marks(&s_scene, true, false);
    US_TEST_CHECK(s_scene.window.faded == 1 && s_scene.window.bar == 0);
}

int main(void) {
    test_shake();
    test_settle();
    test_depth_and_outgoing();
    test_sway();
    test_quake();
    test_effects();
    test_blur_shift();
    test_emitters();
    test_window();
    return us_test_result("test_scene_motion");
}
