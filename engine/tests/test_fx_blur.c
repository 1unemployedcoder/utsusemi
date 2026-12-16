// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of fx's blur (render.md section 7; fx_blur.c) over the host GE recorder: the narrow path's copies and
// taps, the wide path's halvings, box taps and upsampling, BLUR's factor_shift between the paths, no pass sampling its
// own target (INV-GPU-7) or VRAM a later frame needs (INV-GPU-8), gpu's base draw state left behind, and misuse in
// child processes. The pixels are the PPSSPP smoke's (tests/psp/fx).

#include "us_test_fx.h"

// ---- the blur --------------------------------------------------------------------------------

#define BANDS (US_VRAM_SCREEN_H / US_BUDGET_RENDER_BLUR_BAND_ROWS)

// The pixels the sprites drawn since `from` cover, summed.
static uint64_t area_px(uint32_t from) {
    uint64_t sum = 0;
    for (uint32_t i = from; i < ev_count(); i++) {
        const us_gpu_host_event_t *e = ev(i);
        if (e->kind == US_GPU_HOST_SPRITE) {
            const uint64_t w = (uint64_t)(e->q.x1 - e->q.x0) / SUB;
            const uint64_t h = (uint64_t)(e->q.y1 - e->q.y0) / SUB;
            sum += w * h;
        }
    }
    return sum;
}

// A bilinear pass's pixels across: its pieces of 64 px, the last running on into the target's scissor (fx_blur.c).
static uint64_t pieces_px(uint32_t px) {
    return (uint64_t)64u * ((px + 63u) / 64u);
}

// The pixels the wide path at width w and factor f covers: per band two margins of m + 1 pixels, the log2(f)
// halvings, the 2m + 1 box taps over band B's rw + 2 columns and the upsampling over the row, each its band's rows.
static uint64_t wide_area_px(uint32_t w, uint32_t f) {
    const uint32_t m = (w + f - 1u) / (2u * f);
    const uint32_t rw = US_VRAM_SCREEN_W / f;
    uint64_t row = 2u * (m + 1u) + (2u * m + 1u) * (rw + 2u) + pieces_px(US_VRAM_SCREEN_W);
    for (uint32_t width = US_VRAM_SCREEN_W; width > rw; width /= 2u) {
        row += pieces_px(width / 2u);
    }
    return (uint64_t)BANDS * US_BUDGET_RENDER_BLUR_BAND_ROWS * row;
}

// The narrow path at w = 3: per band the copy into band A, the edge margin, a pair tap (weight 2/3) replacing
// and the single tap (1/3) added, each quad moved by its offset with whole texels; the pieces cover the margin and
// the single tap's row exactly, the pair tap's row (one pixel more: its quad starts half a pixel left of the screen)
// in its bilinear pieces.
static void test_blur_narrow(void) {
    const uint32_t from = frame_start();
    us_fx_blur(3u, 0);
    US_TEST_CHECK(count(US_GPU_HOST_COPY, from) == 4u);
    const uint32_t b0 = find(US_GPU_HOST_BLEND, from);
    const uint32_t b1 = find(US_GPU_HOST_BLEND, b0 + 1u);
    US_TEST_CHECK(blend_is(ev(b0), US_GPU_BLEND_ADD, US_GPU_FACTOR_FIX, US_GPU_FACTOR_FIX, grey(170u), 0u));
    US_TEST_CHECK(blend_is(ev(b1), US_GPU_BLEND_ADD, US_GPU_FACTOR_FIX, US_GPU_FACTOR_FIX, grey(85u), grey(255u)));
    // the pair tap's first piece: pixel x samples texel coordinate x (the edge between texels x - 1 and x)
    const us_gpu_quad_t *q = &ev(find(US_GPU_HOST_SPRITE, b0))->q;
    US_TEST_CHECK(q->u0 == -SUB && q->x0 == -SUB / 2 && q->x1 - q->x0 == q->u1 - q->u0);
    US_TEST_CHECK(area_px(from) ==
                  (uint64_t)BANDS * US_BUDGET_RENDER_BLUR_BAND_ROWS * (1u + pieces_px(481u) + US_VRAM_SCREEN_W));
    US_TEST_CHECK(base_state_after(from));
    US_TEST_CHECK(us_gpu_host_self_reads() == 0u);
    frame_finish();
    const uint32_t none = frame_start();
    us_fx_blur(1u, 0);
    US_TEST_CHECK(ev_count() == none);
    frame_finish();
}

