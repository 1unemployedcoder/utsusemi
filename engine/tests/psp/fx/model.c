// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: the GE arithmetic model.h states (PF-13; PPSSPP's software renderer measured as a black box).
// The fx smoke's CPU model: the GE's arithmetic and the blur as fx draws it, from render.md section 7 and the
// pass description in fx_blur.c's header, computed pixel by pixel.

#include "model.h"

#include <stddef.h>

uint32_t model_ch(uint32_t c, uint32_t k) {
    return (c >> (8u * k)) & 0xFFu;
}

uint32_t model_mul(uint32_t c, uint32_t f) {
    return ((2u * c + 1u) * (2u * f + 1u)) >> 10;
}

uint32_t model_blend(uint32_t s, uint32_t sf, uint32_t d, uint32_t df, bool subtract) {
    uint32_t out = d & 0xFF000000u;
    for (uint32_t k = 0; k < 3u; k++) {
        const int32_t a = (int32_t)model_mul(model_ch(s, k), sf);
        const int32_t b = (int32_t)model_mul(model_ch(d, k), df);
        int32_t v = subtract ? a - b : a + b;
        v = v < 0 ? 0 : (v > 255 ? 255 : v);
        out |= (uint32_t)v << (8u * k);
    }
    return out;
}

int32_t model_coord(int32_t p, int32_t c0, int32_t c1, int32_t t0, int32_t t1) {
    const int64_t num = ((int64_t)p * 16 + 8 - c0) * ((int64_t)t1 - t0);
    const int64_t den = (int64_t)c1 - c0;
    const int64_t q = num >= 0 ? num / den : -((-num + den - 1) / den);
    return (int32_t)(t0 + q);
}

static uint32_t texel(const model_tex_t *t, int32_t i, int32_t j) {
    const int32_t x = i < 0 ? 0 : (i >= (int32_t)t->w ? (int32_t)t->w - 1 : i);
    const int32_t y = j < 0 ? 0 : (j >= (int32_t)t->h ? (int32_t)t->h - 1 : j);
    return t->px[(size_t)y * t->stride + (size_t)x];
}

uint32_t model_bilinear(const model_tex_t *t, int32_t u, int32_t v) {
    const int32_t uu = u - 8;
    const int32_t vv = v - 8;
    const int32_t i = uu >> 4;
    const int32_t j = vv >> 4;
    const uint32_t fu = (uint32_t)(uu & 15);
    const uint32_t fv = (uint32_t)(vv & 15);
    const uint32_t a = texel(t, i, j);
    const uint32_t b = texel(t, i + 1, j);
    const uint32_t c = texel(t, i, j + 1);
    const uint32_t d = texel(t, i + 1, j + 1);
    uint32_t out = 0;
    for (uint32_t k = 0; k < 4u; k++) {
        const uint32_t s = model_ch(a, k) * (16u - fu) * (16u - fv) + model_ch(b, k) * fu * (16u - fv) +
                           model_ch(c, k) * (16u - fu) * fv + model_ch(d, k) * fu * fv;
        out |= (s >> 8) << (8u * k);
    }
    return out;
}

uint32_t model_modulate(uint32_t t, uint32_t c) {
    uint32_t out = 0;
    for (uint32_t k = 0; k < 4u; k++) {
        out |= ((model_ch(t, k) * (c + 1u)) >> 8) << (8u * k);
    }
    return out;
}

