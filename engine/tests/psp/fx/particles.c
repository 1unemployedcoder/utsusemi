// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: analysis note A-18 section 3.5 (what reaches the frame of the lights: the layer's colour floor(s w / 128)
// and alpha min(255, 2 w), w = floor(floor(a / 2) L / 256), composited as floor(c floor(A / 2) / 128)) and section 3.8
// (a rain streak moves the frame toward its colour by floor(alpha / 2) / 128); observed, no code. The GE arithmetic of
// model.h.
// The fx smoke's lights and rain (ADR-0065): a synthetic light picture (a premultiplied glow, the converter's asset
// stand-in) drawn by us_fx_lights_draw over a gradient, every pixel compared with the GE's arithmetic of fx.h's
// passes computed on the CPU (the two sums, their product, the addition), and with A-18's law within a stated
// distance; rain streaks against the blend's arithmetic; and the timings at the densest site's live counts (the CPU
// update of about 15 000 lights, the pre-run, the GE's draw), which PPSSPP's emulated clock stands in for (Check 3 item
// 3 measures the PSP).

#include <string.h>

#include <pspkernel.h>

#include "fx/fx.h"
#include "fx/fx_effects_int.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "smoke.h"
#include "sys/sys.h"

#define W MODEL_W
#define H MODEL_H
// The light picture: 17 x 16 payload texels (a 45 x 43 source picture at the canvas's 3 / 8) in one 128-texel tile.
#define PIC_W    17u
#define PIC_H    16u
#define TILE     128u
#define TILE_B   (TILE * TILE * 4u)
#define SRC_W    45u
#define SRC_H    43u
#define ONE      65536
#define FRAME_US 16683u

static uint32_t s_pic[TILE][TILE]; // the tile, linear: what the model samples
static us_dma_buf_t s_tile;        // the same, swizzled, for the GE
static uint8_t s_fx_mem[US_FX_EFFECTS_BYTES] __attribute__((aligned(64)));

// The screen shows the canvas's lowest 272 rows at its scale: source pixel x at 3 / 8 screen pixels.
static const us_fx_place_t k_place = {.off = {0, -88 * ONE}, .scale = {24576, 24576}};

// A premultiplied warm glow: alpha falling with the square of the distance from the centre, the colour (255, 236,
// 200) times it; transparent in the gutter and beyond.
static void make_picture(void) {
    memset(s_pic, 0, sizeof s_pic);
    for (uint32_t v = 0; v < PIC_H; v++) {
        for (uint32_t u = 0; u < PIC_W; u++) {
            const int32_t dx = 2 * (int32_t)u + 1 - (int32_t)PIC_W;
            const int32_t dy = 2 * (int32_t)v + 1 - (int32_t)PIC_H;
            const int32_t r2 = dx * dx + dy * dy; // (2 r)^2
            const int32_t edge = (int32_t)(PIC_W * PIC_W);
            const int32_t f = r2 >= edge ? 0 : 255 * (edge - r2) / edge;
            const uint32_t a = (uint32_t)(f * f / 255);
            const uint32_t rgb = (255u * a / 255u) | (236u * a / 255u) << 8 | (200u * a / 255u) << 16;
            s_pic[v + 1u][u + 1u] = a << 24 | rgb;
        }
    }
    uint32_t *out = s_tile.ptr;
    for (uint32_t v = 0; v < TILE; v++) {
        for (uint32_t u = 0; u < TILE; u++) {
            // blocks of 16 bytes (4 texels) by 8 rows, row-major (gpu.h)
            const uint32_t block = (v / 8u) * (TILE / 4u) + u / 4u;
            out[block * 32u + (v % 8u) * 4u + u % 4u] = s_pic[v][u];
        }
    }
    us_sys_dma_to_device(&s_tile, 0, TILE_B);
}

static us_fx_light_pic_t light_pic(void) {
    return (us_fx_light_pic_t){
        .tex = {.ram = &s_tile, .stride_px = TILE, .log2_w = 7, .log2_h = 7, .swizzled = true, .linear = true},
        .w = PIC_W,
        .h = PIC_H,
        .src_w = SRC_W,
        .src_h = SRC_H};
}

