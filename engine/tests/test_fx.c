// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module fx over the host GE recorder (gpu/host/gpu_host.h): what each pass emits (targets,
// textures and their origins, palettes and their entries, blends, strips and sample positions), that each
// leaves gpu's base draw state, that no pass samples the buffer it renders into but branch A of the colour
// filter (INV-GPU-7), that no pass reads VRAM a later frame would need (INV-GPU-8), and misuse in child
// processes. The blur's are test_fx_blur.c. The pixels are the PPSSPP smoke's (tests/psp/fx) and T-HW-REG's, but a
// rule wipe's screen colours on Check 3 item 7 (d)'s grid, from the ramp palettes through the GE's blend product.

#include "gen/us_formats.h"
#include "us_test_fx.h"

static US_ALIGNED(64) uint8_t s_ram[65536];

// ---- pass 1: the rule alpha ------------------------------------------------------------------------

// The ramp palette of the first palette event at or after `from` (a static zero palette when there is none, so a
// missing event fails the checks, not the program).
static const uint16_t *ramp_palette(uint32_t from) {
    static const uint16_t none[256];
    const uint32_t c = find(US_GPU_HOST_CLUT, from);
    const uint16_t *p = c == UINT32_MAX ? NULL : ev(c)->ptr;
    return p == NULL ? none : p;
}

static us_gpu_tex_t mask_tile(void) {
    static us_dma_buf_t buf;
    buf = (us_dma_buf_t){.ptr = s_ram, .bytes = sizeof s_ram};
    return (us_gpu_tex_t){
        .ram = &buf, .stride_px = 256u, .log2_w = 8u, .log2_h = 8u, .format = US_GPU_FORMAT_T8, .swizzled = true};
}

// A-17 section 5.2's closed form at softness 0, written apart from fx's general one: the new picture's weight in
// 1/128 for mask level m at progress p.
static uint32_t ramp_s0(uint32_t m, uint32_t p) {
    const int32_t w = (int32_t)p - 1 - (int32_t)(m / 2u);
    return (uint32_t)(w < 0 ? 0 : (w > 128 ? 128 : w));
}

// A palette entry of the ramp: the weight x / 256 as the factor x - 1 in the high byte (fx.h).
static uint16_t ramp_entry(uint32_t x) {
    return (uint16_t)((x == 0u ? 0u : x - 1u) << 8u);
}

// The ramp palette (5650, high byte the alpha), the alias target, the tile's columns doubled in strips of 64
// alias pixels, then the back buffer's 8888 view again (ADR-0011). At softness 0 every entry is A-17 section 5.2's
// weight.
static void test_rule_alpha(void) {
    const uint32_t from = frame_start();
    us_fx_rule_alpha_begin(128u, 0u);
    const uint32_t c = find(US_GPU_HOST_CLUT, from);
    US_TEST_CHECK(c != UINT32_MAX && ev(c)->a == (uint32_t)US_GPU_CLUT_5650 && ev(c)->b == 0u);
    const uint16_t *pal = ramp_palette(from);
    bool a17 = true;
    for (uint32_t m = 0; m < 256u; m++) {
        a17 = a17 && pal[m] == ramp_entry(2u * ramp_s0(m, 128u));
    }
    US_TEST_CHECK(a17);
    const uint32_t a = find(US_GPU_HOST_ALIAS16, from);
    US_TEST_CHECK(a != UINT32_MAX && ev(a)->surface.offset == us_gpu_back_buffer().offset);
    const us_gpu_tex_t tile = mask_tile();
    const us_gpu_quad_t q = {
        .x0 = 0, .y0 = 0, .x1 = 254 * SUB, .y1 = 254 * SUB, .u0 = SUB, .v0 = SUB, .u1 = 255 * SUB, .v1 = 255 * SUB};
    const uint32_t d = ev_count();
    us_fx_rule_alpha_draw(&tile, US_GPU_ORIGIN_RAM, &q);
    US_TEST_CHECK(count(US_GPU_HOST_SPRITE, d) == 8u); // 508 alias pixels in strips of 64
    const uint32_t s = find(US_GPU_HOST_SPRITE, d);
    US_TEST_CHECK(ev(s)->q.x0 == 0 && ev(s)->q.x1 == 64 * SUB && ev(s)->q.u0 == SUB && ev(s)->q.u1 == 33 * SUB);
    US_TEST_CHECK(ev(last(US_GPU_HOST_SPRITE, d))->q.x1 == 508 * SUB);
    us_fx_rule_alpha_end();
    US_TEST_CHECK(base_state_after(from));
    US_TEST_CHECK(us_gpu_host_self_reads() == 0u);
    frame_finish();
}

// The ramp palette at progress p and softness soft.
static const uint16_t *ramp_at(uint32_t p, uint32_t soft) {
    static uint16_t s_pal[256];
    const uint32_t from = frame_start();
    us_fx_rule_alpha_begin(p, soft);
    const uint16_t *pal = ramp_palette(from);
    for (uint32_t m = 0; m < 256u; m++) {
        s_pal[m] = pal[m];
    }
    us_fx_rule_alpha_end();
    frame_finish();
    return s_pal;
}

