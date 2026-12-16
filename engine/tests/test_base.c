// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module base (C-TEST-1): the error table generated from spec/errors.toml, the
// fixed-point arithmetic, curve tables against the converter's evaluation, sine and cosine, CRC32 against
// its bitwise definition, the save writer interface, and US_ASSERT's fatal path (in child processes).

#include <stdint.h>
#include <string.h>

#include "base/base.h"
#include "base/us_assert.h"
#include "base/us_errors.h"
#include "base/us_serial.h"
#include "gen/us_formats.h"
#include "us_test.h"
#include "us_test_death.h"

// the curve table's sample count is the format's (base cannot include gen; this test sees both)
_Static_assert(US_BASE_CURVE_SAMPLES == US_FORMATS_KEY_CURVE_SAMPLES, "curve samples differ from formats.toml");

static void test_errors(void) {
    US_TEST_CHECK(strcmp(us_err_name(US_OK), "US_OK") == 0);
    US_TEST_CHECK(strcmp(us_err_name(US_E_VM_BAD_OP), "US_E_VM_BAD_OP") == 0);
    US_TEST_CHECK(strcmp(us_err_name(US_E_IO_READ), "US_E_IO_READ") == 0);
    US_TEST_CHECK(us_err_severity(US_E_VM_BAD_OP) == US_ERR_SEVERITY_FATAL);
    US_TEST_CHECK(us_err_severity(US_E_IO_READ) == US_ERR_SEVERITY_RETRY);
    US_TEST_CHECK(us_err_message(US_E_IO_READ)[0] != '\0');
    US_TEST_CHECK(strcmp(us_err_message(US_OK), "") == 0);
    // an error code is negative and carries its family in the second byte (ADR-0053)
    US_TEST_CHECK(US_E_VM_BAD_OP < 0 && -(int)US_E_VM_BAD_OP / 256 == (int)US_ERR_FAMILY_VM);
}

static void test_fixed_point(void) {
    const int32_t one = (int32_t)US_BASE_ONE;
    US_TEST_CHECK(us_base_mul_q16(3 * one, 2 * one) == 6 * one);
    US_TEST_CHECK(us_base_mul_q16(one / 2, 5) == 2);   // 2.5 floors to 2
    US_TEST_CHECK(us_base_mul_q16(-one / 2, 5) == -3); // -2.5 floors to -3
    US_TEST_CHECK(us_base_mul_q16(-1, 1) == -1);
    US_TEST_CHECK(us_base_div_q16(one, 2 * one) == one / 2);
    US_TEST_CHECK(us_base_div_q16(-1, 3 * one) == -1); // floor(-1/3)
    US_TEST_CHECK(us_base_div_q16(7 * one, -2 * one) == -7 * one / 2);
    US_TEST_CHECK(us_base_lerp(0, 100, 0) == 0);
    US_TEST_CHECK(us_base_lerp(0, 100, US_BASE_ONE) == 100);
    US_TEST_CHECK(us_base_lerp(0, 100, US_BASE_ONE / 2u) == 50);
    US_TEST_CHECK(us_base_lerp(0, -1, US_BASE_ONE / 2u) == -1); // the reference floors negative deltas too
    US_TEST_CHECK(us_base_lerp(-7, 9, 3u * US_BASE_ONE) == 9);  // a factor past the end is the end
    US_TEST_CHECK(us_base_lerp(INT32_MIN, INT32_MAX, US_BASE_ONE) == INT32_MAX);
    // the reciprocal lerp: exact ends; halfway from 1x to 2x is 1 / 0.75; 1x to 640x halfway is 1280/641
    US_TEST_CHECK(us_base_lerp_recip(US_BASE_ONE, 2u * US_BASE_ONE, 0) == US_BASE_ONE);
    US_TEST_CHECK(us_base_lerp_recip(US_BASE_ONE, 640u * US_BASE_ONE, US_BASE_ONE) == 640u * US_BASE_ONE);
    US_TEST_CHECK(us_base_lerp_recip(US_BASE_ONE, 2u * US_BASE_ONE, US_BASE_ONE / 2u) == 87381u);
    const uint32_t zoom = us_base_lerp_recip(US_BASE_ONE, 640u * US_BASE_ONE, US_BASE_ONE / 2u);
    US_TEST_CHECK(zoom >= 130866u && zoom <= 130868u); // 1280/641 * 65536 = 130867.27
}

