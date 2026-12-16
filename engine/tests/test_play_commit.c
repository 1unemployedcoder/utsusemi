// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of play's waits on changes under the player's click and skip mode, and of COMMIT_NOW's batch after its
// wait for the running changes (play/play.c, play/play_commit.c, play/play_fx.c; the bytecode spec's COMMIT_NOW and
// WAIT_FX docs, analysis note A-19 section 3.1) on hand-assembled one-unit packages (us_test_play.h): a waiting
// commit's changes and a WAIT_FX's effects end at a click or at skip mode, in the scene and in play's ledger, so a
// later commit's wait for the running changes holds for nothing; a commit's batch applies to the scene where that wait
// ends. And the presents rule's look at the running requesters alone (play_clock.c's index, lane HWRUN3), the engine
// ms its pass divides out, and a capture's key lookups' parses of the blocks' key tables (lane HWRUN3).

#include <stdbool.h>
#include <stdint.h>

#include "gen/us_formats.h"
#include "gen/us_ops.h"
#include "pack/pack.h"
#include "play/play.h"
#include "play/play_int.h"
#include "scene/scene.h"
#include "us_test.h"
#include "us_test_pack.h"
#include "us_test_play.h"

enum { CODE_MAX = 128, TRACED = 16 };

static uint32_t s_code[CODE_MAX];
static uint32_t s_words;
static uint64_t s_ends[TRACED]; // each traced op's end
static uint32_t s_ops;

static void record(void *ctx, uint32_t unit, uint32_t pc, const us_op_t *op, uint64_t start_us, uint64_t end_us) {
    (void)ctx, (void)unit, (void)pc, (void)op, (void)start_us;
    if (s_ops < TRACED) {
        s_ends[s_ops++] = end_us;
    }
}

static void emit(uint32_t code, const uint32_t *operands, uint32_t n) {
    s_code[s_words++] = code | n << 8u;
    for (uint32_t i = 0; i < n; i++) {
        s_code[s_words++] = operands[i];
    }
}

#define OP(code, ...) emit((code), (const uint32_t[]){__VA_ARGS__}, (uint32_t)(sizeof((uint32_t[]){__VA_ARGS__}) / 4u))

// Starts the session (screen effects on) and runs `frames` frames of input `in`.
static void run(bool effects, us_play_input_t in, uint32_t frames) {
    const us_play_config_t config = {.auto_wait = 2, .text_speed = 0, .effects = effects};
    s_ops = 0;
    US_TEST_CHECK(us_play_start(&s_pt_play, 0, 1u, &config) == US_OK);
    for (uint32_t f = 0; f < frames && !us_play_ended(&s_pt_play); f++) {
        US_TEST_CHECK(pt_frame(in, false) == US_OK);
    }
}

static uint64_t vblank(uint32_t k) {
    return (uint64_t)k * US_VM_VBLANK_US;
}

// Boots the code assembled so far with one object picture (asset OBJ0).
#define OBJ0 US_PACK_ID(US_ASSET_CLASS_OBJ, 0u)
static void boot(void) {
    static uint8_t pic[US_TEST_SECTOR + US_TEST_BLOCK];
    static us_test_asset_t objs[1];
    objs[0] = (us_test_asset_t){pic, us_test_picture(pic, sizeof pic, 0, 1, 1, 1, 1), 0};
    us_test_package_t extra = {0};
    extra.assets[US_ASSET_CLASS_OBJ] = objs;
    extra.count[US_ASSET_CLASS_OBJ] = 1;
    const us_play_hooks_t hooks = {.trace = record};
    US_TEST_CHECK(pt_package(s_code, s_words, &extra, &hooks));
}

// Starts the session and runs frames until object 3 shows mid-fade (its picture, opacity above 0 and below half); its
// view.
static us_scene_obj_view_t until_fading(void) {
    run(true, (us_play_input_t){0}, 0);
    us_scene_obj_view_t v = {0};
    for (uint32_t f = 0; f < 30u && (v.asset == 0u || v.opacity == 0u); f++) {
        US_TEST_CHECK(pt_frame((us_play_input_t){0}, false) == US_OK);
        us_scene_obj_view(&s_pt_play.scene, 3, &v);
    }
    US_TEST_CHECK(v.asset != 0u && v.opacity > 0u && v.opacity < 128u);
    return v;
}

