// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// Host unit tests for the bench's pure logic (pixmath, fmt, stats), built with the Mac's
// clang by `make check`. Exit status is the number of failed checks (capped at 1).
#include <limits.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../src/fmt.h"
#include "../src/pixmath.h"
#include "../src/stats.h"

static int g_checks, g_failed;

#define CHECK(cond, ...)                                                                                               \
    do {                                                                                                               \
        g_checks++;                                                                                                    \
        if (!(cond)) {                                                                                                 \
            g_failed++;                                                                                                \
            fprintf(stderr, "FAIL %s:%d: ", __FILE__, __LINE__);                                                       \
            fprintf(stderr, __VA_ARGS__);                                                                              \
            fputc('\n', stderr);                                                                                       \
        }                                                                                                              \
    } while (0)

// ---- ramp ----------------------------------------------------------------------------

static void test_ramp_reference(void) {
    static const int vagues[] = {0, 1, 2, 3, 16, 64, 128, 200, 255};
    int mismatches = 0;
    for (size_t vi = 0; vi < sizeof(vagues) / sizeof(vagues[0]); vi++) {
        const int vague = vagues[vi];
        const double v = vague < 1 ? 1.0 : (double)vague;
        for (uint32_t t = 0; t <= T_ONE; t += (t < T_ONE - 257 ? 257 : 1)) {
            for (int m = 0; m < 256; m++) {
                double x = ((double)t / 65536.0 * (255.0 + v) - m) / v;
                x = x < 0 ? 0 : (x > 1 ? 1 : x);
                const double ref = 255.0 * x;
                const double fl = floor(ref + 0.5);
                const int got = ramp_value(m, t, vague);
                const double frac = ref - floor(ref);
                const int ambiguous = fabs(frac - 0.5) < 1e-9;
                if (!(got == (int)fl || (ambiguous && (got == (int)floor(ref) || got == (int)ceil(ref))))) {
                    if (mismatches++ < 5) {
                        fprintf(stderr, "ramp m=%d t=%u V=%d got %d ref %.6f\n", m, t, vague, got, ref);
                    }
                }
            }
            if (t == T_ONE) {
                break;
            }
        }
    }
    CHECK(mismatches == 0, "ramp_value differs from the real-valued reference in %d cases", mismatches);
}

static void test_ramp_edges(void) {
    for (int vague = 0; vague <= 255; vague++) {
        int bad0 = 0, bad1 = 0, mono_m = 0, same01 = 0;
        for (int m = 0; m < 256; m++) {
            bad0 += ramp_value(m, 0, vague) != 0;
            bad1 += ramp_value(m, T_ONE, vague) != 255;
            if (m > 0) {
                mono_m += ramp_value(m, T_ONE / 2, vague) > ramp_value(m - 1, T_ONE / 2, vague);
            }
            if (vague == 0) {
                same01 += ramp_value(m, 12345, 0) != ramp_value(m, 12345, 1);
            }
        }
        CHECK(bad0 == 0, "t=0 must give 0 for all m (V=%d, %d bad)", vague, bad0);
        CHECK(bad1 == 0, "t=1 must give 255 for all m (V=%d, %d bad)", vague, bad1);
        CHECK(mono_m == 0, "ramp must not increase with m (V=%d)", vague);
        CHECK(same01 == 0, "V=0 must behave as V=1");
    }
    int mono_t = 0;
    for (int m = 0; m < 256; m += 5) {
        int prev = 0;
        for (uint32_t t = 0; t <= T_ONE; t += 64) {
            const int r = ramp_value(m, t, 77);
            mono_t += r < prev;
            prev = r;
        }
    }
    CHECK(mono_t == 0, "ramp must not decrease with t");
    CHECK(ramp_value(0, T_ONE + 5000, 10) == 255, "t beyond 1 clamps");
}

// ---- conversions and CLUTs -----------------------------------------------------------

