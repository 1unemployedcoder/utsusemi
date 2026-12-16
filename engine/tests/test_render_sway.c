// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the CPU work of a sway's strips (INV-TIME-6, lane CPUFRAME; render.md section 8): over gpu's host
// recorder and a synthetic scene of three full-screen sways, each screen row's span in each tile column from the split
// sums of its skew and the tile's edges, no row rounded from wide sums, no culling grid read where nothing covers; and
// the split sums exact against us_render_sub, at the carry's edge too. Synthetic pictures only (us_test_render.h).

#include "us_test_render.h"

// INV-TIME-6, lane CPUFRAME: the CPU work of a sway's strips (three full-screen sways drawn at 53:16278-16488 took the
// PSP's main thread 13.9-15.6 ms a frame against its 14 ms): each screen row's span in each tile column from 32-bit
// sums of the row's skew and the tile's edges, not rounded from 64-bit sums row by row (a tile's axis alone is); no
// word of a culling grid read where no layer above covers the rows.
static void test_sway_strip_work(void) {
    start();
    background(B1);
    static const uint32_t k_period[3] = {180, 200, 220};
    static const uint32_t k_amp[3] = {1310, 1966, 2621};
    for (uint32_t i = 0; i < 3u; i++) {
        object(i, B1, 0, 0, 0, 0, ONE, US_BLEND_ALPHA);
        us_op_t op = {.code = US_OP_SWAY};
        op.u.sway =
            (us_op_sway_t){.obj = i, .period = k_period[i], .amplitude = k_amp[i], .speed = ONE, .tick = 4, .unit = 6};
        apply(&op, NULL);
    }
    drawn();
    us_gpu_host_forget();
    const us_render_work_t w0 = us_render_work();
    frame();
    const us_render_work_t w1 = us_render_work();
    const uint32_t rows = w1.rows - w0.rows;
    const uint32_t wide = w1.wide - w0.wide;
    const uint32_t axes = w1.axes - w0.axes;
    const uint32_t cells = w1.cells - w0.cells;
    const uint32_t coords = w1.coords - w0.coords;
    (void)printf(
        "test_render_sway: a frame of three sways: %u row spans, %u rounded wide, %u axis spans, %u cover words, "
        "%u divisions\n",
        rows, wide, axes, cells, coords);
    US_TEST_CHECK(rows >= 3u * US_VRAM_SCREEN_H && "each row of each sway a span");
    US_TEST_CHECK(wide == axes && "a row's span rounded from 64-bit sums");
    US_TEST_CHECK(cells == 0u && "a culling grid read where no layer covers");
    // a row the screen's edge cuts takes its texture coordinate by the reciprocal of its width, a division only when
    // that width changes, not one a row
    US_TEST_CHECK(coords * 16u < rows && "a cut row's coordinate by a division");
}

// INV-TIME-6: a row's edge from the split sums is us_render_sub of the 64-bit sum of the tile's edge and the row's
// skew, whatever their signs, and where the two parts past whole sixteenths sum to exactly a sixteenth, one less, or
// one more.
static void test_split_sum(void) {
    uint32_t seed = 9001u;
    uint32_t bad = 0;
    uint32_t boundary = 0;
    for (uint32_t n = 0; n < 200000u; n++) {
        seed = seed * 1664525u + 1013904223u;
        const int64_t e = ((int64_t)(int32_t)seed) * 37;
        seed = seed * 1664525u + 1013904223u;
        int64_t k = ((int64_t)(int32_t)seed) * 3;
        int32_t ew;
        uint32_t ef;
        us_render_split(e + US_RENDER_SUB / 2, &ew, &ef);
        if (n % 3u != 0u) {
            // the skew's part past whole sixteenths set to complete the edge's to a sixteenth, give or take one
            const int64_t want = (int64_t)US_RENDER_SUB - (int64_t)ef + (int64_t)(n % 3u) - 2;
            const int64_t whole = k >= 0 ? k / US_RENDER_SUB : -((-k + US_RENDER_SUB - 1) / US_RENDER_SUB);
            k = whole * US_RENDER_SUB + (want + US_RENDER_SUB) % US_RENDER_SUB;
        }
        int32_t kw;
        uint32_t kf;
        us_render_split(k, &kw, &kf);
        bad += kf >= (uint32_t)US_RENDER_SUB || (int64_t)kw * US_RENDER_SUB + kf != k ? 1u : 0u;
        bad += us_render_split_sum(ew, ef, kw, kf) != us_render_sub(e + k) ? 1u : 0u;
        boundary += ef + kf == (uint32_t)US_RENDER_SUB ? 1u : 0u;
    }
    US_TEST_CHECK(bad == 0u && boundary > 1000u);
}

// The divisor test_recip_div checks for case n: a power of two, one past it, one short of it, or one of a row's widths.
static uint32_t divisor(uint32_t n, uint32_t seed) {
    const uint32_t base = (uint32_t)1u << (n % 31u);
    switch (n % 4u) {
    case 0u:
        return base;
    case 1u:
        return base + 1u;
    case 2u:
        return base > 1u ? base - 1u : 3u;
    default:
        return 2u + seed % 9000u;
    }
}

// The numerators of divisor d its reciprocal gets wrong: around 0 and d, the largest, the last multiple of d below
// them, and multiples of d and one short of the next, drawn by `seed`.
static uint32_t recip_misses(uint32_t d, uint32_t *seed) {
    uint32_t m;
    uint32_t k;
    us_render_recip(d, &m, &k);
    const uint32_t top = (1u << US_RENDER_RECIP_BITS) - 1u;
    const uint32_t q0 = top / d;
    const uint32_t probe[8] = {0u, 1u, d - 1u, d, top, top - 1u, q0 * d, q0 * d - 1u};
    uint32_t bad = 0;
    for (uint32_t i = 0; i < 8u; i++) {
        const uint32_t a = probe[i] > top ? top : probe[i];
        bad += us_render_recip_div(a, m, k) != a / d ? 1u : 0u;
    }
    for (uint32_t i = 0; i < 64u; i++) {
        *seed = *seed * 1664525u + 1013904223u;
        const uint32_t a = (*seed >> 2u) % (q0 + 1u) * d + (i % 2u == 0u ? 0u : d - 1u);
        bad += a <= top && us_render_recip_div(a, m, k) != a / d ? 1u : 0u;
    }
    return bad;
}

// INV-TIME-6: a cut row's texture coordinate by a reciprocal is the division's, for every divisor's numerators near its
// multiples, the largest numerators, and divisors at powers of two and beside them.
static void test_recip_div(void) {
    uint32_t bad = 0;
    uint32_t seed = 4711u;
    for (uint32_t n = 0; n < 4000u; n++) {
        seed = seed * 1664525u + 1013904223u;
        bad += recip_misses(divisor(n, seed), &seed);
    }
    US_TEST_CHECK(bad == 0u);
}

// A US_ASSERT that fails in this process names its place before the program stops.
static void report_panic(const us_panic_t *p) {
    (void)printf("test_render_sway: panic %s:%u (error %d)\n", p->file, (unsigned)p->line, (int)p->err);
    (void)fflush(stdout);
}

int main(void) {
    us_panic_set_hook(report_panic);
    if (!us_test_tmpdir(s_dir, sizeof s_dir, "render_sway") || !write_package()) {
        (void)printf("test_render_sway: no synthetic package\n");
        return 1;
    }
    boot();
    test_sway_strip_work();
    test_split_sum();
    test_recip_div();
    return us_test_result("test_render_sway");
}
