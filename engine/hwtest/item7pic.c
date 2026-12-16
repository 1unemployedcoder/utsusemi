// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: formats.toml [pack.index_entry] (a picture's smaller variants at the next ids) and
// [unit.variant] (a unit's diffused variants keyed (asset, step)); analysis note A-4 (the diffusion: one random map
// per 0x351, still at its full level, sections 3.1-3.2; the constant-strength site's strength 256, E4).
// Check 3 item 7's picture questions (check3.md; item7.c asks the sound ones): (d) a rule transition's soft edge with
// the package's grey mask, between two different backgrounds (one per variant chain), its motion measured on screen
// in-program (sense.c hw_motion: the frame sampled across the wipe); (e) the save icon on the save list's entry of the
// program's own save, written first (the list cancelled);
// (f) diffusion: option A (the package's diffused variant of a background, through its unit's variant table, as the
// runtime draws it), B (the warp) and A at half level (drawn as the warp scaled, as the runtime draws a level below
// full), all at the constant-strength site's strength, and the warp's cells at 8, 12 and 16 pixels (ruling LR-41);
// every version's effect checked on screen (the frame changes visibly against the plain picture). The original's
// diffusion is still once its level is full (A-4): the samples show it so, the warp cells too.

#include <stdio.h>
#include <string.h>

#include <pspiofilemgr.h>

#include "dlg/dlg.h"
#include "fx/fx.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "gen/us_ops.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "hw.h"
#include "item7.h"
#include "pack/pack.h"
#include "pad/pad.h"
#include "save/save.h"
#include "scene/scene.h"
#include "sys/sys.h"

#define W              US_VRAM_SCREEN_W
#define H              US_VRAM_SCREEN_H
#define STRIDE         US_VRAM_STRIDE_PX
#define FULL           256u
#define SCAN_MAX       512u                        // picture headers the grey mask's search reads at most
#define WIPE_MS        (hw_smoke() ? 150u : 4000u) // the soft edge's wipe (smoke: ends within its shortened sample)
#define WIPE_CAP_MS    12000u // the wipe's frames are drawn this long at most (the loader may stall its pictures)
#define MOTION         9u     // the wipe's frame sampled at its start, every eighth of it and its end
#define FRAME_SCENE_US 16683u // the scene time a frame drawn whole advances (pkg.c: one vblank at 59.94 Hz)
#define SITE_STRENGTH  256u   // the diffusion's strength at its constant-strength site (A-4 E4)
#define APPLIED_MIN    10u    // per mille of the picture's grid points an effect changes visibly at least

// The answers: 0 clean / fine / the first choice; 1 an artefact / the second choice; 2 the third.
enum { A_CLEAN = 0, A_ARTEFACT = 1, A_THIRD = 2 };

static struct {
    uint32_t bg_a; // two backgrounds of the package and the grey mask of the canvas's size (0: none)
    uint32_t bg_b;
    us_asset_picture_t head_a; // their headers (their source frames place them on the canvas)
    us_asset_picture_t head_b;
    uint32_t mask;
    us_unit_variant_t var; // a background's diffused variant (option A's picture) and its unit (var.asset 0: none)
    uint32_t var_unit;
    us_asset_picture_t var_head;
    bool save_up;
    us_dma_buf_t frame; // a captured frame, 512 x 512 RAM texture
} s;

static const hw_option_t k_edge[] = {{US_PAD_CONFIRM, A_CLEAN, "smooth"},
                                     {US_PAD_CANCEL, A_ARTEFACT, "stripes or steps"}};
static const hw_option_t k_icon[] = {{US_PAD_CONFIRM, A_CLEAN, "picture looks right"},
                                     {US_PAD_CANCEL, A_ARTEFACT, "picture looks wrong"}};
static const hw_option_t k_three[] = {
    {US_PAD_LEFT, A_CLEAN, "the 1st"}, {US_PAD_UP, A_ARTEFACT, "the 2nd"}, {US_PAD_RIGHT, A_THIRD, "the 3rd"}};
