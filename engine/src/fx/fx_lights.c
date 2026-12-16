// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: analysis notes A-14 (sections 3.1, 3.6: the lights' set-up, lifetimes, fades, motion, exits, counts) and
// A-18 (sections 3.2-3.6, 3.11: births per pass, the pre-run, levels, what reaches the frame, size and depth as
// drawn); OpenBGI's particle-rain document (format documentation, L-CR-5: births, the pre-run, the copies, the draw
// order). Observed and documented facts, no code.
// The floating lights (ADR-0065): the CPU update of the light engine on its 8 ms ticks with the births of each pass,
// the pre-run as its result (each light alive after 20 s placed at its age along its own motion), the projection into
// this frame's drawn lights; and their GE draw, the additive glow whose brightness is the summed colour times the
// summed alpha (A-18 section 3.5): two sums in the blur bands' VRAM band by band, multiplied, then added to the frame.
// A light's motion over n ticks is evaluated at once along its stretches (sums of its linear steps), so a light that
// cannot reach the canvas within US_FX_LAZY_FRAMES frames is moved only once every so many frames: the same motion, the
// CPU spent on the lights a frame may show (W4-R17's fork; the timings are the smoke's).

#include <stddef.h>

#include "base/us_assert.h"
#include "fx/fx_effects_int.h"
#include "gen/us_vram.h"

// 16.16 world units per world unit.
#define UNIT 65536
// How far beyond the canvas a light's centre may lie and its copy still reach the canvas, source pixels: half the
// largest copy (A-18 section 3.5: the picture is 45 x 43), rounded up with room; the draw clips exactly.
#define CULL_MARGIN 32
// How far a far light may move between two of its moves, world units per axis: US_FX_LAZY_FRAMES frames of up to 4
// ticks (2 at 60 frames a second, one frame overrun) at up to 1.6 units a tick (A-14 section 3.6's keys), rounded up.
#define REACH ((int32_t)US_FX_LAZY_FRAMES * 4 * 2)
// The bands of the two sums: the rows one blur band holds at the VRAM stride (spec/vram.toml R2), over the screen.
#define BAND_ROWS (US_VRAM_BLUR_BAND_A_BYTES / (US_VRAM_STRIDE_PX * US_VRAM_PIXEL_BYTES))
#define BANDS     ((US_VRAM_SCREEN_H + BAND_ROWS - 1u) / BAND_ROWS)
// One whole colour channel as a FIX factor ((2c + 1) x 511 >> 10 = c).
#define FIX_ONE 0x00FFFFFFu
// The weights a light is drawn at: 2, 4, ... 256 (A-18 section 3.5: every level is even), by w / 2.
#define WEIGHTS 129u
// A screen scale the draw takes in 32-bit arithmetic: below 16 screen pixels per source pixel.
#define SCALE_MAX (16 * UNIT)

// ---- motion ----------------------------------------------------------------------------------------------------

// A velocity key component as a 16.16 step: -409 ... 409 in 1/256 world units (A-14 section 3.6).
static int32_t key(uint32_t *rng) {
    return ((int32_t)us_fx_rnd(rng, 2u * US_FX_KEY_VAR) - (int32_t)US_FX_KEY_VAR) * (UNIT / 256);
}

// A new stretch from the step the light has now: the next key and the stretch's length (A-14 section 3.6: at step t of
// a stretch of `turn` the step is v0 + (v1 - v0) t / turn, t = 0 ... turn).
static void stretch(us_fx_light_t *g, uint32_t *rng) {
    int32_t to[3];
    for (uint32_t i = 0; i < 3u; i++) {
        to[i] = key(rng);
    }
    const uint32_t turn = US_FX_TURN_BASE + us_fx_rnd(rng, US_FX_TURN_VAR);
    const int64_t per = (int64_t)(0x80000000u / turn); // 1 / turn in 1.31: one division for the three axes
    for (uint32_t i = 0; i < 3u; i++) {
        g->dv[i] = (int16_t)us_fx_shr64((int64_t)(to[i] - g->v[i]) * per, 31u);
    }
    g->left = (uint16_t)turn;
}

