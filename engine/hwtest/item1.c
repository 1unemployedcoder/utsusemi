// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Check 3 item 1 (check3.md): the 0x340 blur on the GE, fx's own passes (render.md section 7), its cost and its
// error. Error: per width W, each of the four test images blurred once and every pixel compared with the exact box
// computed on the PSP (the row's edge pixels repeated, as fx.h states; per channel the mean rounded to nearest, as
// the fx smoke's model takes it): the largest error against its path's bound (the narrow path's, the wide path's
// full scale f / 2W plus the GE's rounding), the mean error of the worst channel recorded; and the output itself
// against the exact-GE model's (a CRC of its colour bytes against tests.toml check3.item1.model_crc, which PPSSPP's
// software renderer gives: equal outputs, the model's documented error). Cost: per width, with and without a rule
// transition in the frame (the rule alpha through the alias, the new scene, the composite from SNAP, then the blur,
// render.md section 3.3's order), the GE time of check3.frames frames that blur less the median of frames that do
// not (one in four, interleaved), beside the real load, against the price ir.cost gives the width (cost-model
// blur.cost_*: a narrow width's measured cost, the wide path's line plus its margin; ruling LR-179). The image is
// drawn in render's strips, as a real layer is: one wide sprite from RAM took most of the frame and its jitter entered
// every blur's cost (the first two PSP runs). The diffusion sites' frames against the reference's (ruling W4-R21)
// need the package and the reference's frames on the card: the next round's part of this item.

#include <stdio.h>
#include <string.h>

#include "base/base.h"
#include "fx/fx.h"
#include "gen/us_cost.h"
#include "gen/us_tests.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "hw.h"
#include "sys/sys.h"

#define W      US_VRAM_SCREEN_W
#define H      US_VRAM_SCREEN_H
#define STRIDE US_VRAM_STRIDE_PX
#define MASK   512u // the rule mask: a 512 x 512 T8 texture
#define WIDTHS US_TESTS_CHECK3_ITEM1_WIDTHS_COUNT

_Static_assert(US_COST_BLUR_COST_T0_US_COUNT == WIDTHS && US_COST_BLUR_COST_T1_US_COUNT == WIDTHS &&
                   US_COST_BLUR_COST_PX_COUNT == WIDTHS,
               "the cost model's blur costs: one per width the item measures");
_Static_assert(US_TESTS_CHECK3_ITEM1_MODEL_CRC_COUNT == WIDTHS * HW_IMAGES,
               "the model's output of every width and image");

static const uint32_t k_cost_us[2][WIDTHS] = {US_COST_BLUR_COST_T0_US, US_COST_BLUR_COST_T1_US};
static const uint32_t k_cost_px[WIDTHS] = US_COST_BLUR_COST_PX;
static const uint32_t k_model_crc[WIDTHS * HW_IMAGES] = US_TESTS_CHECK3_ITEM1_MODEL_CRC;

static struct {
    us_dma_buf_t mask;
    uint32_t t[US_TESTS_CHECK3_FRAMES];
    uint32_t base[US_TESTS_CHECK3_FRAMES / 4u + 2u];
    uint32_t prefix[3][W + 1u];
    uint32_t row[W];
} s;

typedef struct frame_t {
    hw_image_t img;
    uint32_t w;        // the box; 1 draws no blur
    bool transition;   // a rule transition in the frame
    uint32_t progress; // its progress, 0 .. US_FX_LEVEL_FULL
} frame_t;

static void make_mask(void) {
    s.mask = hw_take(MASK * MASK);
    uint8_t *m = s.mask.ptr;
    uint32_t seed = 0x3A5C0000u;
    for (uint32_t y = 0; y < MASK; y++) {
        for (uint32_t x = 0; x < MASK; x++) {
            const int32_t v =
                (int32_t)((x * 255u / (W - 1u) + y * 255u / (H - 1u)) / 2u) + (int32_t)(hw_rand(&seed) & 15u) - 8;
            m[y * MASK + x] = (uint8_t)(v < 0 ? 0 : (v > 255 ? 255 : v));
        }
    }
    us_sys_dma_to_device(&s.mask, 0, s.mask.bytes);
}