static const hw_option_t k_cells[] = {{US_PAD_LEFT, A_CLEAN, "the 1st (small)"},
                                      {US_PAD_UP, A_ARTEFACT, "the 2nd (medium)"},
                                      {US_PAD_RIGHT, A_THIRD, "the 3rd (large)"}};

// Screen pixels a background of header `h` covers.
static uint32_t on_screen(const us_asset_picture_t *h) {
    hw_rect_t r;
    return hw_scene_bg_rect(h, &r);
}

// A background for the picture questions other than `after` (8888 or T8, among the first 64 ids, one per variant
// chain: a chain's smaller levels are the same picture), the first that fills the screen, else the one that covers
// most of it (a test package's are small), into *out; 0 when none shows.
static uint32_t pick_bg(uint32_t after, us_asset_picture_t *out) {
    uint32_t best = 0;
    uint32_t most = 0;
    for (uint32_t i = 0; i < us_pack_count(US_ASSET_CLASS_BG) && i < 64u && most < W * H;
         i += hw_pic_step(US_PACK_ID(US_ASSET_CLASS_BG, i))) {
        const uint32_t id = US_PACK_ID(US_ASSET_CLASS_BG, i);
        us_asset_picture_t h;
        if (id != after && hw_pic_head(id, &h) && (h.format == 0u || h.format == 1u) &&
            (on_screen(&h) > most || best == 0u)) {
            best = id;
            most = on_screen(&h);
            *out = h;
        }
    }
    return best;
}

// A diffused variant of a background in the units' variant tables (render.md section 8.1: option A's pictures, which
// the converter renders at the sites that keep option A) into s.var, its unit into s.var_unit.
static void find_variant(void) {
    for (uint32_t u = 0; u < hw_pkg_units() && s.var.asset == 0u; u++) {
        const uint8_t *block = NULL;
        uint32_t bytes = 0;
        uint32_t n = 0;
        const uint8_t *v = hw_pkg_unit(u, &block, &bytes) ? hw_pkg_unit_variants(block, bytes, &n) : NULL;
        for (uint32_t i = 0; i < n && s.var.asset == 0u; i++) {
            us_unit_variant_t e;
            us_unit_variant_read(v + (size_t)i * sizeof(us_unit_variant_t), &e);
            if (US_PACK_CLASS(e.asset) == US_ASSET_CLASS_BG && hw_pic_head(e.asset, &s.var_head)) {
                s.var = e;
                s.var_unit = u;
            }
        }
    }
}

void hw_item7_find_pictures(void) {
    s.bg_a = pick_bg(0u, &s.head_a);
    s.bg_b = s.bg_a != 0u ? pick_bg(s.bg_a, &s.head_b) : 0u;
    s.mask = hw_pkg_canvas_mask(SCAN_MAX);
    find_variant();
    char v[64];
    (void)snprintf(v, sizeof v, "0x%08lx 0x%08lx (levels %lu %lu), mask 0x%08lx", (unsigned long)s.bg_a,
                   (unsigned long)s.bg_b, (unsigned long)hw_pic_levels(s.bg_a), (unsigned long)hw_pic_levels(s.bg_b),
                   (unsigned long)s.mask);
    hw_put("c3.item7.pictures", v);
    if (s.var.asset != 0u) {
        (void)snprintf(v, sizeof v, "0x%08lx step %lu (unit %lu)", (unsigned long)s.var.asset,
                       (unsigned long)s.var.step, (unsigned long)s.var_unit);
    }
    hw_put("c3.item7.variant", s.var.asset != 0u ? v : "none: the package has no diffused variant of a background");
}

// ---- (d) the rule transition's soft edge, (f) diffusion ------------------------------------------------------