// A start coordinate on +-spread world units, 16.16 (the particle-engine's Rnd(2 spread) - spread on 24.8 values).
static int32_t spread(uint32_t *rng, int32_t units) {
    const uint32_t s = (uint32_t)units * 256u;
    return ((int32_t)us_fx_rnd(rng, 2u * s) - (int32_t)s) * (UNIT / 256);
}

// A newborn light of life `life`: its place in the birth box, its first key, then its first stretch (the draws' order
// of the particle-rain document after the life).
static void born(us_fx_light_t *g, uint32_t life, uint32_t *rng) {
    g->life = (uint16_t)life;
    g->age = 0;
    g->p[0] = spread(rng, US_FX_SPREAD_X);
    g->p[1] = US_FX_START_Y * UNIT;
    g->p[2] = spread(rng, US_FX_SPREAD_Z);
    for (uint32_t i = 0; i < 3u; i++) {
        g->v[i] = key(rng);
    }
    stretch(g, rng);
}

// The lowest height a light reaches over the next m ticks of its stretch (y and v the height and step now, dv the
// step's change; m at most a stretch, so every product fits 32 bits): the end, or where its step turns from falling to
// rising.
static int32_t lowest(int32_t y, int32_t v, int32_t dv, int32_t m) {
    int32_t low = y + m * v + dv * (m * (m - 1) / 2);
    if (dv > 0 && v < 0) {
        int32_t j = (-v + dv - 1) / dv; // the first tick whose step is not negative
        j = j < m ? j : m;
        const int32_t at = y + j * v + dv * (j * (j - 1) / 2);
        low = at < low ? at : low;
    }
    return low;
}

// Whether a position lies outside the world (the particle-rain document's Ticking), compared in 16.16.
static bool outside(const int32_t p[3]) {
    const int32_t wx = US_FX_WORLD_X * UNIT;
    const int32_t wz = US_FX_WORLD_Z * UNIT;
    return p[1] < 0 || p[1] > US_FX_WORLD_Y * UNIT || p[0] > wx || p[0] < -wx || p[2] > wz || p[2] < -wz;
}

bool us_fx_light_move(us_fx_light_t *g, uint32_t n, uint32_t *rng, bool *exit) {
    *exit = false;
    // it moves `life` ticks and is removed at the next (A-18 section 3.4)
    const uint32_t can = g->life > g->age ? (uint32_t)g->life - g->age : 0u;
    const bool dies = n > can;
    uint32_t todo = dies ? can : n;
    while (todo > 0u) {
        const uint32_t m = todo < (uint32_t)g->left + 1u ? todo : (uint32_t)g->left + 1u;
        const int32_t mi = (int32_t)m;
        if (lowest(g->p[1], g->v[1], g->dv[1], mi) < 0) {
            *exit = true;
            return false;
        }
        const int32_t half = mi * (mi - 1) / 2;
        for (uint32_t i = 0; i < 3u; i++) {
            g->p[i] += mi * g->v[i] + half * g->dv[i];
        }
        if (m == (uint32_t)g->left + 1u) { // the stretch ends: its last step stays the next stretch's first
            for (uint32_t i = 0; i < 3u; i++) {
                g->v[i] += g->dv[i] * (mi - 1);
            }
            stretch(g, rng);
        } else {
            for (uint32_t i = 0; i < 3u; i++) {
                g->v[i] += g->dv[i] * mi;
            }
            g->left = (uint16_t)(g->left - m);
        }
        g->age = (uint16_t)(g->age + m);
        todo -= m;
    }
    if (outside(g->p)) {
        *exit = true;
        return false;
    }
    return !dies;
}

// ---- the projection (A-18 section 3.6) -------------------------------------------------------------------------

// A light in camera space, world units (angles 0: no rotation): x, its size, the height above the camera and the
// depth.
typedef struct cam_t {
    int32_t x;
    int32_t ax;
    int32_t y;
    int32_t z;
} cam_t;

static cam_t cam_of(const us_fx_light_t *g) {
    const int32_t x = us_fx_shr(g->p[0], 16u);
    return (cam_t){.x = x,
                   .ax = x < 0 ? -x : x,
                   .y = us_fx_shr(g->p[1], 16u) - US_FX_CAM_Y,
                   .z = us_fx_shr(g->p[2], 16u) - US_FX_CAM_Z};
}