static void draw(void *arg) {
    const frame_t *f = arg;
    if (f->transition) {
        us_fx_rule_alpha_begin(f->progress, 0u);
        const us_gpu_tex_t t = {
            .ram = &s.mask, .stride_px = MASK, .log2_w = 9u, .log2_h = 9u, .format = US_GPU_FORMAT_T8};
        const us_gpu_quad_t q = {0, 0, (int32_t)W * 16, (int32_t)H * 16, 0, 0, (int32_t)W * 16, (int32_t)H * 16};
        us_fx_rule_alpha_draw(&t, US_GPU_ORIGIN_RAM, &q);
        us_fx_rule_alpha_end();
    }
    hw_image_draw_strips(f->img);
    if (f->transition) {
        us_fx_composite_rule();
    }
    if (f->w > 1u) {
        us_fx_blur(f->w, 0); // the width's own factor (render.md section 7)
    }
}

static uint32_t ch(uint32_t c, uint32_t k) {
    return (c >> (8u * k)) & 0xFFu;
}

// The error of the frame just drawn (image `img` blurred by `w`) against the exact box: per channel the summed
// |GE - box| into err[k], the largest into *worst.
static void error_of(hw_image_t img, uint32_t w, uint64_t err[3], uint32_t *worst) {
    const uint32_t *fb = hw_frame_px();
    const uint32_t h = (w - 1u) / 2u;
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t k = 0; k < 3u; k++) {
            s.prefix[k][0] = 0;
        }
        for (uint32_t x = 0; x < W; x++) {
            const uint32_t c = hw_image_px(img, x, y);
            for (uint32_t k = 0; k < 3u; k++) {
                s.prefix[k][x + 1u] = s.prefix[k][x] + ch(c, k);
            }
        }
        const uint32_t first = hw_image_px(img, 0, y);
        const uint32_t last = hw_image_px(img, W - 1u, y);
        for (uint32_t x = 0; x < W; x++) {
            const uint32_t lo = x >= h ? x - h : 0u;
            const uint32_t hi = x + h < W ? x + h : W - 1u;
            const uint32_t before = h > x ? h - x : 0u;
            const uint32_t after = x + h > W - 1u ? x + h - (W - 1u) : 0u;
            const uint32_t ge = fb[y * STRIDE + x];
            for (uint32_t k = 0; k < 3u; k++) {
                const uint32_t sum =
                    s.prefix[k][hi + 1u] - s.prefix[k][lo] + before * ch(first, k) + after * ch(last, k);
                const uint32_t box = (sum + w / 2u) / w;
                const uint32_t got = ch(ge, k);
                const uint32_t e = got > box ? got - box : box - got;
                err[k] += e;
                *worst = e > *worst ? e : *worst;
            }
        }
    }
}

// The CRC-32 of the frame just drawn: its colour bytes, row by row, alpha zeroed (the GE's stand-in writes the alpha
// byte otherwise than the PSP, T-GE-PARITY; the blur draws colour only).
static uint32_t crc_of(void) {
    const uint32_t *fb = hw_frame_px();
    uint32_t crc = 0;
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            s.row[x] = fb[y * STRIDE + x] & 0x00FFFFFFu;
        }
        crc = us_base_crc32(crc, s.row, (uint32_t)sizeof s.row);
    }
    return crc;
}

// The reduction factor fx.h states for w >= 9: the largest power of two at most w / 4, within cost-model's range.
static uint32_t factor(uint32_t w) {
    uint32_t f = US_COST_BLUR_F_MIN;
    while (f * 2u <= w / US_COST_BLUR_WIDE_FACTOR_DEN && f * 2u <= US_COST_BLUR_F_MAX) {
        f *= 2u;
    }
    return f;
}