// The package: object 3 set up with a fade of 1000 ms under a waiting commit, then tweened along x for 1000 ms under a
// commit without wait, then a WAIT and the end; and the run with no input: the change's time and its hand-off tail.
static void check_commit_unclicked(void) {
    const uint32_t wait = (uint32_t)US_COMMIT_FLAGS_WAIT | (uint32_t)US_COMMIT_FLAGS_AFTER_RUNNING;
    const uint32_t staged = (uint32_t)US_OBJ_FLAGS_STAGED;
    const uint32_t asset = OBJ0;
    s_words = 0;
    // obj, asset, x, y, scale, angle, origin x, y, opacity, key, blend, fade, flags, stop, stop_new, free, start
    OP(US_OP_OBJ_SET, 3, asset, 0, 0, 65536, 0, 0, 0, 256, 0x210, 0, 1000, staged, 0, 0, 0, 0);
    OP(US_OP_COMMIT_NOW, wait, 1);
    // obj, props, x, y, scale, angle, opacity, time (an immediate), curves, flags, stop, stop_new
    OP(US_OP_OBJ_TWEEN, 3, US_TWEEN_PROPS_X, 640, 0, 65536, 0, 256, 1000, 0, 0, staged, 0, 0);
    OP(US_OP_COMMIT_NOW, (uint32_t)US_COMMIT_FLAGS_AFTER_RUNNING, 1);
    OP(US_OP_WAIT, 100, 0);
    emit(US_OP_END, NULL, 0);
    boot();
    run(true, (us_play_input_t){0}, 400);
    US_TEST_CHECK(us_play_ended(&s_pt_play) && s_ops == 6u && s_ends[1] > 1000000u);
}

// A click during a waiting COMMIT_NOW's change (analysis note A-19 section 3.1: the bust-shot controller's tween has
// its skip option on at every waiting commit): once the batch has applied, the click ends its changes at their end
// state and the wait, and the next commit on the object waits for nothing; a commit without wait runs its change
// uninterrupted (check_commit_unclicked's package).
static void check_commit_click(void) {
    run(true, (us_play_input_t){0}, 0);
    us_scene_obj_view_t v = {0};
    uint32_t f = 0;
    for (; f < 30u && (v.asset == 0u || v.opacity == 0u); f++) { // until the batch has applied and its fade shows
        US_TEST_CHECK(pt_frame((us_play_input_t){0}, false) == US_OK);
        us_scene_obj_view(&s_pt_play.scene, 3, &v);
    }
    US_TEST_CHECK(v.asset != 0u && v.opacity > 0u && v.opacity < 128u && s_ops == 1u);
    US_TEST_CHECK(pt_frame((us_play_input_t){.confirm = true}, false) == US_OK); // a click mid-change
    const bool click_ends_the_commit = s_ops >= 2u && s_ends[1] < 1000000u;
    US_TEST_CHECK(click_ends_the_commit);
    us_scene_obj_view(&s_pt_play.scene, 3, &v);
    US_TEST_CHECK(v.opacity == 256u);                     // the change at its end state
    for (; f < 400u && !us_play_ended(&s_pt_play); f++) { // the commit without wait: its tween runs on, clicks or not
        US_TEST_CHECK(pt_frame((us_play_input_t){.confirm = true}, false) == US_OK);
        if (s_ops == 4u) {
            us_scene_obj_view(&s_pt_play.scene, 3, &v);
            US_TEST_CHECK(s_ends[3] <= s_ends[1] + vblank(1) && v.x < 640); // it waited for nothing
        }
    }
    US_TEST_CHECK(us_play_ended(&s_pt_play) && s_ops == 6u);
}

// Skip mode entered during the waiting commit's change (check_commit_unclicked's package) ends it as a click does.
static void check_commit_skip(void) {
    (void)until_fading();
    US_TEST_CHECK(s_ops == 1u && pt_frame((us_play_input_t){.skip = true}, false) == US_OK);
    us_scene_obj_view_t v;
    us_scene_obj_view(&s_pt_play.scene, 3, &v);
    const bool skip_ends_the_commit = s_ops >= 2u && s_ends[1] < 1000000u && v.opacity == 256u;
    US_TEST_CHECK(skip_ends_the_commit);
}

