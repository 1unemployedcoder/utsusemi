// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the scene's part of a game save (C-TEST-1; synthetic ops, tables and keys): a scene with objects
// running effects, an outgoing layer, a shake and a sway, a track, a background change, effect layers, a transition
// and a staged batch is written, read back into a fresh scene and written again byte for byte (the walk restores
// every field it writes), with assets, tracks and curves named by keys a fake package maps; a check reads without
// changing the scene; an unknown key is US_E_SAVE_REVISION and bytes out of range US_E_SAVE_CORRUPT (INV-SYS-8); an
// object never set is not written; the window's faded mark is not restored (script.md section 10); the views of the
// restored scene equal the saved one's as it advances; the lights' system picture is stored by its key (ruling LR-45).

#include <stddef.h>
#include <stdint.h>
#include <string.h>

#include "gen/us_formats.h"
#include "gen/us_ops.h"
#include "scene/scene.h"
#include "scene/scene_int.h"
#include "us_test.h"

enum { ONE = 65536, FULL = 256, SAMPLES = 257, KEY = 0x1000, CURVE_KEY = 0x500 };

// An object's record without effects or parts (scene_save.c's layout): its two keys, values, origin, sort key, scroll,
// times, flipbook, flags, then its slot and part bits.
#define OBJ_BASE (8u + 8u + 20u + 8u + 4u + 8u + 8u + 8u + 4u + 2u + 5u + 2u)

static const uint64_t MS = 1000;

static us_scene_t s_scene;
static us_scene_t s_back;
static uint16_t s_square[SAMPLES];
static const uint16_t *s_curves[2];
static uint8_t s_track[8 + 2 * 28]; // a track asset (formats.toml [asset.track]): two keyframes
static uint8_t s_rec[16384];
static uint8_t s_again[16384];
static uint32_t s_unknown; // an asset id the fake package has no key for

// The fake package: asset id k has key KEY + k (ids from 1; s_unknown none); curve k key CURVE_KEY + k; the track's
// bytes are asset 77's.
static bool asset_key(void *ctx, uint32_t asset, uint64_t *key) {
    (void)ctx;
    *key = KEY + (uint64_t)asset;
    return asset != s_unknown;
}

static bool asset_id(void *ctx, uint64_t key, uint32_t *asset) {
    (void)ctx;
    *asset = (uint32_t)(key - KEY);
    return key > KEY && key < KEY + 0x100u;
}

static bool curve_key(void *ctx, uint32_t curve, uint64_t *key) {
    (void)ctx;
    *key = CURVE_KEY + (uint64_t)curve;
    return curve < 2u;
}

static bool curve_index(void *ctx, uint64_t key, uint32_t *curve) {
    (void)ctx;
    *curve = (uint32_t)(key - CURVE_KEY);
    return key == CURVE_KEY + 1u;
}

static bool track_asset(void *ctx, const uint8_t *track, uint32_t *asset) {
    (void)ctx;
    *asset = 77;
    return track == s_track;
}

static bool track_bytes(void *ctx, uint32_t asset, const uint8_t **track, uint32_t *bytes) {
    (void)ctx;
    *track = s_track;
    *bytes = sizeof s_track;
    return asset == 77u;
}

static const us_scene_keys_t KEYS = {asset_key, asset_id, curve_key, curve_index, track_asset, track_bytes, NULL};

static void put32(uint8_t *p, uint32_t v) {
    for (uint32_t i = 0; i < 4u; i++) {
        p[i] = (uint8_t)(v >> (8u * i));
    }
}

static void reset(us_scene_t *s) {
    for (uint32_t i = 0; i < SAMPLES; i++) {
        s_square[i] = (uint16_t)((i * i * 65535u + 32768u) / 65536u);
    }
    s_curves[0] = s_square;
    s_curves[1] = s_square;
    US_TEST_CHECK(us_scene_init(s, s_curves, 2) == US_OK);
}

static void apply(const us_op_t *op, uint64_t t, const us_scene_facts_t *f) {
    US_TEST_CHECK(us_scene_apply(&s_scene, op, t, false, f) == US_OK);
}