// The wide paths: log2(f) halvings, the last into band A beside its margins, 2m + 1 box taps into band B with
// weights summing to 255, the interpolation back; no pass samples its target (INV-GPU-7).
static void test_blur_wide(void) {
    static const uint32_t k_w[] = {9u, 31u, 75u, 193u, US_FX_BLUR_W_MAX};
    // f = 2, 4, 16, 32, 32; m = (w + f - 1) / 2f
    static const uint32_t k_f[] = {2u, 4u, 16u, 32u, 32u};
    static const uint32_t k_taps[] = {5u, 9u, 5u, 7u, 9u};
    for (uint32_t i = 0; i < sizeof k_w / sizeof k_w[0]; i++) {
        const uint32_t from = frame_start();
        us_fx_blur(k_w[i], 0);
        // per band: 2 margins + the halvings + the taps + the upsampling, each covered once by its pieces
        US_TEST_CHECK(area_px(from) == wide_area_px(k_w[i], k_f[i]));
        uint32_t sum = 0;
        uint32_t at = from;
        for (uint32_t t = 0; t < k_taps[i]; t++) {
            at = find(US_GPU_HOST_BLEND, at + 1u);
            sum += ev(at)->blend.src_fix & 0xFFu;
        }
        US_TEST_CHECK(sum == 255u);
        US_TEST_CHECK(base_state_after(from));
        US_TEST_CHECK(us_gpu_host_self_reads() == 0u);
        frame_finish();
    }
}

// The tap weights of the blur drawn since `from`: each tap's blend's source factor, in order, into w[]; their count.
static uint32_t tap_weights(uint32_t from, uint32_t w[], uint32_t max) {
    uint32_t n = 0;
    for (uint32_t at = find(US_GPU_HOST_BLEND, from); at < ev_count() && n < max;
         at = find(US_GPU_HOST_BLEND, at + 1u)) {
        if (ev(at)->blend.src == US_GPU_FACTOR_FIX && ev(at)->blend.dst == US_GPU_FACTOR_FIX) {
            w[n++] = ev(at)->blend.src_fix & 0xFFu;
        }
    }
    return n;
}