// A-17 section 5.3: progress 0 is the old scene and 256 the new one at every level and softness; at softness 0 a
// level m = 0 starts at 2 and ends at 129, 255 starts at 129 and ends at 256 (the lowest bit of the mask idle).
static void test_ramp_ends(void) {
    for (uint32_t soft = 0; soft <= US_FX_SOFT_MAX; soft++) {
        const uint16_t *p0 = ramp_at(0u, soft);
        bool old = true;
        for (uint32_t m = 0; m < 256u; m++) {
            old = old && p0[m] == 0u;
        }
        const uint16_t *p1 = ramp_at(US_FX_LEVEL_FULL, soft);
        bool all = true;
        for (uint32_t m = 0; m < 256u; m++) {
            all = all && p1[m] == 0xFF00u;
        }
        US_TEST_CHECK(old && all);
    }
    US_TEST_CHECK(ramp_at(1u, 0u)[0] == 0u && ramp_at(2u, 0u)[0] == ramp_entry(2u));
    US_TEST_CHECK(ramp_at(128u, 0u)[0] != 0xFF00u && ramp_at(129u, 0u)[0] == 0xFF00u);
    US_TEST_CHECK(ramp_at(128u, 0u)[255] == 0u && ramp_at(129u, 0u)[255] == ramp_entry(2u));
    US_TEST_CHECK(ramp_at(255u, 0u)[255] != 0xFF00u && ramp_at(129u, 0u)[254] == ramp_entry(2u));
}

// A threshold ramp (softness 0 .. 7) rises with progress and falls with the level, and a level mixes for at most
// 256 / (2^soft + 1) progress steps (A-17 section 5.3): softness 7 is a hard edge.
static void check_threshold_ramp(uint32_t soft) {
    static uint16_t prev[256]; // too large for one stack frame with the tests inlined beside it (main thread)
    static uint32_t mixing[256];
    for (uint32_t m = 0; m < 256u; m++) {
        prev[m] = 0;
        mixing[m] = 0;
    }
    bool shape = true;
    for (uint32_t p = 0; p <= US_FX_LEVEL_FULL; p++) {
        const uint16_t *pal = ramp_at(p, soft);
        for (uint32_t m = 0; m < 256u; m++) {
            shape = shape && pal[m] >= prev[m] && (pal[m] & 0xFFu) == 0u && (m == 0u || pal[m] <= pal[m - 1u]);
            mixing[m] += pal[m] != 0u && pal[m] != 0xFF00u ? 1u : 0u;
            prev[m] = pal[m];
        }
    }
    const uint32_t span = 256u / ((1u << soft) + 1u) + 1u;
    uint32_t longest = 0;
    for (uint32_t m = 0; m < 256u; m++) {
        longest = mixing[m] > longest ? mixing[m] : longest;
    }
    US_TEST_CHECK(shape && longest <= span && (soft != 7u || mixing[128] <= 2u));
}

// The threshold ramps; softness 8 is softness 0's ramp at 1/256 (2p - 1 - m); softness 9 bands (one fall before the
// last rise: index 100 is 256 - (300 - 256) = 212).
static void test_ramp_soft(void) {
    for (uint32_t soft = 0; soft <= 7u; soft++) {
        check_threshold_ramp(soft);
    }
    const uint16_t *k0 = ramp_at(60u, 8u);
    US_TEST_CHECK(k0[19] == ramp_entry(100u) && k0[118] == ramp_entry(1u) && k0[119] == 0u);
    US_TEST_CHECK(ramp_at(60u, 9u)[19] == ramp_entry(212u));
}

// ---- a background wipe as the screen shows it, on Check 3 item 7 (d)'s grid -------------------------------------

// The grid points of item 7 (d)'s motion check (engine/hwtest/sense.c: every 8th pixel of every 8th row) and its
// threshold of a visible difference (the channels' absolute differences summed).
#define WIPE_POINTS  (60u * 34u)
#define WIPE_VISIBLE 48u

// A synthetic grid point: the old and the new picture's colour and the mask level under it.
typedef struct wipe_point_t {
    uint32_t old;
    uint32_t now;
    uint32_t level;
} wipe_point_t;

static uint32_t wipe_xs(uint32_t *state) {
    uint32_t x = *state;
    x ^= x << 13u;
    x ^= x >> 17u;
    x ^= x << 5u;
    *state = x;
    return x;
}

static uint32_t wipe_dist(uint32_t a, uint32_t b) {
    uint32_t d = 0;
    for (uint32_t k = 0; k < 24u; k += 8u) {
        const uint32_t x = (a >> k) & 0xFFu;
        const uint32_t y = (b >> k) & 0xFFu;
        d += x > y ? x - y : y - x;
    }
    return d;
}

// A colour byte times a factor byte as the GE blends (provenance.md PF-13; the PSP confirmed it on every pixel).
static uint32_t ge_mul(uint32_t c, uint32_t f) {
    return ((2u * c + 1u) * (2u * f + 1u)) >> 10u;
}

// The screen colour of point `pt` under the ramp palette `pal` (render.md section 3.3 pass 3, BG_RULE): the old
// picture through ONE_MINUS_DST_ALPHA over the new one at DST_ALPHA, the alpha pass 1 wrote from the palette.
static uint32_t wipe_shown(const wipe_point_t *pt, const uint16_t *pal) {
    const uint32_t a = (uint32_t)pal[pt->level] >> 8u;
    uint32_t c = 0;
    for (uint32_t k = 0; k < 24u; k += 8u) {
        const uint32_t v = ge_mul((pt->old >> k) & 0xFFu, 255u - a) + ge_mul((pt->now >> k) & 0xFFu, a);
        c |= (v > 255u ? 255u : v) << k;
    }
    return c;
}

// A-17 section 5.2's mix at softness 0, written apart from fx: each byte old + floor((new - old) w / 128).
static uint32_t wipe_exact(const wipe_point_t *pt, uint32_t p) {
    const int32_t w = (int32_t)ramp_s0(pt->level, p);
    uint32_t c = 0;
    for (uint32_t k = 0; k < 24u; k += 8u) {
        const int32_t o = (int32_t)((pt->old >> k) & 0xFFu);
        const int32_t d = ((int32_t)((pt->now >> k) & 0xFFu) - o) * w;
        c |= (uint32_t)(o + (d >= 0 ? d / 128 : -((-d + 127) / 128))) << k;
    }
    return c;
}