// Whether a light at `c` may have its copy on the canvas once it has moved `reach` world units on each axis toward it:
// in front of the camera and its centre within the canvas widened by CULL_MARGIN, tested without a division.
static bool in_view(const cam_t *c, int32_t reach) {
    const int32_t z = c->z + reach;
    if (z < 0) {
        return false;
    }
    const int32_t dist = z + US_FX_DIST;
    const int32_t ax = c->ax - reach;
    return (ax < 0 ? 0 : ax) * US_FX_DIST < (US_FX_CX + CULL_MARGIN) * dist &&
           (c->y + reach) * US_FX_DIST > -CULL_MARGIN * dist &&
           (c->y - reach) * US_FX_DIST < (US_FX_CY + CULL_MARGIN) * dist;
}

// Makes light `g`'s drawn record from its camera-space place `c`: false when it is off the canvas or fully
// transparent. One division: r = 1200 x 65536 / (z + 1200), the copy 32 - floor(r / 2048) (exactly
// 32 - floor(38400 / (z + 1200))), the place 640 + x r / 65536 and 960 - y r / 65536 (to the source pixel).
static bool project(const us_fx_light_t *g, const cam_t *c, us_fx_draw_t *d) {
    const uint32_t w = us_fx_light_weight(g->age, g->life);
    if (w == 0u || !in_view(c, 0)) {
        return false; // a newborn or a light at its end is drawn as nothing (A-18 section 3.2)
    }
    const int32_t r = US_FX_DIST * UNIT / (c->z + US_FX_DIST);
    const uint32_t q = (uint32_t)r >> 11u;
    d->x = (int16_t)(US_FX_CX + us_fx_shr(c->x * r, 16u));
    d->y = (int16_t)(US_FX_CY - us_fx_shr(c->y * r, 16u));
    d->w = (uint16_t)w;
    d->copy = (uint8_t)(q >= US_FX_COPIES ? 0u : US_FX_COPIES - q);
    d->pad = 0;
    return true;
}

// ---- start, re-arm, advance --------------------------------------------------------------------------------------

// The phase of a light at `c` just moved at frame `frame`: near (0) when it may reach the canvas within
// US_FX_LAZY_FRAMES frames, else due again that many frames on.
static uint8_t phase_of(const cam_t *c, uint32_t frame) {
    return in_view(c, REACH) ? 0u : (uint8_t)(1u + frame % US_FX_LAZY_FRAMES);
}

void us_fx_lights_start(us_fx_lights_t *l, uint32_t interval, uint32_t seed, uint64_t now_us) {
    l->running = true;
    l->count = 0;
    l->draws = 0;
    l->n = (us_fx_lights_count_t){0};
    l->interval = interval;
    l->seed = seed;
    l->rng = seed;
    l->t0_us = now_us;
    l->ticks = 1; // the tick at the origin is the pre-run's last
    l->birth_ms = interval;
    l->frame = 0;
    for (uint32_t i = 0; i < US_FX_LAZY_FRAMES; i++) {
        l->ring[i] = l->ticks;
    }
    if (interval == 0u) {
        return;
    }
    // the pre-run as its result: a birth every `interval` ms over the last 20 s, each alive at its age now; the far
    // ones' first moves spread over the phases
    for (uint32_t b = 0; b < US_FX_PRERUN_MS && l->count < US_BUDGET_FX_PARTICLES_MAX; b += interval) {
        const uint32_t life = US_FX_LIFE_BASE + us_fx_rnd(&l->rng, US_FX_LIFE_VAR);
        const uint32_t age = (US_FX_PRERUN_MS - b) / US_FX_TICK_MS;
        if (age > life) {
            continue; // removed before the first frame
        }
        us_fx_light_t *g = &l->slot[l->count];
        born(g, life, &l->rng);
        bool exit = false;
        if (age == 0u || us_fx_light_move(g, age, &l->rng, &exit)) {
            const cam_t c = cam_of(g);
            l->phase[l->count] = phase_of(&c, l->count); // alive now (a light that left the world on the way is not)
            l->count++;
        }
    }
}

void us_fx_lights_rearm(us_fx_lights_t *l, uint32_t interval, uint64_t now_us) {
    l->interval = interval;
    l->birth_ms = (now_us - l->t0_us) / 1000u; // the schedule restarts from this moment
}