// A WAIT_FX on object 3's fade of 1000 ms, then a commit (without wait) that waits for its running changes first: a
// click, or skip mode entered, ends the fade at its end state in the scene and in the ledger, so the commit holds for
// nothing.
static void check_wait_fx_end(void) {
    const uint32_t staged = (uint32_t)US_OBJ_FLAGS_STAGED;
    s_words = 0;
    OP(US_OP_OBJ_SET, 3, OBJ0, 0, 0, 65536, 0, 0, 0, 256, 0x210, 0, 1000, 0, 0, 0, 0, 0);
    OP(US_OP_WAIT_FX, 3, US_WAIT_FLAGS_CLICKABLE);
    OP(US_OP_OBJ_TWEEN, 3, US_TWEEN_PROPS_X, 640, 0, 65536, 0, 256, 1000, 0, 0, staged, 0, 0);
    OP(US_OP_COMMIT_NOW, (uint32_t)US_COMMIT_FLAGS_AFTER_RUNNING, 1);
    emit(US_OP_END, NULL, 0);
    boot();
    for (uint32_t k = 0; k < 2u; k++) { // a click, then skip mode
        (void)until_fading();
        const us_play_input_t in = {.confirm = k == 0u, .skip = k == 1u};
        US_TEST_CHECK(s_ops == 1u && pt_frame(in, false) == US_OK);
        US_TEST_CHECK(pt_frame((us_play_input_t){0}, false) == US_OK);
        us_scene_obj_view_t v;
        us_scene_obj_view(&s_pt_play.scene, 3, &v);
        US_TEST_CHECK(s_ops >= 2u && s_ends[1] < 1000000u && v.opacity == 256u); // the wait and the fade end
        const bool commit_waits_for_nothing = s_ops >= 4u && s_ends[3] <= s_ends[1] + vblank(1);
        US_TEST_CHECK(commit_waits_for_nothing);
    }
}

// A commit without wait starts object 3's fade of 1000 ms at x 0; the next commit, which waits for the running changes
// first, sets the object at x 640: its batch applies to the scene where that wait ends, not at the op.
static void check_commit_after_running(void) {
    const uint32_t staged = (uint32_t)US_OBJ_FLAGS_STAGED;
    const uint32_t wait = (uint32_t)US_COMMIT_FLAGS_WAIT | (uint32_t)US_COMMIT_FLAGS_AFTER_RUNNING;
    s_words = 0;
    OP(US_OP_OBJ_SET, 3, OBJ0, 0, 0, 65536, 0, 0, 0, 256, 0x210, 0, 1000, staged, 0, 0, 0, 0);
    OP(US_OP_COMMIT_NOW, (uint32_t)US_COMMIT_FLAGS_AFTER_RUNNING, 1);
    OP(US_OP_OBJ_SET, 3, OBJ0, 640, 0, 65536, 0, 0, 0, 256, 0x210, 0, 0, staged, 0, 0, 0, 0);
    OP(US_OP_COMMIT_NOW, wait, 1);
    emit(US_OP_END, NULL, 0);
    boot();
    us_scene_obj_view_t v = until_fading();
    const bool first_change_runs = v.x == 0 && s_ops == 3u;
    US_TEST_CHECK(first_change_runs);
    for (uint32_t f = 0; f < 120u && !us_play_ended(&s_pt_play); f++) {
        US_TEST_CHECK(pt_frame((us_play_input_t){0}, false) == US_OK);
    }
    us_scene_obj_view(&s_pt_play.scene, 3, &v);
    US_TEST_CHECK(us_play_ended(&s_pt_play) && s_ops == 5u && s_ends[3] >= 1000000u && v.x == 640);
}

// The presents rule looks only at the effects whose requester may run (lane HWRUN3: auto mode's advance polls it at
// every vblank of a voice and its wait within one frame, and a look at every key per poll took the PSP's step up to
// 121 ms where a sway ran): a pass with one live requester looks at that one entry, however many keys the ledger has;
// an entry whose requester has ended is looked at once more, then no longer.
static void check_presents_live(void) {
    s_words = 0;
    emit(US_OP_END, NULL, 0);
    const us_play_hooks_t hooks = {.trace = record};
    US_TEST_CHECK(pt_package(s_code, s_words, NULL, &hooks));
    us_play_t *p = &s_pt_play;
    us_play_ledger_start(p->led); // a session's start: no requester runs
    const us_play_rq_t every = {.kind = US_PLAY_RQ_EVERY};
    const uint32_t key = us_play_key(US_TARGET_WINDOW, US_PLAY_LP_SHAKE);
    us_play_fx_start(p, key, 0, US_PLAY_ENDLESS, US_PLAY_NONE, &every);
    uint32_t before = us_play_rq_looked();
    US_TEST_CHECK(us_play_presents(p, (int64_t)US_VM_VBLANK_US));
    US_TEST_CHECK(us_play_rq_looked() - before == 1u);
    p->led->fx[key].has_rq = 0; // its requester ended elsewhere (a commit's drop)
    before = us_play_rq_looked();
    (void)us_play_presents(p, 2 * (int64_t)US_VM_VBLANK_US);
    (void)us_play_presents(p, 3 * (int64_t)US_VM_VBLANK_US);
    US_TEST_CHECK(us_play_rq_looked() - before == 1u);
}