// BLUR's factor_shift (render.md section 7): the width's own factor times two to the shift, between one and f_max. A
// narrow width with a shift of one takes the wide path at f = 2 (no band copy: log2(f) halvings, a box of 2m + 1
// taps); a halved factor at 9 the narrow path (its weights the cumulative sums of 2 / w and 1 / w, rounded); halved
// at 193 sixteen (4 halvings, 13 taps); f_max holds against a larger shift; a factor of one past the narrow path's
// margin (w 75) is drawn as two; the widest narrow box (65) fills the margin; any shift is clamped (at 9, f_max's box
// lies within one reduced pixel: one tap of full weight).
static void test_blur_shift(void) {
    typedef struct {
        uint32_t w;
        int32_t shift;
        uint32_t copies; // per frame: 4 on the narrow path (a band copy each), 0 on the wide one
        uint32_t f;      // the factor drawn
        uint32_t taps;   // per band
    } shift_case_t;
    static const shift_case_t k_cases[] = {
        {3u, 1, 0u, 2u, 3u},      {7u, 1, 0u, 2u, 5u},          {9u, -1, 4u, 1u, 5u},
        {193u, -1, 0u, 16u, 13u}, {193u, 1, 0u, 32u, 7u},       {75u, -5, 0u, 2u, 39u},
        {65u, -9, 4u, 1u, 33u},   {9u, INT32_MAX, 0u, 32u, 1u}, {31u, INT32_MIN, 4u, 1u, 16u},
    };
    for (uint32_t i = 0; i < sizeof k_cases / sizeof k_cases[0]; i++) {
        const shift_case_t *c = &k_cases[i];
        const uint32_t from = frame_start();
        us_fx_blur(c->w, c->shift);
        US_TEST_CHECK(count(US_GPU_HOST_COPY, from) == c->copies);
        uint32_t w[256] = {0};
        const uint32_t n = tap_weights(from, w, 256u);
        uint32_t sum = 0;
        for (uint32_t t = 0; t < c->taps; t++) {
            sum += w[t];
        }
        US_TEST_CHECK(n == 4u * c->taps && sum == 255u);
        if (c->copies == 0u) {
            // per band: 2 margins + the halvings + the taps + the upsampling, each covered once by its pieces
            US_TEST_CHECK(area_px(from) == wide_area_px(c->w, c->f));
        }
        US_TEST_CHECK(base_state_after(from));
        US_TEST_CHECK(us_gpu_host_self_reads() == 0u);
        frame_finish();
    }
    // at 9 halved: the narrow weights 57, 56, 57, 57 and the single 28 (cumulative 2 / 9 steps)
    const uint32_t from = frame_start();
    us_fx_blur(9u, -1);
    uint32_t w[8] = {0};
    US_TEST_CHECK(tap_weights(from, w, 8u) == 8u && w[0] == 57u && w[1] == 56u && w[2] == 57u && w[3] == 57u &&
                  w[4] == 28u);
    frame_finish();
}

// ---- the GE's rules for the blur's sprites (Check 3 item 1) ------------------------------------------------------

// The widths and factor shifts the GE rule tests draw: every path, the shifted factors and the narrow path's margin.
typedef struct {
    uint32_t w;
    int32_t shift;
} blur_case_t;
static const blur_case_t k_rule_cases[] = {
    {3u, 0}, {5u, 0}, {7u, 0},  {9u, 0},   {15u, 0},  {37u, 0},   {75u, 0}, {193u, 0}, {US_FX_BLUR_W_MAX, 0},
    {3u, 1}, {7u, 1}, {9u, -1}, {65u, -9}, {75u, -5}, {193u, -1},
};

static bool pow2(int32_t n) {
    return n > 0 && ((uint32_t)n & ((uint32_t)n - 1u)) == 0u;
}

// The widest strip the GE's texture cache keeps fast from VRAM: Stage 0's B1 measured strips of 32 to 128 px within
// about a tenth of each other and one sprite the screen's width at about five times their cost; Check 3 item 1 the
// blur's unstriped draws at about five times its strips' (render.md sections 7 and 10).
#define STRIP_MAX_PX 128

// What breaks a GE rule in blur sprite `q` (the texture bound linear or not), or NULL. `strips`: STRIP_MAX_PX at
// most. `sampling`: on the PSP a bilinear sample of a sprite whose width times height is not a power of two lands a
// hair below its coordinate, so a sample meant between two texels or on a centre takes the sixteenth below it (Check 3
// item 1: every image's error at every width reproduced by that alone); a bilinear sprite is therefore of power-of-two
// size, and a sample on texel centres (a 1:1 sprite whose texels sit under the pixels' centres, or a constant
// coordinate) is nearest, exact on any GE.
static const char *rule_broken(const us_gpu_quad_t *q, bool linear, bool strips, bool sampling) {
    const int32_t w = q->x1 - q->x0;
    const int32_t h = q->y1 - q->y0;
    if (w % SUB != 0 || h % SUB != 0) {
        return "not whole pixels";
    }
    if (strips && w / SUB > STRIP_MAX_PX) {
        return "wider than the texture cache's strip";
    }
    if (!sampling || !linear) {
        return NULL;
    }
    if (!pow2(w / SUB) || !pow2(h / SUB)) {
        return "bilinear and not of power-of-two size";
    }
    const int32_t du = q->u1 - q->u0;
    const bool centres = du == 0 || (du == w && ((q->u0 - q->x0) % SUB + SUB) % SUB == 0);
    return centres ? "bilinear on texel centres" : NULL;
}