// Item 7 (d)'s points that differ visibly, every mask level among them (a ramp with noise, as the package's masks).
static uint32_t wipe_points(wipe_point_t *pts) {
    uint32_t seed = 0x5EED7Du;
    uint32_t n = 0;
    for (uint32_t i = 0; i < WIPE_POINTS; i++) {
        const uint32_t noise = wipe_xs(&seed) & 15u;
        const wipe_point_t pt = {.old = wipe_xs(&seed) & 0xFFFFFFu,
                                 .now = wipe_xs(&seed) & 0xFFFFFFu,
                                 .level = (i * 255u / (WIPE_POINTS - 1u) + noise) & 0xFFu};
        if (wipe_dist(pt.old, pt.now) >= WIPE_VISIBLE) {
            pts[n++] = pt;
        }
    }
    return n;
}

// The points that frame `at` shows visibly nearer the old picture than frame `prev` did (sense.c hw_grid_back);
// `prev` holds `at` after.
static uint32_t wipe_back(const wipe_point_t *pts, uint32_t n, uint32_t *prev, const uint32_t *at) {
    uint32_t back = 0;
    for (uint32_t i = 0; i < n; i++) {
        back += wipe_dist(at[i], pts[i].old) + WIPE_VISIBLE <= wipe_dist(prev[i], pts[i].old) ? 1u : 0u;
        prev[i] = at[i];
    }
    return back;
}

// The largest distance of a byte of colour `c` from A-17's mix at point `pt` and progress p (softness 0).
static uint32_t wipe_off(const wipe_point_t *pt, uint32_t c, uint32_t p) {
    const uint32_t want = wipe_exact(pt, p);
    uint32_t off = 0;
    for (uint32_t k = 0; k < 24u; k += 8u) {
        const int32_t d = (int32_t)((c >> k) & 0xFFu) - (int32_t)((want >> k) & 0xFFu);
        off = (uint32_t)(d < 0 ? -d : d) > off ? (uint32_t)(d < 0 ? -d : d) : off;
    }
    return off;
}

// The wipe of softness `soft` through fx's ramp palettes: the back steps over every progress step (all) and over item
// 7 (d)'s nine samples (A-17's P = 32 i at the i-th eighth of a linear wipe), and with `exact` the largest distance of
// a byte from A-17's mix.
static void wipe_run(uint32_t soft, uint32_t *all, uint32_t *sampled, uint32_t *exact) {
    static wipe_point_t pts[WIPE_POINTS];
    static uint32_t prev[WIPE_POINTS];
    static uint32_t at[WIPE_POINTS];
    static uint32_t sample[WIPE_POINTS];
    const uint32_t n = wipe_points(pts);
    *all = 0;
    *sampled = 0;
    *exact = 0;
    for (uint32_t p = 0; p <= US_FX_LEVEL_FULL; p++) {
        const uint16_t *pal = ramp_at(p, soft);
        for (uint32_t i = 0; i < n; i++) {
            at[i] = wipe_shown(&pts[i], pal);
            const uint32_t off = soft == 0u ? wipe_off(&pts[i], at[i], p) : 0u;
            *exact = off > *exact ? off : *exact;
        }
        const uint32_t step = wipe_back(pts, n, prev, at);
        *all += p > 0u ? step : 0u;
        if (p % 32u == 0u) {
            const uint32_t eighth = wipe_back(pts, n, sample, at);
            *sampled += p > 0u ? eighth : 0u;
        }
    }
}

// The fifth PSP run's flicker (Check 3 item 7 (d) past 60-70 % of its wipe, the owner saw) reproduced on item 7 (d)'s
// grid: the game's softness 0 (every rule site, A-17 section 5.3) never steps back, at any progress step or sample, and
// the screen is within 1 LSB of A-17's mix; every threshold ramp (0 .. 7) is monotone too; the banded softness 15 the
// program passed rises and falls before its last rise, so its points go visibly back to the old picture.
static void test_wipe_monotone(void) {
    uint32_t all = 0;
    uint32_t sampled = 0;
    uint32_t exact = 0;
    wipe_run(0u, &all, &sampled, &exact);
    US_TEST_CHECK(all == 0u);     // no point visibly back at any progress step
    US_TEST_CHECK(sampled == 0u); // nor between item 7 (d)'s samples
    US_TEST_CHECK(exact <= 1u);   // the screen within 1 LSB of A-17's mix
    for (uint32_t soft = 1; soft <= 7u; soft++) {
        wipe_run(soft, &all, &sampled, &exact);
        US_TEST_CHECK(all == 0u && sampled == 0u);
    }
    wipe_run(15u, &all, &sampled, &exact);
    US_TEST_CHECK(sampled > 0u); // the banded ramp's points go back between item 7 (d)'s samples
}

// Ruling LR-19 item 1: the decoder refuses a rule whose softness fx cannot draw (A-17 section 5.3's ramp parameter,
// up to US_FX_SOFT_MAX), so no package reaches fx's assert; the top of the range decodes.
static void test_soft_decoded(void) {
    const uint32_t mask = US_ASSET_CLASS_FX << US_FORMATS_KEY_ASSET_INDEX_BITS | 1u;
    const uint32_t bg = US_ASSET_CLASS_BG << US_FORMATS_KEY_ASSET_INDEX_BITS | 2u;
    for (uint32_t soft = US_FX_SOFT_MAX; soft <= US_FX_SOFT_MAX + 1u; soft++) {
        const uint32_t commit[8] = {(uint32_t)US_OP_COMMIT_RULE | 7u << 8u, mask, 100u, 0u, soft, 0u, 0u, 0u};
        const uint32_t change[6] = {(uint32_t)US_OP_BG_RULE | 5u << 8u, bg, mask, 100u, 0u, soft};
        const us_err_t want = soft <= US_FX_SOFT_MAX ? US_OK : US_E_VM_BAD_OP;
        us_op_t op;
        uint32_t next = 0;
        US_TEST_CHECK(us_ops_decode(commit, 8u, 0u, &op, &next) == want);
        US_TEST_CHECK(us_ops_decode(change, 6u, 0u, &op, &next) == want);
    }
}