// ---- the model -------------------------------------------------------------------------------------------------

// A drawn light's sprite as fx.h places it: its copy's size centred on its place, whole pixels.
static void sprite_of(const us_fx_draw_t *d, int32_t r[4]) {
    int32_t size[2];
    const uint32_t src[2] = {SRC_W, SRC_H};
    for (uint32_t i = 0; i < 2u; i++) {
        const int64_t px = src[i] * (32u - d->copy) / 32u;
        const int64_t sc = ((int64_t)k_place.scale[i] * px + ONE / 2) >> 16;
        size[i] = (int32_t)(sc < 1 ? 1 : sc);
    }
    const int64_t cx = (int64_t)k_place.off[0] + (int64_t)k_place.scale[0] * d->x;
    const int64_t cy = (int64_t)k_place.off[1] + (int64_t)k_place.scale[1] * d->y;
    r[0] = (int32_t)((cx - (int64_t)size[0] * (ONE / 2) + ONE / 2) >> 16);
    r[1] = (int32_t)((cy - (int64_t)size[1] * (ONE / 2) + ONE / 2) >> 16);
    r[2] = r[0] + size[0];
    r[3] = r[1] + size[1];
}

static uint32_t sat(uint32_t v) {
    return v > 255u ? 255u : v;
}

// The weight's grey byte as fx.h modulates with it.
static uint32_t grey(uint32_t w) {
    return (w * 255u + 128u) / 256u;
}

// Per pixel the two sums of the lights (the GE's: bilinear samples, modulated, added with saturation), and A-18's
// layer (the original's integer law on the same samples).
typedef struct sums_t {
    uint8_t c[H][W][3];  // the colour sum
    uint8_t a[H][W];     // the alpha sum
    uint8_t lc[H][W][3]; // A-18's layer colour
    uint8_t la[H][W];    // and its alpha
} sums_t;

static sums_t s_sums;

static void add_light(const us_fx_draw_t *d) {
    int32_t r[4];
    sprite_of(d, r);
    const model_tex_t tex = {.px = &s_pic[0][0], .w = TILE, .h = TILE, .stride = TILE};
    const uint32_t g = grey(d->w);
    for (int32_t y = r[1] < 0 ? 0 : r[1]; y < r[3] && y < (int32_t)H; y++) {
        for (int32_t x = r[0] < 0 ? 0 : r[0]; x < r[2] && x < (int32_t)W; x++) {
            const int32_t u = model_coord(x, r[0] * 16, r[2] * 16, 16, 16 * (1 + (int32_t)PIC_W));
            const int32_t v = model_coord(y, r[1] * 16, r[3] * 16, 16, 16 * (1 + (int32_t)PIC_H));
            const uint32_t t = model_bilinear(&tex, u, v);
            const uint32_t m = model_modulate(t, g);
            const uint32_t a = model_ch(t, 3u);
            const uint32_t ma = (a * (g + 1u)) >> 8;
            s_sums.a[y][x] = (uint8_t)sat(s_sums.a[y][x] + ma);
            // A-18: w = floor(floor(a / 2) L / 256), the layer gains floor(s w / 128) (s the straight channel) and
            // min(255, 2 w)
            const uint32_t w = (a / 2u) * d->w / 256u;
            s_sums.la[y][x] = (uint8_t)sat(s_sums.la[y][x] + 2u * w);
            for (uint32_t k = 0; k < 3u; k++) {
                s_sums.c[y][x][k] = (uint8_t)sat(s_sums.c[y][x][k] + model_ch(m, k));
                const uint32_t straight = a == 0u ? 0u : sat(model_ch(t, k) * 255u / a);
                s_sums.lc[y][x][k] = (uint8_t)sat(s_sums.lc[y][x][k] + straight * w / 128u);
            }
        }
    }
}