static void test_conversions(void) {
    int bad = 0;
    for (uint32_t v = 0; v < 65536; v++) {
        bad += ge_8888_to_565(ge_565_to_8888((uint16_t)v)) != v;
    }
    CHECK(bad == 0, "565 -> 8888 -> 565 must be the identity (%d bad)", bad);

    uint8_t lut[256];
    uint16_t pal16[256];
    uint32_t pal32[256];
    for (int m = 0; m < 256; m++) {
        lut[m] = (uint8_t)(255 - m);
    }
    clut_5650_from_lut(pal16, lut);
    clut_dprime_from_lut(pal32, lut);
    int bad_d = 0, bad_dp = 0;
    for (int m = 0; m < 256; m++) {
        // (d): the 5650 CLUT entry goes through GE expansion then truncation unchanged,
        // and its high byte is the ramp.
        const uint16_t written = ge_8888_to_565(ge_565_to_8888(pal16[m]));
        bad_d += written != pal16[m] || (written >> 8) != lut[m] || (written & 0xFF) != 0;
        // (d'): the 8888 entry truncates to exactly (a << 8).
        bad_dp += ge_8888_to_565(pal32[m]) != (uint16_t)(lut[m] << 8);
    }
    CHECK(bad_d == 0, "(d) CLUT round trip (%d bad)", bad_d);
    CHECK(bad_dp == 0, "(d') CLUT entries (%d bad)", bad_dp);
    CHECK(ge_8888_to_565(DPRIME_PMSKC) == 0x00FF, "(d') colour mask must cover exactly the low byte, got %04x",
          ge_8888_to_565(DPRIME_PMSKC));

    clut_alpha8888_from_lut(pal32, lut);
    int bad_a = 0;
    for (int m = 0; m < 256; m++) {
        bad_a += pal32[m] != ((uint32_t)lut[m] << 24);
    }
    CHECK(bad_a == 0, "(a') CLUT entries");
}

static void test_blend_model(void) {
    int bad_fix = 0, bad_zero = 0;
    for (int c = 0; c < 256; c++) {
        bad_fix += ge_mul(c, 255) != c;
        bad_zero += ge_mul(c, 0) != 0;
    }
    CHECK(bad_fix == 0, "FIX 0xFF factor must pass colours through exactly");
    CHECK(bad_zero == 0, "factor 0 must give 0");
    CHECK(ge_blend_add(200, 255, 200, 255) == 255, "sum saturates");
    // dst alpha 255 keeps dst, 0 takes the snapshot, alpha byte untouched.
    const uint32_t snap = 0x00123456u, dst = 0x00ABCDEFu;
    CHECK(ge_dst_alpha_composite(snap, dst | 0xFF000000u) == (dst | 0xFF000000u), "alpha 255 keeps dst");
    CHECK(ge_dst_alpha_composite(snap, dst) == snap, "alpha 0 takes the snapshot");
    // Model vs ideal blend: report only (the PSP is compared against the model, not the ideal).
    int worst = 0;
    for (int a = 0; a < 256; a += 3) {
        for (int s = 0; s < 256; s += 5) {
            for (int d = 0; d < 256; d += 7) {
                const int m = ge_blend_add(s, 255 - a, d, a);
                const int ideal = (int)floor((s * (255.0 - a) + d * (double)a) / 255.0 + 0.5);
                const int e = abs(m - ideal);
                worst = e > worst ? e : worst;
            }
        }
    }
    CHECK(worst <= 2, "GE blend model drifts %d LSB from the ideal blend", worst);
}

// ---- colour matrices -----------------------------------------------------------------

