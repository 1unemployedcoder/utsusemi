// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// GE benchmark items B1-B13: shared resources, pass builders and checks.
#ifndef BENCH_GESUITE_H
#define BENCH_GESUITE_H

#include <stdint.h>

#include "bench.h"
#include "ge.h"

typedef struct {
    uint8_t *mask;     // T8 rule mask 512x272, linear (reference copy in RAM)
    uint8_t *mask_swz; // swizzled copy; uploaded to VRAM at OFF_MASK
    uint32_t *noise;   // 512x272 8888 noise incl. alpha (RAM texture / initial patterns)
    uint32_t *grad;    // 512x272 8888 gradient
    uint32_t *snap;    // 512x272 8888 "old scene" snapshot content (also uploaded to VRAM)
    uint32_t *rb;      // readback buffers, 512x272x4 each
    uint32_t *rb2;
    uint16_t *pal16[2]; // 256-entry CLUTs, ping-pong
    uint32_t *pal32[2];
    int reps;   // timing repetitions per measurement
    int frames; // B5 frames
    int b10_frames;
} GeRes;
extern GeRes g_ge;

void ge_prepare(void);
void ge_suite(const Clock *c);

// Items.
void b1_fetch(const Clock *c, int with_sas);
void b2_alpha_survives(const Clock *c);
void b3_alias(const Clock *c);
void b4_composite(const Clock *c);
void b5_transition(const Clock *c, int with_sas);
void b6_fallbacks(const Clock *c);
void b7_copyimage(const Clock *c);
void b8_rtt(const Clock *c);
void b9_filters(const Clock *c);
void b10_palette(const Clock *c);
void b11_untextured(const Clock *c);
void b12_dither(const Clock *c);

// Pass builders (emit into the list being built).
void emit_alias_pass(uint32_t fb_off, const uint16_t *pal, int strip);
void emit_dprime_pass(uint32_t fb_off, const uint32_t *pal32);
void emit_composite(const void *snap_tex);
void emit_fill_from(uint32_t fb_off, const void *tex, int psm, int swizzle); // opaque 1:1 copy

// Checks over the visible 480x272 region of a readback (stride 512).
// Alpha bytes compared with ramp[mask] at the same pixel and with the whole image shifted
// by one texel (right/left/down/up); a pass needs 100% in one of them.
typedef struct {
    int exact, shift_p1, shift_m1, shift_vp1, shift_vm1;
} AlphaMatch;
void alpha_match(const uint32_t *fb, const uint8_t lut[256], AlphaMatch *r);
int alpha_match_pass(const AlphaMatch *r);
int count_alpha_equal(const uint32_t *a, const uint32_t *b);
int count_rgb_equal(const uint32_t *a, const uint32_t *b);
uint32_t fb_crc(const uint32_t *fb);

// Puts `src` (512x272 8888) into VRAM at `off` and waits until it is there.
void fb_load(uint32_t off, const uint32_t *src);
void fb_read(uint32_t *dst, uint32_t off);

// Timing helper: runs `list` once to warm up, then reps times; writes summary keys.
void time_list(const char *key, const void *list, int reps, Summary *out);

#endif
