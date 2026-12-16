// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module scene (C-TEST-1): curves and value domains, object effects and their per-property
// conflicts (render.md section 3.2), the outgoing layer and the cross-fade, removals and tracks, the staged
// batch and the commit protocol (render.md section 3.1), destination-alpha owners, the background's changes,
// the effect gate, and WAIT_FX's queries. Synthetic ops and tables only. The motion manager's shakes, sways
// and the quake are in test_scene_motion.c.

#include <stddef.h>
#include <stdint.h>

#include "gen/us_formats.h"
#include "gen/us_ops.h"
#include "scene/scene.h"
#include "scene/scene_int.h" // the curve and lerp helpers, tested directly
#include "us_test.h"

enum { ONE = 65536, FULL = 256, SAMPLES = 257 };

static const uint64_t MS = 1000;     // a millisecond in the scene's microseconds
static const uint64_t FRAME = 16680; // a vblank

static us_scene_t s_scene;
static uint16_t s_square[SAMPLES]; // curve 1: u squared
static const uint16_t *s_curves[2];

static void reset(void) {
    for (uint32_t i = 0; i < SAMPLES; i++) {
        s_square[i] = (uint16_t)((i * i * 65535u + 32768u) / 65536u);
    }
    s_curves[0] = s_square; // index 0 is the line whatever its table holds
    s_curves[1] = s_square;
    US_TEST_CHECK(us_scene_init(&s_scene, s_curves, 2) == US_OK);
}

static us_err_t apply(const us_op_t *op, uint64_t t) {
    return us_scene_apply(&s_scene, op, t, false, NULL);
}

static us_op_t obj_set(uint32_t obj, uint32_t asset, int32_t x, uint32_t fade, uint32_t flags) {
    us_op_t op = {.code = US_OP_OBJ_SET};
    op.u.obj_set = (us_op_obj_set_t){.obj = obj,
                                     .asset = asset,
                                     .x = x,
                                     .scale = ONE,
                                     .opacity = FULL,
                                     .key = 0x200 + obj,
                                     .fade = fade,
                                     .flags = flags,
                                     .origin_x = 10 * (int32_t)asset};
    return op;
}

static us_op_t obj_tween(uint32_t obj, uint32_t props, int32_t x, uint32_t opacity, uint32_t ms, uint32_t curve) {
    us_op_t op = {.code = US_OP_OBJ_TWEEN};
    op.u.obj_tween = (us_op_obj_tween_t){
        .obj = obj, .props = props, .x = x, .y = x, .scale = ONE, .opacity = opacity, .time = ms, .curve_move = curve};
    return op;
}

static us_scene_obj_view_t view(uint32_t obj) {
    us_scene_obj_view_t v;
    us_scene_obj_view(&s_scene, obj, &v);
    return v;
}

static void advance(uint64_t t) {
    US_TEST_CHECK(us_scene_advance(&s_scene, t) == US_OK);
}

static void test_curves(void) {
    reset();
    // the elapsed time from the start, never below zero; no time: at its end at once
    US_TEST_CHECK(us_scene_eased(&s_scene, 0, 1000, 2000, 2000) == ONE / 2);
    US_TEST_CHECK(us_scene_eased(&s_scene, 0, 1000, 2000, 500) == 0);
    US_TEST_CHECK(us_scene_eased(&s_scene, 0, 1000, 0, 0) == ONE);
    US_TEST_CHECK(us_scene_eased(&s_scene, 0, 0, 2000, UINT64_MAX) == ONE);
    // the line is exact (index 0 whatever table the header gives it); a table interpolates between its samples
    // and reaches both ends exactly
    US_TEST_CHECK(us_scene_eased(&s_scene, 0, 0, ONE, 12345) == 12345);
    US_TEST_CHECK(us_scene_eased(&s_scene, 1, 0, 2000, 1000) == ONE / 4);
    US_TEST_CHECK(us_scene_eased(&s_scene, 1, 0, 2000, 0) == 0 && us_scene_eased(&s_scene, 1, 0, 2000, 2000) == ONE);
    // a layer's scale in the reciprocal: half way from 1 to 3 is 1 / ((1 + 1/3) / 2) = 1.5 (ADR-0019)
    uint32_t mid = us_scene_scale_lerp(ONE, 3 * ONE, ONE / 2, true);
    US_TEST_CHECK(mid >= 3 * ONE / 2 - 2 && mid <= 3 * ONE / 2 + 2);
    US_TEST_CHECK(us_scene_scale_lerp(ONE, 641 * ONE, ONE, true) == 641 * ONE);
    US_TEST_CHECK(us_scene_scale_lerp(ONE, 3 * ONE, ONE / 2, false) == 2 * ONE);
    // a scale with no reciprocal the lerp can carry is lerped straight
    US_TEST_CHECK(us_scene_scale_lerp(0, 2 * ONE, ONE / 2, true) == ONE);
}

