// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// GE suite: shared resources, the pass builders every item reuses, readback checks.
#include "gesuite.h"

#include <malloc.h>
#include <string.h>

#include <pspkernel.h>

GeRes g_ge;

static void *xalloc(size_t n) {
    void *p = memalign(64, n);
    if (!p) {
        res_error("out of memory preparing GE resources");
        bench_finish(1);
    }
    memset(p, 0, n);
    return p;
}

void ge_prepare(void) {
    g_ge.mask = (uint8_t *)xalloc(MASK_BYTES);
    g_ge.mask_swz = (uint8_t *)xalloc(MASK_BYTES);
    gen_rule_mask(g_ge.mask, FB_STRIDE, SCR_W, SCR_H, 0x1234u);
    swizzle_tex(g_ge.mask_swz, g_ge.mask, FB_STRIDE, SCR_H);

    g_ge.noise = (uint32_t *)xalloc(FB_BYTES);
    g_ge.grad = (uint32_t *)xalloc(FB_BYTES);
    g_ge.snap = (uint32_t *)xalloc(FB_BYTES);
    g_ge.rb = (uint32_t *)xalloc(FB_BYTES);
    g_ge.rb2 = (uint32_t *)xalloc(FB_BYTES);
    gen_noise_8888(g_ge.noise, FB_STRIDE, FB_STRIDE, SCR_H, 0xA11CEu);
    gen_gradient_8888(g_ge.grad, FB_STRIDE, SCR_W, SCR_H);
    gen_noise_8888(g_ge.snap, FB_STRIDE, FB_STRIDE, SCR_H, 0x5EEDu);
    for (int i = 0; i < 2; i++) {
        g_ge.pal16[i] = (uint16_t *)xalloc(256 * sizeof(uint16_t));
        g_ge.pal32[i] = (uint32_t *)xalloc(256 * sizeof(uint32_t));
    }
    g_ge.reps = g_env.smoke ? 2 : 20;
    g_ge.frames = g_env.smoke ? 20 : 600;
    g_ge.b10_frames = g_env.smoke ? 4 : 120;
    sceKernelDcacheWritebackAll();
    ge_upload(OFF_MASK, g_ge.mask_swz, MASK_BYTES);

    res_prefix("ge.");
    res_hex("vram_fb0", OFF_FB0);
    res_hex("vram_fb1", OFF_FB1);
    res_hex("vram_scratch", OFF_SCRATCH);
    res_hex("vram_mask", OFF_MASK);
    res_int("vram_free_after_two_fbs", 0x200000 - 2 * FB_BYTES);
    // Empty call list: the fixed cost inside every timed region below.
    gl_reset();
    gl_begin();
    void *empty = gl_end();
    Summary s;
    time_list("empty_call_us", empty, g_ge.reps, &s);
    res_flush();
}

void ge_suite(const Clock *c) {
    b1_fetch(c, 0);
    b1_fetch(c, 1);
    b2_alpha_survives(c);
    b3_alias(c);
    b4_composite(c);
    b6_fallbacks(c);
    b7_copyimage(c);
    b8_rtt(c);
    b9_filters(c);
    b10_palette(c);
    b11_untextured(c);
    b12_dither(c);
    b5_transition(c, 0);
    b5_transition(c, 1);
    ge_show(OFF_FB1);
    ui_repaint();
}

// ---------------------------------------------------------------------------------------
// Pass builders

void emit_alias_pass(uint32_t fb_off, const uint16_t *pal, int strip) {
    // The back buffer as 5650 at twice the stride: every 8888 pixel is two 16-bit pixels,
    // and the high byte of the odd one is the 8888 alpha byte. 960x272 needs raw scissor
    // and region commands (sceGuScissor is limited to the display size).
    ge_fb(fb_off, GU_PSM_5650, 2 * FB_STRIDE);
    ge_scissor(2 * SCR_W, SCR_H);
    sceGuEnable(GU_TEXTURE_2D);
    ge_texmode(GU_PSM_T8, 1);
    ge_tex(VRAM_ABS(OFF_MASK), FB_STRIDE, 9, 9);
    ge_texflush();
    sceGuTexFunc(GU_TFX_REPLACE, GU_TCC_RGB);
    sceGuTexFilter(GU_NEAREST, GU_NEAREST);
    sceGuClutMode(GU_PSM_5650, 0, 0xFF, 0);
    if (pal) {
        sceGuClutLoad(256 * 2 / 32, pal);
    }
    if (strip > 0) {
        ge_strips_t(0, 0, 2 * SCR_W, SCR_H, 0, 0, strip, 1, 2);
    } else {
        ge_sprite_t(0, 0, 2 * SCR_W, SCR_H, 0, 0, SCR_W, SCR_H);
    }
    sceGuDisable(GU_TEXTURE_2D);
    ge_fb(fb_off, GU_PSM_8888, FB_STRIDE);
    ge_scissor(SCR_W, SCR_H);
}