static us_op_t obj_set(uint32_t obj, uint32_t asset, uint32_t fade, uint32_t flags) {
    us_op_t op = {.code = US_OP_OBJ_SET};
    op.u.obj_set = (us_op_obj_set_t){.obj = obj,
                                     .asset = asset,
                                     .x = 160,
                                     .scale = ONE,
                                     .opacity = FULL,
                                     .key = 0x200 + obj,
                                     .fade = fade,
                                     .flags = flags | (uint32_t)US_OBJ_FLAGS_FADE_OUT_SHOWN};
    return op;
}

// A scene in the middle of everything a save must carry.
static void busy_scene(void) {
    reset(&s_scene);
    put32(s_track, 2u);           // count, style (no loop)
    put32(s_track + 4, 0x1Fu);    // props, loop
    put32(s_track + 8 + 28, 400); // the second keyframe's time
    const us_scene_facts_t track = {.track = s_track, .track_bytes = sizeof s_track};
    us_op_t op = {.code = US_OP_BG_FADE};
    op.u.bg_fade = (us_op_bg_fade_t){.asset = 3, .time = 300, .curve = 1};
    apply(&op, 0, &(us_scene_facts_t){.w_px = 800, .h_px = 600});
    apply(&(us_op_t){.code = US_OP_OBJ_SET, .u.obj_set = obj_set(0, 5, 0, 0).u.obj_set}, 0, NULL);
    const us_op_t again = obj_set(0, 6, 200, 0); // the old picture fades out on the outgoing layer
    apply(&again, 50 * MS, NULL);
    op = (us_op_t){.code = US_OP_OBJ_TWEEN};
    op.u.obj_tween = (us_op_obj_tween_t){
        .obj = 0, .props = 0x3, .x = 400, .y = 80, .scale = ONE, .opacity = FULL, .time = 250, .curve_move = 1};
    apply(&op, 60 * MS, NULL);
    op = (us_op_t){.code = US_OP_SHAKE};
    op.u.shake =
        (us_op_shake_t){.target = 0, .amplitude = 3, .segment = 2, .tick = 16, .count = 4, .unit = 16, .seed = 5};
    apply(&op, 60 * MS, NULL);
    op = (us_op_t){.code = US_OP_SWAY};
    op.u.sway =
        (us_op_sway_t){.obj = 0, .period = 30, .amplitude = ONE, .speed = ONE / 2, .tick = 20, .ramp = 40, .unit = 16};
    apply(&op, 60 * MS, NULL);
    apply(&(us_op_t){.code = US_OP_OBJ_SET, .u.obj_set = obj_set(4, 9, 0, 0).u.obj_set}, 70 * MS, NULL);
    op = (us_op_t){.code = US_OP_OBJ_TRACK};
    op.u.obj_track = (us_op_obj_track_t){.obj = 4, .track = 77};
    apply(&op, 70 * MS, &track);
    op = (us_op_t){.code = US_OP_RAIN};
    op.u.rain = (us_op_rain_t){.on = 1, .mask = 11, .color = 0x80FFFFFFu, .amount = 3, .redraw = 50, .time = 40};
    apply(&op, 80 * MS, NULL);
    op = (us_op_t){.code = US_OP_PARTICLES};
    op.u.particles = (us_op_particles_t){.kind = 0, .interval = 40, .key = 50, .picture = 13}; // its system picture
    apply(&op, 80 * MS, NULL);
    op = (us_op_t){.code = US_OP_FILTER};
    op.u.filter = (us_op_filter_t){.kind = 1, .color = 0x80FF0000u, .strength = 200, .time = 120, .curve = 1};
    apply(&op, 80 * MS, NULL);
    op = (us_op_t){.code = US_OP_BLUR}; // a blur fading out holds its factor's shift (render.md section 7)
    op.u.blur = (us_op_blur_t){.level = 40, .time = 0, .factor_shift = -1};
    apply(&op, 80 * MS, NULL);
    op = (us_op_t){.code = US_OP_BLUR_OFF};
    op.u.blur_off = (us_op_blur_off_t){.time = 300};
    apply(&op, 85 * MS, NULL);
    US_TEST_CHECK(us_scene_advance(&s_scene, 90 * MS) == US_OK);
    apply(&(us_op_t){.code = US_OP_OBJ_SET, .u.obj_set = obj_set(7, 12, 90, US_OBJ_FLAGS_STAGED).u.obj_set}, 90 * MS,
          NULL);
    op = (us_op_t){.code = US_OP_CAMERA};
    op.u.camera = (us_op_camera_t){.y = 32, .scale = ONE * 2, .time = 100, .curve = 1, .flags = US_CAMERA_FLAGS_STAGED};
    apply(&op, 90 * MS, NULL);
    op = (us_op_t){.code = US_OP_COMMIT_RULE};
    op.u.commit_rule = (us_op_commit_rule_t){.mask = 11, .time = 150, .curve = 1, .clear_below = 0x100, .lead = 10};
    apply(&op, 95 * MS, NULL);
    us_scene_window_set(&s_scene, true, US_WINDOW_ADV);
    us_scene_window_marks(&s_scene, true, false); // the transition pending: its batch applies at the next frame
}

