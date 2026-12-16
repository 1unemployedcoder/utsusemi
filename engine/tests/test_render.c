// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module render (T-RENDER-REC; C-TEST-1): synthetic scenes drawn through the real scene, cache,
// loader and pack over gpu's host recorder, every GE call checked: the pass order (INV-GPU-2: the rule alpha
// before every colour draw, nothing writing alpha after it; INV-GPU-5: the snapshot after the scene band, before
// the effects and the window band), the commit protocol (frame k copies the old state, k + 1 composites the new one
// with SNAP, no other VRAM kept: INV-GPU-8), the destination-alpha owners' draws, placement through the camera,
// 32-pixel strips, opaque-cell culling and the clear it leaves out, variants, the moves, residency stalls (no draw,
// no swap) and the fence's list number. Synthetic pictures only (us_test_pack.h).

#include "us_test_render.h"

static US_ALIGNED(64) uint8_t s_fx_region[US_FX_EFFECTS_BYTES]; // fx's lights and rain (main boots fx)

// ---- the tests -----------------------------------------------------------------------------------------------------

// script.md section 8: a picture not resident yet draws nothing and holds the last frame (its list is never handed
// over), the clocks held; once it arrives the frame draws.
static void test_stall(void) {
    start();
    background(B2);
    frame();
    US_TEST_CHECK(s_stalled && draws(s_n0, s_n1) == 0u);
    US_TEST_CHECK(find(US_GPU_HOST_LIST_FINISH, s_n1, events()) < events());
    US_TEST_CHECK(find(US_GPU_HOST_KICK, s_n1, events()) == events());
    const uint64_t held = s_now;
    drawn();
    US_TEST_CHECK(s_now == held + FRAME && bind_of(B2, 0, s_n0, s_n1) < s_n1);
}

// Ruling LR-14: the cache's frame starts with the newest list the GE has completed: the one before when done, else
// the one before that.
static void test_newest_done(void) {
    start();
    frame();
    US_TEST_CHECK(us_render_frame_begin() == US_OK);
    const uint32_t l = us_gpu_list_number();
    US_TEST_CHECK(us_render_newest_done(l) == l - 2u);
    US_TEST_CHECK(us_render_draw(&s_scene, &s_text, s_now) == US_OK);
    us_render_frame_end();
    us_gpu_drain();
    US_TEST_CHECK(us_render_frame_begin() == US_OK);
    US_TEST_CHECK(us_render_newest_done(us_gpu_list_number()) == l);
    US_TEST_CHECK(us_render_draw(&s_scene, &s_text, s_now) == US_OK);
    us_render_frame_end();
}

// A test build's draw clock (render.h us_render_part_t; lane CPUFRAME: the PSP's draw split): each part of a drawn
// frame told once, in order; a frame stalled on a missing picture tells none (nothing was drawn).
static uint32_t s_parts[8];
static uint32_t s_part_count;

static void part_hook(uint32_t part) {
    if (s_part_count < 8u) {
        s_parts[s_part_count] = part;
    }
    s_part_count++;
}

static void test_parts(void) {
    const us_render_hooks_t with = {.text_draw = text_hook, .ui_draw = ui_hook, .part = part_hook};
    us_render_init(&with);
    start();
    s_part_count = 0;
    frame();
    US_TEST_CHECK(s_part_count == (uint32_t)US_RENDER_PARTS);
    for (uint32_t k = 0; k < (uint32_t)US_RENDER_PARTS && k < s_part_count; k++) {
        US_TEST_CHECK(s_parts[k] == k);
    }
    const us_render_hooks_t without = {.text_draw = text_hook, .ui_draw = ui_hook};
    us_render_init(&without);
    s_part_count = 0;
    frame();
    US_TEST_CHECK(s_part_count == 0u);
}

