// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The runtime's integer and fixed-point arithmetic (C-FLT-1: no double, prefer integers): Q16.16
// products and quotients, the lerps of tweens in their two domains (render.md section 2), curve-table
// evaluation (ADR-0019; the tables of spec/formats.toml key.curve), sine and cosine, and the CRC32 of
// packs and saves. Pure functions without state: any thread may call every one.
// Conventions: Q16.16 values are int32_t or uint32_t with 0x10000 = 1.0; a fixed-point product or
// quotient rounds toward minus infinity (floor), the reference's own rounding for integer quantities
// (analysis note A-8 section 3.5); a result that does not fit its type is a failed US_ASSERT.

#ifndef US_BASE_H
#define US_BASE_H

#include <stdint.h>

#include "base/us_compiler.h"

// 1.0 in Q16.16; also the end value of an eased factor (us_base_curve_at) and of a lerp's factor.
#define US_BASE_ONE 0x10000u

// The samples of one curve table (spec/formats.toml key.curve.samples): u16 values, 0 = 0.0 and 0xFFFF =
// 1.0, the curve at u = i / (samples - 1).
#define US_BASE_CURVE_SAMPLES 257u

// floor(a * b / 65536): a Q16.16 product (a scale times a length, two scales). The result must fit int32.
US_THREADS(any)
int32_t us_base_mul_q16(int32_t a, int32_t b);

// floor(a * 65536 / b): a Q16.16 quotient (a length divided by a stored scale); b != 0 and the result must
// fit int32 (both asserted).
US_THREADS(any)
int32_t us_base_div_q16(int32_t a, int32_t b);

// a + floor((b - a) * f / 65536) for an eased factor f in 0 .. US_BASE_ONE: exactly a at f = 0 and b at
// f = US_BASE_ONE (a larger f is taken as US_BASE_ONE). A tween's value in its own domain (positions,
// levels, angles; render.md section 2), the reference's floor for every sign of the delta (A-8 3.5).
US_THREADS(any)
int32_t us_base_lerp(int32_t a, int32_t b, uint32_t f);

// The lerp of a layer scale in the reciprocal domain (render.md section 2, `XFORM` scale_reciprocal and the
// zoom-through): 1/s = 1/s0 + (1/s1 - 1/s0) * f / 65536, returned as the Q16.16 scale s; exactly s0 at
// f = 0 and s1 at f >= US_BASE_ONE. s0 and s1 are Q16.16 scales of at least 1/256 (0x100, asserted);
// the reciprocal is carried with 32 fraction bits, so the error stays below one unit of the result for
// every scale the game uses (A-8 measured the reference's own step at 0.76 % near 640x).
US_THREADS(any)
uint32_t us_base_lerp_recip(uint32_t s0, uint32_t s1, uint32_t f);

// The eased factor of a tween at `elapsed` of `duration` (the same unit, e.g. microseconds of scene time):
// the curve table `samples` (US_BASE_CURVE_SAMPLES values) at u = elapsed / duration, interpolated
// linearly between samples, as 0 .. US_BASE_ONE (rounded to the nearest unit). `samples` NULL is the exact
// linear shape. elapsed >= duration, and duration 0, give exactly US_BASE_ONE (A-8 3.2: the end state is
// exact). Agrees with the converter's ir.curves CurveTable.at within one unit.
US_THREADS(any)
uint32_t us_base_curve_at(const uint16_t *samples, uint32_t elapsed, uint32_t duration);

// A binary angle: a whole turn is 2^32, so an angle wraps by itself. us_base_turn_of_centideg converts the
// bytecode's `angle` (degrees x 100, clockwise as the op gives it) to one, to the nearest unit.
US_THREADS(any)
uint32_t us_base_turn_of_centideg(int32_t centideg);

// sin of a binary angle in Q16.16 (-65536 .. 65536), truncated toward zero; within one unit of the exact
// value, exact at the quarter turns.
US_THREADS(any)
int32_t us_base_sin(uint32_t turn);

// cos of a binary angle in Q16.16, as us_base_sin(turn + a quarter turn).
US_THREADS(any)
int32_t us_base_cos(uint32_t turn);

// The CRC-32 of zlib and PNG (reflected polynomial 0xEDB88320, initial and final value 0xFFFFFFFF;
// Python's zlib.crc32) of `bytes` bytes at `data`, continuing `crc`: pass 0 to start; a buffer
// checksummed in pieces gives the CRC of the whole. The pack header and index checks and the save
// records (spec/formats.toml pack.header, save.*).
US_THREADS(any)
uint32_t us_base_crc32(uint32_t crc, const void *data, uint32_t bytes);

#endif // US_BASE_H