static uint32_t save(const us_scene_t *s, uint8_t *buf, uint32_t room) {
    us_serial_t w;
    us_serial_writer(&w, buf, room);
    US_TEST_CHECK(us_scene_save(s, &w, &KEYS) == US_OK);
    return w.pos;
}

static us_err_t load(us_scene_t *s, uint32_t bytes, const us_scene_keys_t *keys, bool apply_it) {
    us_serial_t r;
    us_serial_reader(&r, s_rec, bytes);
    us_err_t err = us_scene_load(s, &r, keys, apply_it);
    return err == US_OK && r.pos != bytes ? US_E_ASSERT : err;
}

static void test_round_trip(void) {
    busy_scene();
    const uint32_t walks = us_scene_obj_walks();
    const uint32_t bytes = save(&s_scene, s_rec, sizeof s_rec);
    // each object is walked once to tell whether it was ever set (lane HWRUN3: the save runs at every message's
    // start, and walking each twice was 41 % of the PSP's capture)
    US_TEST_CHECK(us_scene_obj_walks() - walks == US_LIMIT_OBJECTS);
    reset(&s_back);
    US_TEST_CHECK(load(&s_back, bytes, NULL, false) == US_OK && load(&s_back, bytes, &KEYS, false) == US_OK);
    US_TEST_CHECK(s_back.obj[0].asset == 0u && s_back.batch_count == 0u); // a check changes nothing
    US_TEST_CHECK(load(&s_back, bytes, &KEYS, true) == US_OK);
    US_TEST_CHECK(s_back.window.faded == 0u && s_scene.window.faded == 1u); // not restored (script.md section 10)
    s_back.window.faded = 1u;
    US_TEST_CHECK(save(&s_back, s_again, sizeof s_again) == bytes && memcmp(s_rec, s_again, bytes) == 0);
    US_TEST_CHECK(s_back.obj[4].fx[0].track == s_track && s_back.batch_count == 2u && s_back.tr.state == 1u);
    US_TEST_CHECK(s_back.effect[US_SCENE_E_PARTICLES].p[US_SCENE_P_PICTURE] == 13u);
    for (uint64_t t = 110 * MS; t < 600 * MS; t += 17 * MS) { // both run on alike
        US_TEST_CHECK(us_scene_advance(&s_scene, t) == US_OK && us_scene_advance(&s_back, t) == US_OK);
        us_scene_obj_view_t a;
        us_scene_obj_view_t b;
        us_scene_obj_view(&s_scene, 0, &a);
        us_scene_obj_view(&s_back, 0, &b);
        US_TEST_CHECK(memcmp(&a, &b, sizeof a) == 0);
        us_scene_obj_view(&s_scene, 4, &a);
        us_scene_obj_view(&s_back, 4, &b);
        US_TEST_CHECK(memcmp(&a, &b, sizeof a) == 0);
        bool shown = false;
        US_TEST_CHECK(us_scene_effect_view(&s_scene, US_TARGET_FILTER, &shown, NULL) ==
                      us_scene_effect_view(&s_back, US_TARGET_FILTER, &shown, NULL));
    }
    // objects never set are not written; one whose sort key alone changed is: its index and its record
    reset(&s_back);
    const uint32_t fresh = save(&s_back, s_again, sizeof s_again);
    s_back.obj[30].key = 5;
    US_TEST_CHECK(save(&s_back, s_again, sizeof s_again) == fresh + 1u + OBJ_BASE);
}

