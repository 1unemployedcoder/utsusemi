// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: analysis notes A-14 (sections 3.3, 3.6: the rain's set-up, units, spawn rounding, depth fade, lifetime,
// live count, start) and A-18 (sections 3.7-3.9, 3.11: stages, the 50 ms redraw, what reaches the frame); OpenBGI's
// particle-rain document (format documentation, L-CR-5: stages, the near plane, the frame driver). Observed and
// documented facts, no code.
// The rain (ADR-0065): its drops on their 16 ms stages, an image of streaks at every multiple of the redraw interval of
// the session clock (each streak a one-pixel vertical line, its alpha faded by depth), and its GE draw: each streak a
// thin fill blended toward the streak colour, culled on the CPU against the layer's mask.

#include <stddef.h>

#include "base/us_assert.h"
#include "fx/fx_effects_int.h"
#include "gen/us_vram.h"

// The canvas in source pixels (spec/bytecode.toml [canvas]).
#define SRC_W ((int32_t)US_CANVAS_SOURCE_WIDTH)
#define SRC_H ((int32_t)US_CANVAS_SOURCE_HEIGHT)
// A gap of this many ms or more between two updates runs no stages: the clock only resynchronises (the particle-rain
// document's Stages).
#define RESYNC_MS 500u
// Q16 one.
#define ONE 65536

// ---- the stages (A-14 section 3.6) -----------------------------------------------------------------------------

// One stage: every drop falls, those whose upper end then lies on the floor or below go, then `amount` new drops.
static void stage(us_fx_rain_t *r) {
    for (uint32_t i = 0; i < r->count;) {
        us_fx_drop_t *d = &r->drop[i];
        d->y = (int16_t)(d->y - US_FX_RAIN_FALL);
        if (d->y + US_FX_RAIN_LENGTH <= US_FX_RAIN_FLOOR) {
            // its head offset is what its fall left of 10000 modulo the fall (less than one fall): 49 or less lived 46
            const int32_t offset = (US_FX_RAIN_TOP - d->y) % US_FX_RAIN_FALL;
            r->n.removed_late += offset < 50 ? 1u : 0u;
            r->n.removed++;
            r->drop[i] = r->drop[--r->count];
            continue;
        }
        i++;
    }
    for (uint32_t k = 0; k < r->amount; k++) {
        const uint32_t x = us_fx_rand15(&r->rng) % US_FX_RAIN_SPAN;
        const uint32_t h = us_fx_rand15(&r->rng) % US_FX_RAIN_R;
        const uint32_t z = us_fx_rand15(&r->rng) % US_FX_RAIN_SPAN;
        if (r->count >= US_BUDGET_FX_RAIN_STREAKS_MAX) {
            r->n.dropped++;
            continue;
        }
        r->drop[r->count++] = (us_fx_drop_t){.x = (int16_t)(US_FX_RAIN_X0 + (int32_t)x),
                                             .z = (int16_t)(US_FX_RAIN_Z0 + (int32_t)z),
                                             .y = (int16_t)(US_FX_RAIN_TOP - (int32_t)h)};
        r->n.spawns++;
    }
    r->n.stages++;
}

// The image of the drops as they are: each drop in front of the near plane, both ends projected (the camera at the
// origin, angles 0, quotients truncated), its streak's rows clipped to the canvas, its alpha faded by its depth.
static void image(us_fx_rain_t *r) {
    const uint32_t a = r->colour >> 24u;
    r->streaks = 0;
    for (uint32_t i = 0; i < r->count; i++) {
        const us_fx_drop_t *d = &r->drop[i];
        const int32_t z = d->z;
        if (z <= US_FX_RAIN_DIST) {
            continue; // at or before the near plane (both ends share the depth)
        }
        const int32_t x = US_FX_RAIN_CX + US_FX_RAIN_DIST * d->x / z;
        const int32_t head = US_FX_RAIN_CY - US_FX_RAIN_DIST * d->y / z;
        const int32_t tail = US_FX_RAIN_CY - US_FX_RAIN_DIST * (d->y + US_FX_RAIN_LENGTH) / z;
        const int32_t y0 = tail < 0 ? 0 : tail;
        const int32_t y1 = head > SRC_H - 1 ? SRC_H - 1 : head;
        const uint32_t alpha = us_fx_rain_alpha(a, z);
        if (x < 0 || x >= SRC_W || y1 < y0 || alpha == 0u) {
            continue;
        }
        r->streak[r->streaks++] =
            (us_fx_streak_t){.x = (int16_t)x, .y0 = (int16_t)y0, .y1 = (int16_t)y1, .alpha = (uint8_t)alpha};
    }
    r->n.images++;
}