void emit_dprime_pass(uint32_t fb_off, const uint32_t *pal32) {
    // Order-independent variant: only the odd 16-bit pixels are drawn (480 one-pixel-wide
    // sprites) and the colour mask protects their low byte (the 8888 blue), so RGB stays.
    ge_fb(fb_off, GU_PSM_5650, 2 * FB_STRIDE);
    ge_scissor(2 * SCR_W, SCR_H);
    sceGuEnable(GU_TEXTURE_2D);
    ge_texmode(GU_PSM_T8, 1);
    ge_tex(VRAM_ABS(OFF_MASK), FB_STRIDE, 9, 9);
    ge_texflush();
    sceGuTexFunc(GU_TFX_REPLACE, GU_TCC_RGB);
    sceGuTexFilter(GU_NEAREST, GU_NEAREST);
    sceGuClutMode(GU_PSM_8888, 0, 0xFF, 0);
    sceGuClutLoad(256 * 4 / 32, pal32);
    ge_pmask(DPRIME_PMSKC, 0);
    VtxT *v = (VtxT *)sceGuGetMemory((int)(2 * SCR_W * sizeof(VtxT)));
    for (int x = 0; x < SCR_W; x++) {
        VtxT *a = &v[2 * x];
        a[0].u = (uint16_t)x;
        a[0].v = 0;
        a[0].x = (int16_t)(2 * x + 1);
        a[0].y = 0;
        a[0].z = 0;
        a[1].u = (uint16_t)(x + 1);
        a[1].v = SCR_H;
        a[1].x = (int16_t)(2 * x + 2);
        a[1].y = SCR_H;
        a[1].z = 0;
    }
    sceGuDrawArray(GU_SPRITES, VTX_T, 2 * SCR_W, NULL, v);
    ge_pmask(0, 0);
    sceGuDisable(GU_TEXTURE_2D);
    ge_fb(fb_off, GU_PSM_8888, FB_STRIDE);
    ge_scissor(SCR_W, SCR_H);
}

void emit_composite(const void *snap_tex) {
    sceGuEnable(GU_TEXTURE_2D);
    ge_texmode(GU_PSM_8888, 0);
    ge_tex(snap_tex, FB_STRIDE, 9, 9);
    ge_texflush();
    sceGuTexFunc(GU_TFX_REPLACE, GU_TCC_RGB);
    sceGuEnable(GU_BLEND);
    sceGuBlendFunc(GU_ADD, GU_ONE_MINUS_DST_ALPHA, GU_DST_ALPHA, 0, 0);
    ge_strips_t(0, 0, SCR_W, SCR_H, 0, 0, 64, 1, 1);
    sceGuDisable(GU_BLEND);
    sceGuDisable(GU_TEXTURE_2D);
}

void emit_fill_from(uint32_t fb_off, const void *tex, int psm, int swizzle) {
    ge_fb(fb_off, GU_PSM_8888, FB_STRIDE);
    sceGuEnable(GU_TEXTURE_2D);
    ge_texmode(psm, swizzle);
    ge_tex(tex, FB_STRIDE, 9, 9);
    ge_texflush();
    sceGuTexFunc(GU_TFX_REPLACE, GU_TCC_RGBA);
    sceGuDisable(GU_BLEND);
    ge_strips_t(0, 0, SCR_W, SCR_H, 0, 0, 64, 1, 1);
    sceGuDisable(GU_TEXTURE_2D);
}

// ---------------------------------------------------------------------------------------
// Checks

void alpha_match(const uint32_t *fb, const uint8_t lut[256], AlphaMatch *r) {
    r->exact = r->shift_p1 = r->shift_m1 = r->shift_vp1 = r->shift_vm1 = 0;
    for (int y = 0; y < SCR_H; y++) {
        const uint32_t *row = fb + y * FB_STRIDE;
        const uint8_t *m = g_ge.mask + y * FB_STRIDE;
        const uint8_t *md = g_ge.mask + (y < SCR_H - 1 ? y + 1 : y) * FB_STRIDE;
        const uint8_t *mu = g_ge.mask + (y > 0 ? y - 1 : y) * FB_STRIDE;
        for (int x = 0; x < SCR_W; x++) {
            const uint32_t a = row[x] >> 24;
            const int xp = x < SCR_W - 1 ? x + 1 : x;
            const int xm = x > 0 ? x - 1 : x;
            r->exact += a == lut[m[x]];
            r->shift_p1 += a == lut[m[xp]];
            r->shift_m1 += a == lut[m[xm]];
            r->shift_vp1 += a == lut[md[x]];
            r->shift_vm1 += a == lut[mu[x]];
        }
    }
}

int alpha_match_pass(const AlphaMatch *r) {
    return r->exact == SCR_PIXELS || r->shift_p1 == SCR_PIXELS || r->shift_m1 == SCR_PIXELS ||
           r->shift_vp1 == SCR_PIXELS || r->shift_vm1 == SCR_PIXELS;
}

int count_alpha_equal(const uint32_t *a, const uint32_t *b) {
    int n = 0;
    for (int y = 0; y < SCR_H; y++) {
        for (int x = 0; x < SCR_W; x++) {
            n += (a[y * FB_STRIDE + x] >> 24) == (b[y * FB_STRIDE + x] >> 24);
        }
    }
    return n;
}

int count_rgb_equal(const uint32_t *a, const uint32_t *b) {
    int n = 0;
    for (int y = 0; y < SCR_H; y++) {
        for (int x = 0; x < SCR_W; x++) {
            n += ((a[y * FB_STRIDE + x] ^ b[y * FB_STRIDE + x]) & 0x00FFFFFFu) == 0;
        }
    }
    return n;
}

uint32_t fb_crc(const uint32_t *fb) {
    return crc32_fb32(fb, FB_STRIDE, SCR_W, SCR_H);
}

void fb_load(uint32_t off, const uint32_t *src) {
    sceGuSync(0, 0);
    ge_upload(off, src, FB_BYTES);
}

void fb_read(uint32_t *dst, uint32_t off) {
    sceGuSync(0, 0);
    ge_readback(dst, off, FB_BYTES);
}

#define MAX_REPS 1024
static uint32_t g_samples[MAX_REPS];

void time_list(const char *key, const void *list, int reps, Summary *out) {
    if (reps > MAX_REPS) {
        reps = MAX_REPS;
    }
    gl_run(list); // warm-up
    for (int i = 0; i < reps; i++) {
        g_samples[i] = gl_run(list);
    }
    res_summary(key, g_samples, reps, out);
}
