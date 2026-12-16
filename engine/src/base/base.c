// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Integer and fixed-point arithmetic of base.h: Q16.16 products and quotients, the two lerps, curve-table
// evaluation and the sine kernel. Every intermediate is 64-bit; no floating point (C-FLT-1).

#include "base/base.h"

#include <stddef.h>

#include "base/us_assert.h"

// The sine kernel works in Q2.30: 1.0 = 2^30.
#define Q30 ((int64_t)(UINT64_C(1) << 30u))
// pi/2 in Q2.30, rounded to the nearest unit (1.5707963267948966 * 2^30).
#define HALF_PI_Q30 INT64_C(1686629713)
// 1/k in Q2.30, rounded: the Taylor coefficients' divisors become products.
#define INV_Q30(k) ((Q30 + (k) / 2) / (k))

// floor(a / b), b != 0 (C's division truncates toward zero).
static int64_t floor_div(int64_t a, int64_t b) {
    int64_t q = a / b;
    if (a % b != 0 && (a < 0) != (b < 0)) {
        q -= 1;
    }
    return q;
}

// floor(v / 2^k) for any sign: a division, not a shift, because a right shift of a negative value is
// implementation-defined in C11.
static int64_t floor_shift(int64_t v, uint32_t k) {
    return floor_div(v, (int64_t)(UINT64_C(1) << k));
}

static int32_t to_i32(int64_t v) {
    US_ASSERT(v >= INT32_MIN && v <= INT32_MAX);
    return (int32_t)v;
}

int32_t us_base_mul_q16(int32_t a, int32_t b) {
    return to_i32(floor_shift((int64_t)a * b, 16u));
}

int32_t us_base_div_q16(int32_t a, int32_t b) {
    US_ASSERT(b != 0);
    return to_i32(floor_div((int64_t)a * (int64_t)US_BASE_ONE, b));
}

int32_t us_base_lerp(int32_t a, int32_t b, uint32_t f) {
    if (f > US_BASE_ONE) {
        f = US_BASE_ONE;
    }
    // at f = 2^16 the shift is exact, so the end value is b itself; between, the result lies between a and b
    return (int32_t)(a + floor_shift(((int64_t)b - a) * (int64_t)f, 16u));
}

uint32_t us_base_lerp_recip(uint32_t s0, uint32_t s1, uint32_t f) {
    US_ASSERT(s0 >= 0x100u && s1 >= 0x100u);
    if (f == 0u) {
        return s0;
    }
    if (f >= US_BASE_ONE) {
        return s1;
    }
    // 1/s with 32 fraction bits: s is Q16.16, so 1/s = 2^48 / s; s >= 2^-8 keeps it below 2^40 and the
    // product with f below 2^56
    const int64_t one48 = (int64_t)(UINT64_C(1) << 48u);
    const int64_t r0 = one48 / s0;
    const int64_t r1 = one48 / s1;
    const int64_t r = r0 + floor_shift((r1 - r0) * (int64_t)f, 16u);
    const int64_t s = (one48 + r / 2) / r;
    US_ASSERT(s > 0 && s <= (int64_t)UINT32_MAX);
    return (uint32_t)s;
}

uint32_t us_base_curve_at(const uint16_t *samples, uint32_t elapsed, uint32_t duration) {
    if (duration == 0u || elapsed >= duration) {
        return US_BASE_ONE;
    }
    if (samples == NULL) {
        return (uint32_t)((((uint64_t)elapsed << 16u) + duration / 2u) / duration);
    }
    // the position in segments (US_BASE_CURVE_SAMPLES - 1 = 2^8 of them) with 16 fraction bits
    const uint64_t x = ((uint64_t)elapsed << 24u) / duration;
    const uint32_t i = (uint32_t)(x >> 16u);
    const int64_t frac = (int64_t)(x & 0xFFFFu);
    const int64_t a = samples[i];
    const int64_t b = samples[i + 1u];
    // the interpolated sample in units of 1/(65535 * 65536), then in units of 1/65536, to the nearest
    const int64_t v = a * 65536 + (b - a) * frac;
    US_ASSERT(v >= 0);
    return (uint32_t)((v + 32767) / 65535);
}

uint32_t us_base_turn_of_centideg(int32_t centideg) {
    const int64_t full = 36000;
    int64_t c = (int64_t)centideg % full;
    if (c < 0) {
        c += full;
    }
    return (uint32_t)((((uint64_t)c << 32u) + (uint64_t)full / 2u) / (uint64_t)full);
}

// a * b in Q2.30 for non-negative operands below 2^31, truncated
static int64_t mul_q30(int64_t a, int64_t b) {
    return (int64_t)(((uint64_t)a * (uint64_t)b) >> 30u);
}

// sin x and cos x for x in [0, pi/4] (Q2.30 radians): Taylor series to x^11 and x^12, whose next terms are
// below 2^-36 there, evaluated as nested products (Horner).
static int64_t sin_kernel(int64_t x) {
    const int64_t x2 = mul_q30(x, x);
    int64_t p = Q30 - mul_q30(x2, INV_Q30(110));
    p = Q30 - mul_q30(mul_q30(x2, INV_Q30(72)), p);
    p = Q30 - mul_q30(mul_q30(x2, INV_Q30(42)), p);
    p = Q30 - mul_q30(mul_q30(x2, INV_Q30(20)), p);
    p = Q30 - mul_q30(mul_q30(x2, INV_Q30(6)), p);
    return mul_q30(x, p);
}

static int64_t cos_kernel(int64_t x) {
    const int64_t x2 = mul_q30(x, x);
    int64_t p = Q30 - mul_q30(x2, INV_Q30(132));
    p = Q30 - mul_q30(mul_q30(x2, INV_Q30(90)), p);
    p = Q30 - mul_q30(mul_q30(x2, INV_Q30(56)), p);
    p = Q30 - mul_q30(mul_q30(x2, INV_Q30(30)), p);
    p = Q30 - mul_q30(mul_q30(x2, INV_Q30(12)), p);
    return Q30 - mul_q30(mul_q30(x2, INV_Q30(2)), p);
}

// sin of an angle in [0, a quarter turn) given as t / 2^30 of the quarter turn, in Q2.30
static int64_t sin_quarter(uint32_t t) {
    const int64_t half = (int64_t)(UINT64_C(1) << 29u); // an eighth of a turn
    if ((int64_t)t <= half) {
        return sin_kernel(mul_q30((int64_t)t, HALF_PI_Q30));
    }
    return cos_kernel(mul_q30(Q30 - (int64_t)t, HALF_PI_Q30));
}

int32_t us_base_sin(uint32_t turn) {
    const uint32_t quadrant = turn >> 30u;
    const uint32_t t = turn & 0x3FFFFFFFu;
    // the second and fourth quadrants mirror the first: sin(pi/2 + x) = sin(pi/2 - x)
    const int64_t m = (quadrant & 1u) != 0u ? sin_quarter((uint32_t)(Q30 - t)) : sin_quarter(t);
    const int32_t v = (int32_t)((uint64_t)m >> 14u); // Q2.30 to Q16.16, truncated (m is not negative)
    return quadrant >= 2u ? -v : v;
}

int32_t us_base_cos(uint32_t turn) {
    return us_base_sin(turn + 0x40000000u);
}
