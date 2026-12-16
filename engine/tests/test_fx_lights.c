// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of fx's floating lights (ADR-0065) against analysis note A-18's laws (C-TEST-1): the fade table (the level
// over a light's life and the brightness it reaches the frame with, both squared), the copy a depth picks, the lives
// and the exits, the steady live counts of the three sites within the note's spread and the 1 ms site's climb, the
// share drawn and where and how big, births per pass, the screen populated from its first frame, deletion at once,
// the effects save section; and what the GE draw emits (the two sums in the blur bands, their product, its addition,
// INV-GPU-7, INV-GPU-8) over gpu's host recorder. Fixed seeds; synthetic data only.

#include <stdint.h>
#include <time.h>

#include "base/us_assert.h"
#include "base/us_compiler.h"
#include "fx/fx.h"
#include "fx/fx_effects_int.h" // the simulation's laws, tested directly
#include "gen/us_budget.h"
#include "gen/us_ops.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "gpu/host/gpu_host.h"
#include "mem/mem.h"
#include "mem/us_dma.h"
#include "scene/scene.h"
#include "sys/host/sys_host.h"
#include "us_test.h"

// A vblank of the scene clock, us (59.94 Hz).
#define FRAME_US 16683u
// The light's picture A-18 section 3.5 states: 45 x 43 source pixels.
#define PIC_W 45
#define PIC_H 43

static US_ALIGNED(64) uint8_t s_fx_mem[US_FX_EFFECTS_BYTES];
static US_ALIGNED(64) uint8_t s_gpu_mem[US_BUDGET_GPU_BYTES];
static US_ALIGNED(64) uint8_t s_tex[128u * 128u * 4u];
static us_scene_t s_scene;

static void fx_boot(void) {
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_fx_mem, sizeof s_fx_mem);
    US_TEST_CHECK(us_fx_effects_init(&a) == US_OK);
}

// ---- the laws of one light (A-18 sections 3.4-3.6) ---------------------------------------------------------------

// The level law: 256 - 2 age over the first 128 ticks, 0, 256 - 2 (life - age) over the last 128, the fade-out first;
// a fade spans 128 ticks of 8 ms (1.024 s).
static void test_fade_table(void) {
    const uint32_t life = 2000;
    US_TEST_CHECK(us_fx_light_weight(0, life) == 0u); // a newborn: level 256, drawn as nothing
    US_TEST_CHECK(us_fx_light_weight(1, life) == 2u);
    US_TEST_CHECK(us_fx_light_weight(64, life) == 128u); // half-way through the fade-in
    US_TEST_CHECK(us_fx_light_weight(127, life) == 254u);
    US_TEST_CHECK(us_fx_light_weight(128, life) == 256u); // shown
    US_TEST_CHECK(us_fx_light_weight(1000, life) == 256u);
    US_TEST_CHECK(us_fx_light_weight(life - 128u, life) == 256u);
    US_TEST_CHECK(us_fx_light_weight(life - 127u, life) == 254u);
    US_TEST_CHECK(us_fx_light_weight(life - 1u, life) == 2u);
    US_TEST_CHECK(us_fx_light_weight(life, life) == 0u); // transparent exactly when it dies
    US_TEST_CHECK(us_fx_light_weight(100, 150) == 100u); // both fades at once: the fade-out wins
    US_TEST_CHECK(US_FX_FADE_TICKS * US_FX_TICK_MS == 1024u);
    // every level is even (A-18 section 3.5: 129 levels seen, all even)
    for (uint32_t age = 0; age <= 2500u; age++) {
        US_TEST_CHECK(us_fx_light_weight(age, 2500u) % 2u == 0u);
    }
}

// What reaches the frame (A-18 section 3.5's table): the layer gains floor(s floor(floor(a / 2) L / 256) / 128) and
// alpha min(255, 2 w), the frame floor(c floor(A / 2) / 128). The GE form (fx.h: C x A of the two sums) is that
// product; the table's squared column is checked here against the exact integer law, and the smoke checks the GE's.
static uint32_t drawn(uint32_t s, uint32_t a, uint32_t l) {
    const uint32_t w = (a / 2u) * l / 256u;
    const uint32_t c = s * w / 128u;
    const uint32_t alpha = 2u * w > 255u ? 255u : 2u * w;
    return (c > 255u ? 255u : c) * (alpha / 2u) / 128u;
}