// ---- pass 6: the composites and the moving transitions ---------------------------------------------

// SNAP bound after its copy (TEXSYNC, render.md section 11), drawn 1:1 in strips with the blend, then no blend.
static void test_composites(void) {
    uint32_t from = frame_start();
    us_fx_composite_fade(US_FX_T_ONE / 4u); // a = 64
    const uint32_t sync = find(US_GPU_HOST_TEX_SYNC, from);
    US_TEST_CHECK(sync != UINT32_MAX && ev(sync + 1u)->ptr == us_gpu_host_vram() + US_VRAM_SNAP_OFFSET);
    US_TEST_CHECK(blend_is(ev(find(US_GPU_HOST_BLEND, from)), US_GPU_BLEND_ADD, US_GPU_FACTOR_FIX, US_GPU_FACTOR_FIX,
                           grey(191u), grey(64u)));
    US_TEST_CHECK(count(US_GPU_HOST_SPRITE, from) == 8u && base_state_after(from));
    from = ev_count();
    us_fx_composite_fade(US_FX_T_ONE); // the new scene alone: nothing drawn
    US_TEST_CHECK(ev_count() == from);
    us_fx_composite_rule();
    US_TEST_CHECK(blend_is(ev(find(US_GPU_HOST_BLEND, from)), US_GPU_BLEND_ADD, US_GPU_FACTOR_ONE_MINUS_DST_ALPHA,
                           US_GPU_FACTOR_DST_ALPHA, 0u, 0u));
    US_TEST_CHECK(base_state_after(from));
    frame_finish();
}

// A-17 sections 6.2 and 6.3: the slide pushes SNAP right by whole pixels, 1:1 in strips; the zoom samples SNAP at
// c + (x - c) / s as one bilinear sprite (a copy at scale one).
static void test_slide_zoom(void) {
    uint32_t from = frame_start();
    us_fx_slide(100u);
    const uint32_t s = find(US_GPU_HOST_SPRITE, from);
    US_TEST_CHECK(count(US_GPU_HOST_SPRITE, from) == 6u && ev(s)->q.x0 == 100 * SUB && ev(s)->q.u0 == 0);
    US_TEST_CHECK(ev(last(US_GPU_HOST_SPRITE, from))->q.x1 == 480 * SUB &&
                  ev(last(US_GPU_HOST_SPRITE, from))->q.u1 == 380 * SUB);
    US_TEST_CHECK(ev(find(US_GPU_HOST_TEX, from))->tex.linear && find(US_GPU_HOST_TEX_SYNC, from) != UINT32_MAX);
    from = ev_count();
    us_fx_slide(480u); // all new: nothing drawn
    US_TEST_CHECK(ev_count() == from);
    us_fx_zoom(240 * SUB, 136 * SUB, 2u * 65536u);
    const us_gpu_quad_t *z = &ev(find(US_GPU_HOST_SPRITE, from))->q;
    US_TEST_CHECK(count(US_GPU_HOST_SPRITE, from) == 1u && z->x1 == 480 * SUB && z->y1 == 272 * SUB);
    US_TEST_CHECK(z->u0 == 120 * SUB && z->u1 == 360 * SUB && z->v0 == 68 * SUB && z->v1 == 204 * SUB);
    // A-17's fixed point, the centre of a pixel: its sample stays put at any scale
    from = ev_count();
    us_fx_zoom(3843, 2883, 641u * 65536u);
    z = &ev(find(US_GPU_HOST_SPRITE, from))->q;
    const int64_t w16 = (int64_t)480 * SUB;
    const int64_t u_at_c = z->u0 + ((int64_t)3843 * (z->u1 - z->u0) + w16 / 2) / w16;
    US_TEST_CHECK(u_at_c >= 3842 && u_at_c <= 3844);
    from = ev_count();
    us_fx_zoom(100 * SUB, 50 * SUB, 65536u);
    US_TEST_CHECK(count(US_GPU_HOST_SPRITE, from) == 8u && ev(find(US_GPU_HOST_SPRITE, from))->q.u0 == 0);
    US_TEST_CHECK(base_state_after(from) && us_gpu_host_self_reads() == 0u);
    frame_finish();
}

// The targets of the mosaic's reductions from `from` on: the band A ones (the old scene's) and band B ones.
static void mosaic_targets(uint32_t from, uint32_t *a, uint32_t *b) {
    *a = 0;
    *b = 0;
    for (uint32_t i = from; i < ev_count(); i++) {
        if (ev(i)->kind == US_GPU_HOST_TARGET) {
            *a += ev(i)->surface.offset == US_VRAM_BLUR_BAND_A_OFFSET ? 1u : 0u;
            *b += ev(i)->surface.offset == US_VRAM_BLUR_BAND_B_OFFSET ? 1u : 0u;
        }
    }
}