// Placement (render.md sections 1 and 10): an object's origin on its anchor through the camera; 32-pixel strips; the
// clear first when no opaque picture covers the screen, the background before the objects; nearest sampling 1:1,
// bilinear scaled; the fit camera's scale about the canvas's horizontal centre and the camera's top.
static void test_placement(void) {
    start();
    background(B2);
    object(0, O2, 200, 50, 10, 20, ONE, US_BLEND_ALPHA);
    camera(8, ONE);
    drawn();
    const uint32_t b = bind_of(O2, 0, s_n0, s_n1);
    US_TEST_CHECK(find(US_GPU_HOST_CLEAR, s_n0, s_n1) < bind_of(B2, 0, s_n0, s_n1));
    US_TEST_CHECK(bind_of(B2, 11, s_n0, s_n1) < b && b < s_n1 && !ev(b)->tex.linear);
    const us_gpu_host_event_t *first = ev(UINT32_MAX);
    const us_gpu_host_event_t *last = ev(UINT32_MAX);
    US_TEST_CHECK(strips(b, &first, &last) == 4u);
    US_TEST_CHECK(first->q.x0 == 193 * SUB && first->q.y0 == 27 * SUB && first->q.u0 == SUB);
    US_TEST_CHECK(last->q.x1 == 319 * SUB && last->q.y1 == 153 * SUB);
    for (uint32_t i = b + 1u; tile_event(i); i++) {
        US_TEST_CHECK(ev(i)->kind != US_GPU_HOST_SPRITE ||
                      ev(i)->q.x1 - ev(i)->q.x0 <= (int32_t)US_BUDGET_RENDER_STRIP_PX * SUB);
    }
    camera(8, ONE / 2);
    drawn();
    const uint32_t c = bind_of(O2, 0, s_n0, s_n1);
    US_TEST_CHECK(c < s_n1 && ev(c)->tex.linear && strips(c, &first, &last) == 2u);
    US_TEST_CHECK(first->q.x0 == 3464 && first->q.y0 == 216 && last->q.x1 == 4472);
}

// Opaque-cell culling (render.md section 6): a background tile whose every pixel lies in cells an opaque object
// covers is not drawn; its neighbours are; the opaque background covers the screen, so there is no clear.
static void test_culling(void) {
    start();
    background(B1);
    object(0, O1, 100, 100, 0, 0, ONE, US_BLEND_ALPHA);
    drawn();
    US_TEST_CHECK(find(US_GPU_HOST_CLEAR, s_n0, s_n1) == s_n1);
    US_TEST_CHECK(bind_of(B1, 5, s_n0, s_n1) == s_n1);
    US_TEST_CHECK(bind_of(B1, 0, s_n0, s_n1) < s_n1 && bind_of(B1, 6, s_n0, s_n1) < s_n1);
    US_TEST_CHECK(bind_of(O1, 0, s_n0, s_n1) < s_n1 && bind_of(O1, 3, s_n0, s_n1) < s_n1);
    object(0, O1, 100, 100, 0, 0, ONE, US_BLEND_ADD); // an added picture covers nothing
    drawn();
    US_TEST_CHECK(bind_of(B1, 5, s_n0, s_n1) < s_n1);
}

static void stage_background(uint32_t asset) {
    us_op_t op = {.code = US_OP_BG_SET};
    op.u.bg_set = (us_op_bg_set_t){.asset = asset};
    apply(&op, &k_bg_facts);
}

// The band copies of the narrow path (the only copies of a frame without a snapshot) in the last frame.
static uint32_t copies(void) {
    uint32_t n = 0;
    for (uint32_t i = find(US_GPU_HOST_COPY, s_n0, s_n1); i < s_n1; i = find(US_GPU_HOST_COPY, i + 1u, s_n1)) {
        n++;
    }
    return n;
}

// BLUR's factor_shift (render.md section 7): a narrow width (level 8: W 7) is drawn by the narrow path, its band copied
// into band A four times a frame; with a shift of one it takes the wide path (no copy). The shift holds through
// BLUR_OFF's fade (its W 5 still wide) and the next BLUR replaces it.
static void test_blur_shift(void) {
    start();
    background(B2);
    us_op_t blur = {.code = US_OP_BLUR};
    blur.u.blur = (us_op_blur_t){.level = 8, .time = 0, .factor_shift = 0};
    apply(&blur, NULL);
    drawn();
    US_TEST_CHECK(copies() == 4u);
    blur.u.blur.factor_shift = 1;
    apply(&blur, NULL);
    drawn();
    US_TEST_CHECK(copies() == 0u && find(US_GPU_HOST_TARGET, s_n0, s_n1) < s_n1);
    us_op_t off = {.code = US_OP_BLUR_OFF};
    off.u.blur_off = (us_op_blur_off_t){.time = 1000};
    apply(&off, NULL);
    s_now += 500000u; // half the fade: L 4, W 5
    drawn();
    bool shown = false;
    US_TEST_CHECK(us_scene_effect_view(&s_scene, US_TARGET_BLUR, &shown, NULL) == 4u && copies() == 0u);
    blur.u.blur.factor_shift = 0;
    apply(&blur, NULL);
    drawn();
    US_TEST_CHECK(copies() == 4u);
}