static void test_squared_brightness(void) {
    // the L columns of A-18 section 3.5 for a white pixel of alpha 255: 0.012, 0.055, ... 0.984 (x 255)
    const uint32_t l[8] = {32, 64, 96, 128, 160, 192, 224, 256};
    const uint32_t want255[8] = {3, 14, 34, 61, 96, 140, 191, 251};
    const uint32_t want128[8] = {0, 3, 8, 15, 24, 35, 48, 63};
    for (uint32_t i = 0; i < 8u; i++) {
        US_TEST_CHECK(drawn(255, 255, l[i]) == want255[i]);
        US_TEST_CHECK(drawn(255, 128, l[i]) == want128[i]);
    }
    // half-way through a fade a light shows at about a quarter of its brightness; two coincident half-faded lights
    // give about four times one (super-linear)
    US_TEST_CHECK(drawn(255, 255, 128) * 4u >= drawn(255, 255, 256) - 8u);
    const uint32_t one = drawn(255, 255, 64);
    const uint32_t w = (255u / 2u) * 64u / 256u;
    const uint32_t two = (2u * (255u * w / 128u)) * ((4u * w > 255u ? 255u : 4u * w) / 2u) / 128u;
    US_TEST_CHECK(two >= 3u * one && two <= 5u * one);
}

// The copy a depth picks: 32 - floor(38400 / (z + 1200)) (A-18 section 3.6), 0 just in front of the camera.
static void test_copy_index(void) {
    for (int32_t z = 0; z <= 20000; z++) {
        const uint32_t want = 32u - 38400u / (uint32_t)(z + 1200);
        US_TEST_CHECK(us_fx_light_copy(z) == want);
    }
    US_TEST_CHECK(us_fx_light_copy(0) == 0u);
    US_TEST_CHECK(us_fx_light_copy(5919) == 27u); // the deepest drawn in the runs (A-18 section 3.6)
}

// ---- the population (A-18 sections 3.2-3.4, 3.6) -----------------------------------------------------------------

typedef struct stats_t {
    uint64_t sum;
    uint32_t min;
    uint32_t max;
    uint32_t n;
} stats_t;

static void stat_add(stats_t *s, uint32_t v) {
    s->sum += v;
    s->min = s->n == 0u || v < s->min ? v : s->min;
    s->max = s->n == 0u || v > s->max ? v : s->max;
    s->n++;
}

// The mean in tenths (integers only: C-FLT-1).
static uint32_t stat_mean10(const stats_t *s) {
    return s->n == 0u ? 0u : (uint32_t)(s->sum * 10u / s->n);
}

// Runs `frames` frames from `*now`, gathering the live count.
static stats_t run(us_fx_lights_t *l, uint64_t *now, uint32_t frames) {
    stats_t st = {0};
    for (uint32_t f = 0; f < frames; f++) {
        *now += FRAME_US;
        us_fx_lights_advance(l, *now);
        stat_add(&st, l->count);
    }
    return st;
}

// L18 (a birth every 4 ms): A-18 section 3.3 measured 3741.5 alive (3659 ... 3817) from the first frame (3751), A-14
// about 3740; births 4 or 5 a pass at 60 frames a second, 250 a second.
static void test_site_18(void) {
    us_fx_lights_t *l = us_fx_effects_lights();
    uint64_t now = 3000000;
    us_fx_lights_start(l, 4, 0x18181818u, now);
    US_TEST_CHECK(l->count >= 3650u && l->count <= 3850u); // the pre-run: steady from the first frame
    const uint64_t births0 = l->n.births;
    uint32_t low = 999;
    uint32_t high = 0;
    stats_t st = {0};
    for (uint32_t f = 0; f < 1200u; f++) {
        const uint64_t b = l->n.births;
        now += FRAME_US;
        us_fx_lights_advance(l, now);
        const uint32_t per = (uint32_t)(l->n.births - b);
        low = per < low ? per : low;
        high = per > high ? per : high;
        stat_add(&st, l->count);
    }
    (void)printf("L18: mean %u.%u min %u max %u\n", stat_mean10(&st) / 10u, stat_mean10(&st) % 10u, st.min, st.max);
    US_TEST_CHECK(stat_mean10(&st) > 36800u && stat_mean10(&st) < 38000u);
    US_TEST_CHECK(st.min >= 3620u && st.max <= 3860u);
    US_TEST_CHECK(low == 4u && high == 5u);
    const uint64_t per_ks = (l->n.births - births0) * 1000000000u / (1200u * (uint64_t)FRAME_US); // per 1000 s
    US_TEST_CHECK(per_ks > 248000u && per_ks < 252000u);
}

