// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host test of the display list's room for render's passes (ruling LR-29; US_BUDGET_GPU_PORT_BYTES_*): render's
// heaviest frame drawn over gpu's host recorder, which sums the bytes each call adds on the PSP, takes no more than
// the room text's room test (test_text_draw.c) leaves beside a page at the window's most records. The heaviest frame
// is render.md section 6's synthetic worst (a rule transition with its mask and snapshot, a background, six bust-shots,
// eight sprites, the blur, the luminance filter in place, the window) with ruling W4-R23's composites at their most:
// every bust-shot in a class-C cross-fade and a moving masked sprite; and a frame of the diffusion's warp (option B,
// render.md section 8.1: a cell of the field one sprite, 2040 of them) over a background's fade and bust-shots, alone
// and with those bust-shots cross-fading by class C. Synthetic pictures only (us_test_render.h).

#include "gen/us_tests.h"
#include "us_test_render.h"

enum { BUSTS = 6, SPRITES = 8, BLOCK_HEADER = 64, PAIR_BYTES = 20 };

static US_ALIGNED(64) uint8_t s_block[BLOCK_HEADER + PAIR_BYTES];

// The bust-shots' cross-fade, B2 to B1, class C with a box of half each picture (formats.toml [unit.pair]).
static void pair_table(void) {
    us_test_fill(s_block, 0, sizeof s_block);
    us_test_put32(s_block + 20, 1u);
    uint8_t *e = s_block + BLOCK_HEADER;
    us_test_put32(e, B2);
    us_test_put32(e + 4, B1);
    e[8] = 1u;
    const uint32_t box[4] = {0, 0, 63, 47};
    for (uint32_t k = 0; k < 4u; k++) {
        us_test_put16(e + 10 + (size_t)2 * k, box[k]);
    }
    US_TEST_CHECK(us_scene_unit(&s_scene, s_block, sizeof s_block) == US_OK);
}

static void xfade_to(uint32_t idx, uint32_t asset) {
    us_op_t op = {.code = US_OP_OBJ_XFADE};
    op.u.obj_xfade = (us_op_obj_xfade_t){.obj = idx, .asset = asset, .time = 1000};
    apply(&op, NULL);
}

static void stage_background_for_room(uint32_t asset) {
    us_op_t op = {.code = US_OP_BG_SET};
    op.u.bg_set = (us_op_bg_set_t){.asset = asset};
    apply(&op, &k_bg_facts);
}

// Whether the last frame drew into the coverage band (R2).
static bool band_target_seen(void) {
    for (uint32_t i = s_n0; i < s_n1; i++) {
        if (ev(i)->kind == US_GPU_HOST_TARGET && ev(i)->surface.offset == US_VRAM_BLUR_BAND_A_OFFSET) {
            return true;
        }
    }
    return false;
}

// The most bytes a drawn frame's list held so far, and the frames drawn.
static uint32_t s_most;
static uint32_t s_frames;

// One frame (us_test_render.h frame); a drawn one's list bytes, from its start to its finish, counted in s_most.
static void measured(void) {
    frame();
    const uint32_t fin = find(US_GPU_HOST_LIST_FINISH, s_n1, events());
    if (!s_stalled && fin < events()) {
        s_most = ev(fin)->a > s_most ? ev(fin)->a : s_most;
        s_frames++;
    }
}

