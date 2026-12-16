// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// A sway's skew of a picture's rows on the screen (SWAY's doc, analysis note A-9 section 3.7; render.md section 8): the
// screen rows stepped one after another to the picture's rows and the wave's, and each wave row's skew kept in the
// picture's table of them while its wave and its scale stay (the phase, which moves each frame, only shifts the wave
// rows the screen rows read); render_draw.c draws a sway's strips with it.

#include "base/base.h"
#include "base/us_assert.h"
#include "render/render_int.h"

// a / d rounded down, d > 0.
static int64_t floor_div(int64_t a, int64_t d) {
    const int64_t q = a / d;
    return (a % d != 0 && a < 0) ? q - 1 : q;
}

static uint32_t s_waves; // us_render_sway_waves

uint32_t us_render_sway_waves(void) {
    return s_waves;
}

// The sway rows worked out (us_render_sway_rows).
static uint32_t s_sway_rows;

uint32_t us_render_sway_rows(void) {
    return s_sway_rows;
}

// What the skew of a sway's wave row depends on (us_render_sway_skew): the wave (its period, amplitude and row size),
// the picture's width and stored scale, its drawn scale across; not the phase, which only moves the wave rows the
// screen rows read, nor where the picture lies on the screen.
typedef struct wave_key_t {
    int64_t across;
    int32_t amp;
    uint32_t period;
    int32_t unit;
    uint32_t stored_scale;
    uint32_t src_w;
} wave_key_t;

// The wave rows a table holds (a longer period works each row out alone) and the tables kept: each swaying picture of a
// frame its own, the one read least lately making room for another.
#define WAVE_ROWS 512u
#define WAVES     4u

// The swaying pictures' skew by wave row (US_RENDER_PX), a row worked out the first time a frame reads it: its sine and
// its 64-bit division once while the picture's wave and scale stay, not again each frame its phase moves on (lane
// HWRUN3: three full-screen sways worked out 816 sines a frame).
static struct {
    wave_key_t key;
    uint32_t used;                  // the look that read it last (0: none)
    uint32_t have[WAVE_ROWS / 32u]; // the rows worked out, a bit each
    int64_t skew[WAVE_ROWS];
} s_wave[WAVES];
static uint32_t s_wave_looks;

// The skew of wave row `at` of `key`, the picture `width` rows wide: -D rows of the unit, through the picture's stored
// texels to the screen (SWAY's doc).
static int64_t wave_skew(const wave_key_t *key, int64_t width, int64_t at) {
    s_waves++;
    const int32_t sine = us_base_sin((uint32_t)(((uint64_t)at << 32u) / (uint64_t)key->period));
    const int64_t d = floor_div((int64_t)sine * width * key->amp / 65536, 2); // trunc, then the halving
    // -D rows of `unit` px: canvas US_RENDER_PX, then stored texels (Q16), then the screen
    const int64_t texels = floor_div(-d * key->unit * (int64_t)key->stored_scale, US_RENDER_ONE);
    return floor_div(texels * key->across, US_RENDER_PX);
}

static bool same_wave(const wave_key_t *a, const wave_key_t *b) {
    return a->across == b->across && a->amp == b->amp && a->period == b->period && a->unit == b->unit &&
           a->stored_scale == b->stored_scale && a->src_w == b->src_w;
}

// The table of `key`'s wave rows, emptied when it held another's; -1 when its period is longer than a table.
static int32_t wave_table(const wave_key_t *key) {
    if (key->period > WAVE_ROWS) {
        return -1;
    }
    s_wave_looks++;
    uint32_t pick = 0;
    for (uint32_t i = 0; i < WAVES; i++) {
        if (s_wave[i].used != 0u && same_wave(&s_wave[i].key, key)) {
            s_wave[i].used = s_wave_looks;
            return (int32_t)i;
        }
        pick = s_wave[i].used < s_wave[pick].used ? i : pick;
    }
    s_wave[pick].key = *key;
    s_wave[pick].used = s_wave_looks;
    for (uint32_t i = 0; i < WAVE_ROWS / 32u; i++) {
        s_wave[pick].have[i] = 0;
    }
    return (int32_t)pick;
}