// The converter's evaluation (ir/curves.py CurveTable.at) as an exact rational, times 65536: the sample
// pair around u = elapsed/duration interpolated linearly, over 65535. Returns the numerator over
// 65535 * duration.
static int64_t curve_exact_num(const uint16_t *t, uint32_t elapsed, uint32_t duration) {
    const uint64_t num = (uint64_t)elapsed * 256u;
    const uint64_t i = num / duration;
    const int64_t rem = (int64_t)(num % duration);
    const int64_t a = t[i];
    const int64_t b = t[i + 1u];
    return (a * (int64_t)duration + (b - a) * rem) * 65536;
}

static void test_curves(void) {
    static uint16_t table[US_BASE_CURVE_SAMPLES];
    // an ease-in table u^2 sampled as the converter samples it (round half up to 1/65535)
    for (uint32_t i = 0; i < US_BASE_CURVE_SAMPLES; i++) {
        table[i] = (uint16_t)((i * i * 65535u + 32768u) / 65536u);
    }
    US_TEST_CHECK(table[0] == 0u && table[256] == 65535u);
    US_TEST_CHECK(us_base_curve_at(table, 0, 1000) == 0u);
    US_TEST_CHECK(us_base_curve_at(table, 1000, 1000) == US_BASE_ONE); // the end is exact
    US_TEST_CHECK(us_base_curve_at(table, 5000, 1000) == US_BASE_ONE);
    US_TEST_CHECK(us_base_curve_at(table, 0, 0) == US_BASE_ONE); // no time: the end state
    US_TEST_CHECK(us_base_curve_at(NULL, 1, 4) == US_BASE_ONE / 4u);
    US_TEST_CHECK(us_base_curve_at(NULL, 2, 3) == 43691u); // 2/3 to the nearest unit
    // within one unit of the converter's value at every elapsed time of several durations (us and ms)
    const uint32_t durations[] = {
        1, 3, 17, 255, 256, 1000, 16683, 2000000, 2000000000u}; // the exact check needs 65535 * 65536 * duration < 2^63
    int worst_ok = 1;
    for (size_t d = 0; d < sizeof durations / sizeof durations[0]; d++) {
        const uint32_t dur = durations[d];
        const uint32_t step = dur > 5000u ? dur / 4999u : 1u;
        for (uint32_t e = 0; e < dur; e += step) {
            const int64_t exact = curve_exact_num(table, e, dur);
            const int64_t den = (int64_t)65535 * dur;
            const int64_t ours = (int64_t)us_base_curve_at(table, e, dur) * den;
            if (ours - exact > den || exact - ours > den) {
                worst_ok = 0;
            }
        }
    }
    US_TEST_CHECK(worst_ok);
}

static void test_trig(void) {
    const uint32_t q = 0x40000000u; // a quarter turn
    US_TEST_CHECK(us_base_sin(0) == 0);
    US_TEST_CHECK(us_base_sin(q) == 65536);
    US_TEST_CHECK(us_base_sin(2u * q) == 0);
    US_TEST_CHECK(us_base_sin(3u * q) == -65536);
    US_TEST_CHECK(us_base_cos(0) == 65536);
    US_TEST_CHECK(us_base_cos(2u * q) == -65536);
    US_TEST_CHECK(us_base_turn_of_centideg(9000) == q);
    US_TEST_CHECK(us_base_turn_of_centideg(-9000) == 3u * q);
    US_TEST_CHECK(us_base_turn_of_centideg(36000) == 0u);
    US_TEST_CHECK(us_base_turn_of_centideg(18000) == 2u * q);
    // trunc(sin(d degrees) * 65536) in double precision, within one unit: 1, 30, 45, 60 degrees
    const int32_t s1 = us_base_sin(us_base_turn_of_centideg(100));
    const int32_t s30 = us_base_sin(us_base_turn_of_centideg(3000));
    const int32_t s45 = us_base_sin(us_base_turn_of_centideg(4500));
    const int32_t s60 = us_base_sin(us_base_turn_of_centideg(6000));
    US_TEST_CHECK(s1 >= 1142 && s1 <= 1144);
    US_TEST_CHECK(s30 >= 32767 && s30 <= 32768);
    US_TEST_CHECK(s45 >= 46339 && s45 <= 46341);
    US_TEST_CHECK(s60 >= 56754 && s60 <= 56756);
    US_TEST_CHECK(us_base_cos(us_base_turn_of_centideg(6000)) >= 32767);
    US_TEST_CHECK(us_base_sin(us_base_turn_of_centideg(22500)) <= -46339); // the third quadrant is negative
}