// Moves light i by n ticks; false when it is removed (counted).
static bool move_one(us_fx_lights_t *l, us_fx_light_t *g, uint32_t n) {
    if (n <= g->left && (uint32_t)g->age + n <= g->life) { // within its stretch and its life
        const int32_t ni = (int32_t)n;
        const int32_t half = ni * (ni - 1) / 2;
        for (uint32_t k = 0; k < 3u; k++) {
            g->p[k] += ni * g->v[k] + half * g->dv[k];
            g->v[k] += g->dv[k] * ni;
        }
        g->left = (uint16_t)(g->left - n);
        g->age = (uint16_t)(g->age + n);
        const bool gone = outside(g->p);
        l->n.exits += gone ? 1u : 0u;
        return !gone;
    }
    bool exit = false;
    const bool alive = us_fx_light_move(g, n, &l->rng, &exit);
    l->n.exits += exit ? 1u : 0u;
    l->n.deaths += !alive && !exit ? 1u : 0u;
    return alive;
}

// Moves the near lights `n` ticks and the far ones due this frame all the ticks since their last move, removing the
// dead (the last light takes a removed one's slot), re-phasing those moved and making the drawn records of the near.
static void step_all(us_fx_lights_t *l, uint32_t n) {
    const uint32_t cur = l->frame % US_FX_LAZY_FRAMES;
    const uint32_t far = (uint32_t)(l->ticks - l->ring[cur]);
    l->ring[cur] = l->ticks;
    l->draws = 0;
    l->n.moved = 0;
    l->n.near = 0;
    for (uint32_t i = 0; i < l->count;) {
        const uint32_t ph = l->phase[i];
        if (ph != 0u && ph != cur + 1u) {
            i++;
            continue; // far, not due
        }
        us_fx_light_t *g = &l->slot[i];
        const uint32_t ticks = ph == 0u ? n : far;
        l->n.moved++;
        if (ticks > 0u && !move_one(l, g, ticks)) {
            l->count--;
            l->slot[i] = l->slot[l->count];
            l->phase[i] = l->phase[l->count];
            continue;
        }
        const cam_t c = cam_of(g);
        l->phase[i] = phase_of(&c, l->frame);
        if (l->phase[i] == 0u) {
            l->n.near++;
            l->draws += project(g, &c, &l->draw[l->draws]) ? 1u : 0u;
        }
        i++;
    }
}

void us_fx_lights_advance(us_fx_lights_t *l, uint64_t now_us) {
    if (!l->running) {
        return;
    }
    uint64_t ms = (now_us - l->t0_us) / 1000u;
    uint64_t due = ms / US_FX_TICK_MS + 1u; // ticks at the origin and every 8 ms after it, up to now
    if ((due - l->ticks) * US_FX_TICK_MS > US_FX_CATCHUP_MS) {
        // too far behind: the clock restarts and the birth schedule with it (the particle-rain document's Ticking); the
        // far lights' moves count from the new origin
        l->t0_us = now_us;
        l->ticks = 0;
        l->birth_ms = l->interval;
        ms = 0;
        due = 1;
        for (uint32_t i = 0; i < US_FX_LAZY_FRAMES; i++) {
            l->ring[i] = 0;
        }
    }
    const uint32_t n = (uint32_t)(due - l->ticks);
    l->ticks = due;
    step_all(l, n);
    // the births of the pass: due on the interval's grid, all at the pass's time, stepping from the next tick
    while (l->interval != 0u && l->birth_ms <= ms && l->count < US_BUDGET_FX_PARTICLES_MAX) {
        us_fx_light_t *g = &l->slot[l->count];
        born(g, US_FX_LIFE_BASE + us_fx_rnd(&l->rng, US_FX_LIFE_VAR), &l->rng);
        const cam_t c = cam_of(g);
        l->phase[l->count++] = phase_of(&c, l->frame);
        l->n.births++;
        l->birth_ms += l->interval;
    }
    if (l->birth_ms <= ms) {
        l->birth_ms = ms; // full: one is born at once when a death makes room (A-14 section 3.6)
    }
    l->frame++;
}

// ---- the draw (A-18 section 3.5) ---------------------------------------------------------------------------------

