// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: ADR-0065 (the lights and the rain updated on the CPU, drawn by the GE), ADR-0050 (their fields
// restart from their parameters on load), spec/formats.toml [save.game] effects.
// The glue of fx's two simulations: their memory, the per-frame update that follows the scene's particle and rain
// layers (a layer created runs a new simulation, one reconfigured re-arms it, one deleted stops it), and the effects
// section of a game save (each running simulation's parameters and seed, from which a load restarts it).

#include <stddef.h>

#include "base/us_assert.h"
#include "fx/fx_effects_int.h"
#include "scene/scene.h"

// The effects section's layout version (spec/formats.toml [save.game] effects).
#define SECTION_VERSION 1u
// The scene layer's parameters fx reads (scene.h us_scene_layer_fx_t p[]): PARTICLES kind, interval; RAIN mask,
// colour, amount, stage, redraw (each layer's creation stamp: US_SCENE_P_STAMP).
#define P_KIND     0u
#define P_INTERVAL 1u
#define R_COLOUR   1u
#define R_AMOUNT   2u
#define R_STAGE    3u
#define R_REDRAW   4u
// The most stages a drop lives (A-14 section 3.6: 45 or 46; spec/modules.toml
// converter.ir.params.rain_stages_alive_max, which bounds a site's drops by its amount times this).
#define RAIN_STAGES_MAX 46u
// The widest birth interval a save may hold, ms: the game's longest is 2048 (A-14 section 3.1); a value past this is a
// damaged section.
#define INTERVAL_MAX 65535u

_Static_assert(sizeof(us_fx_light_t) == US_FX_LIGHT_BYTES, "fx.h's size of a light");
_Static_assert(sizeof(us_fx_draw_t) == US_FX_DRAWN_BYTES, "fx.h's size of a drawn light");
_Static_assert(sizeof(us_fx_drop_t) == US_FX_DROP_BYTES && sizeof(us_fx_streak_t) == US_FX_DROP_BYTES,
               "fx.h's size of a drop and a streak");
_Static_assert(sizeof(us_gpu_sprite_t) == US_FX_SLOT_BYTES, "fx.h's size of a slot");

// What a load restores of one simulation: its stamp, seed and parameters, to restart it at the next update.
typedef struct pending_t {
    uint32_t stamp;
    uint32_t seed;
    uint32_t a; // the lights' interval; the rain's amount
    uint32_t b; // the rain's stage
    uint32_t c; // the rain's redraw
    uint32_t d; // the rain's colour
    bool on;
} pending_t;

// fx's two simulations and what a load restores of them.
typedef struct effects_t {
    us_fx_lights_t lights;
    us_fx_rain_t rain;
    pending_t lights_load;
    pending_t rain_load;
    bool ready;
} effects_t;

static effects_t s;

us_err_t us_fx_effects_init(us_mem_arena_t *arena) {
    void *slot = NULL;
    void *phase = NULL;
    void *draw = NULL;
    void *band = NULL;
    void *drop = NULL;
    void *streak = NULL;
    us_err_t err = us_mem_arena_take(arena, US_BUDGET_FX_PARTICLES_MAX * US_FX_LIGHT_BYTES, 16u, &slot);
    err = err == US_OK ? us_mem_arena_take(arena, US_BUDGET_FX_PARTICLES_MAX, 16u, &phase) : err;
    err = err == US_OK ? us_mem_arena_take(arena, US_BUDGET_FX_PARTICLES_MAX * US_FX_DRAWN_BYTES, 16u, &draw) : err;
    err = err == US_OK ? us_mem_arena_take(arena, US_FX_LIGHT_SLOTS_MAX * US_FX_SLOT_BYTES, 16u, &band) : err;
    err = err == US_OK ? us_mem_arena_take(arena, US_BUDGET_FX_RAIN_STREAKS_MAX * US_FX_DROP_BYTES, 16u, &drop) : err;
    err = err == US_OK ? us_mem_arena_take(arena, US_BUDGET_FX_RAIN_STREAKS_MAX * US_FX_DROP_BYTES, 16u, &streak) : err;
    if (err != US_OK) {
        return err;
    }
    s = (effects_t){0};
    s.lights.slot = slot;
    s.lights.phase = phase;
    s.lights.draw = draw;
    s.lights.band = band;
    s.rain.drop = drop;
    s.rain.streak = streak;
    s.ready = true;
    return US_OK;
}

us_fx_lights_t *us_fx_effects_lights(void) {
    return &s.lights;
}

us_fx_rain_t *us_fx_effects_rain(void) {
    return &s.rain;
}

// A simulation's seed from its layer's creation stamp: each layer the session creates draws its own numbers, the same
// in every run of the same timeline.
static uint32_t seed_of(uint32_t stamp, uint32_t target) {
    return stamp * 2654435761u ^ target;
}