static void test_object_tweens(void) {
    reset();
    us_op_t set = obj_set(3, 7, 0, 0, 0);
    US_TEST_CHECK(apply(&set, 0) == US_OK);
    us_op_t tw = obj_tween(3, US_TWEEN_PROPS_X, 1000, FULL, 1000, 0);
    US_TEST_CHECK(apply(&tw, 0) == US_OK);
    advance(500 * MS);
    US_TEST_CHECK(view(3).x == 500);
    us_op_t eased = obj_tween(3, US_TWEEN_PROPS_OPACITY, 0, 0, 1000, 1); // a different property runs beside it
    US_TEST_CHECK(apply(&eased, 500 * MS) == US_OK);
    advance(1000 * MS);
    US_TEST_CHECK(view(3).x == 1000 && view(3).opacity == FULL - FULL / 4);
    US_TEST_CHECK(us_scene_busy(&s_scene, 3, 1000 * MS) && us_scene_busy_until(&s_scene, 3) == 1500 * MS);
    advance(1500 * MS);
    US_TEST_CHECK(view(3).opacity == 0 && !us_scene_busy(&s_scene, 3, 1500 * MS));
    // a new tween of a property a running one drives ends that one at its end state (render.md section 3.2)
    us_op_t xy = obj_tween(3, (uint32_t)US_TWEEN_PROPS_X | (uint32_t)US_TWEEN_PROPS_Y, 600, 0, 1000,
                           0); // (1000, 0) to (600, 600)
    US_TEST_CHECK(apply(&xy, 2000 * MS) == US_OK);
    us_op_t x2 = obj_tween(3, US_TWEEN_PROPS_X, 400, 0, 1000, 0);
    US_TEST_CHECK(apply(&x2, 2500 * MS) == US_OK);
    advance(2500 * MS);
    US_TEST_CHECK(view(3).y == 600); // the forced end: y jumped to its end, not 300
    US_TEST_CHECK(view(3).x == 600); // and x starts from the end state, not 800
    advance(3000 * MS);
    US_TEST_CHECK(view(3).x == 500);
    // on an object that shows nothing a tween sets its values at once
    us_op_t empty = obj_tween(9, US_TWEEN_PROPS_X, 77, 0, 1000, 0);
    US_TEST_CHECK(apply(&empty, 3000 * MS) == US_OK && view(9).x == 77 && !us_scene_busy(&s_scene, 9, 3000 * MS));
    // the effect gate gives the tween no time
    us_op_t gated = obj_tween(3, US_TWEEN_PROPS_X, -50, 0, 1000, 0);
    US_TEST_CHECK(us_scene_apply(&s_scene, &gated, 3000 * MS, true, NULL) == US_OK);
    US_TEST_CHECK(view(3).x == -50);
}

static void test_set_fades(void) {
    reset();
    us_op_t a = obj_set(1, 5, 100, 1000, 0);
    US_TEST_CHECK(apply(&a, 0) == US_OK);
    advance(250 * MS);
    US_TEST_CHECK(view(1).opacity == FULL / 4); // fades in from transparent
    advance(1000 * MS);
    // fade_out_shown: the shown picture fades out where it stands, the new one fades in at its own placement
    us_op_t b = obj_set(1, 6, 900, 1000, US_OBJ_FLAGS_FADE_OUT_SHOWN);
    US_TEST_CHECK(apply(&b, 1000 * MS) == US_OK);
    advance(1500 * MS);
    us_scene_obj_view_t v = view(1);
    US_TEST_CHECK(v.asset == 6 && v.x == 900 && v.opacity == FULL / 2);
    US_TEST_CHECK(v.out_asset == 5 && v.out_x == 100 && v.out_opacity == FULL / 2 && v.out_key == v.key);
    advance(2000 * MS);
    US_TEST_CHECK(view(1).out_asset == 0); // freed at its end
    // xfade_shown: the picture cross-fades in place; the old origin until the end
    us_op_t c = obj_set(1, 8, 300, 1000, US_OBJ_FLAGS_XFADE_SHOWN);
    US_TEST_CHECK(apply(&c, 2000 * MS) == US_OK);
    advance(2500 * MS);
    v = view(1);
    US_TEST_CHECK(v.asset == 8 && v.xfade_asset == 6 && v.xfade_origin_x == 60 && v.origin_x == 80);
    US_TEST_CHECK(v.xfade_progress == ONE / 2 && v.x == 300 && v.opacity == FULL);
    // OBJ_XFADE on an object that shows nothing: the picture fades in to the object's opacity; with only_shown
    // nothing happens
    us_op_t x = {.code = US_OP_OBJ_XFADE};
    x.u.obj_xfade = (us_op_obj_xfade_t){.obj = 20, .asset = 9, .time = 1000, .flags = US_OBJ_FLAGS_ONLY_SHOWN};
    US_TEST_CHECK(apply(&x, 2500 * MS) == US_OK && view(20).asset == 0);
    x.u.obj_xfade.flags = 0;
    US_TEST_CHECK(apply(&x, 2500 * MS) == US_OK);
    advance(3000 * MS);
    US_TEST_CHECK(view(20).asset == 9 && view(20).opacity == FULL / 2 && view(20).xfade_asset == 0);
}