// L10 (64 ms): 233.2 alive (218 ... 246).
static void test_site_10(void) {
    us_fx_lights_t *l = us_fx_effects_lights();
    uint64_t now = 35000000;
    us_fx_lights_start(l, 64, 0x10101010u, now);
    US_TEST_CHECK(l->count >= 210u && l->count <= 256u);
    const stats_t st = run(l, &now, 3000);
    (void)printf("L10: mean %u.%u min %u max %u\n", stat_mean10(&st) / 10u, stat_mean10(&st) % 10u, st.min, st.max);
    US_TEST_CHECK(stat_mean10(&st) > 2220u && stat_mean10(&st) < 2450u);
    US_TEST_CHECK(st.min >= 205u && st.max <= 260u);
}

// The 1 ms site's steady state (A-14: about 14 950; A-18 section 3.3: 14 962.3, 14 908 ... 15 018 after a 20 s dwell):
// a layer created at that interval starts there.
static void test_site_21_steady(void) {
    us_fx_lights_t *l = us_fx_effects_lights();
    uint64_t now = 1000000;
    us_fx_lights_start(l, 1, 0x21212121u, now);
    US_TEST_CHECK(l->count >= 14800u && l->count <= 15100u);
    const clock_t c0 = clock();
    const stats_t st = run(l, &now, 240);
    const uint64_t host_us = (uint64_t)(clock() - c0) * 1000000u / CLOCKS_PER_SEC / 240u;
    (void)printf("L21 steady: the update on this host (sanitizer build) %u us a frame\n", (uint32_t)host_us);
    (void)printf("L21 steady: mean %u min %u max %u\n", stat_mean10(&st) / 10u, st.min, st.max);
    US_TEST_CHECK(stat_mean10(&st) > 148500u && stat_mean10(&st) < 150700u);
    US_TEST_CHECK(st.max < US_BUDGET_FX_PARTICLES_MAX); // the group maximum is never reached
}

// L21 at the auto pace: the running L18 layer re-armed at 1 ms climbs about 740 a second (A-18 section 3.3: 3760,
// 4505, 5250, 6002, 6747, 7467 once a second), following 3760 (15 - t) / 15 + 1000 t within 0.6 %.
static void test_site_21_climb(void) {
    us_fx_lights_t *l = us_fx_effects_lights();
    uint64_t now = 2989619000ull;
    us_fx_lights_start(l, 4, 0x2118u, now);
    (void)run(l, &now, 600);
    const uint32_t before = l->count;
    us_fx_lights_rearm(l, 1, now);
    const uint64_t t0 = now;
    for (uint32_t sec = 1; sec <= 5u; sec++) {
        while (now - t0 < (uint64_t)sec * 1000000u) {
            now += FRAME_US;
            us_fx_lights_advance(l, now);
        }
        const uint64_t t_ms = (now - t0) / 1000u;
        const uint64_t want = (uint64_t)before * (15000u - t_ms) / 15000u + t_ms; // 1000 births a second
        (void)printf("L21 climb: %u ms %u (%u)\n", (uint32_t)t_ms, l->count, (uint32_t)want);
        US_TEST_CHECK((uint64_t)l->count * 100u > want * 97u && (uint64_t)l->count * 100u < want * 103u);
    }
}

