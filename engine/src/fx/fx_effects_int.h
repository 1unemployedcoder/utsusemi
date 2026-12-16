// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: analysis notes A-14 (the lights' and the rain's model: section 3.1's set-up, section 3.6's units, live
// counts and deaths), A-18 (the reference player's frame statistics; section 3.11, what a player sees) and A-9
// section 3.5 (the engine's generator); OpenBGI's particle-rain document (format documentation, L-CR-5). Observed and
// documented facts, no code.
// What fx's floating lights (fx_lights.c), rain (fx_rain.c) and their glue (fx_effects.c: the scene's layers, the save
// section) share: the model's constants, the state of the two simulations and their entry points, which the host
// tests also call directly.

#ifndef US_FX_EFFECTS_INT_H
#define US_FX_EFFECTS_INT_H

#include <stdbool.h>
#include <stdint.h>

#include "fx/fx.h"
#include "gen/us_budget.h"

// ---- the generator (A-9 section 3.5; A-14 section 3.2) ---------------------------------------------------------

// The engine's generator: S = 214013 S + 2531011 mod 2^32, output floor(S / 65536) mod 32768 (A-9 section 3.5: the
// MSVC sequence the original seeds once from its boot clock; a runtime's own seeded copy is as faithful, A-14 section
// 3.2).
static inline uint32_t us_fx_rand15(uint32_t *state) {
    *state = *state * 214013u + 2531011u;
    return (*state >> 16u) & 0x7FFFu;
}

// A whole number in 0 ... n from two outputs as one 30-bit draw (the particle engine's Rnd(n), A-14 section 3.2),
// scaled into the range instead of the original's remainder: the remainder's bias is below 0.4 % at the lights'
// ranges (A-14 section 3.6) and nothing of it is seen (A-18 section 3.11), so the lights take no division here.
static inline uint32_t us_fx_rnd(uint32_t *state, uint32_t n) {
    const uint32_t hi = us_fx_rand15(state);
    const uint32_t v = hi << 15u | us_fx_rand15(state);
    return (uint32_t)(((uint64_t)v * ((uint64_t)n + 1u)) >> 30u);
}

// v / 2^k rounded down: an arithmetic shift, written on the unsigned representation (32 and 64 bits).
static inline int32_t us_fx_shr(int32_t v, uint32_t k) {
    const uint32_t u = (uint32_t)v >> k;
    return (int32_t)(v < 0 ? u | ~(0xFFFFFFFFu >> k) : u);
}
static inline int64_t us_fx_shr64(int64_t v, uint32_t k) {
    const uint64_t u = (uint64_t)v >> k;
    return (int64_t)(v < 0 ? u | ~(UINT64_MAX >> k) : u);
}

// ---- the lights (A-14 sections 3.1 and 3.6, A-18 sections 3.2-3.6) ---------------------------------------------

// One tick of the lights' engine, ms (1000 / 125, A-14 section 3.1).
#define US_FX_TICK_MS 8u
// The simulation a new layer runs before its first frame, ms (A-14 section 3.1): it starts at its steady state.
#define US_FX_PRERUN_MS 20000u
// A gap the engine does not catch up, ms: its clock restarts (the particle-rain document's Ticking).
#define US_FX_CATCHUP_MS 500u
// A light's life: 1250 + Rnd(1250) ticks (A-14 section 3.6).
#define US_FX_LIFE_BASE 1250u
#define US_FX_LIFE_VAR  1250u
// A stretch: 250 + Rnd(250) ticks (A-14 section 3.6).
#define US_FX_TURN_BASE 250u
#define US_FX_TURN_VAR  250u
// A velocity key component: -409 + Rnd(818) in 1/256 world units per tick (1.6 passed as 16.16, kept as 24.8).
#define US_FX_KEY_VAR 409u
// The birth box: x on +-6400, z on +-3200, y 1600, world units (A-14 section 3.1).
#define US_FX_SPREAD_X 6400
#define US_FX_SPREAD_Z 3200
#define US_FX_START_Y  1600
// The fades: 128 ticks each, the level moving 2 per tick (A-14 section 3.6, A-18 section 3.5).
#define US_FX_FADE_TICKS 128u
// The world a light lives in: |x| <= 16000, 0 <= y <= 16000, |z| <= 8000 (the particle-rain document's Ticking).
#define US_FX_WORLD_X 16000
#define US_FX_WORLD_Y 16000
#define US_FX_WORLD_Z 8000
// The camera (0, 1280, -1600), projection distance 1200 and centre (640, 960) in source pixels (A-14 section 3.1).
#define US_FX_CAM_Y 1280
#define US_FX_CAM_Z (-1600)
#define US_FX_DIST  1200
#define US_FX_CX    640
#define US_FX_CY    960
// The pre-scaled copies of the light's picture: copy k (0 ... 31) is (32 - k) / 32 of it (the particle-rain document).
#define US_FX_COPIES 32u
// A light that cannot reach the canvas within this many frames is moved once every so many frames, by all their ticks
// at once along its stretches (us_fx_light_move: the same motion, its removal at most that late): the CPU update of
// the 82 % of the lights no frame shows (A-18 section 3.6: 25 % behind the camera, 57 % off the canvas), W4-R17's fork.
#define US_FX_LAZY_FRAMES 8u