// A set-up whose batch also tweens the object's position and scale (the lowering of a bust-shot set-up at a new
// placement, analysis note A-19 section 3.7): the tween drives only its own properties (render.md section 3.2), so the
// set-up's fade in, or its in-place cross-fade with xfade_shown, runs on beside it to its own end.
static void test_set_fade_under_tween(void) {
    reset();
    const uint32_t moved = (uint32_t)US_TWEEN_PROPS_X | (uint32_t)US_TWEEN_PROPS_Y | (uint32_t)US_TWEEN_PROPS_SCALE;
    us_op_t set = obj_set(1, 5, -400, 1000, (uint32_t)US_OBJ_FLAGS_STAGED | (uint32_t)US_OBJ_FLAGS_FADE_OUT_SHOWN);
    us_op_t tw = obj_tween(1, moved, 400, 0, 1000, 0);
    tw.u.obj_tween.flags = US_OBJ_FLAGS_STAGED;
    us_op_t now = {.code = US_OP_COMMIT_NOW};
    US_TEST_CHECK(apply(&set, 0) == US_OK && apply(&tw, 0) == US_OK && apply(&now, 0) == US_OK);
    advance(250 * MS);
    us_scene_obj_view_t v = view(1);
    US_TEST_CHECK(v.x == -200 && v.y == 100); // the tween moves it
    const bool fade_runs_beside_the_tween = v.opacity == FULL / 4;
    US_TEST_CHECK(fade_runs_beside_the_tween);
    advance(1000 * MS);
    v = view(1);
    US_TEST_CHECK(v.x == 400 && v.opacity == FULL && !us_scene_busy(&s_scene, 1, 1000 * MS));
    // on the shown object the replaced picture fades out where it stands while the new one fades in and moves
    us_op_t again = obj_set(1, 6, -400, 1000, (uint32_t)US_OBJ_FLAGS_STAGED | (uint32_t)US_OBJ_FLAGS_FADE_OUT_SHOWN);
    US_TEST_CHECK(apply(&again, 1000 * MS) == US_OK && apply(&tw, 1000 * MS) == US_OK &&
                  apply(&now, 1000 * MS) == US_OK);
    advance(1500 * MS);
    v = view(1);
    US_TEST_CHECK(v.out_asset == 5 && v.out_x == 400 && v.out_opacity == FULL / 2 && v.x == 0);
    const bool fade_beside_the_tween_and_outgoing = v.asset == 6 && v.opacity == FULL / 2;
    US_TEST_CHECK(fade_beside_the_tween_and_outgoing);
    advance(2000 * MS);
    // xfade_shown on the shown object, tweened in the same batch: the cross-fade runs on to its own end
    us_op_t c = obj_set(1, 7, 400, 1000, (uint32_t)US_OBJ_FLAGS_STAGED | (uint32_t)US_OBJ_FLAGS_XFADE_SHOWN);
    us_op_t back = obj_tween(1, moved, 0, 0, 1000, 0);
    back.u.obj_tween.flags = US_OBJ_FLAGS_STAGED;
    US_TEST_CHECK(apply(&c, 2000 * MS) == US_OK && apply(&back, 2000 * MS) == US_OK && apply(&now, 2000 * MS) == US_OK);
    advance(2500 * MS);
    v = view(1);
    US_TEST_CHECK(v.x == 200 && v.opacity == FULL);
    const bool xfade_runs_beside_the_tween = v.asset == 7 && v.xfade_asset == 6 && v.xfade_progress == ONE / 2;
    US_TEST_CHECK(xfade_runs_beside_the_tween);
    advance(3000 * MS);
    US_TEST_CHECK(view(1).xfade_asset == 0 && view(1).origin_x == 70);
}

static void test_remove(void) {
    reset();
    us_op_t a = obj_set(2, 5, 0, 0, 0);
    US_TEST_CHECK(apply(&a, 0) == US_OK);
    us_op_t tw = obj_tween(2, US_TWEEN_PROPS_X, 640, 0, 2000, 0);
    US_TEST_CHECK(apply(&tw, 0) == US_OK);
    us_op_t r = {.code = US_OP_OBJ_REMOVE};
    r.u.obj_remove = (us_op_obj_remove_t){.obj = 2, .fade = 1000};
    US_TEST_CHECK(apply(&r, 0) == US_OK);
    advance(500 * MS);
    US_TEST_CHECK(view(2).opacity == FULL / 2 && view(2).x == 160); // its other effects run until the free
    advance(1000 * MS);
    us_scene_obj_view_t v = view(2);
    US_TEST_CHECK(v.asset == 0 && v.x == 320 && v.opacity == 0); // freed; every value keeps its last one
    US_TEST_CHECK(!us_scene_busy(&s_scene, 2, 1000 * MS));
    // with `free` the object waits for its removal's record, which play ends
    US_TEST_CHECK(apply(&a, 1000 * MS) == US_OK);
    r.u.obj_remove.free = 1;
    US_TEST_CHECK(apply(&r, 1000 * MS) == US_OK);
    advance(2500 * MS);
    US_TEST_CHECK(view(2).asset == 5 && us_scene_busy_until(&s_scene, 2) == US_SCENE_END_OPEN);
    uint64_t started = 0;
    US_TEST_CHECK(us_scene_obj_moving(&s_scene, 2, 2500 * MS, &started)); // the record counts as its motion
    us_scene_obj_free(&s_scene, 2, 2500 * MS);
    US_TEST_CHECK(view(2).asset == 0 && !us_scene_busy(&s_scene, 2, 2500 * MS));
}