// The draw's keys: a band's weights (band x WEIGHTS + weight / 2).
#define KEYS (BANDS * WEIGHTS)

// Each key's first slot and next slot in this frame's batch, each band's drawn pixels (band rows: x0, y0, x1, y1),
// and the runs of the band being drawn (main thread only; too large for a stack frame).
static struct {
    uint32_t first[KEYS];
    uint32_t next[KEYS];
    int16_t box[BANDS][4];
    us_gpu_run_t runs[WEIGHTS];
} s;

// Grows band b's box by rectangle r (band rows; clipped to the band and the screen when the boxes are drawn).
static void box_add(uint32_t b, const us_gpu_rect_t *r) {
    int16_t *bx = s.box[b];
    bx[0] = r->x0 < bx[0] ? r->x0 : bx[0];
    bx[1] = r->y0 < bx[1] ? r->y0 : bx[1];
    bx[2] = r->x1 > bx[2] ? r->x1 : bx[2];
    bx[3] = r->y1 > bx[3] ? r->y1 : bx[3];
}

// Clips band b's box to the band and the screen; false when it holds nothing.
static bool box_clip(uint32_t b) {
    int16_t *bx = s.box[b];
    const int16_t rows = (int16_t)(b + 1u < BANDS ? BAND_ROWS : US_VRAM_SCREEN_H - b * BAND_ROWS);
    bx[0] = bx[0] < 0 ? 0 : bx[0];
    bx[1] = bx[1] < 0 ? 0 : bx[1];
    bx[2] = bx[2] > (int16_t)US_VRAM_SCREEN_W ? (int16_t)US_VRAM_SCREEN_W : bx[2];
    bx[3] = bx[3] > rows ? rows : bx[3];
    return bx[2] > bx[0] && bx[3] > bx[1];
}

// The copies' sizes on the screen: copy k is floor(src (32 - k) / 32) source pixels (the particle-rain document's
// 32/32 down to 1/32), at least one screen pixel; and the offsets of their top-left corners from their centres, Q16.
static void sizes_of(const us_fx_place_t *pl, const us_fx_light_pic_t *pic, int16_t size[US_FX_COPIES][2],
                     int32_t half[US_FX_COPIES][2]) {
    const uint32_t src[2] = {pic->src_w, pic->src_h};
    for (uint32_t k = 0; k < US_FX_COPIES; k++) {
        for (uint32_t i = 0; i < 2u; i++) {
            const int64_t px = (int64_t)(src[i] * (US_FX_COPIES - k) / US_FX_COPIES);
            const int64_t sc = us_fx_shr64((int64_t)pl->scale[i] * px + UNIT / 2, 16u);
            size[k][i] = (int16_t)(sc < 1 ? 1 : (sc > 255 ? 255 : sc));
            half[k][i] = UNIT / 2 - size[k][i] * (UNIT / 2); // rounding to the nearest pixel folded in
        }
    }
}

// The band screen row y lies in (a row above the screen: the first; below it: the last), by comparisons.
static uint32_t band_of(int32_t y) {
    uint32_t b = 0;
    for (uint32_t k = 1; k < BANDS; k++) {
        b += y >= (int32_t)(k * BAND_ROWS) ? 1u : 0u;
    }
    return b;
}

