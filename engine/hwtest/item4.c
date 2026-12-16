// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Check 3 item 4 (check3.md, ADR-0029): the luminance filter in place (branch 4A) against the banded filter (4B)
// inside a heavy frame. The frame is item 3's synthetic stack (drawn here, hw_stack_draw; item 3 draws it too): a rule
// transition's alpha, a background, six bust-shot sprites and eight small ones blended, the composite from SNAP, the
// blur at item 3's W, the filter, an ADV window panel; it moves and its transition advances every frame, beside the
// real load (SAS DMA, the mixer, the reader). Each frame is drawn twice, filtered in place and banded. The banded
// filter's three palette passes read a copy of the band (the original texels), so its frame is what the in-place passes
// must give when the GE's texture cache keeps each tile's texels across its passes: (a) compares the two frames on
// every pixel (bit-exact or not), and (b) measures each filter's cost in the frame against frames without one.

#include <stdio.h>

#include "fx/fx.h"
#include "gen/us_tests.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "hw.h"
#include "sys/sys.h"
#include "vram/vram.h"

#define W      US_VRAM_SCREEN_W
#define H      US_VRAM_SCREEN_H
#define STRIDE US_VRAM_STRIDE_PX
#define BUST   256u // the bust-shot texture's side
#define BUST_W 232u // a bust shot: 232 x 256 = 59 392 px (spec/cost-model.toml layer.bust_shot_px)
#define TINT   0x0090B0E0u
#define LEVEL  200u

static struct {
    us_dma_buf_t bust;
    us_dma_buf_t mask;
    uint32_t ta[US_TESTS_CHECK3_FRAMES];
    uint32_t tb[US_TESTS_CHECK3_FRAMES];
    uint32_t t0[US_TESTS_CHECK3_FRAMES / 4u + 2u];
} s;

static void make_textures(void) {
    s.bust = hw_take(BUST * BUST * 4u);
    uint32_t *px = s.bust.ptr;
    for (uint32_t y = 0; y < BUST; y++) {
        for (uint32_t x = 0; x < BUST; x++) {
            // a soft-edged ellipse: alpha falls over the outer eighth of its radius
            const int32_t dx = ((int32_t)x - 116) * 256 / 116;
            const int32_t dy = ((int32_t)y - 140) * 256 / 120;
            const int32_t r2 = dx * dx + dy * dy; // 65536 at the edge
            const int32_t a = r2 >= 65536 ? 0 : (r2 <= 49152 ? 255 : (65536 - r2) * 255 / 16384);
            px[y * BUST + x] = (uint32_t)a << 24 | (0x40u + y / 2u) << 16 | (0x80u + x / 4u) << 8 | 0xD0u;
        }
    }
    us_sys_dma_to_device(&s.bust, 0, s.bust.bytes);
    s.mask = hw_take(512u * 512u);
    uint8_t *m = s.mask.ptr;
    for (uint32_t y = 0; y < 512u; y++) {
        for (uint32_t x = 0; x < 512u; x++) {
            m[y * 512u + x] = (uint8_t)((x + y) / 4u);
        }
    }
    us_sys_dma_to_device(&s.mask, 0, s.mask.bytes);
}

// A bust shot's texels (BUST_W wide, or the whole texture for a small sprite) at (x, y), w x h pixels (scaled).
static void bust_draw(int32_t x, int32_t y, uint32_t w, uint32_t h, bool whole) {
    const us_gpu_tex_t t = {.ram = &s.bust, .stride_px = BUST, .log2_w = 8u, .log2_h = 8u, .linear = true};
    us_gpu_tex_bind(&t, US_GPU_ORIGIN_RAM);
    const us_gpu_rect_t r = {(int16_t)x, (int16_t)y, (int16_t)(x + (int32_t)w), (int16_t)(y + (int32_t)h)};
    const us_gpu_rect_t uv = {0, 0, (int16_t)(whole ? BUST : BUST_W), (int16_t)BUST};
    us_gpu_sprite(&r, &uv);
}

void hw_stack_ready(void) {
    hw_images_make();
    if (s.bust.ptr == NULL) {
        make_textures();
    }
    hw_image_to_snap(HW_IMG_COMPOSITE);
}