// A-17 section 6.4 at L = 128, blocks of 129 source pixels (774 sixteenths at canvas scale): five bands from the
// bottom up, each reducing the new scene (the back buffer, sampled nearest) into band B and the old (SNAP) into
// band A, then the old blocks replacing and the new ones over them at weight 128 / 256; nothing samples its target
// and nothing reads VRAM no draw of the list wrote. At L = 256 SNAP alone replaces; at L = 0 nothing is drawn; with
// new blocks of one pixel the old mosaic goes over the new scene at its weight L / 256.
static void test_mosaic(void) {
    uint32_t from = frame_start();
    const us_fx_mosaic_t m = {.level = 128u, .old_block = 774u, .new_block = 774u, .ox = 0, .oy = 0};
    us_fx_mosaic(&m);
    uint32_t a = 0;
    uint32_t b = 0;
    mosaic_targets(from, &a, &b);
    US_TEST_CHECK(a == 5u && b == 5u);
    const uint32_t t = find(US_GPU_HOST_TARGET, from);
    const uint32_t tex = find(US_GPU_HOST_TEX, t);
    const us_gpu_quad_t *r = &ev(find(US_GPU_HOST_SPRITE, t))->q;
    US_TEST_CHECK(ev(t)->surface.offset == US_VRAM_BLUR_BAND_B_OFFSET && ev(t)->surface.w == 10u &&
                  ev(t)->surface.h == 2u);
    US_TEST_CHECK(ev(tex)->ptr == us_gpu_host_vram() + us_gpu_back_buffer().offset && !ev(tex)->tex.linear);
    // the first band is the bottom one: its blocks' rows from 4, sampled a sixteenth past the corners
    US_TEST_CHECK(r->x1 == 10 * SUB && r->u0 == 1 - 387 && r->v0 == 4 * 774 + 1 - 387 && r->v1 == r->v0 + 2 * 774);
    US_TEST_CHECK(blend_is(ev(find(US_GPU_HOST_BLEND, from)), US_GPU_BLEND_ADD, US_GPU_FACTOR_FIX, US_GPU_FACTOR_FIX,
                           grey(127u), grey(128u)));
    US_TEST_CHECK(base_state_after(from) && us_gpu_host_self_reads() == 0u);
    frame_finish();
    from = frame_start();
    const us_fx_mosaic_t start = {.level = US_FX_LEVEL_FULL, .old_block = 6u, .new_block = 1542u};
    us_fx_mosaic(&start);
    mosaic_targets(from, &a, &b);
    US_TEST_CHECK(a == 0u && b == 0u && count(US_GPU_HOST_BLEND, from) == 0u);
    US_TEST_CHECK(count(US_GPU_HOST_SPRITE, from) == 5u * 8u);
    const uint32_t none = ev_count();
    const us_fx_mosaic_t end = {.level = 0u, .old_block = 1542u, .new_block = 6u};
    us_fx_mosaic(&end);
    US_TEST_CHECK(ev_count() == none);
    const us_fx_mosaic_t late = {.level = 1u, .old_block = 1536u, .new_block = 12u};
    us_fx_mosaic(&late);
    mosaic_targets(none, &a, &b);
    US_TEST_CHECK(a == 5u && b == 0u);
    US_TEST_CHECK(blend_is(ev(find(US_GPU_HOST_BLEND, none)), US_GPU_BLEND_ADD, US_GPU_FACTOR_FIX, US_GPU_FACTOR_FIX,
                           grey(0u), grey(255u)));
    US_TEST_CHECK(base_state_after(none) && us_gpu_host_self_reads() == 0u);
    frame_finish();
}

// ---- the colour filter -------------------------------------------------------------------------------

// Kinds blend and add: the colour term floor(c L / 256) as an opaque fill at factor one, the pixels at g - 1 (blend)
// or one (add); level 0 draws nothing; the negative at full strength one XOR with the colour.
static void test_quad_filters(void) {
    uint32_t from = frame_start();
    us_fx_filter(US_FILTER_BLEND, 0x00336699u, 128u, US_VRAM_FILTER_BANDED);
    US_TEST_CHECK(blend_is(ev(find(US_GPU_HOST_BLEND, from)), US_GPU_BLEND_ADD, US_GPU_FACTOR_FIX, US_GPU_FACTOR_FIX,
                           0x00FFFFFFu, grey(127u)));
    const uint32_t fill = find(US_GPU_HOST_FILL, from);
    US_TEST_CHECK(fill != UINT32_MAX && ev(fill)->a == 0xFF19334Cu && ev(fill)->r.x1 == 480 && ev(fill)->r.y1 == 272);
    US_TEST_CHECK(base_state_after(from));
    from = ev_count();
    us_fx_filter(US_FILTER_BLEND, 0x00FFFFFFu, US_FX_LEVEL_FULL, US_VRAM_FILTER_BANDED);
    US_TEST_CHECK(blend_is(ev(find(US_GPU_HOST_BLEND, from)), US_GPU_BLEND_ADD, US_GPU_FACTOR_FIX, US_GPU_FACTOR_FIX,
                           0x00FFFFFFu, 0u));
    from = ev_count();
    us_fx_filter(US_FILTER_ADD, 0x00102030u, US_FX_LEVEL_FULL, US_VRAM_FILTER_BANDED);
    US_TEST_CHECK(blend_is(ev(find(US_GPU_HOST_BLEND, from)), US_GPU_BLEND_ADD, US_GPU_FACTOR_FIX, US_GPU_FACTOR_FIX,
                           0x00FFFFFFu, grey(255u)));
    US_TEST_CHECK(ev(find(US_GPU_HOST_FILL, from))->a == 0xFF102030u);
    from = ev_count();
    us_fx_filter(US_FILTER_BLEND, 0x00FFFFFFu, 0u, US_VRAM_FILTER_BANDED);
    us_fx_filter(US_FILTER_NEGATIVE, 0x00FFFFFFu, 1u, US_VRAM_FILTER_BANDED); // h = 0
    US_TEST_CHECK(ev_count() == from);
    us_fx_filter(US_FILTER_NEGATIVE, 0x009664FFu, US_FX_LEVEL_FULL, US_VRAM_FILTER_BANDED);
    const uint32_t lg = find(US_GPU_HOST_LOGIC, from);
    US_TEST_CHECK(lg != UINT32_MAX && ev(lg)->a == (uint32_t)US_GPU_LOGIC_XOR);
    US_TEST_CHECK(ev(find(US_GPU_HOST_FILL, from))->a == 0xFF9664FFu && base_state_after(from));
    frame_finish();
}