// Lays this frame's drawn lights into the band slots in their order (a light whose copy crosses a band edge takes one
// in each band, in that band's rows), each slot's key (its band and weight) in its slot field for now; counts each
// key's slots and grows the bands' boxes. Returns the slots.
static uint32_t lay_slots(us_fx_lights_t *l, const us_fx_place_t *pl, const int16_t size[US_FX_COPIES][2],
                          const int32_t half[US_FX_COPIES][2]) {
    for (uint32_t k = 0; k < KEYS; k++) {
        s.next[k] = 0;
    }
    for (uint32_t b = 0; b < BANDS; b++) {
        s.box[b][0] = s.box[b][1] = INT16_MAX;
        s.box[b][2] = s.box[b][3] = INT16_MIN;
    }
    uint32_t slots = 0;
    for (uint32_t i = 0; i < l->draws; i++) {
        const us_fx_draw_t *d = &l->draw[i];
        // the rows first: the lights above or below the screen go at once
        const int32_t y0 = us_fx_shr(pl->off[1] + pl->scale[1] * d->y + half[d->copy][1], 16u);
        const int32_t y1 = y0 + size[d->copy][1];
        if (y1 <= 0 || y0 >= (int32_t)US_VRAM_SCREEN_H) {
            continue;
        }
        const int32_t x0 = us_fx_shr(pl->off[0] + pl->scale[0] * d->x + half[d->copy][0], 16u);
        const int32_t x1 = x0 + size[d->copy][0];
        if (x1 <= 0 || x0 >= (int32_t)US_VRAM_SCREEN_W) {
            continue;
        }
        const uint32_t b0 = band_of(y0);
        const uint32_t b1 = band_of(y1 - 1);
        if (slots + (b1 - b0 + 1u) > US_FX_LIGHT_SLOTS_MAX) {
            l->n.dropped += l->draws - i;
            break;
        }
        const uint32_t weight = d->w / 2u;
        for (uint32_t b = b0; b <= b1; b++) {
            const int32_t top = (int32_t)(b * BAND_ROWS);
            const uint32_t key = b * WEIGHTS + weight;
            us_gpu_sprite_t *sp = &l->band[slots++];
            sp->r = (us_gpu_rect_t){(int16_t)x0, (int16_t)(y0 - top), (int16_t)x1, (int16_t)(y1 - top)};
            sp->slot = key;
            s.next[key]++;
            box_add(b, &sp->r);
        }
    }
    return slots;
}

// Gives each laid slot its place in the batch: the keys' runs one after another (band by band, weight by weight), a
// slot after the earlier ones of its key.
static void place_slots(us_fx_lights_t *l, uint32_t slots) {
    uint32_t at = 0;
    for (uint32_t k = 0; k < KEYS; k++) {
        s.first[k] = at;
        at += s.next[k];
        s.next[k] = s.first[k];
    }
    for (uint32_t i = 0; i < slots; i++) {
        us_gpu_sprite_t *sp = &l->band[i];
        sp->slot = s.next[sp->slot]++;
    }
}

// A blur band as a surface (the screen's width, BAND_ROWS rows at the VRAM stride).
static us_gpu_surface_t band_surface(us_vram_id_t id) {
    return (us_gpu_surface_t){
        .offset = us_vram_alloc(id).offset, .stride_px = US_VRAM_STRIDE_PX, .w = US_VRAM_SCREEN_W, .h = BAND_ROWS};
}

// A blur band as an 8888 texture sampled nearest.
static us_gpu_tex_t band_tex(us_vram_id_t id) {
    return (us_gpu_tex_t){.offset = us_vram_alloc(id).offset,
                          .stride_px = US_VRAM_STRIDE_PX,
                          .log2_w = 9,
                          .log2_h = 7,
                          .format = US_GPU_FORMAT_8888,
                          .linear = false};
}

// A weight or level 0 ... 256 as an opaque grey vertex colour, rounded.
static uint32_t grey_of(uint32_t w) {
    const uint32_t c = (w * 255u + 128u) / 256u;
    return 0xFF000000u | c * 0x010101u;
}

// Band b's runs of slots, weight by weight, each modulated by its weight's grey, into `runs`; their count.
static uint32_t runs_of(uint32_t b, us_gpu_run_t runs[WEIGHTS]) {
    uint32_t n = 0;
    for (uint32_t g = 1; g < WEIGHTS; g++) {
        const uint32_t k = b * WEIGHTS + g;
        const uint32_t count = s.next[k] - s.first[k];
        if (count > 0u) {
            runs[n++] = (us_gpu_run_t){.first = s.first[k], .count = count, .abgr = grey_of(2u * g)};
        }
    }
    return n;
}

static const us_gpu_blend_t k_add = {
    .op = US_GPU_BLEND_ADD, .src = US_GPU_FACTOR_FIX, .dst = US_GPU_FACTOR_FIX, .src_fix = FIX_ONE, .dst_fix = FIX_ONE};
static const us_gpu_blend_t k_times = {
    .op = US_GPU_BLEND_ADD, .src = US_GPU_FACTOR_FIX, .dst = US_GPU_FACTOR_OTHER, .src_fix = 0u, .dst_fix = 0u};