static void show_frames(uint32_t ms) {
    const uint64_t t0 = hw_now_us();
    while (hw_now_us() - t0 < (uint64_t)(hw_smoke() ? ms / 20u : ms) * 1000u) {
        (void)hw_scene_frame(false);
    }
    us_gpu_drain();
}

// Version `v` (0: the only one) of picture sample `q` as the owner sees it: frame `px` against background `h`'s place.
static void eye(const hw_question_t *q, uint32_t v, const us_asset_picture_t *h, const uint32_t *px) {
    char k[64];
    (void)snprintf(k, sizeof k, v == 0u ? "%s" : "%s.v%lu", q->key, (unsigned long)v);
    hw_rect_t r;
    (void)hw_scene_bg_rect(h, &r);
    (void)hw_eye(k, px, &r);
}

// A fresh scene showing background `id`, drawn whole once: false (with `key` recorded) when it does not draw.
static bool scene_on(uint32_t id, const char *key) {
    hw_scene_reset();
    if (hw_scene_background(id) && hw_scene_drawn()) {
        return true;
    }
    hw_skip(key, "the background did not draw");
    return false;
}

// The wipe of version `v` from the frame shown now, background `from`'s, to background `to`, its frames drawn for the
// sample's time and at least until the wipe's end (within WIPE_CAP_MS), the frame sampled on the grid at MOTION evenly
// spaced times of the wipe's scene time (from its first frame to its end): the motion the owner sees where both
// pictures lie (hw_motion; the whole screen for the package's full-screen backgrounds), and the stalled frames.
static bool wipe(const hw_question_t *q, uint32_t v, const us_asset_picture_t *from, uint32_t to,
                 const us_asset_picture_t *to_head) {
    char k[64];
    const uint32_t mark = hw_mark();
    uint32_t *grid = hw_take((MOTION + 1u) * HW_GRID_N * 4u).ptr; // the frame before, then the samples
    hw_grid(hw_scene_px(), grid);
    us_op_t op = {.code = US_OP_BG_RULE};
    const uint32_t ms = hw_seed("c3.item7.d.cut", 0u) != 0u ? 0u : WIPE_MS; // 1: no time, a cut (the smoke's seed)
    // the game's ramp (A-17 section 5.3: every rule site passes softness 0, each pixel's weight rising once over half
    // the wipe); a seed of 9 .. 15 takes a banded ramp, whose weights rise and fall before their last rise, so points
    // go back to the old picture (the fifth PSP run passed 15: the owner saw the old one flicker past 60-70 %)
    const uint32_t soft = hw_seed("c3.item7.d.soft", 0u);
    op.u.bg_rule = (us_op_bg_rule_t){
        .asset = to, .mask = s.mask, .time = ms, .soft = soft < US_FX_SOFT_MAX ? soft : US_FX_SOFT_MAX};
    // its facts place it as the runtime does; without them (seed 0: the smoke's) its corner lands at the centre
    const bool facts = hw_seed("c3.item7.d.facts", 1u) != 0u;
    const uint64_t t0 = hw_scene_now();
    if (!(facts ? hw_scene_bg_op(&op, to) : hw_scene_op(&op))) {
        hw_release(mark);
        return false;
    }
    const uint64_t wall0 = hw_now_us();
    const uint64_t show_us = (uint64_t)(hw_smoke() ? 4500u / 20u : 4500u) * 1000u;
    uint32_t taken = 0;
    uint32_t stalled = 0;
    while (hw_now_us() - wall0 < (uint64_t)WIPE_CAP_MS * 1000u && (taken < MOTION || hw_now_us() - wall0 < show_us)) {
        (void)hw_scene_frame(true);
        stalled += hw_scene_stalled() ? 1u : 0u;
        // the frame just drawn shows scene time now - one frame: sample i falls due at i / (MOTION - 1) of the wipe
        const uint64_t shown = hw_scene_now() - FRAME_SCENE_US - t0;
        if (!hw_scene_stalled() && taken < MOTION && shown * (MOTION - 1u) >= (uint64_t)taken * WIPE_MS * 1000u) {
            hw_grid(hw_scene_px(), grid + (1u + taken) * HW_GRID_N);
            taken++;
        }
    }
    us_gpu_drain();
    (void)snprintf(k, sizeof k, "%s.v%lu", q->key, (unsigned long)v);
    hw_rect_t a;
    hw_rect_t b;
    (void)hw_scene_bg_rect(from, &a);
    (void)hw_scene_bg_rect(to_head, &b);
    const hw_rect_t both = {a.x0 > b.x0 ? a.x0 : b.x0, a.y0 > b.y0 ? a.y0 : b.y0, a.x1 < b.x1 ? a.x1 : b.x1,
                            a.y1 < b.y1 ? a.y1 : b.y1};
    uint32_t shares[MOTION] = {0};
    uint32_t differ = 0;
    uint32_t points = 0;
    const uint32_t *last = grid + (taken > 0u ? taken : 1u) * HW_GRID_N;
    for (uint32_t i = 0; i < taken; i++) {
        shares[i] = hw_grid_share(grid, last, grid + (1u + i) * HW_GRID_N, &both, &differ, &points);
    }
    (void)hw_grid_share(grid, last, last, &both, &differ, &points);
    uint32_t back = 0;
    for (uint32_t i = 1; i < taken; i++) {
        back += hw_grid_back(grid, last, grid + i * HW_GRID_N, grid + (1u + i) * HW_GRID_N, &both);
    }
    char kk[80];
    (void)snprintf(kk, sizeof kk, "%s.stalled_frames", k);
    hw_put_u(kk, stalled);
    (void)hw_motion(k, shares, MOTION, differ, points, back, taken == MOTION);
    hw_release(mark);
    return true;
}