void us_fx_rain_start(us_fx_rain_t *r, uint32_t amount, uint32_t stage_ms, uint32_t redraw, uint32_t colour,
                      uint32_t seed, uint64_t now_us) {
    US_ASSERT(stage_ms > 0u && redraw > 0u);
    r->running = true;
    r->imaged = false;
    r->count = 0;
    r->streaks = 0;
    r->n = (us_fx_rain_count_t){0};
    r->amount = amount;
    r->stage = stage_ms;
    r->redraw = redraw;
    r->colour = colour;
    r->seed = seed;
    r->rng = seed;
    r->t0_us = now_us; // the pre-roll only resynchronises: the stage clock starts here, empty
    r->stages = 0;
    r->image_ms = 0;
}

void us_fx_rain_advance(us_fx_rain_t *r, uint64_t now_us) {
    if (!r->running) {
        return;
    }
    // the latest redraw time: a multiple of the interval on the session clock (RAIN's doc: not counted from its start)
    const uint64_t at = now_us / 1000u / r->redraw * r->redraw;
    if (r->imaged && at == r->image_ms) {
        return;
    }
    const uint64_t at_us = at * 1000u;
    const uint64_t due = at_us > r->t0_us ? (at_us - r->t0_us) / ((uint64_t)r->stage * 1000u) : 0u;
    if (due > r->stages && (due - r->stages) * r->stage >= RESYNC_MS) {
        r->stages = due; // a stall: no stages, the clock resynchronises
    }
    while (r->stages < due) {
        stage(r);
        r->stages++;
    }
    image(r);
    r->image_ms = at;
    r->imaged = true;
}

// ---- the draw (A-18 section 3.8) ---------------------------------------------------------------------------------

// The screen coordinate (Q16 pixels) of source coordinate `src` (Q16 source pixels) on axis i.
static int64_t screen_q16(const us_fx_place_t *pl, uint32_t i, int64_t src) {
    return (int64_t)pl->off[i] + us_fx_shr64((int64_t)pl->scale[i] * src, 16u);
}

// A Q16 coordinate rounded down / up to whole pixels.
static int32_t floor_px(int64_t q) {
    return (int32_t)us_fx_shr64(q, 16u);
}
static int32_t ceil_px(int64_t q) {
    return (int32_t)us_fx_shr64(q + ONE - 1, 16u);
}

// Fills the streak's source rows [y0, y1] of column x on the screen with `abgr` (blended by the caller's state).
static void fill_rows(const us_fx_place_t *pl, int32_t x, int32_t width, int32_t y0, int32_t y1, uint32_t abgr) {
    const int64_t cx = screen_q16(pl, 0, (int64_t)x * ONE + ONE / 2);
    int32_t px0 = floor_px(cx) - (width - 1) / 2;
    int32_t py0 = floor_px(screen_q16(pl, 1, (int64_t)y0 * ONE));
    int32_t py1 = ceil_px(screen_q16(pl, 1, ((int64_t)y1 + 1) * ONE));
    int32_t px1 = px0 + width;
    px0 = px0 < 0 ? 0 : px0;
    py0 = py0 < 0 ? 0 : py0;
    px1 = px1 > (int32_t)US_VRAM_SCREEN_W ? (int32_t)US_VRAM_SCREEN_W : px1;
    py1 = py1 > (int32_t)US_VRAM_SCREEN_H ? (int32_t)US_VRAM_SCREEN_H : py1;
    if (px1 > px0 && py1 > py0) {
        const us_gpu_rect_t rc = {(int16_t)px0, (int16_t)py0, (int16_t)px1, (int16_t)py1};
        us_gpu_fill(&rc, abgr);
    }
}

