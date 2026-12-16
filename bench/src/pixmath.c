// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
#include "pixmath.h"

#include <string.h>

int ramp_value(int m, uint32_t t_q16, int vague) {
    const int64_t v = vague < 1 ? 1 : vague;
    if (t_q16 > T_ONE) {
        t_q16 = T_ONE;
    }
    const int64_t x = (int64_t)t_q16 * (255 + v) - ((int64_t)m << 16);
    if (x <= 0) {
        return 0;
    }
    const int64_t den = v << 16;
    const int64_t val = (255 * x + den / 2) / den;
    return val > 255 ? 255 : (int)val;
}

void ramp_lut(uint8_t lut[256], uint32_t t_q16, int vague) {
    for (int m = 0; m < 256; m++) {
        lut[m] = (uint8_t)ramp_value(m, t_q16, vague);
    }
}

void clut_5650_from_lut(uint16_t pal[256], const uint8_t lut[256]) {
    for (int m = 0; m < 256; m++) {
        pal[m] = (uint16_t)(lut[m] << 8);
    }
}

void clut_alpha8888_from_lut(uint32_t pal[256], const uint8_t lut[256]) {
    for (int m = 0; m < 256; m++) {
        pal[m] = (uint32_t)lut[m] << 24;
    }
}

uint32_t dprime_entry(uint8_t a) {
    // 565 = R5 | G6 << 5 | B5 << 11 must equal a << 8: R5 = 0, G6 = (a & 7) << 3,
    // B5 = a >> 3. The GE truncates 8888 -> 565, so G8 = G6 << 2 and B8 = B5 << 3.
    const uint32_t g8 = (uint32_t)((a & 7) << 3) << 2;
    const uint32_t b8 = (uint32_t)(a >> 3) << 3;
    return 0xFF000000u | (b8 << 16) | (g8 << 8);
}

void clut_dprime_from_lut(uint32_t pal[256], const uint8_t lut[256]) {
    for (int m = 0; m < 256; m++) {
        pal[m] = dprime_entry(lut[m]);
    }
}

uint16_t ge_8888_to_565(uint32_t c) {
    const uint32_t r = c & 0xFF, g = (c >> 8) & 0xFF, b = (c >> 16) & 0xFF;
    return (uint16_t)((r >> 3) | ((g >> 2) << 5) | ((b >> 3) << 11));
}

uint32_t ge_565_to_8888(uint16_t c) {
    const uint32_t r5 = c & 0x1F, g6 = (c >> 5) & 0x3F, b5 = (c >> 11) & 0x1F;
    const uint32_t r = (r5 << 3) | (r5 >> 2);
    const uint32_t g = (g6 << 2) | (g6 >> 4);
    const uint32_t b = (b5 << 3) | (b5 >> 2);
    return 0xFF000000u | (b << 16) | (g << 8) | r;
}

int ge_mul(int c, int f) {
    return ((2 * c + 1) * (2 * f + 1)) >> 10;
}

int ge_blend_add(int s, int sf, int d, int df) {
    const int v = ge_mul(s, sf) + ge_mul(d, df);
    return v > 255 ? 255 : v;
}

uint32_t ge_dst_alpha_composite(uint32_t snap, uint32_t dst) {
    const int a = (int)(dst >> 24);
    uint32_t out = dst & 0xFF000000u;
    for (int k = 0; k < 3; k++) {
        const int s = (int)((snap >> (8 * k)) & 0xFF);
        const int d = (int)((dst >> (8 * k)) & 0xFF);
        out |= (uint32_t)ge_blend_add(s, 255 - a, d, a) << (8 * k);
    }
    return out;
}

const ColorMatrix CM_GREY = {{{299, 587, 114}, {299, 587, 114}, {299, 587, 114}}};
const ColorMatrix CM_SEPIA = {{{393, 769, 189}, {349, 686, 168}, {272, 534, 131}}};

static uint32_t cm_entry(const ColorMatrix *cm, int c, int v) {
    uint32_t e = 0xFF000000u;
    for (int k = 0; k < 3; k++) {
        const int comp = (cm->m[k][c] * v + 500) / 1000;
        e |= (uint32_t)comp << (8 * k);
    }
    return e;
}