// A track asset: header (count, style, props, loop) and keyframes (time, x, y, scale, opacity, angle, curve).
static uint8_t s_track[8 + 3 * 28];

static void put32(uint8_t *p, uint32_t v) {
    for (uint32_t i = 0; i < 4; i++) {
        p[i] = (uint8_t)(v >> (8 * i));
    }
}

static void make_track(uint16_t style, uint32_t curve) {
    for (uint32_t i = 0; i < sizeof s_track; i++) {
        s_track[i] = 0;
    }
    const uint16_t head[4] = {3, style, (uint16_t)((uint32_t)US_TWEEN_PROPS_X | (uint32_t)US_TWEEN_PROPS_Y), 1};
    for (size_t i = 0; i < 4; i++) {
        s_track[2 * i] = (uint8_t)head[i];
        s_track[2 * i + 1] = (uint8_t)(head[i] >> 8u);
    }
    const uint32_t times[3] = {0, 1000, 3000};
    const int32_t xs[3] = {0, 100, 300};
    for (size_t i = 0; i < 3; i++) {
        uint8_t *it = s_track + 8 + 28 * i;
        put32(it, times[i]);
        put32(it + 4, (uint32_t)xs[i]);
        put32(it + 8, (uint32_t)(-xs[i]));
        put32(it + 12, ONE);
        put32(it + 16, FULL);
        put32(it + 24, curve);
    }
}

static void test_track(void) {
    reset();
    us_op_t a = obj_set(4, 5, 0, 0, 0);
    US_TEST_CHECK(apply(&a, 0) == US_OK);
    make_track(0, 0);
    us_scene_facts_t f = {.track = s_track, .track_bytes = sizeof s_track};
    us_op_t t = {.code = US_OP_OBJ_TRACK};
    t.u.obj_track.obj = 4;
    US_TEST_CHECK(us_scene_apply(&s_scene, &t, 0, false, &f) == US_OK);
    advance(500 * MS);
    US_TEST_CHECK(view(4).x == 50 && view(4).y == -50);
    advance(2000 * MS);
    US_TEST_CHECK(view(4).x == 200 && us_scene_busy_until(&s_scene, 4) == 3000 * MS);
    advance(4000 * MS);
    US_TEST_CHECK(view(4).x == 300 && !us_scene_busy(&s_scene, 4, 4000 * MS));
    // a looping track continues at its loop keyframe: here keyframe 1, a period of 2000 ms
    make_track(1, 0);
    US_TEST_CHECK(us_scene_apply(&s_scene, &t, 4000 * MS, false, &f) == US_OK);
    advance(8000 * MS); // 4000 ms in: 1000 + (4000 - 1000) mod 2000 = 2000 ms of the track
    US_TEST_CHECK(view(4).x == 200 && us_scene_busy_until(&s_scene, 4) == US_SCENE_END_OPEN);
    us_scene_finish(&s_scene, 4, 8000 * MS); // a click leaves a looping track running
    US_TEST_CHECK(us_scene_busy(&s_scene, 4, 8000 * MS));
    us_op_t x = obj_tween(4, US_TWEEN_PROPS_X, 0, 0, 0, 0); // an op on one of its properties ends it
    US_TEST_CHECK(apply(&x, 8000 * MS) == US_OK && !us_scene_busy(&s_scene, 4, 8000 * MS));
    // a track that does not fit its bytes, or names a curve beyond the header's tables, is refused
    f.track_bytes = 20;
    US_TEST_CHECK(us_scene_apply(&s_scene, &t, 8000 * MS, false, &f) == US_E_VM_BAD_OP);
    make_track(0, 9);
    f.track_bytes = sizeof s_track;
    US_TEST_CHECK(us_scene_apply(&s_scene, &t, 8000 * MS, false, &f) == US_E_VM_BAD_OP);
}

static void test_stop(void) {
    reset();
    us_op_t a = obj_set(6, 5, 0, 1000, 0);
    US_TEST_CHECK(apply(&a, 0) == US_OK);
    uint64_t started = 0;
    US_TEST_CHECK(us_scene_obj_moving(&s_scene, 6, 100 * MS, &started) && started == 0);
    // an immediate op with `stop` ends the object's motions before it applies (its fade ends opaque)
    us_op_t y = obj_tween(6, US_TWEEN_PROPS_Y, 50, 0, 1000, 0);
    y.u.obj_tween.stop = 1;
    US_TEST_CHECK(apply(&y, 100 * MS) == US_OK);
    advance(100 * MS);
    US_TEST_CHECK(view(6).opacity == FULL);
    US_TEST_CHECK(us_scene_obj_moving(&s_scene, 6, 100 * MS, &started) && started == 100 * MS);
}

// One destination-alpha owner per frame at most: a running BG_RULE and a running COMMIT_RULE (render.md 3.2).
static uint32_t dst_alpha_owners(void) {
    us_scene_layer_view_t bg;
    us_scene_transition_view_t tr;
    uint32_t bg_progress = us_scene_bg_view(&s_scene, false, &bg);
    us_scene_transition_view(&s_scene, &tr);
    uint32_t rule = s_scene.bg.kind == US_OP_BG_RULE && bg_progress < ONE;
    return rule + (tr.kind == US_OP_COMMIT_RULE && tr.snapshot_used);
}