// The canvas pixel (at canvas scale) of source pixel v: v x 3 / 8, rounded down.
static int32_t canvas_of(int32_t v) {
    return v * (int32_t)US_CANVAS_SCALE_NUM / (int32_t)US_CANVAS_SCALE_DEN;
}

// The first source row of canvas row c.
static int32_t source_of(int32_t c) {
    return (c * (int32_t)US_CANVAS_SCALE_DEN + (int32_t)US_CANVAS_SCALE_NUM - 1) / (int32_t)US_CANVAS_SCALE_NUM;
}

// Draws a streak's runs of rows the mask keeps (a canvas pixel whose mask value is not zero: render.md section 5's
// rain mask, culled on the CPU), each run one fill.
static void masked(const us_fx_place_t *pl, const us_fx_streak_t *st, int32_t width, uint32_t abgr,
                   const us_fx_mask_t *mask) {
    const int32_t cx = canvas_of(st->x);
    const int32_t c1 = canvas_of(st->y1);
    int32_t run = -1; // the first canvas row of the run being collected
    for (int32_t c = canvas_of(st->y0); c <= c1 + 1; c++) {
        const bool keep = c <= c1 && mask->at(mask->ctx, cx, c) != 0u;
        if (keep && run < 0) {
            run = c;
        } else if (!keep && run >= 0) {
            const int32_t y0 = source_of(run) > st->y0 ? source_of(run) : st->y0;
            const int32_t y1 = source_of(c) - 1 < st->y1 ? source_of(c) - 1 : st->y1;
            fill_rows(pl, st->x, width, y0, y1, abgr);
            run = -1;
        }
    }
}

void us_fx_rain_draw(const us_fx_place_t *place, uint32_t level, const us_fx_mask_t *mask) {
    const us_fx_rain_t *r = us_fx_effects_rain();
    US_ASSERT(level <= US_FX_LEVEL_FULL);
    if (!r->running || r->streaks == 0u || level == 0u) {
        return;
    }
    // a one-source-pixel streak covers scale / 65536 of a screen pixel's width: drawn one pixel wide at that share of
    // its weight, or as wide as it is when the camera magnifies it past a pixel (render.md section 1: the canvas
    // drawn at its scale)
    const int64_t sx = place->scale[0];
    const int64_t cover = sx < ONE ? sx : ONE;
    const int32_t width = sx < ONE ? 1 : (int32_t)((sx + ONE / 2) / ONE);
    const uint32_t c = r->colour; // 0xAARRGGBB
    const uint32_t bgr = (c & 0xFFu) << 16u | (c & 0xFF00u) | (c >> 16u & 0xFFu);
    static const us_gpu_blend_t k_toward = {
        .op = US_GPU_BLEND_ADD, .src = US_GPU_FACTOR_SRC_ALPHA, .dst = US_GPU_FACTOR_ONE_MINUS_SRC_ALPHA};
    us_gpu_blend(&k_toward);
    for (uint32_t i = 0; i < r->streaks; i++) {
        const us_fx_streak_t *st = &r->streak[i];
        // the frame moves toward the colour by floor(alpha / 2) / 128 (A-18 section 3.8), at the cover and the level
        const int64_t w = (int64_t)(st->alpha / 2u * 2u) * cover * level / ((int64_t)ONE * US_FX_LEVEL_FULL);
        if (w == 0) {
            continue;
        }
        const uint32_t abgr = (uint32_t)(w > 255 ? 255 : w) << 24u | bgr;
        if (mask != NULL) {
            masked(place, st, width, abgr, mask);
        } else {
            fill_rows(place, st->x, width, st->y0, st->y1, abgr);
        }
    }
    us_gpu_blend(NULL);
}