static void lights_follow(const us_scene_t *sc, uint64_t now_us) {
    bool shown = false;
    const uint32_t *p = NULL;
    (void)us_scene_effect_view(sc, US_TARGET_PARTICLES, &shown, &p);
    us_fx_lights_t *l = &s.lights;
    if (!shown || p[P_KIND] != (uint32_t)US_PARTICLES_LIGHTS) {
        l->running = false; // deleted (a transition deletes it at once, A-14 section 3.4)
        l->count = 0;
        l->draws = 0;
        s.lights_load.on = false;
        return;
    }
    if (!l->running || l->stamp != p[US_SCENE_P_STAMP]) {
        const pending_t *ld = &s.lights_load;
        const bool load = ld->on && ld->stamp == p[US_SCENE_P_STAMP];
        us_fx_lights_start(l, load ? ld->a : p[P_INTERVAL],
                           load ? ld->seed : seed_of(p[US_SCENE_P_STAMP], US_TARGET_PARTICLES), now_us);
        l->stamp = p[US_SCENE_P_STAMP];
        s.lights_load.on = false;
    } else if (p[P_INTERVAL] != l->interval) {
        us_fx_lights_rearm(l, p[P_INTERVAL], now_us); // PARTICLES on a running layer (A-18 section 3.1)
    }
    us_fx_lights_advance(l, now_us);
}

static void rain_follow(const us_scene_t *sc, uint64_t now_us) {
    bool shown = false;
    const uint32_t *p = NULL;
    (void)us_scene_effect_view(sc, US_TARGET_RAIN, &shown, &p);
    us_fx_rain_t *r = &s.rain;
    if (!shown || p[R_STAGE] == 0u || p[R_REDRAW] == 0u) {
        r->running = false;
        r->count = 0;
        r->streaks = 0;
        s.rain_load.on = false;
        return;
    }
    if (!r->running || r->stamp != p[US_SCENE_P_STAMP]) {
        const pending_t *ld = &s.rain_load;
        if (ld->on && ld->stamp == p[US_SCENE_P_STAMP]) {
            us_fx_rain_start(r, ld->a, ld->b, ld->c, ld->d, ld->seed, now_us);
        } else {
            us_fx_rain_start(r, p[R_AMOUNT], p[R_STAGE], p[R_REDRAW], p[R_COLOUR],
                             seed_of(p[US_SCENE_P_STAMP], US_TARGET_RAIN), now_us);
        }
        r->stamp = p[US_SCENE_P_STAMP];
        s.rain_load.on = false;
    }
    us_fx_rain_advance(r, now_us);
}

void us_fx_effects_update(const us_scene_t *sc, uint64_t now_us) {
    US_ASSERT(s.ready);
    lights_follow(sc, now_us);
    rain_follow(sc, now_us);
}

// ---- the effects section (spec/formats.toml [save.game] effects) -------------------------------------------------

void us_fx_effects_write(us_serial_t *w, void *ctx) {
    (void)ctx;
    US_ASSERT(s.ready);
    const us_fx_lights_t *l = &s.lights;
    const us_fx_rain_t *r = &s.rain;
    us_serial_put_u8(w, l->running ? 1u : 0u);
    us_serial_put_u32(w, l->stamp);
    us_serial_put_u32(w, l->seed);
    us_serial_put_u32(w, l->interval);
    us_serial_put_u8(w, r->running ? 1u : 0u);
    us_serial_put_u32(w, r->stamp);
    us_serial_put_u32(w, r->seed);
    us_serial_put_u32(w, r->amount);
    us_serial_put_u32(w, r->stage);
    us_serial_put_u32(w, r->redraw);
    us_serial_put_u32(w, r->colour);
}

uint16_t us_fx_effects_version(void) {
    return SECTION_VERSION;
}

us_err_t us_fx_effects_read(us_serial_t *rd, bool apply, void *ctx) {
    (void)ctx;
    US_ASSERT(s.ready);
    const uint8_t lights_on = us_serial_get_u8(rd);
    pending_t l = {.stamp = us_serial_get_u32(rd), .seed = us_serial_get_u32(rd), .a = us_serial_get_u32(rd)};
    const uint8_t rain_on = us_serial_get_u8(rd);
    pending_t r = {.stamp = us_serial_get_u32(rd),
                   .seed = us_serial_get_u32(rd),
                   .a = us_serial_get_u32(rd),
                   .b = us_serial_get_u32(rd),
                   .c = us_serial_get_u32(rd),
                   .d = us_serial_get_u32(rd)};
    us_err_t err = us_serial_status(rd);
    if (err != US_OK) {
        return err;
    }
    // a running simulation's parameters as a converted package can hold them (render.md section 8's caps)
    const bool lights_bad = lights_on > 1u || l.a > INTERVAL_MAX;
    const bool rain_bad = rain_on > 1u || (rain_on != 0u && (r.b == 0u || r.c == 0u)) ||
                          r.a * (uint64_t)RAIN_STAGES_MAX > US_BUDGET_FX_RAIN_STREAKS_MAX;
    if (lights_bad || rain_bad) {
        return US_E_SAVE_CORRUPT;
    }
    if (apply) {
        // ADR-0050: the fields restart from their parameters (the lights' pre-run, the rain empty) at the next update
        l.on = lights_on != 0u;
        r.on = rain_on != 0u;
        s.lights_load = l;
        s.rain_load = r;
        s.lights.running = false;
        s.lights.count = 0;
        s.lights.draws = 0;
        s.rain.running = false;
        s.rain.count = 0;
        s.rain.streaks = 0;
    }
    return US_OK;
}