// The error part of the width at index `wi`: true when every image's largest error is within its path's bound and
// every output equals the exact-GE model's.
static bool error_part(uint32_t wi, uint32_t w) {
    uint32_t mean_worst = 0;
    uint32_t max_worst = 0;
    char k[64];
    char unlike[16] = "";
    for (uint32_t i = 0; i < HW_IMAGES; i++) {
        frame_t f = {.img = (hw_image_t)i, .w = w};
        (void)hw_ge_us(draw, &f);
        (void)snprintf(k, sizeof k, "c3.item1.w%lu.img%lu.crc", (unsigned long)w, (unsigned long)i);
        if (hw_measure(k, crc_of()) != k_model_crc[wi * HW_IMAGES + i]) {
            const size_t len = strlen(unlike);
            (void)snprintf(unlike + len, sizeof unlike - len, " %lu", (unsigned long)i);
        }
        uint64_t err[3] = {0, 0, 0};
        uint32_t worst = 0;
        error_of((hw_image_t)i, w, err, &worst);
        uint64_t m = 0;
        for (uint32_t c = 0; c < 3u; c++) {
            const uint64_t mc = err[c] * 1000u / ((uint64_t)W * H);
            m = mc > m ? mc : m;
        }
        const uint32_t mx = worst * 1000u;
        (void)snprintf(k, sizeof k, "c3.item1.w%lu.img%lu.err_mean_milli", (unsigned long)w, (unsigned long)i);
        hw_put_u(k, (uint32_t)m);
        (void)snprintf(k, sizeof k, "c3.item1.w%lu.img%lu.err_max_milli", (unsigned long)w, (unsigned long)i);
        hw_put_u(k, mx);
        mean_worst = (uint32_t)m > mean_worst ? (uint32_t)m : mean_worst;
        max_worst = mx > max_worst ? mx : max_worst;
    }
    (void)snprintf(k, sizeof k, "c3.item1.w%lu.err_mean_milli", (unsigned long)w);
    (void)hw_measure(k, mean_worst); // recorded: the model's own (render.md section 7), no bound of its own
    (void)snprintf(k, sizeof k, "c3.item1.w%lu.err_max_milli", (unsigned long)w);
    const uint32_t mx = hw_measure(k, max_worst);
    const bool wide = w >= US_COST_BLUR_WIDE_FROM_W;
    const uint32_t bound = wide ? 255u * factor(w) * 1000u / (2u * w) + US_COST_BLUR_WIDE_ROUNDING_LSB_MAX * 1000u
                                : US_COST_BLUR_NARROW_ERROR_LSB_MAX * 1000u;
    (void)snprintf(k, sizeof k, "c3.item1.w%lu.err_max_bound_milli", (unsigned long)w);
    hw_put_u(k, bound);
    char why[96];
    (void)snprintf(why, sizeof why, "images%s unlike the exact-GE model's output", unlike);
    (void)snprintf(k, sizeof k, "c3.item1.w%lu.parity", (unsigned long)w);
    hw_verdict(k, unlike[0] == '\0', why);
    (void)snprintf(why, sizeof why, "max %lu milli-LSB (bound %lu), %s the exact-GE model's output", (unsigned long)mx,
                   (unsigned long)bound, unlike[0] == '\0' ? "equal to" : "unlike");
    const bool pass = mx <= bound && unlike[0] == '\0';
    (void)snprintf(k, sizeof k, "c3.item1.w%lu.error", (unsigned long)w);
    hw_verdict(k, pass, why);
    return pass;
}

// The price ir.cost gives the width at index `wi` with or without a rule transition, in microseconds (render.md
// section 7): a narrow width's measured cost, the wide path's line through the pixels its passes draw plus its margin.
static uint32_t price_us(uint32_t wi, uint32_t w, bool transition) {
    if (w <= US_COST_BLUR_NARROW_TO_W) {
        return k_cost_us[transition ? 1 : 0][wi];
    }
    const float px = (float)k_cost_px[wi];
    const float us = transition ? US_COST_BLUR_WIDE_T1_FIXED_MS * 1000.0f + US_COST_BLUR_WIDE_T1_NS_PX * px / 1000.0f +
                                      US_COST_BLUR_WIDE_T1_MARGIN_MS * 1000.0f
                                : US_COST_BLUR_WIDE_T0_FIXED_MS * 1000.0f + US_COST_BLUR_WIDE_T0_NS_PX * px / 1000.0f +
                                      US_COST_BLUR_WIDE_T0_MARGIN_MS * 1000.0f;
    return (uint32_t)(us + 0.5f);
}