// The presents rule works out the engine ms of a pass's times once a pass and each requester's start and last step once
// a look (lane HWRUN3: its rules divided the 64-bit times again each, nine 64-bit divisions a fade's requester and
// pass, a library call each on the PSP): three fades of 300 ms looked at mid-way cost the pass's two and two each.
static void check_presents_ms(void) {
    s_words = 0;
    emit(US_OP_END, NULL, 0);
    const us_play_hooks_t hooks = {.trace = record};
    US_TEST_CHECK(pt_package(s_code, s_words, NULL, &hooks));
    us_play_t *p = &s_pt_play;
    us_play_ledger_start(p->led);
    const us_play_rq_t fade = {.kind = US_PLAY_RQ_STEPS, .delta = -US_PLAY_FULL, .after = 1};
    for (uint32_t obj = 0; obj < 3u; obj++) {
        us_play_fx_start(p, us_play_key(obj, US_PLAY_P_OPACITY), 0, 300000, US_PLAY_NONE, &fade);
    }
    const uint32_t before = us_play_engine_ms_calls();
    US_TEST_CHECK(us_play_presents(p, 5 * (int64_t)US_VM_VBLANK_US));
    const uint32_t calls = us_play_engine_ms_calls() - before;
    (void)printf("test_play_commit: a pass over three fades worked out %u engine ms\n", calls);
    US_TEST_CHECK(calls <= 2u + 2u * 3u);
}

// A capture's key lookup parses each level's key table once (lane HWRUN3: the save capture at each message's start
// parsed the block's table again for each key it scanned, 890 parses a capture at the median on the real package): the
// background keyed at the last of eight places costs the parses it costs keyed at the first, and the capture holds its
// key.
static void check_key_parses(void) {
    static uint8_t pic[US_TEST_SECTOR + US_TEST_BLOCK];
    static us_test_asset_t bgs[1];
    bgs[0] = (us_test_asset_t){pic, us_test_picture(pic, sizeof pic, 0, 1, 1, 1, 1), us_test_picture_meta(pic, 0)};
    us_test_package_t extra = {0};
    extra.assets[US_ASSET_CLASS_BG] = bgs;
    extra.count[US_ASSET_CLASS_BG] = 1;
    const us_play_hooks_t hooks = {.trace = record};
    uint32_t parses[2] = {0, 0};
    for (uint32_t last = 0; last < 2u; last++) {
        const uint32_t at = last != 0u ? 7u : 0u;
        for (uint32_t k = 0; k < 8u; k++) { // sorted by key: the background's and seven sounds'
            s_pt_keys[k] = 0x5100u + k;
            s_pt_key_ids[k] = k == at ? US_PACK_ID(US_ASSET_CLASS_BG, 0u) : US_PACK_ID(US_ASSET_CLASS_SE, k);
        }
        s_pt_key_count = 8;
        s_words = 0;
        OP(US_OP_BG_SET, US_PACK_ID(US_ASSET_CLASS_BG, 0u));
        OP(US_OP_COMMIT_NOW, 0, 0);
        s_pt_sites[0][0] = s_words; // the WAIT's site
        s_pt_sites[0][1] = 0x77u;
        s_pt_site_count = 1;
        OP(US_OP_WAIT, 100, 0); // resumable: its start takes the capture, the scene's background by its key
        emit(US_OP_END, NULL, 0);
        US_TEST_CHECK(pt_package(s_code, s_words, &extra, &hooks));
        const uint32_t before = us_play_key_parses();
        run(true, (us_play_input_t){0}, 30);
        parses[last] = us_play_key_parses() - before;
        const us_play_capture_t *c = &s_pt_play.cap;
        bool keyed = false;
        for (uint32_t i = 0; i + 8u <= c->len[1]; i++) {
            keyed = keyed || us_le64(c->buf + c->at[1] + i) == 0x5100u + at;
        }
        US_TEST_CHECK(us_play_ended(&s_pt_play) && c->taken == 1u && c->err == US_OK && keyed);
    }
    s_pt_key_count = 0;
    s_pt_site_count = 0;
    (void)printf("test_play_commit: a capture parsed %u key tables (its key first), %u (its key last)\n", parses[0],
                 parses[1]);
    US_TEST_CHECK(parses[0] >= 1u && parses[1] == parses[0]);
}

int main(void) {
    check_commit_unclicked();
    check_commit_click();
    check_commit_skip();
    check_wait_fx_end();
    check_commit_after_running();
    check_presents_live();
    check_presents_ms();
    check_key_parses();
    return us_test_result("test_play_commit");
}