// A light (36 bytes): its position and step in 16.16 world units, the step's change per tick within its stretch, the
// ticks left of the stretch, its age and life in ticks.
typedef struct us_fx_light_t {
    int32_t p[3];  // x, y, z, 16.16 world units
    int32_t v[3];  // this tick's step, 16.16 world units
    int16_t dv[3]; // the step's change per tick, 16.16 world units
    uint16_t left; // ticks of the stretch after this one (0: this tick is its last)
    uint16_t age;  // ticks moved
    uint16_t life; // ticks it moves before it is removed
} us_fx_light_t;

// A drawn light of this frame: the centre of its copy in the original's source pixels, the copy, its visible weight.
typedef struct us_fx_draw_t {
    int16_t x;
    int16_t y;
    uint16_t w; // its visible weight, 1 ... 256 (256 - its level)
    uint8_t copy;
    uint8_t pad;
} us_fx_draw_t;

// What the lights counted (the host tests and the smoke read them).
typedef struct us_fx_lights_count_t {
    uint64_t births;
    uint64_t deaths;  // by age
    uint64_t exits;   // through a wall of the world (the floor, A-18 section 3.4)
    uint32_t moved;   // this frame: lights moved (the near ones and the far ones due)
    uint32_t near;    // this frame: lights that may reach the canvas within US_FX_LAZY_FRAMES frames
    uint32_t dropped; // drawn lights past US_FX_LIGHT_SLOTS_MAX, in all (never at a converted site)
} us_fx_lights_count_t;

// The lights' simulation: the slots, each one's update phase, this frame's drawn lights, the draw's slots, the birth
// schedule on the engine clock, the generator.
typedef struct us_fx_lights_t {
    us_fx_light_t *slot;   // US_BUDGET_FX_PARTICLES_MAX
    uint8_t *phase;        // per slot: 0 near (moved every frame), else 1 + the frame (mod US_FX_LAZY_FRAMES) it is due
    us_fx_draw_t *draw;    // US_BUDGET_FX_PARTICLES_MAX
    us_gpu_sprite_t *band; // US_FX_LIGHT_SLOTS_MAX: the draw's slots, a light's copy in a band's rows
    uint64_t t0_us;        // the engine clock's origin on the scene clock
    uint64_t ticks;        // ticks run since the origin (the first at the origin)
    uint64_t birth_ms;     // the next birth's due time, ms since the origin
    uint64_t ring[US_FX_LAZY_FRAMES]; // the ticks run by the frame of each phase, the last time it came
    uint32_t frame;                   // frames advanced
    us_fx_lights_count_t n;
    uint32_t count;    // alive
    uint32_t draws;    // drawn this frame
    uint32_t interval; // ms between births, 0: none
    uint32_t rng;
    uint32_t seed;
    uint32_t stamp; // the scene layer's creation stamp it runs for
    bool running;
} us_fx_lights_t;

// Starts the lights at `now_us` with births every `interval` ms from generator seed `seed`: the 20 s pre-run as its
// result, the population a steady layer holds (A-18 section 3.2: the screen populated from its first frame), each
// light born on the interval's grid within the last 20 s and alive now drawn at its age along its own motion.
US_THREADS(main)
void us_fx_lights_start(us_fx_lights_t *l, uint32_t interval, uint32_t seed, uint64_t now_us);

// Re-arms the running lights with births every `interval` ms from `now_us` (A-18 section 3.1: the lights alive carry
// on, no pre-run).
US_THREADS(main)
void us_fx_lights_rearm(us_fx_lights_t *l, uint32_t interval, uint64_t now_us);

// Runs the ticks and births due by `now_us` and makes this frame's drawn lights (the pass, A-18 section 3.2).
US_THREADS(main)
void us_fx_lights_advance(us_fx_lights_t *l, uint64_t now_us);

// Moves light `g` by `n` ticks (n >= 1) along its stretches, drawing a new key and stretch from `rng` at each end;
// false when it is removed meanwhile: its life is over (it had moved `life` ticks), or it left the world (its lowest
// point within a stretch below the floor). *exit tells which.
US_THREADS(main)
bool us_fx_light_move(us_fx_light_t *g, uint32_t n, uint32_t *rng, bool *exit);

// A light's visible weight 0 ... 256: 256 - its level, the level 256 - 2 age over its first 128 ticks and
// 256 - 2 (life - age) over its last 128, the fade-out first (A-18 section 3.5).
static inline uint32_t us_fx_light_weight(uint32_t age, uint32_t life) {
    const uint32_t left = life > age ? life - age : 0u;
    uint32_t w = 2u * US_FX_FADE_TICKS;
    w = age < US_FX_FADE_TICKS ? 2u * age : w;
    return left < US_FX_FADE_TICKS ? 2u * left : w;
}

