// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: the GE's blend product ((2c + 1)(2f + 1)) >> 10 (provenance.md PF-13).
// What the GE regression probes share (reg_ge.c, reg_ge2.c): a colour byte, the GE's blend product, the candidate
// formulas of a texel modulated by a vertex byte, and one probe: a frame drawn, every pixel of a rectangle compared
// with its exact model, the bad pixels (through hw_measure), the largest difference, the frame's CRC and the verdict.

#ifndef HW_REG_H
#define HW_REG_H

#include <stdbool.h>
#include <stdint.h>

#include "gpu/gpu.h"
#include "hw.h"

// Byte k (0 red, 1 green, 2 blue, 3 alpha) of a 0xAABBGGRR colour.
uint32_t hw_ch(uint32_t c, uint32_t k);
// The GE's product of a colour byte and a factor byte.
uint32_t hw_mul(uint32_t c, uint32_t f);
// The candidate formulas of texel byte t modulated by vertex byte c: 0 PPSSPP's t (c + 1) >> 8, 1 the blend product,
// 2 rounded, 3 floored; their names in the results.
#define HW_FORMULAS 4u
uint32_t hw_formula(uint32_t f, uint32_t t, uint32_t c);
extern const char *const hw_formula_name[HW_FORMULAS];
// A probe's exact model: the colour pixel (x, y) must have.
typedef uint32_t (*hw_model_t)(uint32_t x, uint32_t y);
// Draws one frame by `draw`, compares the rectangle `r` with `want` (colour bytes, or all four with `alpha`) and writes
// reg.ge.<name>.bad_px, .max_diff, .crc and the verdict reg.ge.<name>: pass at most `tolerance` per channel (0: exact).
void hw_probe(const char *name, hw_draw_t draw, hw_model_t want, const us_gpu_rect_t *r, bool alpha, uint32_t tolerance,
              const char *why);

#endif // HW_REG_H