// The cost part of the width at index `wi` with or without a transition: true when the cost's p99 is within its price.
static bool cost_part(uint32_t wi, uint32_t w, bool transition) {
    const uint32_t frames = hw_frames();
    uint32_t nb = 0;
    uint32_t nt = 0;
    for (uint32_t i = 0; i < frames + frames / 4u + 1u; i++) {
        const bool base = i % 5u == 4u;
        frame_t f = {.img = (hw_image_t)(i % HW_IMAGES),
                     .w = base ? 1u : w,
                     .transition = transition,
                     .progress = (i * US_FX_LEVEL_FULL / (frames + frames / 4u + 1u))};
        const uint32_t us = hw_ge_us(draw, &f);
        if (base) {
            s.base[nb++] = us;
        } else if (nt < frames) {
            s.t[nt++] = us;
        }
    }
    const hw_stats_t b = hw_stats(s.base, nb);
    for (uint32_t i = 0; i < nt; i++) {
        s.t[i] = s.t[i] > b.p50 ? s.t[i] - b.p50 : 0u;
    }
    const hw_stats_t c = hw_stats(s.t, nt);
    char k[64];
    (void)snprintf(k, sizeof k, "c3.item1.w%lu.t%u.frame_us_without_blur", (unsigned long)w, transition ? 1u : 0u);
    hw_put_stats(k, &b);
    (void)snprintf(k, sizeof k, "c3.item1.w%lu.t%u.cost_us", (unsigned long)w, transition ? 1u : 0u);
    hw_put_stats(k, &c);
    (void)snprintf(k, sizeof k, "c3.item1.w%lu.t%u.cost_p99_us", (unsigned long)w, transition ? 1u : 0u);
    const uint32_t p99 = hw_measure(k, c.p99);
    const uint32_t max_us = price_us(wi, w, transition);
    (void)snprintf(k, sizeof k, "c3.item1.w%lu.t%u.price_us", (unsigned long)w, transition ? 1u : 0u);
    hw_put_u(k, max_us);
    char why[80];
    (void)snprintf(why, sizeof why, "p99 %lu us > %lu us", (unsigned long)p99, (unsigned long)max_us);
    (void)snprintf(k, sizeof k, "c3.item1.w%lu.t%u.cost", (unsigned long)w, transition ? 1u : 0u);
    hw_verdict(k, p99 <= max_us, why);
    return p99 <= max_us;
}

void hw_item1(void) {
    if (!hw_load_can_mix(1u)) {
        return;
    }
    hw_images_make();
    if (s.mask.ptr == NULL) {
        make_mask();
    }
    hw_load_start(true, true);
    hw_image_to_snap(HW_IMG_COMPOSITE); // the old scene of the transition frames
    static const uint32_t k_widths[WIDTHS] = US_TESTS_CHECK3_ITEM1_WIDTHS;
    char cost_fail[64] = "";
    char err_fail[64] = "";
    for (uint32_t i = 0; i < WIDTHS; i++) {
        const uint32_t w = k_widths[i];
        hw_stage("item1 blur width");
        hw_put_u("c3.item1.w", w);
        const bool err_ok = error_part(i, w);
        const bool cost_ok = cost_part(i, w, false) & cost_part(i, w, true);
        char n[8];
        (void)snprintf(n, sizeof n, " %lu", (unsigned long)w);
        if (!cost_ok) {
            (void)strncat(cost_fail, n, sizeof cost_fail - strlen(cost_fail) - 1u);
        }
        if (!err_ok) {
            (void)strncat(err_fail, n, sizeof err_fail - strlen(err_fail) - 1u);
        }
    }
    hw_skip("c3.item1.diffusion_sites",
            "next round: the package's diffusion sites and the reference's frames on the card (ruling W4-R21)");
    if (cost_fail[0] == '\0' && err_fail[0] == '\0') {
        hw_branch(1, "1A", "every width within its price and its error bound, every output the model's: as designed");
        return;
    }
    char why[200];
    (void)snprintf(
        why, sizeof why,
        "cost over its price at W%s%s; error over its bound or unlike the model at W%s%s (cost: the model takes "
        "this run's numbers, ir.cost prices again; unlike: fx fixed first; bound: f / 2 where it fits)",
        cost_fail[0] != '\0' ? cost_fail : " none", "", err_fail[0] != '\0' ? err_fail : " none", "");
    hw_branch(1, "1B", why);
}