static void test_color_matrix(const ColorMatrix *cm, const char *name) {
    static uint32_t lut[3][256], lut10[3][256];
    cm_build_luts(cm, lut);
    cm_build_luts10(cm, lut10);
    int worst = 0, cpu_mismatch = 0;
    long long exact = 0;
    for (uint32_t px = 0; px < (1u << 24); px++) {
        const uint32_t a = cm_apply_lut(lut, px), b = cm_apply_exact(cm, px);
        const int e = rgb_max_absdiff(a, b);
        worst = e > worst ? e : worst;
        exact += e == 0;
        cpu_mismatch += cm_apply_lut10(lut10, px | 0xAB000000u) != a;
    }
    CHECK(cpu_mismatch == 0, "%s: CPU 10-bit-lane filter must equal the GE LUT model (%d differ)", name, cpu_mismatch);
    CHECK(worst <= 2, "%s: 3-pass LUT model must stay within 2 LSB of exact over all 2^24 colours (worst %d)", name,
          worst);
    printf("%s: 3-pass LUT model bit-exact vs exact rounding for %lld of 16777216 colours\n", name, exact);

    static uint32_t lut565[3][256];
    cm_build_luts_565(cm, lut565);
    int worst565 = 0;
    for (uint32_t px = 0; px < 65536; px++) {
        const int e = rgb_max_absdiff(cm_apply_lut_565(lut565, (uint16_t)px), cm_apply_exact_565(cm, (uint16_t)px));
        worst565 = e > worst565 ? e : worst565;
    }
    CHECK(worst565 <= 2, "%s: T16 LUT model within 2 LSB (worst %d)", name, worst565);
    // Alpha of the LUT entries is 0xFF and the outputs carry no alpha.
    CHECK((lut[0][17] >> 24) == 0xFF, "%s: LUT alpha", name);
    CHECK((cm_apply_lut(lut, 0xFFFFFFFFu) >> 24) == 0, "%s: output alpha 0", name);
}

// ---- CRC, swizzle, content -----------------------------------------------------------

static void test_crc(void) {
    CHECK(crc32_buf("123456789", 9) == 0xCBF43926u, "CRC-32 check value");
    CHECK(crc32_buf("", 0) == 0, "CRC-32 of empty input");
    uint32_t fb[4 * 8];
    for (int i = 0; i < 32; i++) {
        fb[i] = 0x01020304u * (uint32_t)i;
    }
    uint32_t packed[3 * 4];
    for (int y = 0; y < 4; y++) {
        memcpy(packed + y * 3, fb + y * 8, 12);
    }
    CHECK(crc32_fb32(fb, 8, 3, 4) == crc32_buf(packed, sizeof(packed)), "crc32_fb32 covers only the visible region");
}

static void test_swizzle(void) {
    enum { WB = 64, H = 16 };
    static uint8_t in[WB * H], out[WB * H];
    uint32_t s = 7;
    for (int i = 0; i < WB * H; i++) {
        in[i] = (uint8_t)xs32(&s);
    }
    swizzle_tex(out, in, WB, H);
    int bad = 0;
    for (int y = 0; y < H; y++) {
        for (int x = 0; x < WB; x++) {
            bad += out[swizzle_offset(x, y, WB)] != in[y * WB + x];
        }
    }
    CHECK(bad == 0, "swizzle layout (%d bad)", bad);
    CHECK(swizzle_offset(16, 0, WB) == 128, "second block starts at 128");
    CHECK(swizzle_offset(0, 8, WB) == (size_t)(WB / 16) * 128, "second block row");
    CHECK(swizzle_offset(0, 1, WB) == 16, "rows inside a block are 16 bytes apart");
}

static void test_content(void) {
    static uint8_t mask[SCR_H * FB_STRIDE];
    gen_rule_mask(mask, FB_STRIDE, SCR_W, SCR_H, 99);
    int seen[256] = {0}, levels = 0;
    for (int y = 0; y < SCR_H; y++) {
        for (int x = 0; x < SCR_W; x++) {
            seen[mask[y * FB_STRIDE + x]] = 1;
        }
    }
    for (int i = 0; i < 256; i++) {
        levels += seen[i];
    }
    CHECK(levels == 256, "rule mask must contain every level (has %d)", levels);

    uint8_t vag[16 * 8];
    gen_vag_low(vag, 8, 3);
    CHECK(vag[1] == 0x06 && vag[16 * 7 + 1] == 0x03 && vag[16 * 3 + 1] == 0x02, "VAG loop flags");
    CHECK(vag[0] == 0x0C, "VAG shift/filter byte");
}