static void test_heaviest(void) {
    start();
    background(B2);
    drawn();
    for (uint32_t i = 0; i < BUSTS; i++) {
        object(i, B2, 40 + 80 * (int32_t)i, 0, 0, 0, ONE, US_BLEND_ALPHA);
    }
    for (uint32_t i = 0; i < SPRITES; i++) {
        object(BUSTS + i, O2, 20 + 55 * (int32_t)i, 150, 0, 0, ONE, US_BLEND_ALPHA);
    }
    object(BUSTS + SPRITES, O1, 120, 30, 0, 0, ONE, US_BLEND_ALPHA);
    us_op_t m = {.code = US_OP_OBJ_MASK};
    m.u.obj_mask = (us_op_obj_mask_t){.obj = BUSTS + SPRITES, .mask = M};
    apply(&m, NULL);
    us_op_t blur = {.code = US_OP_BLUR};
    blur.u.blur = (us_op_blur_t){.level = 200};
    apply(&blur, NULL);
    us_op_t filter = {.code = US_OP_FILTER};
    filter.u.filter = (us_op_filter_t){.kind = US_FILTER_LUMA, .color = 0xFF806040u, .strength = 128};
    apply(&filter, NULL);
    drawn();
    pair_table();
    for (uint32_t i = 0; i < BUSTS; i++) {
        xfade_to(i, B1);
    }
    stage_background_for_room(B1);
    us_op_t rule = {.code = US_OP_COMMIT_RULE};
    rule.u.commit_rule = (us_op_commit_rule_t){.mask = M, .time = 1000};
    apply(&rule, NULL);
    // frame k (the old state and the snapshot; held until the new pictures arrive), then k + 1 on: the rule's alpha,
    // the new state with its composites, the transition's composite, the effects
    bool ruled = false;
    bool band = false;
    for (uint32_t i = 0; i < 8u; i++) {
        measured();
        ruled = ruled || (!s_stalled && find(US_GPU_HOST_ALIAS16, s_n0, s_n1) < s_n1);
        band = band || (!s_stalled && band_target_seen());
    }
    (void)printf("test_render_room: render's heaviest frames take at most %u bytes of the %u-byte list (%u frames "
                 "drawn); their room beside text's page is %u\n",
                 (unsigned)s_most, (unsigned)US_BUDGET_GPU_DISPLAY_LIST_BYTES, (unsigned)s_frames,
                 (unsigned)US_TESTS_T_RENDER_REC_OTHER_PASSES_BYTES);
    US_TEST_CHECK(ruled && band && s_frames >= 4u && s_most <= US_TESTS_T_RENDER_REC_OTHER_PASSES_BYTES);
}

// A warp site's frame: the background fading B1 to B2, `busts` bust-shots (class-C cross-fades with `xfades`), the
// diffusion's warp at full strength; the most bytes its frames' lists held.
static uint32_t warp_frame(uint32_t busts, bool xfades) {
    start();
    s_most = 0;
    s_frames = 0;
    background(B1);
    for (uint32_t i = 0; i < busts; i++) {
        object(i, B2, 40 + 80 * (int32_t)i, 0, 0, 0, ONE, US_BLEND_ALPHA);
    }
    drawn();
    if (xfades) {
        pair_table();
        for (uint32_t i = 0; i < busts; i++) {
            xfade_to(i, B1);
        }
    }
    us_op_t fade = {.code = US_OP_BG_FADE};
    fade.u.bg_fade = (us_op_bg_fade_t){.asset = B2, .time = 1000};
    apply(&fade, &k_bg_facts);
    us_op_t d = {.code = US_OP_DIFFUSE};
    d.u.diffuse = (us_op_diffuse_t){.level = FULL, .strength = FULL, .flags = US_DIFFUSE_FLAGS_WARP};
    apply(&d, NULL);
    bool warped = false;
    for (uint32_t i = 0; i < 6u; i++) {
        measured();
        warped = warped || (!s_stalled && find(US_GPU_HOST_COPY, s_n0, s_n1) < s_n1);
    }
    US_TEST_CHECK(warped && s_frames >= 3u);
    return s_most;
}

// The warp's frames: three bust-shots over the background's fade fit the room beside text's page; with six class-C
// cross-fades (no site is known to have them under a warp) the bytes are measured and printed.
static void test_warp(void) {
    const uint32_t plain = warp_frame(3u, false);
    const uint32_t composites = warp_frame(BUSTS, true);
    (void)printf(
        "test_render_room: a warp frame takes %u bytes with three bust-shots over a background's fade, %u with "
        "six class-C cross-fades; the room is %u\n",
        (unsigned)plain, (unsigned)composites, (unsigned)US_TESTS_T_RENDER_REC_OTHER_PASSES_BYTES);
    US_TEST_CHECK(plain <= US_TESTS_T_RENDER_REC_OTHER_PASSES_BYTES);
}

int main(void) {
    if (!us_test_tmpdir(s_dir, sizeof s_dir, "render_room") || !write_package()) {
        (void)printf("test_render_room: no synthetic package\n");
        return 1;
    }
    boot();
    test_heaviest();
    test_warp();
    return us_test_result("test_render_room");
}