static us_op_t commit_rule(uint32_t ms, uint32_t clear_below) {
    us_op_t op = {.code = US_OP_COMMIT_RULE};
    op.u.commit_rule = (us_op_commit_rule_t){.mask = 3, .time = ms, .clear_below = clear_below};
    return op;
}

static void test_commit(void) {
    reset();
    us_op_t a = obj_set(1, 5, 0, 0, 0);
    US_TEST_CHECK(apply(&a, 0) == US_OK);
    // INV-SCR-1: a staged change is never drawn before the commit that applies it
    us_op_t staged = obj_set(1, 6, 480, 0, US_OBJ_FLAGS_STAGED);
    us_op_t cam = {.code = US_OP_CAMERA};
    cam.u.camera = (us_op_camera_t){.y = 88 * 16, .scale = ONE, .flags = US_CAMERA_FLAGS_STAGED};
    US_TEST_CHECK(apply(&staged, 10 * MS) == US_OK && apply(&cam, 10 * MS) == US_OK);
    US_TEST_CHECK(us_scene_batch_objects(&s_scene) == 2u);
    advance(FRAME);
    int32_t cy = 0;
    uint32_t cs = 0;
    us_scene_camera_view(&s_scene, &cy, &cs);
    US_TEST_CHECK(view(1).asset == 5 && view(1).x == 0 && cy == 0);
    // INV-SCR-10: frame k (the commit's frame) keeps the old state and takes the snapshot; frame k + 1 applies
    // the batch, the camera included, and the transition starts
    uint64_t k = 2 * (uint64_t)FRAME;
    us_op_t fade = {.code = US_OP_COMMIT_FADE};
    fade.u.commit_fade = (us_op_commit_fade_t){.time = 1000};
    US_TEST_CHECK(apply(&fade, k + 5 * MS) == US_OK);
    advance(k);
    us_scene_transition_view_t tr;
    us_scene_transition_view(&s_scene, &tr);
    us_scene_camera_view(&s_scene, &cy, &cs);
    US_TEST_CHECK(tr.snapshot_due && !tr.snapshot_used && view(1).asset == 5 && cy == 0);
    advance(k + FRAME);
    us_scene_transition_view(&s_scene, &tr);
    us_scene_camera_view(&s_scene, &cy, &cs);
    US_TEST_CHECK(!tr.snapshot_due && tr.snapshot_used && view(1).asset == 6 && view(1).x == 480 && cy == 88 * 16);
    US_TEST_CHECK(tr.progress == (uint32_t)(((uint64_t)FRAME - 5 * MS) * ONE / (1000 * MS)));
}

// INV-SCR-10 in play's order (play.c us_play_step): the step that runs a commit applies it at its virtual start t0
// inside the frame, then advances the scene to the vblank that frame is shown at (t1 > t0). That frame k still keeps
// the old state and takes the snapshot (a held step's advance to the same vblank too); the next step's advance applies
// the batch at t1, the vblank after the op's step, where play's ledger starts the batch's changes (play_commit.c).
static void test_commit_in_step(void) {
    reset();
    us_op_t a = obj_set(1, 5, 0, 0, 0);
    US_TEST_CHECK(apply(&a, 0) == US_OK);
    advance(FRAME);
    const uint64_t t0 = FRAME + 5 * MS;
    const uint64_t t1 = 2 * FRAME;
    us_op_t staged = obj_set(2, 6, 480, 1000, US_OBJ_FLAGS_STAGED);
    us_op_t fade = {.code = US_OP_COMMIT_FADE};
    fade.u.commit_fade = (us_op_commit_fade_t){.time = 1000};
    US_TEST_CHECK(apply(&staged, t0) == US_OK && apply(&fade, t0) == US_OK);
    us_scene_transition_view_t tr;
    for (uint32_t step = 0; step < 2u; step++) { // frame k, then a held step at the same vblank
        advance(t1);
        us_scene_transition_view(&s_scene, &tr);
        US_TEST_CHECK(tr.snapshot_due && !tr.snapshot_used && view(2).asset == 0);
    }
    advance(t1 + FRAME);
    us_scene_transition_view(&s_scene, &tr);
    US_TEST_CHECK(!tr.snapshot_due && tr.snapshot_used && view(2).asset == 6);
    US_TEST_CHECK(tr.progress == us_scene_eased(&s_scene, 0, t0, 1000 * MS, t1 + FRAME)); // from the op's start
    advance(t1 + 250 * MS);
    US_TEST_CHECK(view(2).opacity == FULL / 4); // the staged fade in from t1
}