// ---- fmt -----------------------------------------------------------------------------

static void test_fmt(void) {
    char buf[256];
    KvBuf kb;
    kv_init(&kb, buf, sizeof(buf));
    kv_int(&kb, "a.b", 12);
    kv_set_prefix(&kb, "ms.333.");
    kv_hex32(&kb, "Crc A", 0xDEADBEEFu);
    kv_milli(&kb, "x", -1234567);
    kv_str(&kb, "s", "two\nlines");
    size_t n;
    const char *p = kv_pending(&kb, &n);
    const char *want = "a.b=12\nms.333.crc_a=0xdeadbeef\nms.333.x=-1234.567\nms.333.s=two lines\n";
    CHECK(n == strlen(want) && memcmp(p, want, n) == 0, "kv output:\n%.*s", (int)n, p);
    kv_clear(&kb);
    kv_pending(&kb, &n);
    CHECK(n == 0, "kv_clear empties the buffer");

    char t[32];
    CHECK(strcmp(fmt_milli(t, sizeof(t), 0), "0.000") == 0, "milli 0 -> %s", t);
    CHECK(strcmp(fmt_milli(t, sizeof(t), 1234), "1.234") == 0, "milli 1234 -> %s", t);
    CHECK(strcmp(fmt_milli(t, sizeof(t), -5), "-0.005") == 0, "milli -5 -> %s", t);
    CHECK(strcmp(fmt_milli(t, sizeof(t), 1000), "1.000") == 0, "milli 1000 -> %s", t);
    fmt_milli(t, sizeof(t), LLONG_MIN);
    CHECK(strcmp(t, "-9223372036854775.808") == 0, "milli LLONG_MIN -> %s", t);

    char small[16];
    kv_init(&kb, small, sizeof(small));
    CHECK(kv_int(&kb, "k", 1) == 0, "short line fits");
    CHECK(kv_str(&kb, "long_key", "long_value") == -1 && kb.overflow, "overflow is reported");
    p = kv_pending(&kb, &n);
    CHECK(n == 4 && memcmp(p, "k=1\n", 4) == 0, "an overflowing line is dropped whole");
}

// ---- stats ---------------------------------------------------------------------------

static void test_stats(void) {
    uint32_t a[100];
    for (int i = 0; i < 100; i++) {
        a[i] = (uint32_t)(100 - i); // 100..1
    }
    Summary s;
    summarize(a, 100, &s);
    CHECK(s.min == 1 && s.max == 100 && s.p50 == 50 && s.p99 == 99, "summary 1..100: %u %u %u %u", s.min, s.p50, s.p99,
          s.max);
    CHECK(s.mean_milli == 50500, "mean of 1..100 = 50.5 (%lld)", s.mean_milli);
    uint32_t one = 7;
    summarize(&one, 1, &s);
    CHECK(s.min == 7 && s.p50 == 7 && s.p99 == 7 && s.mean_milli == 7000, "single sample");
    summarize(NULL, 0, &s);
    CHECK(s.n == 0 && s.max == 0, "empty");

    uint32_t r[1000], st = 5;
    for (int i = 0; i < 1000; i++) {
        r[i] = xs32(&st) % 5000;
    }
    u32_sort(r, 1000);
    int sorted = 1;
    for (int i = 1; i < 1000; i++) {
        sorted &= r[i - 1] <= r[i];
    }
    CHECK(sorted, "heap sort");
    CHECK(pct_sorted(r, 1000, 990) == r[989], "p99 nearest rank of 1000 is the 990th");
}

int main(void) {
    test_ramp_reference();
    test_ramp_edges();
    test_conversions();
    test_blend_model();
    test_color_matrix(&CM_GREY, "grey");
    test_color_matrix(&CM_SEPIA, "sepia");
    test_crc();
    test_swizzle();
    test_content();
    test_fmt();
    test_stats();
    printf("host_tests: %d checks, %d failed\n", g_checks, g_failed);
    return g_failed ? 1 : 0;
}