// The skew of wave row `at` from table `t` (wave_table; -1: worked out alone), the picture `width` rows wide.
static int64_t wave_row(int32_t t, const wave_key_t *key, int64_t width, int64_t at) {
    if (t < 0) {
        return wave_skew(key, width, at);
    }
    const uint32_t i = (uint32_t)at;
    if ((s_wave[t].have[i / 32u] >> (i % 32u) & 1u) == 0u) {
        s_wave[t].skew[i] = wave_skew(key, width, at);
        s_wave[t].have[i / 32u] |= 1u << (i % 32u);
    }
    return s_wave[t].skew[i];
}

void us_render_sway_skew(const us_cache_pic_t *pic, const us_render_geo_t *geo, int32_t lo, int32_t hi, int64_t *skew) {
    const us_render_sway_t *w = &geo->sway;
    const us_asset_picture_t *h = &pic->head;
    const int64_t step = geo->ax[1].step;
    US_ASSERT(lo <= hi && step > 0 && w->unit > 0 && w->period > 0u && h->stored_scale > 0u);
    s_sway_rows += (uint32_t)(hi - lo);
    if (lo == hi) {
        return;
    }
    const int64_t k = US_RENDER_PX * US_RENDER_ONE / (int64_t)h->stored_scale; // a stored texel at canvas scale
    const int64_t unit = (int64_t)w->unit * US_RENDER_SUB;
    const int64_t period = (int64_t)w->period;
    // the picture point at a row's centre, from the picture's top (canvas US_RENDER_PX): texel row 0 lies at its
    // anchor's lattice row crop - c; floor((centre - at) k / step) past it, the numerator moving by d_n a row
    const int64_t first = (int64_t)h->crop_y + us_render_frame_col(h->anchor_y, h->stored_scale);
    const int64_t n0 = (((int64_t)lo * US_GPU_SUB + US_GPU_SUB / 2) * US_RENDER_SUB - geo->ax[1].at) * k;
    int64_t q = floor_div(n0, step);
    int64_t rem = n0 - q * step;
    const int64_t d_n = (int64_t)US_GPU_SUB * US_RENDER_SUB * k;
    const int64_t dq = d_n / step;
    const int64_t dr = d_n % step;
    // the picture row y = floor(point / unit) (its remainder ry), the point moving by dq or dq + 1 a row
    const int64_t point = (int64_t)h->anchor_y * US_RENDER_SUB + first * k + q;
    const int64_t y = floor_div(point, unit);
    int64_t ry = point - y * unit;
    const int64_t dy[2] = {dq / unit, (dq + 1) / unit};
    const int64_t dry[2] = {dq % unit, (dq + 1) % unit};
    // the wave's row (y + the phase's whole rows) modulo the period, moved by dy[0] + 0, 1 or 2 a row (modulo it)
    int64_t at = (y + (int64_t)(w->phase >> 16u)) % period;
    at += at < 0 ? period : 0;
    const int64_t up_mod[3] = {dy[0] % period, (dy[0] + 1) % period, (dy[0] + 2) % period};
    // the picture's width in rows, rounded: its frame in source pixels at canvas scale
    const int64_t width_px = (int64_t)h->src_w * US_CANVAS_SUBPIXELS * US_CANVAS_SCALE_NUM / US_CANVAS_SCALE_DEN;
    const int64_t width = (width_px * US_RENDER_SUB + unit / 2) / unit;
    const wave_key_t key = {.across = geo->ax[0].step,
                            .amp = w->amp,
                            .period = w->period,
                            .unit = w->unit,
                            .stored_scale = h->stored_scale,
                            .src_w = h->src_w};
    const int32_t t = wave_table(&key);
    for (int32_t r = lo; r < hi; r++) {
        if (r > lo) {
            rem += dr;
            const uint32_t carry = rem >= step ? 1u : 0u;
            rem -= carry != 0u ? step : 0;
            int64_t up = dy[carry] - dy[0];
            ry += dry[carry];
            if (ry >= unit) {
                ry -= unit;
                up++;
            }
            at += up_mod[up];
            at -= at >= period ? period : 0;
        }
        skew[r - lo] = wave_row(t, &key, width, at);
    }
}