// The blur fading out keeps its factor's shift through the save (render.md section 7: BLUR_OFF's fade holds it).
static void test_blur_shift(void) {
    busy_scene();
    const uint32_t bytes = save(&s_scene, s_rec, sizeof s_rec);
    reset(&s_back);
    US_TEST_CHECK(load(&s_back, bytes, &KEYS, true) == US_OK);
    const us_scene_layer_fx_t *e = &s_back.effect[US_SCENE_E_BLUR];
    US_TEST_CHECK(e->off == 1u && e->shown == 1u && (int32_t)e->p[US_SCENE_BLUR_SHIFT] == -1);
}

// The byte of a save of the busy scene that holds the low byte of the softness `*soft` (the background change's or the
// transition's), the save at the top of the range in s_rec (*bytes long): the one byte two saves differ in, the
// softness one below the top and at it.
static uint32_t soft_byte(uint32_t *soft, uint32_t *bytes) {
    busy_scene();
    *soft = US_SCENE_SOFT_MAX - 1u;
    *bytes = save(&s_scene, s_again, sizeof s_again);
    *soft = US_SCENE_SOFT_MAX;
    US_TEST_CHECK(save(&s_scene, s_rec, sizeof s_rec) == *bytes);
    uint32_t at = UINT32_MAX;
    uint32_t differ = 0;
    for (uint32_t i = 0; i < *bytes; i++) {
        at = s_rec[i] != s_again[i] ? i : at;
        differ += s_rec[i] != s_again[i] ? 1u : 0u;
    }
    US_TEST_CHECK(differ == 1u);
    return at;
}

// A softness above the decoder's range (ruling LR-19 item 1), the background change's or the transition's, is refused:
// render would hand it to fx, which draws none.
static void test_soft_refused(void) {
    uint32_t *const softs[2] = {&s_scene.bg.soft, &s_scene.tr.soft};
    for (uint32_t k = 0; k < 2u; k++) {
        uint32_t bytes = 0;
        const uint32_t at = soft_byte(softs[k], &bytes);
        reset(&s_back);
        US_TEST_CHECK(at < bytes && load(&s_back, bytes, NULL, false) == US_OK);
        if (at >= bytes || at >= sizeof s_rec) {
            continue;
        }
        s_rec[at] = (uint8_t)(US_SCENE_SOFT_MAX + 1u);
        US_TEST_CHECK(load(&s_back, bytes, NULL, false) == US_E_SAVE_CORRUPT);
    }
}

static void test_refused(void) {
    busy_scene();
    s_unknown = 6;
    us_serial_t w;
    us_serial_writer(&w, s_rec, sizeof s_rec);
    US_TEST_CHECK(us_scene_save(&s_scene, &w, &KEYS) == US_E_SAVE_FAILED); // an id the package cannot name
    s_unknown = 13;
    us_serial_writer(&w, s_rec, sizeof s_rec);
    US_TEST_CHECK(us_scene_save(&s_scene, &w, &KEYS) == US_E_SAVE_FAILED); // the lights' picture goes by its key
    s_unknown = 0;
    us_serial_writer(&w, s_rec, 64);
    US_TEST_CHECK(us_scene_save(&s_scene, &w, &KEYS) == US_E_SAVE_FAILED); // no room
    const uint32_t bytes = save(&s_scene, s_rec, sizeof s_rec);
    reset(&s_back);
    US_TEST_CHECK(load(&s_back, bytes - 1u, NULL, false) == US_E_SAVE_CORRUPT); // short
    // the background's change kind (the first byte after the two clocks) out of range
    s_rec[16] = 0x7Fu;
    US_TEST_CHECK(load(&s_back, bytes, NULL, false) == US_E_SAVE_CORRUPT);
    s_rec[16] = (uint8_t)US_OP_BG_FADE;
    s_rec[17] = 0x77u; // the background mask's key: 0x...77 is none of the package's
    s_rec[23] = 0x77u;
    US_TEST_CHECK(load(&s_back, bytes, NULL, false) == US_OK); // the bytes alone pass
    US_TEST_CHECK(load(&s_back, bytes, &KEYS, false) == US_E_SAVE_REVISION);
}

int main(void) {
    test_round_trip();
    test_blur_shift();
    test_refused();
    test_soft_refused();
    return us_test_result("test_scene_save");
}