// Lives uniform on 1250 ... 2500 ticks (mean 1875); deaths by age at life + 1; exits about 1.7 % of deaths, all
// through the floor (A-18 section 3.4); keys within 1.6 units a tick (section 3.6).
static void test_lives_and_exits(void) {
    us_fx_lights_t *l = us_fx_effects_lights();
    uint64_t now = 0;
    us_fx_lights_start(l, 4, 0x11fe11feu, now);
    stats_t life = {0};
    uint64_t d0 = l->n.deaths;
    uint64_t e0 = l->n.exits;
    for (uint32_t f = 0; f < 4000u; f++) {
        now += FRAME_US;
        us_fx_lights_advance(l, now);
        if (f % 100u == 0u) {
            for (uint32_t i = 0; i < l->count; i++) {
                stat_add(&life, l->slot[i].life);
            }
        }
    }
    for (uint32_t i = 0; i < l->count; i++) {
        const us_fx_light_t *g = &l->slot[i];
        US_TEST_CHECK(g->life >= US_FX_LIFE_BASE && g->life <= US_FX_LIFE_BASE + US_FX_LIFE_VAR && g->age <= g->life);
        for (uint32_t k = 0; k < 3u; k++) {
            const int32_t v = g->v[k] < 0 ? -g->v[k] : g->v[k];
            US_TEST_CHECK(v <= (int32_t)(US_FX_KEY_VAR * 256u) + 1024);
        }
    }
    // the lives of the lights alive weigh long lives by their length: the mean alive life is 1875 + 1250^2 / 12 / 1875
    US_TEST_CHECK(life.min >= US_FX_LIFE_BASE && life.max <= US_FX_LIFE_BASE + US_FX_LIFE_VAR);
    const uint64_t deaths = l->n.deaths - d0;
    const uint64_t exits = l->n.exits - e0;
    const uint64_t share = exits * 10000u / (deaths + exits > 0u ? deaths + exits : 1u); // per ten thousand
    (void)printf("lives: alive mean %u; exits %u of %u (%u.%02u %%)\n", stat_mean10(&life) / 10u, (uint32_t)exits,
                 (uint32_t)(deaths + exits), (uint32_t)share / 100u, (uint32_t)share % 100u);
    US_TEST_CHECK(stat_mean10(&life) > 19100u && stat_mean10(&life) < 19750u);
    US_TEST_CHECK(share > 100u && share < 250u);
}

// The births' lives (uniform, mean 1875 ticks: A-18 section 3.4) and the motion's floor: every newborn at y 1600, x and
// z inside the birth box.
static void test_births(void) {
    uint32_t rng = 0xb1b1u;
    stats_t life = {0};
    for (uint32_t i = 0; i < 40000u; i++) {
        stat_add(&life, US_FX_LIFE_BASE + us_fx_rnd(&rng, US_FX_LIFE_VAR));
    }
    US_TEST_CHECK(life.min == US_FX_LIFE_BASE && life.max == US_FX_LIFE_BASE + US_FX_LIFE_VAR);
    US_TEST_CHECK(stat_mean10(&life) > 18680u && stat_mean10(&life) < 18820u);
    us_fx_lights_t *l = us_fx_effects_lights();
    us_fx_lights_start(l, 2048, 0xb0b0u, 0);
    uint64_t now = 0;
    (void)run(l, &now, 700);
    for (uint32_t i = 0; i < l->count; i++) {
        const us_fx_light_t *g = &l->slot[i];
        if (g->age < 2u) {
            US_TEST_CHECK(g->p[1] / 65536 >= US_FX_START_Y - 4 && g->p[1] / 65536 <= US_FX_START_Y + 4);
        }
        US_TEST_CHECK(g->p[0] / 65536 <= US_FX_WORLD_X && g->p[1] >= 0);
    }
}

// Whether light g's copy of the 45 x 43 picture lies on the canvas (A-18 section 3.6's projection and copies, the
// test's own arithmetic).
static bool on_canvas(const us_fx_light_t *g) {
    const int64_t z = g->p[2] / 65536 + 1600;
    if (z < 0) {
        return false;
    }
    const int64_t d = z + 1200;
    const int64_t k = 32 - 38400 / d;
    const int64_t x = 640 + (int64_t)(g->p[0] / 65536) * 1200 / d;
    const int64_t y = 960 - (int64_t)(g->p[1] / 65536 - 1280) * 1200 / d;
    const int64_t w = (int64_t)PIC_W * (32 - k) / 32;
    const int64_t h = (int64_t)PIC_H * (32 - k) / 32;
    return x + w / 2 >= 0 && x - w / 2 < 1280 && y + h / 2 >= 0 && y - h / 2 < 960;
}

// Whether a light lies behind the camera (A-18 section 3.6: camera-space depth below 0).
static bool behind(const us_fx_light_t *g) {
    return g->p[2] / 65536 + 1600 < 0;
}