uint32_t model_rule_weight(uint32_t m, uint32_t p, uint32_t soft) {
    const int64_t mm = m;
    const int64_t pp = p;
    if (soft <= 7u) {
        // A-17 section 5.3: w = clamp(floor(((2^soft + 1) P - 2^soft (m + 1)) / 2), 0, 128) in 1/128
        const int64_t e = (int64_t)1 << soft;
        const int64_t x = (e + 1) * pp - e * (mm + 1);
        const int64_t w = x < 0 ? 0 : x / 2;
        return 2u * (uint32_t)(w > 128 ? 128 : w);
    }
    // the banded ramps: the triangle wave t_k of 2k + 1 segments of sigma = 256 / (2k + 1) over i = 2P - 1 - m
    const int64_t i = 2 * pp - 1 - mm;
    if (i <= 0) {
        return 0u;
    }
    if (i >= 256) {
        return 256u;
    }
    const int64_t segs = 2 * ((int64_t)soft - 8) + 1;
    const int64_t n = i * segs / 256;        // trunc(i / sigma)
    const int64_t f256 = i * segs - 256 * n; // 256 (i - n sigma) / sigma
    return (uint32_t)(n % 2 == 0 ? f256 : 256 - f256);
}

uint32_t model_weight_factor(uint32_t x) {
    return x == 0u ? 0u : x - 1u;
}

uint32_t model_mix(uint32_t a, uint32_t b, uint32_t x) {
    uint32_t out = a & 0xFF000000u;
    for (uint32_t k = 0; k < 3u; k++) {
        const int32_t ca = (int32_t)model_ch(a, k);
        const int32_t d = ((int32_t)model_ch(b, k) - ca) * (int32_t)x;
        out |= (uint32_t)(ca + (d >= 0 ? d / 256 : -((-d + 255) / 256))) << (8u * k);
    }
    return out;
}

uint32_t model_filter(uint32_t kind, uint32_t c, uint32_t level, uint32_t px) {
    const uint32_t l = (77u * model_ch(px, 0) + 151u * model_ch(px, 1) + 28u * model_ch(px, 2)) / 512u;
    const uint32_t tint = (l + 1u) * level > 32767u ? 32767u : (l + 1u) * level;
    uint32_t out = 0;
    for (uint32_t k = 0; k < 3u; k++) {
        const uint32_t sb = model_ch(px, k);
        const uint32_t cb = model_ch(c, k);
        uint32_t v = sb;
        if (kind == 0u) {
            v = sb * (256u - level) / 256u + cb * level / 256u;
        } else if (kind == 1u) {
            v = sb + cb * level / 256u;
            v = v > 255u ? 255u : v;
        } else if (kind == 2u) {
            v = sb * (256u - level) / 256u + 2u * (tint * cb / 65536u);
        } else {
            const int32_t d = ((int32_t)(sb ^ cb) - (int32_t)sb) * (int32_t)(level / 2u);
            v = (uint32_t)((int32_t)sb + (d >= 0 ? d / 128 : -((-d + 127) / 128)));
        }
        out |= v << (8u * k);
    }
    return out;
}

static uint32_t row_px(const model_img_t *in, uint32_t y, int32_t x) {
    const int32_t c = x < 0 ? 0 : (x >= (int32_t)MODEL_W ? (int32_t)MODEL_W - 1 : x);
    return in->px[y][c];
}

// acc + c x w per channel, saturated (the first tap: c x w alone).
static uint32_t tap(uint32_t acc, uint32_t c, uint32_t w, bool first) {
    return model_blend(c, w, first ? 0u : acc, first ? 0u : 255u, false);
}

// The floored average of two pixels per channel: a bilinear sample half a texel between them.
static uint32_t avg2(uint32_t a, uint32_t b) {
    uint32_t out = 0;
    for (uint32_t k = 0; k < 4u; k++) {
        out |= ((model_ch(a, k) + model_ch(b, k)) >> 1) << (8u * k);
    }
    return out;
}

uint32_t model_blur_factor(uint32_t w, int32_t shift) {
    uint32_t f = 1u;
    while (2u * f <= w / 4u) {
        f *= 2u;
    }
    if (shift > 0) {
        f = shift >= 5 ? 32u : f << (uint32_t)shift;
    } else if (shift < 0) {
        f = shift <= -5 ? 0u : f >> (uint32_t)-shift;
    }
    f = f > 32u ? 32u : (f < 1u ? 1u : f);
    return f == 1u && w > 65u ? 2u : f;
}