void cm_build_luts(const ColorMatrix *cm, uint32_t lut[3][256]) {
    for (int c = 0; c < 3; c++) {
        for (int v = 0; v < 256; v++) {
            lut[c][v] = cm_entry(cm, c, v);
        }
    }
}

static uint32_t sat_sum3(uint32_t e0, uint32_t e1, uint32_t e2);

void cm_build_luts10(const ColorMatrix *cm, uint32_t lut[3][256]) {
    for (int c = 0; c < 3; c++) {
        for (int v = 0; v < 256; v++) {
            const uint32_t e = cm_entry(cm, c, v);
            lut[c][v] = (e & 0xFF) | (((e >> 8) & 0xFF) << 10) | (((e >> 16) & 0xFF) << 20);
        }
    }
}

uint32_t cm_apply_lut(const uint32_t lut[3][256], uint32_t px) {
    return sat_sum3(lut[0][px & 0xFF], lut[1][(px >> 8) & 0xFF], lut[2][(px >> 16) & 0xFF]);
}

static uint32_t cm_exact_rgb(const ColorMatrix *cm, int r, int g, int b) {
    uint32_t out = 0;
    for (int k = 0; k < 3; k++) {
        const int num = cm->m[k][0] * r + cm->m[k][1] * g + cm->m[k][2] * b;
        int v = (num + 500) / 1000;
        if (v > 255) {
            v = 255;
        }
        out |= (uint32_t)v << (8 * k);
    }
    return out;
}

uint32_t cm_apply_exact(const ColorMatrix *cm, uint32_t px) {
    return cm_exact_rgb(cm, (int)(px & 0xFF), (int)((px >> 8) & 0xFF), (int)((px >> 16) & 0xFF));
}

uint32_t cm_apply_exact_565(const ColorMatrix *cm, uint16_t px) {
    const uint32_t e = ge_565_to_8888(px);
    return cm_apply_exact(cm, e);
}

void cm_build_luts_565(const ColorMatrix *cm, uint32_t lut[3][256]) {
    memset(lut, 0, sizeof(uint32_t) * 3 * 256);
    for (int i = 0; i < 32; i++) {
        const int v5 = (i << 3) | (i >> 2);
        lut[0][i] = cm_entry(cm, 0, v5);
        lut[2][i] = cm_entry(cm, 2, v5);
    }
    for (int i = 0; i < 64; i++) {
        const int v6 = (i << 2) | (i >> 4);
        lut[1][i] = cm_entry(cm, 1, v6);
    }
}

static uint32_t sat_sum3(uint32_t e0, uint32_t e1, uint32_t e2) {
    uint32_t out = 0;
    for (int k = 0; k < 3; k++) {
        const int sh = 8 * k;
        uint32_t s = ((e0 >> sh) & 0xFF) + ((e1 >> sh) & 0xFF) + ((e2 >> sh) & 0xFF);
        if (s > 255) {
            s = 255;
        }
        out |= s << sh;
    }
    return out;
}

uint32_t cm_apply_lut_565(const uint32_t lut[3][256], uint16_t px) {
    return sat_sum3(lut[0][px & 0x1F], lut[1][(px >> 5) & 0x3F], lut[2][(px >> 11) & 0x1F]);
}

int rgb_max_absdiff(uint32_t a, uint32_t b) {
    int worst = 0;
    for (int k = 0; k < 3; k++) {
        int d = (int)((a >> (8 * k)) & 0xFF) - (int)((b >> (8 * k)) & 0xFF);
        if (d < 0) {
            d = -d;
        }
        if (d > worst) {
            worst = d;
        }
    }
    return worst;
}

static uint32_t crc_table[256];
static int crc_table_ready;

static void crc_init(void) {
    for (uint32_t i = 0; i < 256; i++) {
        uint32_t c = i;
        for (int k = 0; k < 8; k++) {
            c = (c & 1) ? 0xEDB88320u ^ (c >> 1) : c >> 1;
        }
        crc_table[i] = c;
    }
    crc_table_ready = 1;
}