// What the frames showed: per frame the shares behind the camera and drawn (per mille), and over the drawn copies on
// the canvas their rows, those in the bottom rows 840 ... 959, those of copies 23 ... 26, the deepest copy.
typedef struct shown_t {
    stats_t behind;
    stats_t drawn;
    int64_t rows;
    uint32_t bottom;
    uint32_t mid;
    uint32_t n;
    uint32_t deepest;
} shown_t;

// Adds this frame's drawn lights whose copy is on the canvas, and the lights behind the camera; checks that no light
// fx moves only every US_FX_LAZY_FRAMES frames is on the canvas.
static void frame_shows(const us_fx_lights_t *l, shown_t *sh) {
    uint32_t on = 0;
    for (uint32_t i = 0; i < l->draws; i++) {
        const us_fx_draw_t *d = &l->draw[i];
        const int32_t w = PIC_W * (int32_t)(32u - d->copy) / 32;
        const int32_t h = PIC_H * (int32_t)(32u - d->copy) / 32;
        if (d->x + w / 2 < 0 || d->x - w / 2 >= 1280 || d->y + h / 2 < 0 || d->y - h / 2 >= 960) {
            continue; // within fx's cull margin but its copy off the canvas
        }
        on++;
        sh->rows += d->y;
        sh->bottom += d->y >= 840 ? 1u : 0u;
        sh->mid += d->copy >= 23u && d->copy <= 26u ? 1u : 0u;
        sh->deepest = d->copy > sh->deepest ? d->copy : sh->deepest;
    }
    sh->n += on;
    uint32_t back = 0;
    for (uint32_t i = 0; i < l->count; i++) {
        back += behind(&l->slot[i]) ? 1u : 0u;
        US_TEST_CHECK(l->phase[i] == 0u || !on_canvas(&l->slot[i]));
    }
    const uint32_t alive = l->count > 0u ? l->count : 1u;
    stat_add(&sh->behind, back * 1000u / alive);
    stat_add(&sh->drawn, on * 1000u / alive);
}

// What a frame shows (A-18 sections 3.6, 3.11): of the lights alive about 25 % behind the camera and 18 % drawn, the
// drawn ones crowded into the bottom (mean row 805, 48 % in rows 840 ... 959), mostly copies 23 ... 26 (59 %), none
// beyond 27; every light whose copy is on the canvas among the drawn (the lights fx moves only every
// US_FX_LAZY_FRAMES frames are never on it).
static void test_what_a_frame_shows(void) {
    us_fx_lights_t *l = us_fx_effects_lights();
    uint64_t now = 5000000;
    us_fx_lights_start(l, 4, 0x5eed5eedu, now);
    shown_t sh = {0};
    for (uint32_t f = 0; f < 600u; f++) {
        now += FRAME_US;
        us_fx_lights_advance(l, now);
        frame_shows(l, &sh);
    }
    const uint64_t n = sh.n > 0u ? sh.n : 1u;
    const int64_t row64 = sh.rows / (int64_t)n;
    const uint32_t row = row64 < 0 ? 0u : (uint32_t)row64;
    const uint32_t bottom = (uint32_t)((uint64_t)sh.bottom * 1000u / n); // per mille
    const uint32_t mid = (uint32_t)((uint64_t)sh.mid * 1000u / n);
    (void)printf("frame: behind %u per mille, drawn %u, mean row %u, bottom %u, copies 23-26 %u, deepest %u\n",
                 stat_mean10(&sh.behind) / 10u, stat_mean10(&sh.drawn) / 10u, row, bottom, mid, sh.deepest);
    US_TEST_CHECK(stat_mean10(&sh.behind) > 2200u && stat_mean10(&sh.behind) < 2800u);
    US_TEST_CHECK(stat_mean10(&sh.drawn) > 1600u && stat_mean10(&sh.drawn) < 2000u);
    US_TEST_CHECK(row > 780u && row < 830u);
    US_TEST_CHECK(bottom > 420u && bottom < 540u);
    US_TEST_CHECK(mid > 520u && mid < 660u);
    US_TEST_CHECK(sh.deepest <= 28u);
}