// COMMIT_MOVE's zoom-through: the scale runs to the turn's through the curve in the reciprocal over the first
// half, holds the turn, and comes back the curve's way backward over the third (ADR-0019, render.md section 3.1).
static void test_zoom_through(void) {
    reset();
    us_op_t move = {.code = US_OP_COMMIT_MOVE};
    move.u.commit_move =
        (us_op_commit_move_t){.mode = US_MOVE_ZOOM_THROUGH, .time = 1000, .curve = 1, .scale = 4 * ONE, .hold = 100};
    US_TEST_CHECK(apply(&move, 0) == US_OK);
    us_scene_transition_view_t tr;
    advance(FRAME);
    advance(125 * MS); // a quarter of the first half: curve 1 (u squared) at 1/16
    us_scene_transition_view(&s_scene, &tr);
    uint32_t quarter = tr.scale;
    US_TEST_CHECK(tr.half == 1 && tr.progress == ONE / 16 && quarter > ONE && quarter < 4 * ONE);
    advance(550 * MS); // the turn holds
    us_scene_transition_view(&s_scene, &tr);
    US_TEST_CHECK(tr.half == 2 && tr.progress == ONE && tr.scale == 4 * ONE);
    advance(725 * MS); // a quarter into the third half: the scale of the first half's three quarters
    us_scene_transition_view(&s_scene, &tr);
    US_TEST_CHECK(tr.half == 3 && tr.progress == ONE / 16 && tr.scale > quarter);
    advance(975 * MS); // three quarters in: the first half's quarter again
    us_scene_transition_view(&s_scene, &tr);
    US_TEST_CHECK(tr.half == 3 && tr.progress == 9 * ONE / 16 && tr.scale == quarter);
}

static void test_commit_forced(void) {
    uint64_t k = 2 * FRAME;
    us_op_t staged = obj_set(1, 6, 480, 0, US_OBJ_FLAGS_STAGED);
    us_op_t fade = {.code = US_OP_COMMIT_FADE};
    fade.u.commit_fade = (us_op_commit_fade_t){.time = 1000};
    us_scene_transition_view_t tr;
    // INV-SCR-10: a commit while a transition runs forces that one to its end first
    US_TEST_CHECK(apply(&staged, k + 2 * FRAME) == US_OK);
    us_op_t second = commit_rule(1000, 0);
    US_TEST_CHECK(apply(&second, k + 2 * FRAME) == US_OK);
    us_scene_transition_view(&s_scene, &tr);
    US_TEST_CHECK(tr.kind == US_OP_COMMIT_RULE && tr.snapshot_due);
    advance(k + 3 * FRAME);
    advance(k + 2 * FRAME + 1000 * MS);
    us_scene_transition_view(&s_scene, &tr);
    US_TEST_CHECK(tr.kind == 0); // ended: SNAP released
    // a commit while one is still pending (its batch waits for frame k + 1) ends it first: that batch applies at
    // once, before the new commit's snapshot; the new commit keeps only what was staged after it
    uint64_t j = 100 * (uint64_t)FRAME;
    us_op_t to_100 = obj_set(1, 6, 100, 0, US_OBJ_FLAGS_STAGED);
    us_op_t to_200 = obj_set(1, 6, 200, 0, US_OBJ_FLAGS_STAGED);
    US_TEST_CHECK(apply(&to_100, j) == US_OK && apply(&fade, j) == US_OK && view(1).x == 480);
    US_TEST_CHECK(apply(&to_200, j + MS) == US_OK && apply(&second, j + MS) == US_OK);
    US_TEST_CHECK(view(1).x == 100); // the first commit's batch, forced
    advance(j + FRAME);              // the second commit's frame k: the old state
    US_TEST_CHECK(view(1).x == 100);
    advance(j + 2 * FRAME);
    US_TEST_CHECK(view(1).x == 200);
    // COMMIT_NOW applies the batch at once, each change with its own time from then
    us_op_t later = obj_tween(1, US_TWEEN_PROPS_X, 0, 0, 1000, 0);
    later.u.obj_tween.flags = US_OBJ_FLAGS_STAGED;
    US_TEST_CHECK(apply(&later, 3000 * MS) == US_OK && view(1).x == 200);
    us_op_t now = {.code = US_OP_COMMIT_NOW};
    US_TEST_CHECK(apply(&now, 3000 * MS) == US_OK);
    advance(3500 * MS);
    US_TEST_CHECK(view(1).x == 100 && us_scene_batch_objects(&s_scene) == 0);
}

static void test_clear_below(void) {
    reset();
    us_op_t low = obj_set(1, 5, 0, 0, 0);   // key 0x201
    us_op_t high = obj_set(40, 6, 0, 0, 0); // key 0x228
    US_TEST_CHECK(apply(&low, 0) == US_OK && apply(&high, 0) == US_OK);
    us_op_t p = {.code = US_OP_PARTICLES};
    p.u.particles = (us_op_particles_t){.key = 0x300};
    US_TEST_CHECK(apply(&p, 0) == US_OK);
    // staged: a set-up of object 1 survives the clear, its tween does not
    us_op_t setup = obj_set(1, 7, 99, 0, US_OBJ_FLAGS_STAGED);
    us_op_t tw = obj_tween(1, US_TWEEN_PROPS_X, 5, 0, 0, 0);
    tw.u.obj_tween.flags = US_OBJ_FLAGS_STAGED;
    US_TEST_CHECK(apply(&setup, 0) == US_OK && apply(&tw, 0) == US_OK);
    us_op_t fade = {.code = US_OP_COMMIT_FADE};
    fade.u.commit_fade = (us_op_commit_fade_t){.time = 500, .clear_below = 0x210};
    US_TEST_CHECK(apply(&fade, FRAME) == US_OK);
    advance(2 * FRAME); // frame k: nothing cleared yet
    US_TEST_CHECK(view(1).asset == 5 && view(1).x == 0);
    advance(3 * FRAME);
    bool shown = true;
    US_TEST_CHECK(view(1).asset == 7 && view(1).x == 99 && view(40).asset == 6);
    US_TEST_CHECK(us_scene_effect_view(&s_scene, US_TARGET_PARTICLES, &shown, NULL) == 0 && !shown);
}