static bool play_edge(const hw_question_t *q) {
    if (!scene_on(s.bg_a, "c3.item7.d")) {
        return false;
    }
    for (uint32_t round = 0; round < 2u; round++) {
        const bool forth = round == 0u;
        if (!wipe(q, round + 1u, forth ? &s.head_a : &s.head_b, forth ? s.bg_b : s.bg_a,
                  forth ? &s.head_b : &s.head_a)) {
            break;
        }
        eye(q, round + 1u, round == 0u ? &s.head_b : &s.head_a, hw_screen_px()); // the wipe ended on it
    }
    return true;
}

bool hw_item7_part_d(void) {
    if (s.bg_a == 0u || s.bg_b == 0u || s.mask == 0u) {
        hw_skip("c3.item7.d", "the package lacks two backgrounds or a grey mask of the canvas's size");
        return false;
    }
    static const hw_question_t q = {"c3.item7.d.banding",
                                    "SOFT EDGE (d)",
                                    "A new picture wipes over the old one behind a soft, blurred edge, twice. Good: a "
                                    "smooth soft edge. Bad: visible stripes or steps in it.",
                                    HW_WATCH,
                                    9u,
                                    play_edge,
                                    k_edge,
                                    2u};
    hw_stage("item7 d soft edge");
    return hw_item7_ask(&q) == A_ARTEFACT;
}

// Version `v`'s effect checked against the plain picture: `key`.v<v>.changed_permille, the grid points of the
// picture's place the frame on screen shows visibly changed (seed.txt may replace it), and the verdict `.applied`.
static void applied(const hw_question_t *q, uint32_t v, const uint32_t *plain, const us_asset_picture_t *h) {
    char k[80];
    const uint32_t mark = hw_mark();
    uint32_t *now = hw_take(HW_GRID_N * 4u).ptr;
    hw_grid(hw_screen_px(), now);
    hw_rect_t r;
    (void)hw_scene_bg_rect(h, &r);
    (void)snprintf(k, sizeof k, "%s.v%lu.changed_permille", q->key, (unsigned long)v);
    const uint32_t m = hw_measure(k, hw_grid_changed(plain, now, &r));
    (void)snprintf(k, sizeof k, "%s.v%lu.applied", q->key, (unsigned long)v);
    hw_verdict(k, m >= APPLIED_MIN, "the effect did not visibly change the picture");
    hw_release(mark);
}