// The commit protocol (render.md section 3.1, INV-SCR-10) and INV-GPU-5: frame k draws the old state, copies it into
// SNAP after the scene band and before the filter and the window band, and reads no SNAP; frame k + 1 draws the new
// state and composites SNAP (synced) under the filter; nothing but SNAP is read across frames (INV-GPU-8).
static void test_commit(void) {
    start();
    background(B2);
    us_op_t filter = {.code = US_OP_FILTER};
    filter.u.filter = (us_op_filter_t){.kind = US_FILTER_BLEND, .color = 0xFF000000u, .strength = 128};
    apply(&filter, NULL);
    drawn();
    stage_background(B1);
    us_op_t fade = {.code = US_OP_COMMIT_FADE};
    fade.u.commit_fade = (us_op_commit_fade_t){.time = 1000};
    apply(&fade, NULL);
    frame();
    const uint32_t copy = find(US_GPU_HOST_COPY, s_n0, s_n1);
    US_TEST_CHECK(!s_stalled && copy < s_n1 && ev(copy)->dst.offset == US_VRAM_SNAP_OFFSET);
    US_TEST_CHECK(bind_of(B2, 11, s_n0, s_n1) < copy && bind_of(B1, 0, s_n0, s_n1) == s_n1);
    US_TEST_CHECK(snap_bind(s_n0, s_n1) == s_n1 && find(US_GPU_HOST_FILL, copy, s_n1) < s_n1);
    US_TEST_CHECK(draws(copy, find(US_GPU_HOST_FILL, copy, s_n1)) == 0u);
    US_TEST_CHECK(s_text_at > copy && s_text_at <= s_n1 && s_ui_at >= s_text_at && s_text_x == 0);
    drawn();
    const uint32_t sb = snap_bind(s_n0, s_n1);
    US_TEST_CHECK(bind_of(B1, 0, s_n0, s_n1) < sb && sb < s_n1 && ev(sb - 1u)->kind == US_GPU_HOST_TEX_SYNC);
    US_TEST_CHECK(find(US_GPU_HOST_COPY, s_n0, s_n1) == s_n1 && find(US_GPU_HOST_FILL, sb, s_n1) < s_n1);
    US_TEST_CHECK(us_gpu_host_stale_reads() == 0u && us_gpu_host_self_reads() == 0u);
}

// INV-GPU-2 for COMMIT_RULE: the mask's tiles through the 16-bit alias before every colour draw, then the 8888 view
// and no alias again; the new scene composited through the alpha.
static void test_commit_rule(void) {
    start();
    background(B2);
    drawn();
    stage_background(B1);
    us_op_t rule = {.code = US_OP_COMMIT_RULE};
    rule.u.commit_rule = (us_op_commit_rule_t){.mask = M, .time = 1000};
    apply(&rule, NULL);
    frame();
    US_TEST_CHECK(find(US_GPU_HOST_ALIAS16, s_n0, s_n1) == s_n1);
    drawn();
    const uint32_t a = find(US_GPU_HOST_ALIAS16, s_n0, s_n1);
    const uint32_t t = find(US_GPU_HOST_TARGET, a, s_n1);
    US_TEST_CHECK(a < s_n1 && draws(s_n0, a) == 0u && t < s_n1 && bind_of(M, 0, a, t) < t);
    US_TEST_CHECK(find(US_GPU_HOST_ALIAS16, t, s_n1) == s_n1 && bind_of(B1, 0, t, s_n1) < s_n1);
    const uint32_t sb = snap_bind(t, s_n1);
    US_TEST_CHECK(sb < s_n1 && blend_at(find(US_GPU_HOST_SPRITE, sb, s_n1))->blend.dst == US_GPU_FACTOR_DST_ALPHA);
}