// The background lies below every sort key: a full-screen clear takes it with the objects, so a batch that sets
// none leaves the clear colour (COMMIT_FADE's clear_below doc, ruling LR-67); a batch with BG_SET shows its picture,
// and a commit without a clear keeps the background.
static void test_clear_background(void) {
    reset();
    us_scene_facts_t f = {.w_px = 480 * 16, .h_px = 360 * 16};
    us_op_t bg = {.code = US_OP_BG_SET};
    bg.u.bg_set.asset = 21;
    us_op_t now = {.code = US_OP_COMMIT_NOW};
    US_TEST_CHECK(us_scene_apply(&s_scene, &bg, 0, false, &f) == US_OK && apply(&now, 0) == US_OK);
    advance(FRAME);
    us_scene_layer_view_t v;
    (void)us_scene_bg_view(&s_scene, false, &v);
    US_TEST_CHECK(v.asset == 21);
    us_op_t keep = {.code = US_OP_COMMIT_FADE};
    keep.u.commit_fade = (us_op_commit_fade_t){.time = 100};
    US_TEST_CHECK(apply(&keep, 2 * FRAME) == US_OK);
    advance(3 * FRAME);
    advance(4 * FRAME);
    (void)us_scene_bg_view(&s_scene, false, &v);
    US_TEST_CHECK(v.asset == 21); // no clear: the background stays
    us_op_t fade = {.code = US_OP_COMMIT_FADE};
    fade.u.commit_fade = (us_op_commit_fade_t){.time = 100, .clear_below = 0x210};
    US_TEST_CHECK(apply(&fade, 20 * FRAME) == US_OK);
    advance(21 * FRAME); // frame k: the old state, the background drawn into the snapshot
    (void)us_scene_bg_view(&s_scene, false, &v);
    US_TEST_CHECK(v.asset == 21);
    advance(22 * FRAME); // k + 1: the clear takes the background; the batch sets none
    us_scene_layer_view_t prev;
    (void)us_scene_bg_view(&s_scene, true, &prev);
    US_TEST_CHECK(us_scene_bg_view(&s_scene, false, &v) == ONE && v.asset == 0 && prev.asset == 0);
    // a batch with BG_SET: its picture after the clear
    bg.u.bg_set.asset = 22;
    US_TEST_CHECK(us_scene_apply(&s_scene, &bg, 40 * FRAME, false, &f) == US_OK);
    US_TEST_CHECK(apply(&fade, 40 * FRAME) == US_OK);
    advance(41 * FRAME);
    advance(42 * FRAME);
    (void)us_scene_bg_view(&s_scene, false, &v);
    US_TEST_CHECK(v.asset == 22);
}

static void test_dst_alpha_owner(void) {
    // INV-GPU-1: at most one destination-alpha owner per frame; a newer owner forces the older to its end
    reset();
    us_op_t rule = {.code = US_OP_BG_RULE};
    rule.u.bg_rule = (us_op_bg_rule_t){.asset = 11, .mask = 2, .time = 1000};
    US_TEST_CHECK(apply(&rule, 0) == US_OK);
    advance(FRAME);
    US_TEST_CHECK(dst_alpha_owners() == 1);
    us_op_t commit = commit_rule(1000, 0);
    US_TEST_CHECK(apply(&commit, FRAME + MS) == US_OK);
    us_scene_layer_view_t bg;
    US_TEST_CHECK(us_scene_bg_view(&s_scene, false, &bg) == ONE && bg.asset == 11); // BG_RULE at its end
    uint32_t most = 0;
    for (uint64_t t = 2 * FRAME; t < 60 * (uint64_t)FRAME; t += FRAME) {
        if (t == 10 * (uint64_t)FRAME) {
            US_TEST_CHECK(apply(&rule, t) == US_OK); // ends the running COMMIT_RULE first
        }
        advance(t);
        uint32_t n = dst_alpha_owners();
        most = n > most ? n : most;
    }
    US_TEST_CHECK(most == 1);
}