// The frame after the lights: the GE's (C x A per channel, then added) into *ge, A-18's into *law.
static void model_lights(const us_fx_lights_t *l, const model_img_t *under, model_img_t *ge, model_img_t *law) {
    memset(&s_sums, 0, sizeof s_sums);
    for (uint32_t i = 0; i < l->draws; i++) {
        add_light(&l->draw[i]);
    }
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            const uint32_t f = under->px[y][x];
            const uint32_t ka = (s_sums.a[y][x] * 256u) >> 8; // modulated by the level's byte 255: t (255 + 1) >> 8
            uint32_t g = f & 0xFF000000u;
            uint32_t w = f & 0xFF000000u;
            for (uint32_t k = 0; k < 3u; k++) {
                const uint32_t prod = model_mul(s_sums.c[y][x][k], ka);
                g |= sat(model_ch(f, k) + prod) << (8u * k);
                w |= sat(model_ch(f, k) + s_sums.lc[y][x][k] * (s_sums.la[y][x] / 2u) / 128u) << (8u * k);
            }
            ge->px[y][x] = g;
            law->px[y][x] = w;
        }
    }
}

// ---- the cases -------------------------------------------------------------------------------------------------

static model_img_t s_law;

// A set of lights placed by hand (the draw list fx's update makes): isolated ones at three copies, a coincident pair
// at full weight and one half faded, a light at weight 64, lights across the bands' edges (screen rows 68, 136, 204)
// and at the screen's edges.
static void hand_lights(us_fx_lights_t *l) {
    static const us_fx_draw_t k_set[] = {
        {.x = 160, .y = 400, .w = 256, .copy = 0},  {.x = 400, .y = 400, .w = 256, .copy = 12},
        {.x = 640, .y = 400, .w = 256, .copy = 24}, {.x = 900, .y = 420, .w = 256, .copy = 6},
        {.x = 900, .y = 420, .w = 256, .copy = 6},  {.x = 1100, .y = 420, .w = 128, .copy = 6},
        {.x = 1104, .y = 422, .w = 128, .copy = 6}, {.x = 300, .y = 600, .w = 64, .copy = 2},
        {.x = 500, .y = 269, .w = 256, .copy = 4},  {.x = 700, .y = 451, .w = 200, .copy = 8},
        {.x = 800, .y = 632, .w = 256, .copy = 0},  {.x = 4, .y = 900, .w = 256, .copy = 3},
        {.x = 1276, .y = 950, .w = 256, .copy = 3}, {.x = 600, .y = 958, .w = 160, .copy = 16},
    };
    l->running = true;
    l->draws = (uint32_t)(sizeof k_set / sizeof k_set[0]);
    for (uint32_t i = 0; i < l->draws; i++) {
        l->draw[i] = k_set[i];
    }
}

static void case_lights_glow(void) {
    us_fx_lights_t *l = us_fx_effects_lights();
    hand_lights(l);
    const us_fx_light_pic_t pic = light_pic();
    smoke_begin(false);
    smoke_draw(CONTENT_GRAD);
    us_fx_lights_draw(&k_place, &pic, US_FX_LEVEL_FULL);
    smoke_end();
    model_lights(l, smoke_img(CONTENT_GRAD), smoke_want(), &s_law);
    const uint32_t ge = smoke_max_diff(smoke_want());
    const uint32_t law = smoke_max_diff(&s_law);
    smoke_put_u("particles.lights_glow.max_lsb", ge);
    smoke_put_u("particles.lights_glow.a18_max_lsb", law);
    smoke_verdict("fx.particles.lights_glow", ge <= 1u);
    // the original's floors (floor(a / 2), floor(.. L / 256), floor(s w / 128)) lose up to two units a light in each
    // sum against the GE's rounded products, which the product amplifies where bright lights coincide: 9 LSB measured
    // there (about 3.5 %), within 1 elsewhere
    smoke_verdict("fx.particles.lights_a18", law <= 10u);
}