// BG_RULE (render.md section 3.3 pass 3): the alias pass first, the new background drawn over, then the old one
// through the alpha (ONE_MINUS_DST_ALPHA, DST_ALPHA).
static void test_bg_rule(void) {
    start();
    background(B2);
    drawn();
    us_op_t rule = {.code = US_OP_BG_RULE};
    rule.u.bg_rule = (us_op_bg_rule_t){.asset = B1, .mask = M, .time = 1000};
    apply(&rule, &k_bg_facts);
    drawn();
    const uint32_t a = find(US_GPU_HOST_ALIAS16, s_n0, s_n1);
    const uint32_t now = bind_of(B1, 0, s_n0, s_n1);
    const uint32_t old = bind_of(B2, 0, s_n0, s_n1);
    US_TEST_CHECK(a < now && draws(s_n0, a) == 0u && now < old && old < s_n1);
    US_TEST_CHECK(blend_at(now)->blend.dst == US_GPU_FACTOR_ONE_MINUS_SRC_ALPHA);
    US_TEST_CHECK(blend_at(old)->blend.src == US_GPU_FACTOR_ONE_MINUS_DST_ALPHA &&
                  blend_at(old)->blend.dst == US_GPU_FACTOR_DST_ALPHA);
}

// Ruling LR-83 (INV-MEM-3: the runtime loads what pass 9 counts): a draw reaches the level of the variant chain it
// takes directly (render.md section 10). From a cache that holds nothing, O4 drawn at half its stored scale reads its
// half O5 alone (one block) and draws after one stalled frame; O4 itself (four blocks), the level above, is never read.
static void test_variant_direct(void) {
    start();
    object(0, O4, 100, 100, 0, 0, ONE / 2, US_BLEND_ALPHA);
    const uint64_t held = s_now;
    drawn();
    const us_cache_stats_t st = us_cache_stats();
    US_TEST_CHECK(st.pictures == 1u && st.loading == 0u && st.blocks - st.blocks_free == 1u && st.blocks_held == 1u);
    US_TEST_CHECK(s_now == held + FRAME && bind_of(O5, 0, s_n0, s_n1) < s_n1);
}

// Ruling LR-84 (render.md section 10, Grid): a picture's texels lie where its header anchors its lattice, whatever
// origin a draw gives it. O8, anchored 10 px down (c = 1), drawn with origin zero at (100, 100): its first texel row
// covers picture rows from -6 px, so it lands at y 99.625 (sixteenths: 1594), sampled bilinearly (off the grid).
static void test_anchor(void) {
    start();
    object(0, O8, 100, 100, 0, 0, ONE, US_BLEND_ALPHA);
    drawn();
    const uint32_t b = bind_of(O8, 0, s_n0, s_n1);
    const us_gpu_host_event_t *first = ev(UINT32_MAX);
    const us_gpu_host_event_t *last = ev(UINT32_MAX);
    US_TEST_CHECK(b < s_n1 && strips(b, &first, &last) >= 1u);
    US_TEST_CHECK(first->q.x0 == 100 * SUB && first->q.y0 == 100 * SUB - 6 && ev(b)->tex.linear);
}

// Hard light draws two 8888 terms with no palette (render.md section 2): a T8 picture of two frames is refused (the
// converter stores them 8888, rulings LR-74, LR-87).
static void test_hard_light_t8(void) {
    start();
    object(0, O9, 100, 100, 0, 0, ONE, US_BLEND_HARD_LIGHT);
    us_err_t err = US_OK;
    for (uint32_t k = 0; k < 4u && err == US_OK; k++) {
        US_TEST_CHECK(us_render_frame_begin() == US_OK);
        US_TEST_CHECK(us_scene_advance(&s_scene, s_now) == US_OK);
        err = us_render_draw(&s_scene, &s_text, s_now);
        us_render_frame_end();
        pump();
    }
    US_TEST_CHECK(err == US_E_PACK_ASSET);
}