// The three palettes of the first palette events at or after `from` (8888, shifts 0, 8 and 16 for R, G, B), or
// false with a zero palette in their place.
static bool palettes(uint32_t from, const uint32_t *lut[3]) {
    static const uint32_t k_zero[256];
    const uint32_t c0 = find(US_GPU_HOST_CLUT, from);
    const uint32_t c1 = find(US_GPU_HOST_CLUT, c0 + 1u);
    const uint32_t c2 = find(US_GPU_HOST_CLUT, c1 + 1u);
    const uint32_t c[3] = {c0, c1, c2};
    bool ok = c2 != UINT32_MAX && ev(c0)->a == (uint32_t)US_GPU_CLUT_8888;
    for (uint32_t i = 0; i < 3u; i++) {
        const uint32_t *p = c[i] == UINT32_MAX ? NULL : ev(c[i])->ptr;
        ok = ok && p != NULL && ev(c[i])->b == 8u * i;
        lut[i] = p != NULL ? p : k_zero;
    }
    return ok;
}

// A pixel through three palette passes: per channel the saturated sum of the entries of its three bytes.
static uint32_t through(const uint32_t *const lut[3], uint32_t px) {
    uint32_t out = 0;
    for (uint32_t k = 0; k < 3u; k++) {
        uint32_t sum = 0;
        for (uint32_t c = 0; c < 3u; c++) {
            sum += (lut[c][(px >> (8u * c)) & 0xFFu] >> (8u * k)) & 0xFFu;
        }
        out |= (sum > 255u ? 255u : sum) << (8u * k);
    }
    return out;
}

// A-17 section 4.3's luminance tint of one pixel.
static uint32_t luma_a17(uint32_t px, uint32_t c, uint32_t level) {
    const uint32_t l = (77u * (px & 0xFFu) + 151u * ((px >> 8u) & 0xFFu) + 28u * ((px >> 16u) & 0xFFu)) / 512u;
    const uint32_t t = (l + 1u) * level > 32767u ? 32767u : (l + 1u) * level;
    uint32_t out = 0;
    for (uint32_t k = 0; k < 3u; k++) {
        const uint32_t s = (px >> (8u * k)) & 0xFFu;
        out |= (s * (256u - level) / 256u + 2u * (t * ((c >> (8u * k)) & 0xFFu) / 65536u)) << (8u * k);
    }
    return out;
}

// A-17 section 4.4's negative of one pixel at strength `level`.
static uint32_t negative_a17(uint32_t px, uint32_t c, uint32_t level) {
    uint32_t out = 0;
    for (uint32_t k = 0; k < 3u; k++) {
        const int32_t s = (int32_t)((px >> (8u * k)) & 0xFFu);
        const int32_t x = (int32_t)(((px ^ c) >> (8u * k)) & 0xFFu);
        const int32_t d = (x - s) * (int32_t)(level / 2u);
        out |= (uint32_t)(s + (d >= 0 ? d / 128 : -((-d + 127) / 128))) << (8u * k);
    }
    return out;
}

// The largest channel difference, over a sample of colours, of the luminance tint of colour `c` at `level` from
// A-17's.
static uint32_t luma_worst(uint32_t c, uint32_t level) {
    const uint32_t from = frame_start();
    us_fx_filter(US_FILTER_LUMA, c, level, US_VRAM_FILTER_BANDED);
    const uint32_t *lut[3];
    US_TEST_CHECK(palettes(from, lut));
    uint32_t worst = 0;
    for (uint32_t px = 0; px < 0x1000000u; px += 97u) {
        const uint32_t got = through(lut, px);
        const uint32_t want = luma_a17(px, c, level);
        for (uint32_t k = 0; k < 3u; k++) {
            const int32_t d = (int32_t)((got >> (8u * k)) & 0xFFu) - (int32_t)((want >> (8u * k)) & 0xFFu);
            const uint32_t a = (uint32_t)(d < 0 ? -d : d);
            worst = a > worst ? a : worst;
        }
    }
    frame_finish();
    return worst;
}

// The palette kinds against A-17 over a sample of colours: the negative below full strength exact, the luminance
// tint within 4 LSB per channel, at the game's colours and strengths.
static void test_palette_kinds(void) {
    US_TEST_CHECK(luma_worst(0x00FFFFFFu, 256u) <= 4u && luma_worst(0x00E6E6E6u, 120u) <= 4u);
    US_TEST_CHECK(luma_worst(0x00E6E6E6u, 30u) <= 4u && luma_worst(0x000000FFu, 256u) <= 4u);
    US_TEST_CHECK(luma_worst(0x00000000u, 256u) == 0u);
    const uint32_t from = frame_start();
    us_fx_filter(US_FILTER_NEGATIVE, 0x009664FFu, 100u, US_VRAM_FILTER_BANDED);
    const uint32_t *lut[3];
    US_TEST_CHECK(palettes(from, lut));
    bool exact = true;
    for (uint32_t px = 0; px < 0x1000000u; px += 97u) {
        exact = exact && through(lut, px) == negative_a17(px, 0x009664FFu, 100u);
    }
    US_TEST_CHECK(exact);
    frame_finish();
}