// The layer's level scales the product (PARTICLES' fade-in): at level 128 every light shows half.
static void case_lights_level(void) {
    us_fx_lights_t *l = us_fx_effects_lights();
    hand_lights(l);
    const us_fx_light_pic_t pic = light_pic();
    smoke_begin(false);
    smoke_draw(CONTENT_GRAD);
    us_fx_lights_draw(&k_place, &pic, 128);
    smoke_end();
    model_lights(l, smoke_img(CONTENT_GRAD), smoke_want(), &s_law);
    // the model at level 128: the alpha sum modulated by grey(128) before the product
    model_img_t *want = smoke_want();
    const model_img_t *grad = smoke_img(CONTENT_GRAD);
    for (uint32_t y = 0; y < H; y++) {
        for (uint32_t x = 0; x < W; x++) {
            const uint32_t ka = (s_sums.a[y][x] * (grey(128) + 1u)) >> 8;
            uint32_t g = grad->px[y][x] & 0xFF000000u;
            for (uint32_t k = 0; k < 3u; k++) {
                g |= sat(model_ch(grad->px[y][x], k) + model_mul(s_sums.c[y][x][k], ka)) << (8u * k);
            }
            want->px[y][x] = g;
        }
    }
    const uint32_t ge = smoke_max_diff(want);
    smoke_put_u("particles.lights_level.max_lsb", ge);
    smoke_verdict("fx.particles.lights_level", ge <= 1u);
}

// Rain streaks of the depth fade's alphas, one source pixel wide (3 / 8 of a screen pixel at the canvas's scale):
// each a fill blended toward white by its alpha times that share.
static void case_rain(void) {
    us_fx_rain_t *r = us_fx_effects_rain();
    static const us_fx_streak_t k_set[] = {{.x = 100, .y0 = 300, .y1 = 600, .alpha = 55},
                                           {.x = 400, .y0 = 500, .y1 = 700, .alpha = 33},
                                           {.x = 800, .y0 = 240, .y1 = 959, .alpha = 16},
                                           {.x = 1279, .y0 = 0, .y1 = 959, .alpha = 55}};
    r->running = true;
    r->colour = 0x37FFFFFFu;
    r->streaks = (uint32_t)(sizeof k_set / sizeof k_set[0]);
    for (uint32_t i = 0; i < r->streaks; i++) {
        r->streak[i] = k_set[i];
    }
    smoke_begin(false);
    smoke_draw(CONTENT_GRAD);
    us_fx_rain_draw(&k_place, US_FX_LEVEL_FULL, NULL);
    smoke_end();
    model_img_t *want = smoke_want();
    memcpy(want, smoke_img(CONTENT_GRAD), sizeof *want);
    for (uint32_t i = 0; i < r->streaks; i++) {
        const us_fx_streak_t *st = &k_set[i];
        const uint32_t a = (uint32_t)(st->alpha & ~1u) * 3u / 8u;
        const int32_t x = (int32_t)((3 * (2 * st->x + 1)) / 16); // the pixel holding the column's centre
        const int32_t y0 = (int32_t)((3 * st->y0) / 8) - 88;
        const int32_t y1 = (int32_t)((3 * (st->y1 + 1) + 7) / 8) - 88;
        for (int32_t y = y0 < 0 ? 0 : y0; y < y1 && y < (int32_t)H; y++) {
            if (x >= 0 && x < (int32_t)W) {
                want->px[y][x] = model_blend(0xFFFFFFFFu, a, want->px[y][x], 255u - a, false);
            }
        }
    }
    const uint32_t bad = smoke_bad(want, false);
    smoke_put_u("particles.rain.bad", bad);
    smoke_verdict("fx.particles.rain", bad == 0u);
}