static void test_trig_sweep(void) {
    const uint32_t q = 0x40000000u; // a quarter turn
    const int64_t one2 = (int64_t)(UINT64_C(1) << 32u);
    const int64_t tol = 262144; // sin^2 + cos^2 off by at most 2 * (|s| + |c|) + 2 units of 2^-32
    int sweep_ok = 1;
    int32_t prev = -1;
    for (uint32_t t = 0; t < q; t += 0x00100003u) {
        const int64_t sv = us_base_sin(t);
        const int64_t cv = us_base_cos(t);
        const int64_t norm = sv * sv + cv * cv - one2;
        // the symmetries are exact (odd; a half turn negates; sin(pi - x) = sin x), so every quadrant has
        // its sign; the first quadrant rises; sin^2 + cos^2 = 1 within the truncations
        if (us_base_sin(0u - t) != -sv || us_base_sin(t + 2u * q) != -sv || us_base_sin(2u * q - t) != sv) {
            sweep_ok = 0;
        }
        if (sv < prev || norm > tol || norm < -tol) {
            sweep_ok = 0;
        }
        prev = (int32_t)sv;
    }
    US_TEST_CHECK(sweep_ok);
}

// CRC-32 bit by bit, the definition the nibble table must reproduce.
static uint32_t crc_bitwise(const uint8_t *p, uint32_t n) {
    uint32_t c = 0xFFFFFFFFu;
    for (uint32_t i = 0; i < n; i++) {
        c ^= p[i];
        for (int k = 0; k < 8; k++) {
            c = (c & 1u) != 0u ? (c >> 1u) ^ 0xEDB88320u : c >> 1u;
        }
    }
    return ~c;
}

static void test_crc32(void) {
    static uint8_t buf[4099];
    US_TEST_CHECK(us_base_crc32(0, "123456789", 9) == 0xCBF43926u); // the standard check value
    US_TEST_CHECK(us_base_crc32(0, buf, 0) == 0u);
    uint32_t x = 12345u;
    for (size_t i = 0; i < sizeof buf; i++) {
        x = x * 1103515245u + 12345u;
        buf[i] = (uint8_t)(x >> 16u);
    }
    const uint32_t whole = us_base_crc32(0, buf, sizeof buf);
    US_TEST_CHECK(whole == crc_bitwise(buf, sizeof buf));
    US_TEST_CHECK(us_base_crc32(us_base_crc32(0, buf, 1000), buf + 1000, sizeof buf - 1000) == whole);
}