// The diffusion's three versions on the background that has a diffused variant (s.var), each from its plain frame:
// A at full level through its unit's variant table (render draws the variant), B the warp, A at half level (render
// draws the warp scaled), at the constant-strength site's strength.
static bool play_diffusion(const hw_question_t *q) {
    static const uint32_t k_level[3] = {FULL, FULL, FULL / 2u};
    const uint32_t mark = hw_mark();
    uint32_t *plain = hw_take(HW_GRID_N * 4u).ptr;
    const uint8_t *block = NULL;
    uint32_t bytes = 0;
    bool ok = hw_pkg_unit(s.var_unit, &block, &bytes);
    for (uint32_t v = 0; v < 3u && ok; v++) {
        hw_step_page(q, v + 1u, 3u);
        ok = scene_on(s.var.asset, "c3.item7.f.diffusion") && us_scene_unit(hw_scene(), block, bytes) == US_OK;
        if (ok) {
            hw_grid(hw_screen_px(), plain);
            us_op_t op = {.code = US_OP_DIFFUSE};
            op.u.diffuse = (us_op_diffuse_t){.step = s.var.step,
                                             .level = k_level[v],
                                             .strength = SITE_STRENGTH,
                                             .flags = v == 1u ? (uint32_t)US_DIFFUSE_FLAGS_WARP : 0u};
            ok = hw_scene_op(&op);
        }
        if (ok) {
            show_frames(4000u);
            eye(q, v + 1u, &s.var_head, hw_screen_px());
            applied(q, v + 1u, plain, &s.var_head);
        }
    }
    hw_release(mark);
    return true;
}

// Draws the captured frame and warps it with cells of s_cell pixels at strength s_strength.
static uint32_t s_cell;
static uint32_t s_strength;
static void draw_warp(void *arg) {
    (void)arg;
    const us_gpu_tex_t t = {.ram = &s.frame, .stride_px = STRIDE, .log2_w = 9u, .log2_h = 9u};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    const us_gpu_rect_t r = {0, 0, (int16_t)W, (int16_t)H};
    us_gpu_sprite(&r, &r);
    const us_fx_warp_t w = {.strength = s_strength,
                            .level = US_FX_LEVEL_FULL,
                            .scale = 65536u,
                            .cell_px = s_cell,
                            .ox = 0,
                            .oy = -hw_scene_camera_y()};
    us_fx_warp(&w);
}

static const uint32_t k_cells_px[3] = {8u, 12u, 16u};

// The background captured into a RAM texture (s.frame, taken by part_f), warped with cells of 8, 12 and 16 pixels.
static bool play_cells(const hw_question_t *q) {
    if (!scene_on(s.bg_a, "c3.item7.f.cells")) {
        return false;
    }
    const uint32_t *fb = hw_scene_px();
    uint32_t *px = s.frame.ptr;
    for (uint32_t y = 0; y < H; y++) {
        memcpy(&px[y * STRIDE], &fb[y * STRIDE], W * 4u);
    }
    us_sys_dma_to_device(&s.frame, 0, s.frame.bytes);
    const uint32_t mark = hw_mark();
    uint32_t *plain = hw_take(HW_GRID_N * 4u).ptr;
    hw_grid(fb, plain);
    // the site's strength; seed 0 (the smoke's): none, the warp draws nothing
    s_strength = hw_seed("c3.item7.f.cells_strength", SITE_STRENGTH);
    for (uint32_t v = 0; v < 3u; v++) {
        hw_step_page(q, v + 1u, 3u);
        s_cell = k_cells_px[v];
        const uint64_t t0 = hw_now_us();
        while (hw_now_us() - t0 < (uint64_t)(hw_smoke() ? 200u : 4000u) * 1000u) {
            (void)hw_ge_us(draw_warp, NULL);
        }
        eye(q, v + 1u, &s.head_a, hw_screen_px());
        applied(q, v + 1u, plain, &s.head_a);
    }
    hw_release(mark);
    return true;
}