// The timings at the densest site's live counts: a layer created at the 1 ms birth interval (A-14 section 3.6's
// steady state, about 14 950 lights; A-18 section 3.3: 2690 drawn a frame), its pre-run, its CPU update per frame,
// and the GE's draw of its lights; then the 4 ms site's update. PPSSPP's emulated clock, not the PSP's.
static void case_timings(void) {
    const us_sys_clock_t clock = us_sys_clock_assert(); // the engine's clock (ADR-0006)
    smoke_put_u("particles.cpu_mhz", clock.cpu_mhz);
    us_fx_lights_t *l = us_fx_effects_lights();
    uint64_t now = 10000000;
    SceInt64 t0 = sceKernelGetSystemTimeWide();
    us_fx_lights_start(l, 1, 0x21212121u, now);
    smoke_put_u("particles.densest.prerun_us", (uint32_t)(sceKernelGetSystemTimeWide() - t0));
    smoke_put_u("particles.densest.alive", l->count);
    uint64_t sum = 0;
    uint32_t worst = 0;
    uint64_t drawn = 0;
    uint64_t moved = 0;
    uint64_t near = 0;
    for (uint32_t f = 0; f < 120u; f++) {
        now += FRAME_US;
        t0 = sceKernelGetSystemTimeWide();
        us_fx_lights_advance(l, now);
        const uint32_t us = (uint32_t)(sceKernelGetSystemTimeWide() - t0);
        sum += us;
        worst = us > worst ? us : worst;
        drawn += l->draws;
        moved += l->n.moved;
        near += l->n.near;
    }
    smoke_put_u("particles.densest.update_us_mean", (uint32_t)(sum / 120u));
    smoke_put_u("particles.densest.update_us_max", worst);
    smoke_put_u("particles.densest.drawn_mean", (uint32_t)(drawn / 120u));
    smoke_put_u("particles.densest.moved_mean", (uint32_t)(moved / 120u));
    smoke_put_u("particles.densest.near_mean", (uint32_t)(near / 120u));
    // the GE: an empty list against one that draws the lights
    const us_fx_light_pic_t pic = light_pic();
    uint32_t ge[2] = {0, 0};
    for (uint32_t pass = 0; pass < 2u; pass++) {
        smoke_begin(false);
        smoke_draw(CONTENT_GRAD);
        const SceInt64 b0 = sceKernelGetSystemTimeWide();
        if (pass == 1u) {
            us_fx_lights_draw(&k_place, &pic, US_FX_LEVEL_FULL);
        }
        const uint32_t build = (uint32_t)(sceKernelGetSystemTimeWide() - b0);
        us_gpu_frame_end();
        const SceInt64 k0 = sceKernelGetSystemTimeWide();
        us_gpu_drain();
        ge[pass] = (uint32_t)(sceKernelGetSystemTimeWide() - k0);
        if (pass == 1u) {
            smoke_put_u("particles.densest.draw_cpu_us", build);
        }
    }
    smoke_put_u("particles.densest.ge_us", ge[1] > ge[0] ? ge[1] - ge[0] : 0u);
    // the 4 ms site
    t0 = sceKernelGetSystemTimeWide();
    us_fx_lights_start(l, 4, 0x18181818u, now);
    smoke_put_u("particles.l18.prerun_us", (uint32_t)(sceKernelGetSystemTimeWide() - t0));
    sum = 0;
    for (uint32_t f = 0; f < 120u; f++) {
        now += FRAME_US;
        t0 = sceKernelGetSystemTimeWide();
        us_fx_lights_advance(l, now);
        sum += (uint64_t)(sceKernelGetSystemTimeWide() - t0);
    }
    smoke_put_u("particles.l18.alive", l->count);
    smoke_put_u("particles.l18.update_us_mean", (uint32_t)(sum / 120u));
    smoke_verdict("fx.particles.timings", l->count > 3600u);
}

void cases_particles(void) {
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_fx_mem, sizeof s_fx_mem);
    void *tile = NULL;
    const us_err_t e1 = us_fx_effects_init(&a);
    const us_err_t e2 = us_sys_mem_alloc(TILE_B, &tile);
    smoke_put_u("particles.init.fx_err", (uint32_t)e1);
    smoke_put_u("particles.init.tile_err", (uint32_t)e2);
    const bool ok = e1 == US_OK && e2 == US_OK;
    smoke_verdict("fx.particles.init", ok);
    if (!ok) {
        return;
    }
    s_tile = (us_dma_buf_t){.ptr = tile, .bytes = TILE_B};
    make_picture();
    case_lights_glow();
    case_lights_level();
    case_rain();
    case_timings();
}