void hw_stack_draw(void *arg) {
    const hw_stack_t *fr = arg;
    const uint32_t bw = BUST_W * fr->scale >> 16; // the bust shots at their draw scale (minified below one)
    const uint32_t bh = BUST * fr->scale >> 16;
    us_fx_rule_alpha_begin(fr->f * US_FX_LEVEL_FULL / fr->frames, 0u);
    const us_gpu_tex_t mask = {
        .ram = &s.mask, .stride_px = 512u, .log2_w = 9u, .log2_h = 9u, .format = US_GPU_FORMAT_T8};
    const us_gpu_quad_t q = {0, 0, (int32_t)W * 16, (int32_t)H * 16, 0, 0, (int32_t)W * 16, (int32_t)H * 16};
    us_fx_rule_alpha_draw(&mask, US_GPU_ORIGIN_RAM, &q);
    us_fx_rule_alpha_end();
    hw_image_draw(HW_IMG_GRADIENT);
    static const us_gpu_blend_t k_over = {
        .op = US_GPU_BLEND_ADD, .src = US_GPU_FACTOR_SRC_ALPHA, .dst = US_GPU_FACTOR_ONE_MINUS_SRC_ALPHA};
    us_gpu_blend(&k_over);
    for (uint32_t k = 0; k < 6u; k++) {
        bust_draw((int32_t)((k * 53u + fr->f * 3u) % (W - bw)), 16, bw, bh, false);
    }
    for (uint32_t k = 0; k < 8u; k++) {
        bust_draw((int32_t)((k * 57u + fr->f * 5u) % (W - 64u)), (int32_t)(8u + (k % 2u) * 120u), 64u, 64u, true);
    }
    us_gpu_blend(NULL);
    us_fx_composite_rule();
    us_fx_blur(US_TESTS_CHECK3_ITEM3_BLUR_W, 0);
    if (fr->filter != HW_STACK_NO_FILTER) {
        us_fx_filter(US_FILTER_LUMA, TINT, LEVEL, (us_vram_filter_t)fr->filter);
    }
    // the ADV window's panel: a dark translucent band over the bottom, after the scene band's passes
    static const us_gpu_blend_t k_panel = {.op = US_GPU_BLEND_ADD,
                                           .src = US_GPU_FACTOR_FIX,
                                           .dst = US_GPU_FACTOR_FIX,
                                           .src_fix = 0x00101010u,
                                           .dst_fix = 0x00808080u};
    us_gpu_blend(&k_panel);
    hw_image_draw(HW_IMG_NOISE);
    us_gpu_blend(NULL);
}

// The pixels whose colour differs between the last two frames.
static uint32_t frames_differ(void) {
    const uint32_t *a = hw_frame_px();
    const uint32_t *b = hw_prev_frame_px();
    uint32_t bad = 0;
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            bad += ((a[y * STRIDE + x] ^ b[y * STRIDE + x]) & 0x00FFFFFFu) != 0u ? 1u : 0u;
        }
    }
    return bad;
}

static void put_cost(const char *key, uint32_t *t, uint32_t n, uint32_t base) {
    for (uint32_t i = 0; i < n; i++) {
        t[i] = t[i] > base ? t[i] - base : 0u;
    }
    const hw_stats_t st = hw_stats(t, n);
    hw_put_stats(key, &st);
}

void hw_item4(void) {
    if (!hw_load_can_mix(4u)) {
        return;
    }
    hw_stack_ready();
    hw_load_start(true, true);
    const uint32_t frames = hw_frames();
    uint32_t bad = 0;
    uint32_t bad_frames = 0;
    uint32_t worst = 0;
    uint32_t n0 = 0;
    hw_stage("item4 frames");
    for (uint32_t f = 0; f < frames; f++) {
        hw_stack_t fr = {.f = f, .frames = frames, .filter = US_VRAM_FILTER_BANDED, .scale = 65536u};
        s.tb[f] = hw_ge_us(hw_stack_draw, &fr);
        fr.filter = US_VRAM_FILTER_IN_PLACE;
        s.ta[f] = hw_ge_us(hw_stack_draw, &fr);
        const uint32_t d = frames_differ();
        bad += d;
        bad_frames += d != 0u ? 1u : 0u;
        worst = d > worst ? d : worst;
        if (f % 4u == 0u) {
            fr.filter = HW_STACK_NO_FILTER;
            s.t0[n0++] = hw_ge_us(hw_stack_draw, &fr);
        }
    }
    const hw_stats_t base = hw_stats(s.t0, n0);
    hw_put_stats("c3.item4.frame_us_without_filter", &base);
    put_cost("c3.item4.a.cost_us", s.ta, frames, base.p50);
    put_cost("c3.item4.b.cost_us", s.tb, frames, base.p50);
    hw_put_u("c3.item4.a.frames_differing", bad_frames);
    hw_put_u("c3.item4.a.worst_frame_px", worst);
    const uint32_t m = hw_measure("c3.item4.a.bad_px", bad);
    char why[96];
    (void)snprintf(why, sizeof why, "%lu pixels in %lu of %lu frames differ from the banded filter", (unsigned long)m,
                   (unsigned long)bad_frames, (unsigned long)frames);
    hw_verdict("c3.item4.a.bitexact", m == 0u, why);
    hw_branch(4, m == 0u ? "4A" : "4B",
              m == 0u ? "in place bit-exact under load: filters in place"
                      : "in place not bit-exact: the banded filter, its cost c3.item4.b.cost_us into the cost model");
}