// Variants (render.md section 10): drawn at half its stored scale an object takes its half variant, at its stored
// scale the picture itself; hard light draws both terms of its picture.
static void test_variants(void) {
    start();
    object(0, O4, 100, 100, 0, 0, ONE / 2, US_BLEND_ALPHA);
    drawn();
    US_TEST_CHECK(bind_of(O5, 0, s_n0, s_n1) < s_n1 && bind_of(O4, 0, s_n0, s_n1) == s_n1);
    US_TEST_CHECK(!ev(bind_of(O5, 0, s_n0, s_n1))->tex.linear);
    object(0, O4, 100, 100, 0, 0, ONE, US_BLEND_ALPHA);
    object(1, O3, 300, 100, 0, 0, ONE, US_BLEND_HARD_LIGHT);
    drawn();
    US_TEST_CHECK(bind_of(O4, 0, s_n0, s_n1) < s_n1 && bind_of(O5, 0, s_n0, s_n1) == s_n1);
    US_TEST_CHECK(bind_of(O3, 0, s_n0, s_n1) < bind_of(O3, 1, s_n0, s_n1) && bind_of(O3, 1, s_n0, s_n1) < s_n1);
}

static void commit_move(uint32_t mode) {
    start();
    background(B2);
    drawn();
    stage_background(B1);
    us_op_t move = {.code = US_OP_COMMIT_MOVE};
    move.u.commit_move = (us_op_commit_move_t){.mode = mode, .time = 1000, .scale = 4u * ONE};
    apply(&move, NULL);
    frame();
    drawn();
}

// The moves (A-17 section 6): a slide draws the new scene shifted left by W - k and SNAP from column k; a
// zoom-through's first half draws no scene, only SNAP magnified.
static void test_moves(void) {
    commit_move(US_MOVE_SLIDE_H);
    us_scene_transition_view_t tr;
    us_scene_transition_view(&s_scene, &tr);
    const int32_t k = (int32_t)(((uint64_t)480u * tr.progress + ONE - 1u) >> 16u);
    const uint32_t sb = snap_bind(s_n0, s_n1);
    const uint32_t right = bind_of(B1, 3, s_n0, s_n1);
    const us_gpu_host_event_t *first = ev(UINT32_MAX);
    const us_gpu_host_event_t *last = ev(UINT32_MAX);
    US_TEST_CHECK(k > 0 && sb < s_n1 && ev(find(US_GPU_HOST_SPRITE, sb, s_n1))->q.x0 == k * SUB);
    US_TEST_CHECK(bind_of(B1, 0, s_n0, s_n1) == s_n1 && right < sb && strips(right, &first, &last) > 0u);
    US_TEST_CHECK(first->q.x0 == 0 && last->q.x1 == (BG_W - 12 - 480 + k) * SUB);
    commit_move(US_MOVE_ZOOM_THROUGH);
    US_TEST_CHECK(snap_bind(s_n0, s_n1) < s_n1 && find(US_GPU_HOST_COPY, s_n0, s_n1) == s_n1);
    for (uint32_t k2 = 0; k2 < 12u; k2++) {
        US_TEST_CHECK(bind_of(B1, k2, s_n0, s_n1) == s_n1);
    }
}

