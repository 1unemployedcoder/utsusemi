// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: analysis note A-17 (the filters, the rule ramp and the moves the model follows; observed, no code);
// the GE's blend product ((2c + 1)(2f + 1)) >> 10 (provenance.md PF-13; the PSP confirmed it on
// every pixel, Stage 0 B4, and bench/src/pixmath.c computed it so); PPSSPP's software renderer's bilinear
// sampling and texel modulation as lane E3 measured them with a probe EBOOT (black box, 2026-12-03): a
// pixel samples at its centre, the texel coordinate taken in sixteenths rounded down, weights of sixteenths
// in both directions summed and shifted by 8; a texel modulated by a colour byte c is t (c + 1) >> 8.
// The fx smoke's CPU model (main.c beside it): images of the screen's size, the GE's arithmetic, and the
// expected result of each fx pass computed from its inputs independently of fx's code.

#ifndef FX_SMOKE_MODEL_H
#define FX_SMOKE_MODEL_H

#include <stdbool.h>
#include <stdint.h>

#define MODEL_W 480u
#define MODEL_H 272u

// A screen-sized image, 0xAABBGGRR, one row after the other.
typedef struct model_img_t {
    uint32_t px[MODEL_H][MODEL_W];
} model_img_t;

// A texture image the model samples: w x h texels at `px` with `stride` texels per row.
typedef struct model_tex_t {
    const uint32_t *px;
    uint32_t w;
    uint32_t h;
    uint32_t stride;
} model_tex_t;

// Byte k (0 R, 1 G, 2 B, 3 A) of an 8888 colour.
uint32_t model_ch(uint32_t c, uint32_t k);

// The GE's blend product of a colour byte and a factor byte.
uint32_t model_mul(uint32_t c, uint32_t f);

// Per colour channel: sat(s x sf + d x df) (subtract: max(0, s x sf - d x df)), the factors grey bytes; d's alpha
// kept.
uint32_t model_blend(uint32_t s, uint32_t sf, uint32_t d, uint32_t df, bool subtract);

// The texture coordinate in sixteenths that a sprite from c0 to c1 (sixteenths of a pixel) with texels t0 to t1
// samples at pixel p's centre, rounded down.
int32_t model_coord(int32_t p, int32_t c0, int32_t c1, int32_t t0, int32_t t1);

// The bilinear sample of `t` at (u, v) in sixteenths of a texel (the texel's centre is at 8), the texture's
// edges clamped.
uint32_t model_bilinear(const model_tex_t *t, int32_t u, int32_t v);

// A texel modulated by the grey byte c.
uint32_t model_modulate(uint32_t t, uint32_t c);

// A-17 section 5.3: the new picture's weight in 1/256 that mask level m has at progress p (0 .. 256) with softness
// soft (0 .. 15).
uint32_t model_rule_weight(uint32_t m, uint32_t p, uint32_t soft);

// A weight x / 256 as the GE blend factor fx.h states: x - 1 (0 at 0).
uint32_t model_weight_factor(uint32_t x);

// A-17's mix per colour byte: a + floor((b - a) x / 256), a's alpha kept.
uint32_t model_mix(uint32_t a, uint32_t b, uint32_t x);

// A-17 section 4: the colour filter of kind `kind` (0 blend, 1 add, 2 luma, 3 negative) with colour c at strength
// level on pixel px (the alpha byte zero).
uint32_t model_filter(uint32_t kind, uint32_t c, uint32_t level, uint32_t px);

// The reduction factor of a box of width w under BLUR's factor_shift (render.md section 7): the width's own (one up
// to 7, from 9 the largest power of two at most w / 4) times two to the shift, between one and f_max; two for a
// factor of one past the narrow path's margin (w above 65, fx.h).
uint32_t model_blur_factor(uint32_t w, int32_t shift);

// The blur of `in` at f = 1 (odd w up to 65) as fx draws it: pair taps of floored averages, the single tap, 8-bit
// weights (2 / w and 1 / w as their cumulative sums rounded), the GE's products.
void model_blur_narrow(const model_img_t *in, uint32_t w, model_img_t *out);

// The blur of `in` at f >= 2 as fx draws it: margins, the reduction by f, the reduced box, the upsampling.
void model_blur_wide(const model_img_t *in, uint32_t w, uint32_t f, model_img_t *out);

// The exact box of width w at pixel (x, y) of `in`, the row's edge pixels repeated beyond it: per channel the mean
// rounded to nearest.
uint32_t model_box_exact(const model_img_t *in, uint32_t w, uint32_t x, uint32_t y);

#endif // FX_SMOKE_MODEL_H