// The copy a light at camera-space depth `z` (world units, >= 0) is drawn with: 32 - floor(38400 / (z + 1200))
// (A-18 section 3.6).
static inline uint32_t us_fx_light_copy(int32_t z) {
    const uint32_t q = (uint32_t)(US_FX_COPIES * US_FX_DIST) / (uint32_t)(z + US_FX_DIST);
    return q >= US_FX_COPIES ? 0u : US_FX_COPIES - q;
}

// ---- the rain (A-14 sections 3.3 and 3.6, A-18 sections 3.7-3.9) -----------------------------------------------

// The drop box: x = -10000 + (draw mod 20000), z = -4000 + (draw mod 20000), the head 10000 - (draw mod 100), one
// 15-bit output each in the order x, height, z (A-14 section 3.6); the floor -4000; a stage moves 320 units down;
// the streak's upper end 450 above its head (A-14 section 3.6's units).
#define US_FX_RAIN_SPAN   20000u
#define US_FX_RAIN_X0     (-10000)
#define US_FX_RAIN_Z0     (-4000)
#define US_FX_RAIN_TOP    10000
#define US_FX_RAIN_R      100u
#define US_FX_RAIN_FLOOR  (-4000)
#define US_FX_RAIN_FALL   320
#define US_FX_RAIN_LENGTH 450
// The rain's view: camera at the origin, angles 0, projection distance 600 (also the near plane), centre (640, 480).
#define US_FX_RAIN_DIST 600
#define US_FX_RAIN_CX   640
#define US_FX_RAIN_CY   480

// A drop: x and z, and its head's height, world units.
typedef struct us_fx_drop_t {
    int16_t x;
    int16_t z;
    int16_t y;
    int16_t pad;
} us_fx_drop_t;

// A streak of this image in the original's source pixels: its column, its rows [y0, y1] (inclusive, on the canvas)
// and its alpha after the depth fade.
typedef struct us_fx_streak_t {
    int16_t x;
    int16_t y0;
    int16_t y1;
    uint8_t alpha;
    uint8_t pad;
} us_fx_streak_t;

// What the rain counted.
typedef struct us_fx_rain_count_t {
    uint64_t stages;
    uint64_t spawns;
    uint64_t removed;
    uint64_t removed_late; // removed after 46 stages (a head offset of 49 or less), the rest after 45
    uint32_t images;       // images made (redraws)
    uint32_t dropped;      // spawns beyond US_BUDGET_FX_RAIN_STREAKS_MAX (never for a converted site)
} us_fx_rain_count_t;

// The rain's simulation: its drops, the streaks of its current image, its stage clock and the redraw grid.
typedef struct us_fx_rain_t {
    us_fx_drop_t *drop;     // US_BUDGET_FX_RAIN_STREAKS_MAX
    us_fx_streak_t *streak; // US_BUDGET_FX_RAIN_STREAKS_MAX
    uint64_t t0_us;         // the stage clock's origin (its creation)
    uint64_t stages;        // stages run since the origin
    uint64_t image_ms;      // the session time of the current image (a multiple of `redraw`)
    us_fx_rain_count_t n;
    uint32_t count;   // drops alive
    uint32_t streaks; // streaks of the current image
    uint32_t amount;  // drops per stage
    uint32_t stage;   // ms per stage
    uint32_t redraw;  // ms between images
    uint32_t colour;  // 0xAARRGGBB (the op's), the alpha its opacity
    uint32_t rng;
    uint32_t seed;
    uint32_t stamp;
    bool running;
    bool imaged; // an image has been made
} us_fx_rain_t;

// Starts the rain at `now_us`: empty (its pre-roll only resynchronises, A-14 section 3.6), `amount` drops every
// `stage` ms, a new image every `redraw` ms of the session clock, streaks of `colour` (0xAARRGGBB), seed `seed`.
US_THREADS(main)
void us_fx_rain_start(us_fx_rain_t *r, uint32_t amount, uint32_t stage, uint32_t redraw, uint32_t colour, uint32_t seed,
                      uint64_t now_us);

// Runs the stages due by the latest redraw time at or before `now_us` and makes that image's streaks, once per
// redraw time (A-18 section 3.9: an image every 50 ms, each streak about three stages on).
US_THREADS(main)
void us_fx_rain_advance(us_fx_rain_t *r, uint64_t now_us);

// The drop's streak alpha at depth `z` (world units, > 600): min(a, floor(a 600 / floor(z / 8))) (A-14 section 3.6).
static inline uint32_t us_fx_rain_alpha(uint32_t a, int32_t z) {
    const uint32_t q = a * (uint32_t)US_FX_RAIN_DIST / ((uint32_t)z / 8u);
    return q < a ? q : a;
}

// ---- the glue's state (fx_effects.c) ---------------------------------------------------------------------------

// The two simulations fx keeps (fx_effects.c's), for fx's draws and the host tests.
US_THREADS(main)
us_fx_lights_t *us_fx_effects_lights(void);
US_THREADS(main)
us_fx_rain_t *us_fx_effects_rain(void);

#endif // US_FX_EFFECTS_INT_H
