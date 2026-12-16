// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// Pure pixel math shared by the PSP bench and the host unit tests: the rule-transition
// alpha ramp, CLUT builders, the GE's colour conversions and blend arithmetic, colour-matrix
// filter models, CRC32, texture swizzling and synthetic test content. No PSPSDK dependency.
#ifndef BENCH_PIXMATH_H
#define BENCH_PIXMATH_H

#include <stddef.h>
#include <stdint.h>

#define SCR_W      480
#define SCR_H      272
#define FB_STRIDE  512
#define SCR_PIXELS (SCR_W * SCR_H)

// Transition position t in [0, 1] as Q16: 0 .. T_ONE inclusive.
#define T_ONE 65536u

// ramp_t(m) = clamp((t * (255 + V) - m) / V, 0, 1) scaled to 0..255, rounded half up.
// V is the vague (soft-edge) width in mask levels; V < 1 is treated as 1 (hard edge), so
// t = 0 gives 0 for every m and t = 1 gives 255 for every m.
int ramp_value(int m, uint32_t t_q16, int vague);
void ramp_lut(uint8_t lut[256], uint32_t t_q16, int vague);

// CLUT for technique (d): 16-bit 5650 entries whose high byte is the ramp; drawn into the
// framebuffer aliased as 5650 at twice the stride, the high byte of every odd 16-bit pixel
// lands in the 8888 alpha byte.
void clut_5650_from_lut(uint16_t pal[256], const uint8_t lut[256]);
// CLUT for the stencil bit-plane fallback (a'): alpha = ramp, RGB = 0.
void clut_alpha8888_from_lut(uint32_t pal[256], const uint8_t lut[256]);
// CLUT for (d'): an 8888 colour whose GE 8888->565 conversion is exactly (a << 8).
uint32_t dprime_entry(uint8_t a);
void clut_dprime_from_lut(uint32_t pal[256], const uint8_t lut[256]);
// Colour write mask (GE PMSKC, 8888 layout) that protects the low byte of a 565 pixel:
// R5 (bits 0-4) and the low three bits of G6 (bits 5-7).
#define DPRIME_PMSKC 0x001CF8u

// The GE's format conversions (8888 is R in bits 0-7, A in bits 24-31).
uint16_t ge_8888_to_565(uint32_t c);
uint32_t ge_565_to_8888(uint16_t c); // alpha 0xFF

// GE blend arithmetic: each product is ((2c + 1)(2f + 1)) >> 10, the sum saturates at 255.
int ge_mul(int c, int f);
int ge_blend_add(int s, int sf, int d, int df);
// Expected result of blending snapshot texel `snap` over framebuffer pixel `dst` with
// GU_ADD, GU_ONE_MINUS_DST_ALPHA, GU_DST_ALPHA; the alpha byte of dst is kept.
uint32_t ge_dst_alpha_composite(uint32_t snap, uint32_t dst);

// Colour matrices in thousandths; row = output channel, column = input channel (R, G, B).
typedef struct {
    int16_t m[3][3];
} ColorMatrix;
extern const ColorMatrix CM_GREY;
extern const ColorMatrix CM_SEPIA;

// lut[c][v]: contribution of input channel c at value v to (R, G, B), packed as 8888 with
// alpha 0xFF; each component is round(m[k][c] * v / 1000). These are the three CLUTs of
// the 3-pass depal filter.
void cm_build_luts(const ColorMatrix *cm, uint32_t lut[3][256]);
// Integer model of the 3-pass filter: per output channel, saturating sum of the three
// LUT entries. Result alpha is 0.
uint32_t cm_apply_lut(const uint32_t lut[3][256], uint32_t px);
// Exact reference (infinite precision, rounded half up, clamped). Result alpha is 0.
uint32_t cm_apply_exact(const ColorMatrix *cm, uint32_t px);
// Same, for a 5650 source: channels expanded the way the GE expands them.
uint32_t cm_apply_exact_565(const ColorMatrix *cm, uint16_t px);
// CLUTs for the T16-from-5650 variant: index = channel field (5/6/5 bits); entry =
// contribution of the GE-expanded 8-bit channel value. Unused entries are zero.
void cm_build_luts_565(const ColorMatrix *cm, uint32_t lut[3][256]);
// Integer model of the T16 3-pass filter on a 5650 pixel (fields as CLUT indices).
uint32_t cm_apply_lut_565(const uint32_t lut[3][256], uint16_t px);
// CPU pre-filter LUTs with 10-bit lanes: entry = R | G << 10 | B << 20 with the same
// rounded components as cm_build_luts; three entries sum without carrying between lanes
// (3 * 255 < 1024), so one add per input channel and a saturate per output channel.
void cm_build_luts10(const ColorMatrix *cm, uint32_t lut[3][256]);
static inline uint32_t cm_apply_lut10(const uint32_t lut[3][256], uint32_t px) {
    const uint32_t s = lut[0][px & 0xFF] + lut[1][(px >> 8) & 0xFF] + lut[2][(px >> 16) & 0xFF];
    // Signed lanes let psp-gcc use the Allegrex `min` instruction for the saturation.
    int r = (int)(s & 0x3FF), g = (int)((s >> 10) & 0x3FF), b = (int)(s >> 20);
    r = r > 255 ? 255 : r;
    g = g > 255 ? 255 : g;
    b = b > 255 ? 255 : b;
    return (uint32_t)r | ((uint32_t)g << 8) | ((uint32_t)b << 16);
}
// Largest absolute per-channel difference over R, G, B.
int rgb_max_absdiff(uint32_t a, uint32_t b);

// CRC-32 (IEEE 802.3, reflected, init/xorout 0xFFFFFFFF).
uint32_t crc32_buf(const void *data, size_t n);
// CRC-32 of the visible w x h region of a 32-bit buffer with the given stride (pixels).
uint32_t crc32_fb32(const uint32_t *fb, int stride, int w, int h);

// PSP texture swizzle: 16-byte x 8-row blocks, row-major. width_bytes % 16 == 0,
// height % 8 == 0.
void swizzle_tex(uint8_t *out, const uint8_t *in, int width_bytes, int height);
// Offset of byte (xb, y) of a linear texture inside its swizzled copy.
size_t swizzle_offset(int xb, int y, int width_bytes);

// Deterministic content.
uint32_t xs32(uint32_t *state);
// Rule mask: diagonal ramp covering 0..255 plus a little noise, every level present.
void gen_rule_mask(uint8_t *dst, int stride, int w, int h, uint32_t seed);
void gen_noise_8888(uint32_t *dst, int stride, int w, int h, uint32_t seed);
void gen_gradient_8888(uint32_t *dst, int stride, int w, int h);
// Looping low-level VAG ADPCM: block 0 flagged loop start (6), last block loop end (3).
void gen_vag_low(uint8_t *dst, int blocks, uint32_t seed);

#endif