void hw_item7_part_f(void) {
    if (s.bg_a == 0u) {
        hw_skip("c3.item7.f", "the package has no background");
        return;
    }
    static const char *const k_names[3] = {"A (variants)", "B (warp)", "A at half level"};
    static const hw_question_t diffusion = {"c3.item7.f.diffusion",
                                            "DIFFUSION (f)",
                                            "The same picture with a grainy scatter, three versions, 4 s each. It "
                                            "stands still, as in the game. Pick the one that looks best to you.",
                                            HW_WATCH,
                                            12u,
                                            play_diffusion,
                                            k_three,
                                            3u};
    if (s.var.asset == 0u) {
        hw_skip("c3.item7.f.diffusion", "the package has no diffused variant of a background (option A's pictures, "
                                        "render.md section 8.1): B has nothing to be compared with");
    } else {
        hw_stage("item7 f diffusion");
        const uint32_t d = hw_item7_ask(&diffusion);
        hw_put("c3.item7.f.diffusion.choice", d < 3u ? k_names[d] : "unanswered");
    }
    static const hw_question_t cells = {"c3.item7.f.cells",
                                        "WARP CELLS (f)",
                                        "The picture broken into small shifted squares, three square sizes from "
                                        "small to large, 4 s each. It stands still, as in the game. Pick the one "
                                        "that looks best to you.",
                                        HW_WATCH,
                                        12u,
                                        play_cells,
                                        k_cells,
                                        3u};
    const uint32_t mark = hw_mark();
    s.frame = hw_take(STRIDE * 512u * 4u);
    hw_stage("item7 f warp cells");
    const uint32_t c = hw_item7_ask(&cells);
    hw_put_u("c3.item7.f.cells_px", c < 3u ? k_cells_px[c] : 0u);
    hw_release(mark);
}

// ---- (e) the save icon -----------------------------------------------------------------------------------

// The save the question opens: the program's own game and slot (never the game's own saves, which a list of the
// game's slots shows beside it: the owner could not tell which was the new one, ruling LR-169), a list of that one.
#define ICON_GAME "UTSC30000"
#define ICON_SLOT "C3ICON"
#define ICON_DIR  "ms0:/PSP/SAVEDATA/" ICON_GAME ICON_SLOT
// The icon's own check: at most this share (per mille) of its pixels the page's colour, at least this spread of grey.
#define ICON_PAGE_MAX   500u
#define ICON_SPREAD_MIN 24u