static void test_background(void) {
    reset();
    us_scene_facts_t f = {.w_px = 960 * 16, .h_px = 360 * 16};
    us_op_t a = {.code = US_OP_BG_FADE};
    a.u.bg_fade = (us_op_bg_fade_t){.asset = 21, .time = 1000};
    US_TEST_CHECK(us_scene_apply(&s_scene, &a, 0, false, &f) == US_OK);
    us_op_t pan = {.code = US_OP_XFORM};
    pan.u.xform = (us_op_xform_t){.target = US_TARGET_BACKGROUND,
                                  .x = 0,
                                  .y = 180 * 16,
                                  .scale = 2 * ONE,
                                  .scale_y = 2 * ONE,
                                  .time = 1000,
                                  .flags = US_XFORM_FLAGS_SCALE_RECIPROCAL};
    US_TEST_CHECK(apply(&pan, 0) == US_OK);
    advance(500 * MS);
    us_scene_layer_view_t v;
    uint32_t progress = us_scene_bg_view(&s_scene, false, &v);
    US_TEST_CHECK(progress == ONE / 2 && v.asset == 21 && v.x == 240 * 16 && v.scale_x == 4 * ONE / 3);
    // a background change while another runs ends the older; the new picture starts at its centre, scale one
    a.u.bg_fade.asset = 22;
    US_TEST_CHECK(us_scene_apply(&s_scene, &a, 500 * MS, false, &f) == US_OK);
    us_scene_layer_view_t prev;
    (void)us_scene_bg_view(&s_scene, true, &prev);
    progress = us_scene_bg_view(&s_scene, false, &v);
    US_TEST_CHECK(prev.asset == 21 && v.asset == 22 && v.x == 480 * 16 && v.scale_x == ONE && progress == 0);
    // XFORM and TINT take the background or the scene band only
    pan.u.xform.target = 5;
    US_TEST_CHECK(apply(&pan, 500 * MS) == US_E_VM_BAD_OP);
    // a frame sequence: frame k at its start less its lead plus floor(k * 1000 / fps) ms
    us_op_t seq = {.code = US_OP_BG_SEQ};
    seq.u.bg_seq = (us_op_bg_seq_t){.asset = 23, .time = 0, .lead = 100};
    us_scene_facts_t sf = {.seq_frames = 4, .seq_fps = 12};
    US_TEST_CHECK(us_scene_apply(&s_scene, &seq, 2000 * MS, false, &sf) == US_OK);
    advance(2000 * MS + 150 * MS); // 250 ms from the anchor: frames due at 0, 83, 166, 250
    (void)us_scene_bg_view(&s_scene, false, &v);
    US_TEST_CHECK(v.frame == 3);
    advance(2000 * MS + 240 * MS);
    (void)us_scene_bg_view(&s_scene, false, &v);
    US_TEST_CHECK(v.frame == 0); // 340 ms: frame 4 (333 ms) wraps to 0
    // a full-screen transition's snapshot stops it; its batch then frees it
    us_op_t fade = {.code = US_OP_COMMIT_FADE};
    fade.u.commit_fade.time = 100;
    US_TEST_CHECK(apply(&fade, 3000 * MS) == US_OK);
    advance(3000 * MS);
    US_TEST_CHECK(us_scene_bg_view(&s_scene, false, &v) == ONE && v.asset == 23);
    advance(3000 * MS + FRAME);
    (void)us_scene_bg_view(&s_scene, false, &v);
    US_TEST_CHECK(v.asset == 0);
}

static void test_errors(void) {
    reset();
    us_op_t bad = obj_set(US_LIMIT_OBJECTS, 5, 0, 0, 0);
    US_TEST_CHECK(apply(&bad, 0) == US_E_VM_BAD_OP);
    bad.u.obj_set.flags = US_OBJ_FLAGS_STAGED; // refused when staged, not at its commit
    US_TEST_CHECK(apply(&bad, 0) == US_E_VM_BAD_OP && us_scene_batch_objects(&s_scene) == 0);
    us_op_t curve = obj_tween(1, US_TWEEN_PROPS_X, 0, 0, 100, 2); // the header has two tables
    US_TEST_CHECK(apply(&curve, 0) == US_E_VM_BAD_OP);
    us_op_t wait = {.code = US_OP_WAIT};
    US_TEST_CHECK(apply(&wait, 0) == US_E_VM_BAD_OP);
    us_op_t staged = obj_set(1, 5, 0, 0, US_OBJ_FLAGS_STAGED);
    for (uint32_t i = 0; i < US_LIMIT_STAGED_BATCH; i++) {
        US_TEST_CHECK(apply(&staged, 0) == US_OK);
    }
    US_TEST_CHECK(apply(&staged, 0) == US_E_VM_BAD_OP);
    // a variable time without the VM's value cannot be applied
    us_op_t var = obj_tween(1, US_TWEEN_PROPS_X, 0, 0, (uint32_t)US_VAL_KIND_LWORK << 28u, 0);
    US_TEST_CHECK(apply(&var, 0) == US_E_VM_BAD_OP);
    us_scene_facts_t f = {.val = 250};
    US_TEST_CHECK(us_scene_apply(&s_scene, &var, 0, false, &f) == US_OK);
    const uint16_t *many[US_LIMIT_CURVES + 1] = {0};
    US_TEST_CHECK(us_scene_init(&s_scene, many, US_LIMIT_CURVES + 1) == US_E_VM_BAD_HEADER);
}

int main(void) {
    test_curves();
    test_object_tweens();
    test_set_fades();
    test_set_fade_under_tween();
    test_remove();
    test_track();
    test_stop();
    test_commit();
    test_commit_in_step();
    test_commit_forced();
    test_zoom_through();
    test_clear_below();
    test_clear_background();
    test_dst_alpha_owner();
    test_background();
    test_errors();
    return us_test_result("test_scene");
}