// The sprites the blur of case `c` drew since `from` that break a rule (the first printed with `what`).
static uint32_t rules_broken(uint32_t from, const char *what, const blur_case_t *c, bool strips, bool sampling) {
    bool linear = false;
    uint32_t broken = 0;
    for (uint32_t i = from; i < ev_count(); i++) {
        const us_gpu_host_event_t *e = ev(i);
        if (e->kind == US_GPU_HOST_TEX) {
            linear = e->tex.linear;
        } else if (e->kind == US_GPU_HOST_SPRITE) {
            const char *why = rule_broken(&e->q, linear, strips, sampling);
            if (why != NULL && broken++ == 0u) {
                (void)printf("%s w %u shift %d: sprite %u (%d x %d sixteenths, texels %d..%d): %s\n", what,
                             (unsigned)c->w, (int)c->shift, (unsigned)i, (int)(e->q.x1 - e->q.x0),
                             (int)(e->q.y1 - e->q.y0), (int)e->q.u0, (int)e->q.u1, why);
            }
        }
    }
    return broken;
}

// Every blur sprite is a strip the texture cache keeps fast: the wide path's halvings, box taps and upsampling and the
// narrow path's taps alike (the cost cause of Check 3 item 1).
static void test_blur_strips(void) {
    for (size_t i = 0; i < sizeof k_rule_cases / sizeof k_rule_cases[0]; i++) {
        const uint32_t from = frame_start();
        us_fx_blur(k_rule_cases[i].w, k_rule_cases[i].shift);
        US_TEST_CHECK(rules_broken(from, "strips", &k_rule_cases[i], true, false) == 0u);
        frame_finish();
    }
}

// Every bilinear blur sprite is of power-of-two size and samples off the texel centres; every sample on a centre is
// nearest (the error cause of Check 3 item 1).
static void test_blur_sampling(void) {
    for (size_t i = 0; i < sizeof k_rule_cases / sizeof k_rule_cases[0]; i++) {
        const uint32_t from = frame_start();
        us_fx_blur(k_rule_cases[i].w, k_rule_cases[i].shift);
        US_TEST_CHECK(rules_broken(from, "sampling", &k_rule_cases[i], false, true) == 0u);
        frame_finish();
    }
}

// ---- misuse --------------------------------------------------------------------------------------------------------

static void blur_even(void) {
    frame_start();
    us_fx_blur(4u, 0);
}

static void blur_too_wide(void) {
    frame_start();
    us_fx_blur(US_FX_BLUR_W_MAX + 2u, 0);
}

static void test_misuse(void) {
    static void (*const k_cases[])(void) = {blur_even, blur_too_wide};
    for (size_t i = 0; i < sizeof k_cases / sizeof k_cases[0]; i++) {
        const us_test_death_t d = us_test_death(k_cases[i], true, false);
        if (!died_in(d, "fx_blur.c")) {
            (void)printf("misuse case %zu: hook calls %d, file %s\n", i, d.hook_calls, d.file);
        }
        US_TEST_CHECK(died_in(d, "fx_blur.c"));
    }
}

// A US_ASSERT that fails in this process names its place before the program stops.
static void report_panic(const us_panic_t *p) {
    (void)printf("test_fx_blur: panic %s:%u (error %d)\n", p->file, (unsigned)p->line, (int)p->err);
    (void)fflush(stdout);
}

int main(void) {
    us_panic_set_hook(report_panic);
    fx_test_boot();
    test_blur_narrow();
    test_blur_wide();
    test_blur_shift();
    test_blur_strips();
    test_blur_sampling();
    test_misuse();
    return us_test_result("test_fx_blur");
}