// A gap past the catch-up limit restarts the clock instead of running every tick at once.
static void test_catch_up(void) {
    us_fx_lights_t *l = us_fx_effects_lights();
    uint64_t now = 0;
    us_fx_lights_start(l, 4, 0xcafeu, now);
    const uint32_t before = l->count;
    now += 3000000; // 3 s
    us_fx_lights_advance(l, now);
    US_TEST_CHECK(l->ticks == 1u && l->t0_us == now);
    US_TEST_CHECK(l->count + 10u >= before && l->count <= before + 10u);
}

// ---- through the scene: start, re-arm, deletion, the save section ---------------------------------------------------

static us_op_t particles_op(uint32_t interval, uint32_t key, uint32_t time) {
    us_op_t op = {.code = US_OP_PARTICLES};
    op.u.particles =
        (us_op_particles_t){.kind = US_PARTICLES_LIGHTS, .interval = interval, .speed = 0, .key = key, .time = time};
    return op;
}

static void advance_scene(uint64_t *now) {
    *now += FRAME_US;
    US_TEST_CHECK(us_scene_advance(&s_scene, *now) == US_OK);
    us_fx_effects_update(&s_scene, *now);
}

static void test_through_scene(void) {
    US_TEST_CHECK(us_scene_init(&s_scene, NULL, 0) == US_OK);
    uint64_t now = 2000000;
    const us_op_t on = particles_op(4, 0x740000, 1);
    US_TEST_CHECK(us_scene_apply(&s_scene, &on, now, false, NULL) == US_OK);
    us_fx_effects_update(&s_scene, now);
    const us_fx_lights_t *l = us_fx_effects_lights();
    US_TEST_CHECK(l->running && l->count > 3600u && l->draws > 500u); // populated from the first frame
    const uint32_t stamp = l->stamp;
    for (uint32_t f = 0; f < 60u; f++) {
        advance_scene(&now);
    }
    // PARTICLES on the running layer: re-armed at once, the lights alive carry on
    const uint32_t before = l->count;
    const us_op_t again = particles_op(1, 0x740000, 0);
    US_TEST_CHECK(us_scene_apply(&s_scene, &again, now, false, NULL) == US_OK);
    advance_scene(&now);
    US_TEST_CHECK(l->stamp == stamp && l->interval == 1u && l->count + 10u >= before && l->count <= before + 20u);
    // the save section: written, read back, applied: the lights restart from their parameters and seed
    uint8_t rec[128];
    us_serial_t w;
    us_serial_writer(&w, rec, sizeof rec);
    us_fx_effects_write(&w, NULL);
    US_TEST_CHECK(us_serial_status(&w) == US_OK && w.pos == 13u + 25u);
    us_serial_t r;
    us_serial_reader(&r, rec, w.pos);
    US_TEST_CHECK(us_fx_effects_read(&r, false, NULL) == US_OK && l->running);
    us_serial_reader(&r, rec, w.pos);
    US_TEST_CHECK(us_fx_effects_read(&r, true, NULL) == US_OK && !l->running && l->count == 0u);
    advance_scene(&now);
    US_TEST_CHECK(l->running && l->stamp == stamp && l->interval == 1u && l->count > 14000u); // the 1 ms steady state
    // a damaged section
    uint8_t bad[sizeof rec];
    us_test_copy(bad, rec, w.pos);
    bad[0] = 2;
    us_serial_reader(&r, bad, w.pos);
    US_TEST_CHECK(us_fx_effects_read(&r, false, NULL) == US_E_SAVE_CORRUPT);
    us_serial_reader(&r, rec, w.pos - 1u);
    US_TEST_CHECK(us_fx_effects_read(&r, false, NULL) == US_E_SAVE_CORRUPT);
    // PARTICLES_OFF with no time: gone at once (A-18 section 3.1)
    us_op_t off = {.code = US_OP_PARTICLES_OFF};
    off.u.particles_off = (us_op_particles_off_t){.time = 0, .flags = 0};
    US_TEST_CHECK(us_scene_apply(&s_scene, &off, now, false, NULL) == US_OK);
    advance_scene(&now);
    US_TEST_CHECK(!l->running && l->count == 0u && l->draws == 0u);
    // a layer created anew starts a new simulation (a new stamp, its own numbers)
    now += 1000;
    US_TEST_CHECK(us_scene_apply(&s_scene, &on, now, false, NULL) == US_OK);
    advance_scene(&now);
    US_TEST_CHECK(l->running && l->stamp != stamp && l->interval == 4u && l->count > 3600u);
}