// The icon's rows from the scene's frame (sampled), or (seed c3.item7.e.from_page=1) from the frame on screen, the
// page: what the first PSP runs' icon showed, a dark page with its green title. Then its check: not mostly the page's
// colour and not one flat colour (a blank or white tile).
static bool icon_rows(const hw_question_t *q) {
    if (!s.save_up) {
        us_mem_arena_t arena;
        void *mem = NULL;
        if (us_sys_mem_alloc(US_BUDGET_SAVE_BYTES, &mem) != US_OK) {
            hw_skip("c3.item7.e", "no memory left for save's buffers");
            return false;
        }
        us_mem_arena_init(&arena, mem, US_BUDGET_SAVE_BYTES);
        s.save_up = us_save_init(&arena) == US_OK;
    }
    if (!s.save_up || !scene_on(s.bg_a, "c3.item7.e")) {
        hw_skip("c3.item7.e", "save did not start or the background did not draw");
        return false;
    }
    const uint32_t *fb = hw_scene_px(); // the icon: the scene's frame scaled down by sampling
    eye(q, 0u, &s.head_a, fb);
    if (hw_seed("c3.item7.e.from_page", 0u) != 0u) {
        hw_sample_page(q);
        fb = hw_screen_px();
    }
    const uint32_t bg = HW_PAGE_BG;
    uint32_t page = 0;
    uint32_t lo = 255;
    uint32_t hi = 0;
    for (uint32_t y = 0; y < US_SAVE_ICON_H; y++) {
        uint8_t *row = us_save_icon_row(y);
        for (uint32_t x = 0; x < US_SAVE_ICON_W; x++) {
            const uint32_t c = fb[(y * H / US_SAVE_ICON_H) * STRIDE + x * W / US_SAVE_ICON_W];
            bool near = true;
            uint32_t grey = 0;
            for (uint32_t ch = 0; ch < 3u; ch++) {
                const uint32_t v = (c >> (8u * ch)) & 0xFFu;
                const uint32_t b = (bg >> (8u * ch)) & 0xFFu;
                near = near && (v > b ? v - b : b - v) <= 12u;
                grey += v;
                row[3u * x + ch] = (uint8_t)v;
            }
            page += near ? 1u : 0u;
            lo = grey / 3u < lo ? grey / 3u : lo;
            hi = grey / 3u > hi ? grey / 3u : hi;
        }
    }
    const uint32_t share = page * 1000u / (US_SAVE_ICON_W * US_SAVE_ICON_H);
    hw_put_u("c3.item7.e.icon_rows.page_permille", share);
    hw_put_u("c3.item7.e.icon_rows.spread", hi - lo);
    const bool ok = share <= ICON_PAGE_MAX && hi - lo >= ICON_SPREAD_MIN;
    hw_verdict("c3.item7.e.icon_rows", ok,
               ok ? NULL : "the icon is the page's colour or one flat colour, not the scene");
    return ok;
}

// The program's own earlier save of the question removed (its files and its folder; only its own name), so the entry
// the list shows is the one written now.
static void icon_save_remove(void) {
    static const char *const k_files[] = {"PARAM.SFO", "ICON0.PNG", "DATA.BIN"};
    uint32_t removed = 0;
    for (uint32_t i = 0; i < 3u; i++) {
        char path[96];
        (void)snprintf(path, sizeof path, "%s/%s", ICON_DIR, k_files[i]);
        removed += remove(path) == 0 ? 1u : 0u;
    }
    removed += sceIoRmdir(ICON_DIR) >= 0 ? 1u : 0u;
    hw_put_u("c3.item7.e.removed", removed);
}

// The entry's name as the list shows it: the subtitle with today's date from the results file's name.
static void icon_subtitle(char *out, size_t bytes) {
    const char *r = hw_result_name(); // check3_<yyyymmdd>_<hhmmss>.txt
    const char *d = strchr(r, '_');
    (void)snprintf(out, bytes, "icon test %.4s-%.2s-%.2s", d != NULL ? d + 1 : "????", d != NULL ? d + 5 : "??",
                   d != NULL ? d + 7 : "??");
}

// The savedata utility run with the question's save (`mode`: its autosave or its list of that one slot, with the
// scene's icon), the page drawn under it: its outcome.
static us_err_t icon_dialog(us_dlg_mode_t mode, const char *subtitle) {
    static const char *const k_slots[] = {ICON_SLOT};
    static uint8_t k_data[64];
    uint32_t png_bytes = 0;
    const uint8_t *png = us_save_icon_png(&png_bytes);
    const us_dlg_save_t req = {.mode = mode,
                               .game = ICON_GAME,
                               .name = ICON_SLOT,
                               .slots = k_slots,
                               .slot_count = 1u,
                               .data = k_data,
                               .data_bytes = sizeof k_data,
                               .title = "Utsusemi Check 3",
                               .subtitle = subtitle,
                               .detail = "safe to delete",
                               .icon = png,
                               .icon_bytes = png_bytes};
    us_dlg_save_start(&req);
    us_dlg_result_t res;
    memset(&res, 0, sizeof res);
    bool running = true;
    while (running) {
        us_gpu_frame_begin();
        hw_page_draw();
        us_gpu_frame_end();
        us_gpu_drain();
        running = us_dlg_update(&res);
        hw_tick();
    }
    return res.err;
}