static uint32_t crc_update(uint32_t crc, const uint8_t *p, size_t n) {
    for (size_t i = 0; i < n; i++) {
        crc = crc_table[(crc ^ p[i]) & 0xFF] ^ (crc >> 8);
    }
    return crc;
}

uint32_t crc32_buf(const void *data, size_t n) {
    if (!crc_table_ready) {
        crc_init();
    }
    return crc_update(0xFFFFFFFFu, (const uint8_t *)data, n) ^ 0xFFFFFFFFu;
}

uint32_t crc32_fb32(const uint32_t *fb, int stride, int w, int h) {
    if (!crc_table_ready) {
        crc_init();
    }
    uint32_t crc = 0xFFFFFFFFu;
    for (int y = 0; y < h; y++) {
        crc = crc_update(crc, (const uint8_t *)(fb + (size_t)y * (size_t)stride), (size_t)w * 4);
    }
    return crc ^ 0xFFFFFFFFu;
}

void swizzle_tex(uint8_t *out, const uint8_t *in, int width_bytes, int height) {
    const int bx_count = width_bytes / 16;
    for (int by = 0; by < height / 8; by++) {
        for (int bx = 0; bx < bx_count; bx++) {
            for (int r = 0; r < 8; r++) {
                memcpy(out, in + (size_t)(by * 8 + r) * (size_t)width_bytes + (size_t)bx * 16, 16);
                out += 16;
            }
        }
    }
}

size_t swizzle_offset(int xb, int y, int width_bytes) {
    const size_t bx_count = (size_t)width_bytes / 16;
    return (((size_t)y / 8) * bx_count + (size_t)xb / 16) * 128 + ((size_t)y % 8) * 16 + (size_t)xb % 16;
}

uint32_t xs32(uint32_t *state) {
    uint32_t x = *state;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    *state = x;
    return x;
}

void gen_rule_mask(uint8_t *dst, int stride, int w, int h, uint32_t seed) {
    uint32_t s = seed ? seed : 1;
    for (int y = 0; y < h; y++) {
        for (int x = 0; x < w; x++) {
            const int base = ((x * 255) / (w - 1) + (y * 255) / (h - 1)) / 2;
            int v = base + (int)(xs32(&s) & 15) - 8;
            v = v < 0 ? 0 : (v > 255 ? 255 : v);
            dst[(size_t)y * (size_t)stride + (size_t)x] = (uint8_t)v;
        }
    }
}

void gen_noise_8888(uint32_t *dst, int stride, int w, int h, uint32_t seed) {
    uint32_t s = seed ? seed : 1;
    for (int y = 0; y < h; y++) {
        for (int x = 0; x < w; x++) {
            dst[(size_t)y * (size_t)stride + (size_t)x] = xs32(&s);
        }
    }
}

void gen_gradient_8888(uint32_t *dst, int stride, int w, int h) {
    for (int y = 0; y < h; y++) {
        for (int x = 0; x < w; x++) {
            const uint32_t r = (uint32_t)(x * 255 / (w - 1));
            const uint32_t g = (uint32_t)(y * 255 / (h - 1));
            const uint32_t b = (uint32_t)((x + y) * 255 / (w + h - 2));
            const uint32_t a = (uint32_t)((x ^ y) & 0xFF);
            dst[(size_t)y * (size_t)stride + (size_t)x] = (a << 24) | (b << 16) | (g << 8) | r;
        }
    }
}

void gen_vag_low(uint8_t *dst, int blocks, uint32_t seed) {
    uint32_t s = seed ? seed : 1;
    for (int b = 0; b < blocks; b++) {
        uint8_t *blk = dst + (size_t)b * 16;
        blk[0] = 0x0C; // filter 0, shift 12: nibbles decode to +-8 of 32767, inaudible
        blk[1] = (uint8_t)(b == 0 ? 0x06 : (b == blocks - 1 ? 0x03 : 0x02));
        for (int i = 2; i < 16; i++) {
            blk[i] = (uint8_t)xs32(&s);
        }
    }
}