static void test_serial(void) {
    uint8_t rec[32];
    us_serial_t w;
    us_serial_writer(&w, rec, sizeof rec);
    us_serial_put_u8(&w, 0xA1);
    us_serial_put_u16(&w, 0xB2C3);
    us_serial_put_u32(&w, 0xD4E5F607u);
    us_serial_put_u64(&w, 0x0102030405060708u);
    us_serial_put_i32(&w, -2);
    us_serial_put_bytes(&w, "key", 3);
    US_TEST_CHECK(us_serial_status(&w) == US_OK && w.pos == 22u);
    // little-endian on the card, whatever the host
    US_TEST_CHECK(rec[0] == 0xA1 && rec[1] == 0xC3 && rec[2] == 0xB2 && rec[3] == 0x07 && rec[6] == 0xD4);
    US_TEST_CHECK(rec[7] == 0x08 && rec[14] == 0x01 && rec[15] == 0xFE && rec[18] == 0xFF && rec[19] == 'k');
    us_serial_t r;
    us_serial_reader(&r, rec, w.pos);
    char key[3];
    US_TEST_CHECK(us_serial_get_u8(&r) == 0xA1);
    US_TEST_CHECK(us_serial_get_u16(&r) == 0xB2C3);
    US_TEST_CHECK(us_serial_get_u32(&r) == 0xD4E5F607u);
    US_TEST_CHECK(us_serial_get_u64(&r) == 0x0102030405060708u);
    US_TEST_CHECK(us_serial_get_i32(&r) == -2);
    us_serial_get_bytes(&r, key, 3);
    US_TEST_CHECK(memcmp(key, "key", 3) == 0 && us_serial_status(&r) == US_OK && r.pos == w.pos);
    // past the end a reader fails once and stays failed: zeros, the bytes zero-filled
    US_TEST_CHECK(us_serial_get_u32(&r) == 0u && us_serial_status(&r) == US_E_SAVE_CORRUPT);
    us_serial_get_bytes(&r, key, 3);
    US_TEST_CHECK(key[0] == 0 && key[2] == 0 && r.pos == w.pos);
    // a writer without room fails with nothing half-written, and stays failed
    us_serial_writer(&w, rec, 5);
    us_serial_put_u32(&w, 1u);
    us_serial_put_u16(&w, 2u);
    us_serial_put_u8(&w, 3u);
    US_TEST_CHECK(us_serial_status(&w) == US_E_SAVE_FAILED && w.pos == 4u);
    US_TEST_CHECK(us_serial_get_u8(&w) == 0u); // a writer is no reader
}

static void assert_true(void) {
    US_ASSERT(1 + 1 == 2);
}

static const uint32_t k_assert_false_line = (uint32_t)__LINE__ + 2u; // the US_ASSERT two lines down
static void assert_false(void) {
    US_ASSERT(1 + 1 == 3);
}

static void test_assert(void) {
    const us_test_death_t ok = us_test_death(assert_true, true, false);
    US_TEST_CHECK(ok.returned && ok.hook_calls == 0 && !ok.trapped);
    // a failed US_ASSERT: the hook once, with US_E_ASSERT, this file's base name and the line; then the trap
    const us_test_death_t d = us_test_death(assert_false, true, false);
    US_TEST_CHECK(d.hook_calls == 1 && d.err == US_E_ASSERT && d.trapped && !d.returned);
    US_TEST_CHECK(strcmp(d.file, "test_base.c") == 0 && d.line == k_assert_false_line);
    // a panic inside the hook traps at once instead of entering it again
    const us_test_death_t n = us_test_death(assert_false, true, true);
    US_TEST_CHECK(n.hook_calls == 1 && n.trapped && !n.returned);
    // no hook registered: the trap alone
    const us_test_death_t bare = us_test_death(assert_false, false, false);
    US_TEST_CHECK(bare.hook_calls == 0 && bare.trapped && !bare.returned);
}

// The harness's bound on a forked child (us_test.h, which every fork helper arms): a child that never ends is ended by
// it, and its parent reads that from the child's status. This program's own child, bound to a second.
static void spin(void) {
    for (;;) {
    }
}

static void test_child_bound(void) {
    (void)fflush(stdout);
    const pid_t pid = fork();
    if (pid == 0) {
        us_test_child_bound(1u);
        spin();
    }
    int status = 0;
    US_TEST_CHECK(pid > 0 && waitpid(pid, &status, 0) == pid);
    US_TEST_CHECK(us_test_child_timed_out(status, "test_base: the bound's own test (expected)"));
}

int main(void) {
    test_child_bound();
    test_errors();
    test_fixed_point();
    test_curves();
    test_trig();
    test_trig_sweep();
    test_crc32();
    test_serial();
    test_assert();
    return us_test_result("test_base");
}