// The zoom-through's turn and second half (render.md section 3.3's table, ruling LR-109): the new scene is drawn
// transformed, each picture from the level its magnified scale takes (O4 drawn at half scale and magnified four times:
// its stored level, not its half O5) with its texels magnified four times about the fixed point; nothing is copied
// into SNAP and SNAP is not drawn.
static void test_zoom_turn(void) {
    start();
    background(B2);
    drawn();
    stage_background(B1);
    object(0, O4, 240, 180, 0, 0, ONE / 2, US_BLEND_ALPHA);
    us_op_t move = {.code = US_OP_COMMIT_MOVE};
    move.u.commit_move =
        (us_op_commit_move_t){.mode = US_MOVE_ZOOM_THROUGH, .time = 1000, .scale = 4u * ONE, .hold = 50};
    apply(&move, NULL);
    us_scene_transition_view_t tr = {.half = 1};
    for (uint32_t n = 0; n < 64u && tr.half == 1u; n++) {
        drawn();
        us_scene_transition_view(&s_scene, &tr);
    }
    US_TEST_CHECK(tr.half == 2u && tr.scale == 4u * ONE);
    US_TEST_CHECK(bind_of(O4, 0, s_n0, s_n1) < s_n1 && bind_of(O5, 0, s_n0, s_n1) == s_n1);
    US_TEST_CHECK(find(US_GPU_HOST_COPY, s_n0, s_n1) == s_n1 && snap_bind(s_n0, s_n1) == s_n1);
    uint32_t b = s_n1;
    for (uint32_t k = 0; k < 12u && b == s_n1; k++) {
        b = bind_of(B1, k, s_n0, s_n1);
    }
    const us_gpu_host_event_t *first = ev(UINT32_MAX);
    const us_gpu_host_event_t *last = ev(UINT32_MAX);
    US_TEST_CHECK(b < s_n1 && strips(b, &first, &last) > 0u);
    const int32_t off = 4 * (first->q.u1 - first->q.u0) - (first->q.x1 - first->q.x0);
    US_TEST_CHECK(first->q.u1 > first->q.u0 && off >= -8 && off <= 8);
}

// The objects' order (render.md section 2, ADR-0043): an outgoing layer beneath every object of its key, objects of
// one key by index, a cross-fade's old picture over its new one (class X); TINT darkens the colour, not the alpha.
static void test_order(void) {
    start();
    object_key(1, O2, 10, 20, 0, 0);
    object_key(2, O4, 200, 20, 0, 0);
    drawn();
    object_key(1, O1, 10, 20, US_OBJ_FLAGS_FADE_OUT_SHOWN, 1000);
    object_key(0, O5, 300, 20, 0, 0);
    drawn();
    drawn(); // the new picture fades in from nothing: drawn from the frame after its op
    const uint32_t out = bind_of(O2, 0, s_n0, s_n1);
    US_TEST_CHECK(out < bind_of(O5, 0, s_n0, s_n1) && bind_of(O5, 0, s_n0, s_n1) < bind_of(O1, 0, s_n0, s_n1));
    US_TEST_CHECK(bind_of(O1, 0, s_n0, s_n1) < bind_of(O4, 0, s_n0, s_n1) && bind_of(O4, 0, s_n0, s_n1) < s_n1);
    start();
    object_key(0, O2, 10, 20, 0, 0);
    drawn();
    object_key(0, O5, 10, 20, US_OBJ_FLAGS_XFADE_SHOWN, 1000);
    us_op_t tint = {.code = US_OP_TINT};
    tint.u.tint = (us_op_tint_t){.target = US_TARGET_SCENE, .level = FULL / 2u};
    apply(&tint, NULL);
    drawn();
    drawn();
    const uint32_t now = bind_of(O5, 0, s_n0, s_n1);
    const uint32_t old = bind_of(O2, 0, s_n0, s_n1);
    US_TEST_CHECK(now < old && old < s_n1);
    uint32_t mod = s_n0;
    for (uint32_t i = s_n0; i < now; i++) {
        mod = ev(i)->kind == US_GPU_HOST_MODULATE ? i : mod;
    }
    US_TEST_CHECK(ev(mod)->kind == US_GPU_HOST_MODULATE && ev(mod)->a == 0xFF808080u);
}

// The first event in [from, to) that makes a surface at `offset` the target, or `to`.
static uint32_t target_of(uint32_t offset, uint32_t from, uint32_t to) {
    for (uint32_t i = from; i < to; i++) {
        if (ev(i)->kind == US_GPU_HOST_TARGET && ev(i)->surface.offset == offset) {
            return i;
        }
    }
    return to;
}