// One band: the summed alpha (the picture's alpha byte through a grey palette) and the summed colour, each light at
// its weight; the colour sum times the alpha sum (times the layer's level); that product added to the frame.
static void draw_band(const us_gpu_batch_t *batch, uint32_t b, const us_fx_light_pic_t *pic, uint32_t level) {
    us_gpu_run_t *runs = s.runs;
    const uint32_t n = runs_of(b, runs);
    const int16_t *bx = s.box[b];
    const us_gpu_rect_t box = {bx[0], bx[1], bx[2], bx[3]};
    const us_gpu_surface_t sums[2] = {band_surface(US_VRAM_BLUR_BAND_A), band_surface(US_VRAM_BLUR_BAND_B)};
    us_gpu_blend(NULL);
    for (uint32_t i = 0; i < 2u; i++) {
        us_gpu_target(&sums[i]);
        us_gpu_fill(&box, 0u);
    }
    us_gpu_blend(&k_add);
    us_gpu_tex_t alpha = pic->tex; // band B: the alpha bytes as indices of the grey palette loaded before
    alpha.format = US_GPU_FORMAT_T32;
    us_gpu_tex_bind(&alpha, US_GPU_ORIGIN_RAM);
    us_gpu_batch_draw_runs(batch, runs, n);
    us_gpu_target(&sums[0]);
    us_gpu_tex_bind(&pic->tex, US_GPU_ORIGIN_RAM);
    us_gpu_batch_draw_runs(batch, runs, n);
    const us_gpu_tex_t tex_b = band_tex(US_VRAM_BLUR_BAND_B);
    us_gpu_tex_bind(&tex_b, US_GPU_ORIGIN_VRAM_TARGET);
    us_gpu_modulate(grey_of(level));
    us_gpu_blend(&k_times);
    us_gpu_sprite(&box, &box);
    const us_gpu_surface_t back = us_gpu_back_buffer();
    us_gpu_target(&back);
    const us_gpu_tex_t tex_a = band_tex(US_VRAM_BLUR_BAND_A);
    us_gpu_tex_bind(&tex_a, US_GPU_ORIGIN_VRAM_TARGET);
    us_gpu_modulate(0xFFFFFFFFu);
    us_gpu_blend(&k_add);
    const int16_t top = (int16_t)(b * BAND_ROWS);
    const us_gpu_rect_t on_screen = {box.x0, (int16_t)(box.y0 + top), box.x1, (int16_t)(box.y1 + top)};
    us_gpu_sprite(&on_screen, &box);
}

void us_fx_lights_draw(const us_fx_place_t *place, const us_fx_light_pic_t *pic, uint32_t level) {
    us_fx_lights_t *l = us_fx_effects_lights();
    US_ASSERT(level <= US_FX_LEVEL_FULL && pic->w > 0u && pic->h > 0u);
    US_ASSERT(place->scale[0] > 0 && place->scale[0] < SCALE_MAX && place->scale[1] > 0 && place->scale[1] < SCALE_MAX);
    if (!l->running || l->draws == 0u || level == 0u) {
        return;
    }
    int16_t size[US_FX_COPIES][2];
    int32_t half[US_FX_COPIES][2];
    sizes_of(place, pic, size, half);
    const uint32_t slots = lay_slots(l, place, size, half);
    if (slots == 0u) {
        return;
    }
    place_slots(l, slots);
    const us_gpu_batch_t batch = us_gpu_batch(slots);
    const us_gpu_rect_t uv = {1, 1, (int16_t)(1u + pic->w), (int16_t)(1u + pic->h)}; // the payload in its gutter
    us_gpu_batch_put(&batch, l->band, slots, &uv);
    uint32_t *grey = us_gpu_list_memory(US_GPU_CLUT_ENTRIES * 4u);
    for (uint32_t i = 0; i < US_GPU_CLUT_ENTRIES; i++) {
        grey[i] = 0xFF000000u | i * 0x010101u;
    }
    us_gpu_clut(grey, US_GPU_CLUT_8888, US_GPU_CLUT_ENTRIES, 24u);
    for (uint32_t b = 0; b < BANDS; b++) {
        if (box_clip(b)) {
            draw_band(&batch, b, pic, level);
        }
    }
    us_gpu_blend(NULL);
}