// Branch B: every band of the back buffer copied into the filter band and filtered back from there, three
// passes each, the first replacing; no pass samples its target (INV-GPU-7). Branch A: 32 x 64 tiles of the back
// buffer filtered in place: the one pass ADR-0029 lets sample its own target.
static void test_palette_branches(void) {
    uint32_t from = frame_start();
    us_fx_filter(US_FILTER_LUMA, 0x00FFFFFFu, US_FX_LEVEL_FULL, US_VRAM_FILTER_BANDED);
    const uint32_t bands = US_VRAM_SCREEN_H / US_BUDGET_RENDER_FILTER_BAND_ROWS;
    US_TEST_CHECK(count(US_GPU_HOST_COPY, from) == bands && count(US_GPU_HOST_CLUT, from) == 3u * bands);
    const uint32_t cp = find(US_GPU_HOST_COPY, from);
    US_TEST_CHECK(ev(cp)->dst.offset == US_VRAM_FILTER_BAND_OFFSET && ev(cp)->r.y1 == 34);
    US_TEST_CHECK(ev(find(US_GPU_HOST_TEX, from))->tex.format == US_GPU_FORMAT_T32);
    US_TEST_CHECK(base_state_after(from));
    US_TEST_CHECK(us_gpu_host_self_reads() == 0u);
    frame_finish();
    from = frame_start();
    us_fx_filter(US_FILTER_LUMA, 0x00FFFFFFu, US_FX_LEVEL_FULL, US_VRAM_FILTER_IN_PLACE);
    const uint32_t tiles = 15u * 5u;
    US_TEST_CHECK(count(US_GPU_HOST_TEX, from) == tiles && count(US_GPU_HOST_SPRITE, from) == 3u * tiles);
    const uint32_t t2 = find(US_GPU_HOST_TEX, find(US_GPU_HOST_TEX, from) + 1u);
    US_TEST_CHECK(ev(t2)->ptr == us_gpu_host_vram() + (size_t)us_gpu_back_buffer().offset + (size_t)32u * 4u);
    US_TEST_CHECK(ev(t2)->tex.log2_w == 5u && ev(t2)->tex.log2_h == 6u);
    US_TEST_CHECK(us_gpu_host_self_reads() == 3u * tiles);
    US_TEST_CHECK(base_state_after(from));
    frame_finish();
}

// ---- pass 9 and hard light -------------------------------------------------------------------------

// The magnify copies its rectangle's pixels with one more on the far sides; at the screen's edge none is there
// and the samples stop at the last copied texel's centre.
static void test_magnify(void) {
    uint32_t from = frame_start();
    const us_fx_rect_t mid = {.x0 = 1608, .y0 = 964, .x1 = 3528, .y1 = 2052};
    us_fx_magnify(&mid, US_FX_LEVEL_FULL);
    const us_gpu_host_event_t *cp = ev(find(US_GPU_HOST_COPY, from));
    US_TEST_CHECK(cp->r.x0 == 100 && cp->r.y0 == 60 && cp->r.x1 == 222 && cp->r.y1 == 130);
    US_TEST_CHECK(cp->dst.offset == US_VRAM_MAGNIFY_OFFSET && cp->dst.stride_px == 160u);
    const us_gpu_quad_t *q = &ev(find(US_GPU_HOST_SPRITE, from))->q;
    US_TEST_CHECK(q->u0 == 8 && q->u1 == 1928 && q->v0 == 4 && q->v1 == 1092 && q->x1 == 480 * SUB);
    US_TEST_CHECK(ends_off(US_GPU_PORT_CAP_BLEND, from) && count(US_GPU_HOST_BLEND, from) == 0u);
    from = ev_count();
    const us_fx_rect_t corner = {.x0 = 360 * SUB, .y0 = 204 * SUB, .x1 = 480 * SUB, .y1 = 272 * SUB};
    us_fx_magnify(&corner, 128u);
    cp = ev(find(US_GPU_HOST_COPY, from));
    US_TEST_CHECK(cp->r.x1 == 480 && cp->r.y1 == 272);
    q = &ev(find(US_GPU_HOST_SPRITE, from))->q;
    US_TEST_CHECK(q->u1 == 120 * SUB - SUB / 2 && q->v1 == 68 * SUB - SUB / 2);
    US_TEST_CHECK(blend_is(ev(find(US_GPU_HOST_BLEND, from)), US_GPU_BLEND_ADD, US_GPU_FACTOR_FIX, US_GPU_FACTOR_FIX,
                           grey(128u), grey(127u)));
    US_TEST_CHECK(base_state_after(from));
    // ruling LR-85: the tallest rectangle (112.5 canvas rows) at a fractional offset straddles 114 rows, which the
    // copy holds (spec/vram.toml magnify_rows)
    from = ev_count();
    const us_fx_rect_t tall = {.x0 = 0, .y0 = 1612, .x1 = 150 * SUB, .y1 = 1612 + 1800};
    us_fx_magnify(&tall, US_FX_LEVEL_FULL);
    cp = ev(find(US_GPU_HOST_COPY, from));
    US_TEST_CHECK(cp->r.y0 == 100 && cp->r.y1 == 214 && cp->r.y1 - cp->r.y0 == (int32_t)US_VRAM_MAGNIFY_ROWS);
    US_TEST_CHECK(us_gpu_host_self_reads() == 0u);
    frame_finish();
}