// fx's layers in the scene band's sort order (ADR-0065; spec/bytecode.toml PARTICLES, RAIN: above the objects of an
// equal key): the lights between an object of a lower key and one of a higher, drawn from their picture through the
// blur bands; the rain after them, its I8 mask resident; a full-screen transition draws both into its snapshot and
// deletes them with its batch (render.md section 3.1).
static void test_effects(void) {
    start();
    s_fx_on = true;
    object_key(0, O1, 10, 100, 0, 0);
    object_key(1, O4, 200, 300, 0, 0);
    us_op_t lights = {.code = US_OP_PARTICLES};
    lights.u.particles = (us_op_particles_t){.kind = US_PARTICLES_LIGHTS, .interval = 4, .key = 200, .picture = O2};
    apply(&lights, NULL);
    us_op_t rain = {.code = US_OP_RAIN};
    rain.u.rain =
        (us_op_rain_t){.on = 1, .mask = M, .color = 0x37FFFFFFu, .amount = 10, .stage = 16, .redraw = 50, .key = 250};
    apply(&rain, NULL);
    for (uint32_t i = 0; i < 12u; i++) {
        drawn();
        us_gpu_host_reset(); // between frames: the record kept small, gpu going on
        us_gpu_host_keep(US_VRAM_SNAP_OFFSET, US_VRAM_SNAP_BYTES);
    }
    drawn();
    const uint32_t band = target_of(US_VRAM_BLUR_BAND_B_OFFSET, s_n0, s_n1);
    const uint32_t light = bind_of(O2, 0, s_n0, s_n1);
    const uint32_t streak = find(US_GPU_HOST_FILL, band, s_n1);
    US_TEST_CHECK(bind_of(O1, 0, s_n0, s_n1) < band && band < light && light < bind_of(O4, 0, s_n0, s_n1));
    uint32_t last_band = band;
    for (uint32_t i = band; i < s_n1; i++) {
        last_band =
            ev(i)->kind == US_GPU_HOST_TARGET && ev(i)->surface.offset == US_VRAM_BLUR_BAND_A_OFFSET ? i : last_band;
    }
    uint32_t rain_fill = s_n1;
    for (uint32_t i = last_band; i < s_n1 && rain_fill == s_n1; i++) {
        rain_fill = ev(i)->kind == US_GPU_HOST_FILL && ev(i)->a >> 24u != 0u ? i : s_n1;
    }
    US_TEST_CHECK(streak < s_n1 && rain_fill < bind_of(O4, 0, s_n0, s_n1));
    US_TEST_CHECK(us_gpu_host_self_reads() == 0u && us_gpu_host_stale_reads() == 0u);
    us_op_t fade = {.code = US_OP_COMMIT_FADE};
    fade.u.commit_fade = (us_op_commit_fade_t){.time = 1000, .clear_below = 0x7FFFFFFFu};
    apply(&fade, NULL);
    us_gpu_host_reset();
    us_gpu_host_keep(US_VRAM_SNAP_OFFSET, US_VRAM_SNAP_BYTES);
    frame(); // frame k: the old scene, lights and rain included, into SNAP
    const uint32_t copy = find(US_GPU_HOST_COPY, s_n0, s_n1);
    US_TEST_CHECK(target_of(US_VRAM_BLUR_BAND_B_OFFSET, s_n0, s_n1) < copy && copy < s_n1);
    frame(); // k + 1: the batch deleted them
    US_TEST_CHECK(target_of(US_VRAM_BLUR_BAND_B_OFFSET, s_n0, s_n1) == s_n1);
    s_fx_on = false;
}

// A stop outside a death test names its place before the trap.
static void report_panic(const us_panic_t *p) {
    (void)printf("test_render: stopped at %s:%u (%s)\n", p->file, (unsigned)p->line, us_err_name(p->err));
    (void)fflush(stdout);
}

int main(void) {
    us_panic_set_hook(report_panic);
    if (!us_test_tmpdir(s_dir, sizeof s_dir, "render") || !write_package()) {
        (void)printf("test_render: no synthetic package\n");
        return 1;
    }
    boot();
    us_mem_arena_t fx;
    us_mem_arena_init(&fx, s_fx_region, sizeof s_fx_region);
    US_TEST_CHECK(us_fx_effects_init(&fx) == US_OK);
    test_variant_direct(); // first: the cache holds nothing yet
    test_stall();
    test_newest_done();
    test_parts();
    test_placement();
    test_culling();
    test_blur_shift();
    test_commit();
    test_commit_rule();
    test_bg_rule();
    test_variants();
    test_anchor();
    test_hard_light_t8();
    test_moves();
    test_zoom_turn();
    test_order();
    test_effects();
    return us_test_result("test_render");
}