// ---- the draw over the host recorder -------------------------------------------------------------------------------

static const us_gpu_host_event_t *events(uint32_t *n) {
    return us_gpu_host_events(n);
}

static void gpu_boot(void) {
    us_sys_host_reset();
    us_gpu_host_reset();
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_gpu_mem, sizeof s_gpu_mem);
    US_TEST_CHECK(us_gpu_init(&a) == US_OK);
}

static us_fx_light_pic_t light_pic(us_dma_buf_t *buf) {
    *buf = (us_dma_buf_t){.ptr = s_tex, .bytes = sizeof s_tex};
    return (us_fx_light_pic_t){.tex = {.ram = buf,
                                       .stride_px = 128,
                                       .log2_w = 7,
                                       .log2_h = 7,
                                       .format = US_GPU_FORMAT_8888,
                                       .swizzled = true,
                                       .linear = true},
                               .w = 17,
                               .h = 16,
                               .src_w = PIC_W,
                               .src_h = PIC_H};
}

// The canvas at its scale: source pixel x at 3 / 8 screen pixels, the screen showing the canvas's lowest 272 rows.
static const us_fx_place_t k_place = {.off = {0, -88 * 65536}, .scale = {24576, 24576}};

// What a lights draw emitted: binds of the T32 view, product blends, sprites into band A, band B and elsewhere; the
// sums' draw calls and their sprites (in band B: of one weight each, the weights ascending in a band), a call's
// sprites after a modulation by another colour than the grey of an even weight, calls out of weight order.
typedef struct emitted_t {
    uint32_t t32;
    uint32_t times;
    uint32_t to_back;
    uint32_t a;
    uint32_t b;
    uint32_t sum_calls;
    uint32_t odd_colours;
    uint32_t unordered;
} emitted_t;

// The even weight 2 ... 256 whose grey (fx_lights.c's (w x 255 + 128) / 256, opaque) `c` is; 0 for none.
static uint32_t weight_of(uint32_t c) {
    for (uint32_t w = 2; w <= 256u; w += 2u) {
        if (c == (0xFF000000u | ((w * 255u + 128u) / 256u) * 0x010101u)) {
            return w;
        }
    }
    return 0u;
}

// Counts a sprite into its target's tally.
static void tally_sprite(uint32_t target, emitted_t *out) {
    out->a += target == US_VRAM_BLUR_BAND_A_OFFSET ? 1u : 0u;
    out->b += target == US_VRAM_BLUR_BAND_B_OFFSET ? 1u : 0u;
    out->to_back += target != US_VRAM_BLUR_BAND_A_OFFSET && target != US_VRAM_BLUR_BAND_B_OFFSET ? 1u : 0u;
}

// Counts a draw call of the alpha sum (its first sprite into band B) at the weight modulated last, after `*last`.
static void tally_call(const us_gpu_host_event_t *x, uint32_t target, uint32_t weight, uint32_t *last, emitted_t *out) {
    if (target != US_VRAM_BLUR_BAND_B_OFFSET || x->a != 0u) {
        return;
    }
    out->sum_calls++;
    out->odd_colours += weight == 0u ? 1u : 0u;
    out->unordered += weight <= *last ? 1u : 0u;
    *last = weight;
}

static void tally(const us_gpu_host_event_t *e, uint32_t from, uint32_t to, emitted_t *out) {
    uint32_t target = 0;
    bool palette = false;
    uint32_t weight = 0;
    uint32_t last = 0;
    for (uint32_t i = from; i < to; i++) {
        const us_gpu_host_event_t *x = &e[i];
        if (x->kind == US_GPU_HOST_TARGET) {
            target = x->surface.offset;
        } else if (x->kind == US_GPU_HOST_CLUT) {
            palette = x->b == 24u && x->c == 256u; // the alpha byte through a 256-entry grey palette
        } else if (x->kind == US_GPU_HOST_TEX && x->tex.format == US_GPU_FORMAT_T32) {
            out->t32++;
            last = 0; // a band's alpha sum starts
            US_TEST_CHECK(palette && target == US_VRAM_BLUR_BAND_B_OFFSET);
        } else if (x->kind == US_GPU_HOST_BLEND && x->blend.dst == US_GPU_FACTOR_OTHER) {
            out->times++; // the product: the destination times the source's colour, the source term zero
            US_TEST_CHECK(target == US_VRAM_BLUR_BAND_A_OFFSET && x->blend.src_fix == 0u);
        } else if (x->kind == US_GPU_HOST_SPRITE) {
            tally_sprite(target, out);
            tally_call(x, target, weight, &last, out);
        } else if (x->kind == US_GPU_HOST_MODULATE) {
            weight = weight_of(x->a);
        }
    }
}