// Hard light: the multiply term drawn with (0, 1 - source colour), the screen term with (1 - target colour, 1),
// both modulated by the opacity in strips of 32, then the base state (render.md section 2).
static void test_hard_light(void) {
    const uint32_t from = frame_start();
    static us_dma_buf_t buf;
    buf = (us_dma_buf_t){.ptr = s_ram, .bytes = sizeof s_ram};
    const us_gpu_tex_t tm = {.ram = &buf, .stride_px = 64u, .log2_w = 6u, .log2_h = 6u};
    const us_gpu_tex_t ts = {.ram = &buf, .offset = 16384u, .stride_px = 64u, .log2_w = 6u, .log2_h = 6u};
    const us_gpu_quad_t q = {
        .x0 = 200 * SUB, .y0 = 100 * SUB, .x1 = 264 * SUB, .y1 = 164 * SUB, .u1 = 64 * SUB, .v1 = 64 * SUB};
    us_fx_hard_light(&tm, &ts, US_GPU_ORIGIN_RAM, &q, NULL, 128u);
    US_TEST_CHECK(ev(find(US_GPU_HOST_MODULATE, from))->a == 0x80808080u);
    const uint32_t b0 = find(US_GPU_HOST_BLEND, from);
    const uint32_t b1 = find(US_GPU_HOST_BLEND, b0 + 1u);
    US_TEST_CHECK(blend_is(ev(b0), US_GPU_BLEND_ADD, US_GPU_FACTOR_FIX, US_GPU_FACTOR_ONE_MINUS_OTHER, 0u, 0u));
    US_TEST_CHECK(blend_is(ev(b1), US_GPU_BLEND_ADD, US_GPU_FACTOR_ONE_MINUS_OTHER, US_GPU_FACTOR_FIX, 0u, grey(255u)));
    US_TEST_CHECK(ev(find(US_GPU_HOST_TEX, b0))->ptr == s_ram + 16384 && count(US_GPU_HOST_SPRITE, from) == 4u);
    US_TEST_CHECK(base_state_after(from));
    frame_finish();
}

// ---- INV-GPU-7's check, and misuse -----------------------------------------------------------------

// INV-GPU-7: the recorder counts a sprite sampling its own target (the seeded violation), and none of the passes
// above draws one but branch A.
static void test_self_read_seen(void) {
    frame_start();
    const us_gpu_surface_t back = us_gpu_back_buffer();
    const us_gpu_tex_t t = {.offset = back.offset, .stride_px = back.stride_px, .log2_w = 9u, .log2_h = 9u};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_VRAM_TARGET);
    const us_gpu_rect_t r = {.x0 = 0, .y0 = 0, .x1 = 8, .y1 = 8};
    us_gpu_sprite(&r, &r);
    US_TEST_CHECK(us_gpu_host_self_reads() == 1u);
    frame_finish();
}

static void draw_without_begin(void) {
    frame_start();
    const us_gpu_tex_t tile = mask_tile();
    const us_gpu_quad_t q = {.x1 = SUB, .y1 = SUB, .u1 = SUB, .v1 = SUB};
    us_fx_rule_alpha_draw(&tile, US_GPU_ORIGIN_RAM, &q);
}

static void begin_twice(void) {
    frame_start();
    us_fx_rule_alpha_begin(0u, 0u);
    us_fx_rule_alpha_begin(0u, 0u);
}

static void mask_not_t8(void) {
    frame_start();
    us_fx_rule_alpha_begin(0u, 0u);
    us_gpu_tex_t tile = mask_tile();
    tile.format = US_GPU_FORMAT_8888;
    const us_gpu_quad_t q = {.x1 = SUB, .y1 = SUB, .u1 = SUB, .v1 = SUB};
    us_fx_rule_alpha_draw(&tile, US_GPU_ORIGIN_RAM, &q);
}

static void magnify_too_big(void) {
    frame_start();
    const us_fx_rect_t r = {.x0 = 0, .y0 = 0, .x1 = 161 * SUB, .y1 = 10 * SUB};
    us_fx_magnify(&r, US_FX_LEVEL_FULL);
}

static void level_too_high(void) {
    frame_start();
    us_fx_filter(US_FILTER_BLEND, 0u, US_FX_LEVEL_FULL + 1u, US_VRAM_FILTER_BANDED);
}

static void soft_too_high(void) {
    frame_start();
    us_fx_rule_alpha_begin(0u, US_FX_SOFT_MAX + 1u);
}

static void progress_too_high(void) {
    frame_start();
    us_fx_rule_alpha_begin(US_FX_LEVEL_FULL + 1u, 0u);
}

static void slide_too_far(void) {
    frame_start();
    us_fx_slide(US_VRAM_SCREEN_W + 1u);
}

static void zoom_below_one(void) {
    frame_start();
    us_fx_zoom(0, 0, 65535u);
}

static void mosaic_level_too_high(void) {
    frame_start();
    const us_fx_mosaic_t m = {.level = US_FX_LEVEL_FULL + 1u, .old_block = 32u, .new_block = 32u};
    us_fx_mosaic(&m);
}

static void test_misuse(void) {
    static void (*const k_cases[])(void) = {
        draw_without_begin, begin_twice,       mask_not_t8,   magnify_too_big, level_too_high,
        soft_too_high,      progress_too_high, slide_too_far, zoom_below_one,  mosaic_level_too_high};
    const char *const files[] = {"fx.c", "fx.c", "fx.c", "fx.c", "fx.c", "fx.c", "fx.c", "fx.c", "fx.c", "fx.c"};
    for (size_t i = 0; i < sizeof k_cases / sizeof k_cases[0]; i++) {
        const us_test_death_t d = us_test_death(k_cases[i], true, false);
        if (!died_in(d, files[i])) {
            (void)printf("misuse case %zu: hook calls %d, file %s\n", i, d.hook_calls, d.file);
        }
        US_TEST_CHECK(died_in(d, files[i]));
    }
}

static void report_panic(const us_panic_t *p) {
    (void)printf("test_fx: panic %s:%u (error %d)\n", p->file, (unsigned)p->line, (int)p->err);
    (void)fflush(stdout);
}

int main(void) {
    us_panic_set_hook(report_panic);
    fx_test_boot();
    test_rule_alpha();
    test_ramp_ends();
    test_ramp_soft();
    test_wipe_monotone();
    test_soft_decoded();
    test_composites();
    test_slide_zoom();
    test_mosaic();
    test_quad_filters();
    test_palette_kinds();
    test_palette_branches();
    test_magnify();
    test_hard_light();
    test_self_read_seen();
    test_misuse();
    return us_test_result("test_fx");
}