// The question's own save written as the list will show it: the earlier one removed, then written anew with the
// scene's icon by the utility's autosave (no dialog), and its ICON0 read back against the icon made. The list then
// opens on that entry: with no save of its name it showed only its new-data entry, a white tile (the owner's Check 3
// run of 2026-12-12, item 7 (e)). Seed c3.item7.e.no_write=1 removes it only, as that run did.
static bool icon_entry(const char *subtitle) {
    icon_save_remove();
    if (hw_seed("c3.item7.e.no_write", 0u) == 0u) {
        hw_put("c3.item7.e.written", us_err_name(icon_dialog(US_DLG_AUTOSAVE, subtitle)));
    }
    uint32_t png_bytes = 0;
    const uint8_t *png = us_save_icon_png(&png_bytes);
    static uint8_t got[US_BUDGET_SAVE_ICON0_BYTES + 1u];
    uint32_t n = 0;
    FILE *f = fopen(ICON_DIR "/ICON0.PNG", "rb");
    if (f != NULL) {
        n = (uint32_t)fread(got, 1, sizeof got, f);
        (void)fclose(f);
    }
    const bool ok = png != NULL && n == png_bytes && memcmp(got, png, n) == 0;
    hw_put_u("c3.item7.e.entry_icon_bytes", n);
    hw_verdict("c3.item7.e.entry_icon", ok, ok ? NULL : "the entry the list opens on has not the scene's icon");
    return ok;
}

static bool play_icon(const hw_question_t *q) {
    if (!icon_rows(q)) {
        return false;
    }
    static char subtitle[32];
    icon_subtitle(subtitle, sizeof subtitle);
    (void)icon_entry(subtitle);
    char para[256];
    (void)snprintf(para, sizeof para,
                   "One save in the list: Utsusemi Check 3, %s. Its small picture should be a "
                   "scene: not a dark page, not a white tile. Close the list with %s.",
                   subtitle, hw_cancel_name());
    hw_page_para(HW_TONE_TURN, "LOOK: SAVE ICON (e)", para, NULL, 0, "");
    hw_stage("item7 save list");
    hw_put("c3.item7.e.outcome", us_err_name(icon_dialog(US_DLG_LISTSAVE, subtitle)));
    hw_put("c3.item7.e.entry", subtitle);
    return true;
}

bool hw_item7_part_e(void) {
    if (s.bg_a == 0u) {
        hw_skip("c3.item7.e", "the package has no background for the icon");
        return false;
    }
    static const hw_question_t q = {"c3.item7.e.icon",
                                    "SAVE ICON (e)",
                                    "A save list opens with one entry, the program's own: look at its small picture. "
                                    "Good: a small, clear copy of a scene. Bad: a dark page, a white tile, cut off, "
                                    "squashed or wrong colours.",
                                    HW_DIALOG,
                                    0u,
                                    play_icon,
                                    k_icon,
                                    2u};
    if (hw_smoke()) {       // the icon is made and checked; the list takes the PSP's own buttons, not a script
        hw_sample_page(&q); // a page of its own over the scene's reads (no read under an answered page)
        if (icon_rows(&q)) {
            char subtitle[32];
            icon_subtitle(subtitle, sizeof subtitle);
            (void)icon_entry(subtitle); // the write takes no button: the list is the owner's
        }
        hw_skip("c3.item7.e.icon", "smoke mode (the save list takes the PSP's own buttons, not a script)");
        return false;
    }
    hw_stage("item7 e save icon");
    return hw_item7_ask(&q) == A_ARTEFACT;
}