// The draw: per band with lights its two sums (band B the alpha sum through the T32 view and its grey palette, band A
// the colour sum), each one draw call a weight, ascending, its grey the modulation; the product, its addition to the
// frame; no pass reading its own target (INV-GPU-7), nothing read from an earlier frame (INV-GPU-8); level 0 draws
// nothing. And the display list's share at the densest site.
static void test_draw(void) {
    gpu_boot();
    us_fx_lights_t *l = us_fx_effects_lights();
    us_fx_lights_start(l, 4, 0xd4a3u, 0);
    us_fx_lights_advance(l, FRAME_US);
    US_TEST_CHECK(l->draws > 500u);
    us_dma_buf_t buf;
    const us_fx_light_pic_t pic = light_pic(&buf);
    us_gpu_frame_begin();
    uint32_t n0 = 0;
    (void)events(&n0);
    us_fx_lights_draw(&k_place, &pic, US_FX_LEVEL_FULL);
    uint32_t n = 0;
    const us_gpu_host_event_t *e = events(&n);
    emitted_t em = {0};
    tally(e, n0, n, &em);
    (void)printf("draw: %u drawn, %u band passes, sprites A %u B %u, %u to the frame, list %u bytes\n", l->draws,
                 em.t32, em.a, em.b, em.to_back, us_gpu_host_list_bytes());
    US_TEST_CHECK(em.t32 >= 2u && em.t32 == em.times && em.to_back == em.times); // a band: sums, product, addition
    US_TEST_CHECK(em.b + em.times == em.a && em.b >= l->draws / 2u);
    US_TEST_CHECK(em.sum_calls >= em.t32 && em.odd_colours == 0u && em.unordered == 0u);
    US_TEST_CHECK(us_gpu_host_self_reads() == 0u); // INV-GPU-7
    us_gpu_frame_end();
    US_TEST_CHECK(us_gpu_host_stale_reads() == 0u); // INV-GPU-8: the bands live within the pass
    us_gpu_frame_begin();
    (void)events(&n0);
    us_fx_lights_draw(&k_place, &pic, 0);
    (void)events(&n);
    US_TEST_CHECK(n == n0); // the layer at level 0 draws nothing
    us_gpu_frame_end();
    // the densest site's frame (the 1 ms steady state): the display list's bytes of the lights
    us_gpu_host_reset(); // between frames: the record emptied, gpu going on
    us_fx_lights_start(l, 1, 0x21212121u, 0);
    us_fx_lights_advance(l, FRAME_US);
    us_gpu_frame_begin();
    const uint32_t before = us_gpu_host_list_bytes();
    us_fx_lights_draw(&k_place, &pic, US_FX_LEVEL_FULL);
    (void)printf("draw at the densest: %u drawn, %u list bytes\n", l->draws, us_gpu_host_list_bytes() - before);
    US_TEST_CHECK(l->n.dropped == 0u);
    us_gpu_frame_end();
}

// A stop outside a death test names its place before the trap.
static void report_panic(const us_panic_t *p) {
    (void)printf("test_fx_lights: stopped at %s:%u (%s)\n", p->file, (unsigned)p->line, us_err_name(p->err));
    (void)fflush(stdout);
}

int main(void) {
    us_panic_set_hook(report_panic);
    fx_boot();
    test_fade_table();
    test_squared_brightness();
    test_copy_index();
    test_births();
    test_site_18();
    test_site_10();
    test_site_21_steady();
    test_site_21_climb();
    test_lives_and_exits();
    test_what_a_frame_shows();
    test_catch_up();
    test_through_scene();
    test_draw();
    return us_test_result("test_fx_lights");
}