void model_blur_narrow(const model_img_t *in, uint32_t w, model_img_t *out) {
    const int32_t k = (int32_t)(w / 2u);
    uint32_t weight[64];
    uint32_t previous = 0;
    for (int32_t j = 0; j <= k; j++) {
        const uint32_t cumulative = j < k ? (510u * (uint32_t)(j + 1) + w / 2u) / w : 255u;
        weight[j] = cumulative - previous;
        previous = cumulative;
    }
    for (uint32_t y = 0; y < MODEL_H; y++) {
        for (int32_t x = 0; x < (int32_t)MODEL_W; x++) {
            uint32_t acc = 0;
            for (int32_t j = 0; j <= k; j++) {
                const uint32_t c =
                    j < k ? avg2(row_px(in, y, x - k + 2 * j), row_px(in, y, x - k + 2 * j + 1)) : row_px(in, y, x + k);
                acc = tap(acc, c, weight[j], j == 0);
            }
            out->px[y][x] = acc;
        }
    }
}

// One row of the wide blur: band A (margins and the halvings), band B (the reduced box), the upsampling.
static void wide_row(const model_img_t *in, uint32_t y, uint32_t w, uint32_t f, model_img_t *out) {
    static uint32_t s_a[MODEL_W];
    static uint32_t s_b[MODEL_W];
    static uint32_t s_h[MODEL_W];
    const uint32_t rw = MODEL_W / f;
    const uint32_t m = (w + f - 1u) / (2u * f);
    const uint32_t pad = m + 1u;
    for (uint32_t x = 0; x < MODEL_W; x++) {
        s_h[x] = in->px[y][x];
    }
    for (uint32_t width = MODEL_W; width > rw; width /= 2u) {
        for (uint32_t x = 0; x < width / 2u; x++) {
            s_h[x] = avg2(s_h[2u * x], s_h[2u * x + 1u]);
        }
    }
    for (uint32_t c = 0; c < rw + 2u * pad; c++) {
        s_a[c] = c < pad ? in->px[y][0] : (c >= pad + rw ? in->px[y][MODEL_W - 1u] : s_h[c - pad]);
    }
    const uint32_t end = m == 0u ? 2u * w : w + f - 2u * f * m; // m = 0: the box within the one tap
    for (uint32_t c = 0; c < rw + 2u; c++) {
        uint32_t acc = 0;
        uint32_t sum = 0;
        uint32_t previous = 0;
        for (uint32_t i = 0; i <= 2u * m; i++) {
            sum += i == 0u || i == 2u * m ? end : 2u * f;
            const uint32_t cumulative = (255u * sum + w) / (2u * w);
            acc = tap(acc, s_a[c + i], cumulative - previous, i == 0u);
            previous = cumulative;
        }
        s_b[c] = acc;
    }
    const model_tex_t b = {.px = s_b, .w = rw + 2u, .h = 1u, .stride = MODEL_W};
    for (uint32_t x = 0; x < MODEL_W; x++) {
        const int32_t u = model_coord((int32_t)x, 0, (int32_t)MODEL_W * 16, 16, (int32_t)(rw + 1u) * 16);
        out->px[y][x] = model_bilinear(&b, u, 8);
    }
}

void model_blur_wide(const model_img_t *in, uint32_t w, uint32_t f, model_img_t *out) {
    for (uint32_t y = 0; y < MODEL_H; y++) {
        wide_row(in, y, w, f, out);
    }
}

uint32_t model_box_exact(const model_img_t *in, uint32_t w, uint32_t x, uint32_t y) {
    const int32_t k = (int32_t)(w / 2u);
    uint32_t out = 0;
    for (uint32_t ch = 0; ch < 3u; ch++) {
        uint32_t sum = 0;
        for (int32_t i = -k; i <= k; i++) {
            sum += model_ch(row_px(in, y, (int32_t)x + i), ch);
        }
        out |= ((sum + w / 2u) / w) << (8u * ch);
    }
    return out;
}
