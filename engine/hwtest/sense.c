// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: the GNU linker's --wrap=<symbol> (binutils ld manual): every undefined reference to the symbol
// goes to __wrap_<symbol>, and __real_<symbol> reaches the definition.
// What the owner would hear and see, measured (hw.h, "what the owner hears and sees"): the Makefile links snd's
// us_snd_out_write through a tap that reads every grain on its way to the hardware (the mixer's grains and the ones
// the program mixes itself; a few microseconds a grain, outside the mixer's own grain time), and a sample's grains
// give its RMS; the frame on screen gives the share of a picture's screen rectangle its pixels cover (neither black
// nor the page's own colour); frames sampled on a grid across a change give its motion (the share of the points where
// the old and the new picture differ that show the new one, time by time) and an effect's visible change against the
// plain picture. A seeded silent output, a picture drawn into a corner, a wipe between one picture's levels or as a
// cut, an effect that draws nothing fail the verdicts, so the gate proves a sound heard, a picture seen, a change
// moving and an effect applied, not a call made.

#include <stdio.h>

#include "audio/audio.h"
#include "base/us_compiler.h"
#include "gen/us_budget.h"
#include "gen/us_vram.h"
#include "hw.h"
#include "hw_int.h"
#include "snd/snd.h"
#include "sys/sys.h"

#define GRAIN_SAMPLES (US_BUDGET_AUDIO_GRAIN_SAMPLES * 2u) // stereo 16-bit samples per grain
#define GRAIN_BYTES   (GRAIN_SAMPLES * 2u)
#define ENERGY_SHIFT  8u   // a grain's mean square (below 2^30) adds at most 2^22: a window of 1024 grains (23 s) fits
#define HEARD_RMS     64u  // LSB: a sample whose output stays below is silent (the quietest sample is far above it)
#define SEEN_PERMILLE 500u // of every quarter of the picture's screen rectangle (a corner or a black screen: near 0)
#define CLEAR_RGB     0x000000u
#define PAGE_RGB      (HW_PAGE_BG & 0xFFFFFFu)
#define STRIDE        US_VRAM_STRIDE_PX

// The tap's counters: written by the thread that outputs a grain (the mixer's, or main's while the mixer is parked
// or halted: never both at once), read by main with acquire. Both wrap; a window's differences stay exact.
static struct {
    uint32_t grains;
    uint32_t loud;   // grains of an audible RMS (HEARD_RMS and up)
    uint32_t energy; // the grains' mean squares >> ENERGY_SHIFT, summed
} s_tap;

// The verdicts so far (main): samples listened to and pictures looked at, and how many of each failed.
static struct {
    uint32_t listened;
    uint32_t unheard;
    uint32_t looked;
    uint32_t unseen;
    uint32_t moving; // changes watched for motion, and those that did not move as they should
    uint32_t still;
} s_n;

us_err_t __real_us_snd_out_write(const us_dma_buf_t *buf, uint32_t offset);
us_err_t __wrap_us_snd_out_write(const us_dma_buf_t *buf, uint32_t offset);

us_err_t __wrap_us_snd_out_write(const us_dma_buf_t *buf, uint32_t offset) {
    // the SAS added its voices by DMA after snd wrote the grain back (snd.h us_snd_sas_mix): read memory, not the cache
    us_sys_dma_from_device(buf, offset, GRAIN_BYTES);
    const int16_t *pcm = (const int16_t *)buf->ptr + offset / 2u;
    uint64_t sq = 0;
    for (uint32_t i = 0; i < GRAIN_SAMPLES; i++) {
        sq += (uint64_t)((int32_t)pcm[i] * (int32_t)pcm[i]);
    }
    const uint32_t mean = (uint32_t)(sq / GRAIN_SAMPLES);
    US_STORE_REL(&s_tap.loud, s_tap.loud + (mean >= HEARD_RMS * HEARD_RMS ? 1u : 0u));
    US_STORE_REL(&s_tap.energy, s_tap.energy + (mean >> ENERGY_SHIFT));
    US_STORE_REL(&s_tap.grains, s_tap.grains + 1u);
    return __real_us_snd_out_write(buf, offset);
}

// The mixer's counters, or zeros while it has not started (audio's stats are its own thread's counters).
static us_audio_stats_t mixer_stats(void) {
    return hw_audio_running() ? us_audio_stats() : (us_audio_stats_t){0};
}

hw_ear_t hw_ear_open(void) {
    const us_audio_stats_t st = mixer_stats();
    return (hw_ear_t){.grains = US_LOAD_ACQ(&s_tap.grains),
                      .loud = US_LOAD_ACQ(&s_tap.loud),
                      .energy = US_LOAD_ACQ(&s_tap.energy),
                      .decode_errors = st.decode_errors,
                      .bad_streams = st.bad_streams};
}

static uint32_t isqrt(uint64_t v) {
    uint64_t r = 0;
    for (uint64_t bit = (uint64_t)1 << 62; bit != 0u; bit >>= 2) {
        if (v >= r + bit) {
            v -= r + bit;
            r = (r >> 1) + bit;
        } else {
            r >>= 1;
        }
    }
    return (uint32_t)r;
}

uint32_t hw_ear_close(const char *key, hw_ear_t at) {
    const uint32_t grains = US_LOAD_ACQ(&s_tap.grains) - at.grains;
    const uint32_t loud = US_LOAD_ACQ(&s_tap.loud) - at.loud;
    const uint32_t energy = US_LOAD_ACQ(&s_tap.energy) - at.energy;
    char k[80];
    (void)snprintf(k, sizeof k, "%s.grains", key); // a start late or a sound cut short: fewer loud grains than grains
    hw_put_u(k, grains);
    (void)snprintf(k, sizeof k, "%s.loud_grains", key);
    hw_put_u(k, loud);
    (void)snprintf(k, sizeof k, "%s.rms", key);
    const uint32_t rms = hw_measure(k, grains > 0u ? isqrt(((uint64_t)energy << ENERGY_SHIFT) / grains) : 0u);
    (void)snprintf(k, sizeof k, "%s.heard", key);
    hw_verdict(k, rms >= HEARD_RMS, "the output stayed silent while the sample played (RMS below 64 LSB)");
    s_n.listened++;
    s_n.unheard += rms >= HEARD_RMS ? 0u : 1u;
    const us_audio_stats_t st = mixer_stats();
    if (hw_audio_running()) {
        (void)snprintf(k, sizeof k, "%s.decode_errors", key);
        hw_put_u(k, st.decode_errors - at.decode_errors);
        (void)snprintf(k, sizeof k, "%s.bad_streams", key);
        hw_put_u(k, st.bad_streams - at.bad_streams);
    }
    return rms;
}

// A scene pixel: neither the clear colour nor the page's background.
static bool scene_px(uint32_t abgr) {
    const uint32_t rgb = abgr & 0xFFFFFFu;
    return rgb != CLEAR_RGB && rgb != PAGE_RGB;
}

uint32_t hw_eye(const char *key, const uint32_t *px, const hw_rect_t *r) {
    char k[80];
    if (r->x1 < r->x0 + 2u || r->y1 < r->y0 + 2u) {
        (void)snprintf(k, sizeof k, "%s.seen", key);
        hw_skip(k, "the picture lies outside the screen");
        return 0u;
    }
    const uint32_t xm = (r->x0 + r->x1) / 2u;
    const uint32_t ym = (r->y0 + r->y1) / 2u;
    uint32_t least = 1000u;
    for (uint32_t q = 0; q < 4u; q++) { // the least covered quarter
        const uint32_t qx0 = (q & 1u) != 0u ? xm : r->x0;
        const uint32_t qx1 = (q & 1u) != 0u ? r->x1 : xm;
        const uint32_t qy0 = (q & 2u) != 0u ? ym : r->y0;
        const uint32_t qy1 = (q & 2u) != 0u ? r->y1 : ym;
        uint32_t hit = 0;
        for (uint32_t y = qy0; y < qy1; y++) {
            for (uint32_t x = qx0; x < qx1; x++) {
                hit += scene_px(px[y * STRIDE + x]) ? 1u : 0u;
            }
        }
        const uint32_t share = hit * 1000u / ((qx1 - qx0) * (qy1 - qy0));
        least = share < least ? share : least;
    }
    (void)snprintf(k, sizeof k, "%s.cover", key);
    least = hw_measure(k, least);
    (void)snprintf(k, sizeof k, "%s.seen", key);
    hw_verdict(k, least >= SEEN_PERMILLE,
               "the picture did not cover its place on screen (a quarter of it below half: a corner, or black)");
    s_n.looked++;
    s_n.unseen += least >= SEEN_PERMILLE ? 0u : 1u;
    return least;
}

// ---- motion ------------------------------------------------------------------------------------------------

#define GRID_W     (US_VRAM_SCREEN_W / HW_GRID_PX)
#define GRID_H     (US_VRAM_SCREEN_H / HW_GRID_PX)
#define VISIBLE    48u  // a grid point's channels summed differ by this much: two pictures differ visibly there
#define SAME       16u  // ... by less than this: the same colour (rounding, dither)
#define DIFFER_MIN 100u // per mille of the grid points: two pictures differ this much at least (a wipe to show)
#define START_MAX  100u // per mille: the change's first frame shows the old picture (at most this share new)
#define BETWEEN_LO 50u  // a sample inside the change shows both pictures: its share between these
#define BETWEEN_HI 950u

void hw_grid(const uint32_t *px, uint32_t *out) {
    for (uint32_t y = 0; y < GRID_H; y++) {
        for (uint32_t x = 0; x < GRID_W; x++) {
            const uint32_t at = (y * HW_GRID_PX + HW_GRID_PX / 2u) * STRIDE + x * HW_GRID_PX + HW_GRID_PX / 2u;
            out[y * GRID_W + x] = px[at] & 0xFFFFFFu;
        }
    }
}

// The channels' absolute differences of two colours, summed.
static uint32_t dist(uint32_t a, uint32_t b) {
    uint32_t d = 0;
    for (uint32_t k = 0; k < 24u; k += 8u) {
        const uint32_t x = (a >> k) & 0xFFu;
        const uint32_t y = (b >> k) & 0xFFu;
        d += x > y ? x - y : y - x;
    }
    return d;
}

// Whether grid point i lies inside screen rectangle `r`.
static bool in_rect(uint32_t i, const hw_rect_t *r) {
    const uint32_t x = (i % GRID_W) * HW_GRID_PX + HW_GRID_PX / 2u;
    const uint32_t y = (i / GRID_W) * HW_GRID_PX + HW_GRID_PX / 2u;
    return x >= r->x0 && x < r->x1 && y >= r->y0 && y < r->y1;
}

uint32_t hw_grid_share(const uint32_t *from, const uint32_t *to, const uint32_t *at, const hw_rect_t *r,
                       uint32_t *differ, uint32_t *points) {
    uint32_t inside = 0;
    uint32_t n = 0;
    uint32_t closer = 0;
    for (uint32_t i = 0; i < HW_GRID_N; i++) {
        if (!in_rect(i, r)) {
            continue;
        }
        inside++;
        if (dist(from[i], to[i]) >= VISIBLE) {
            n++;
            closer += dist(at[i], to[i]) < SAME ? 1u : 0u;
        }
    }
    if (differ != NULL) {
        *differ = n;
    }
    if (points != NULL) {
        *points = inside;
    }
    return n > 0u ? closer * 1000u / n : 0u;
}

uint32_t hw_grid_changed(const uint32_t *a, const uint32_t *b, const hw_rect_t *r) {
    uint32_t inside = 0;
    uint32_t changed = 0;
    for (uint32_t i = 0; i < HW_GRID_N; i++) {
        if (in_rect(i, r)) {
            inside++;
            changed += dist(a[i], b[i]) >= VISIBLE ? 1u : 0u;
        }
    }
    return inside > 0u ? changed * 1000u / inside : 0u;
}

uint32_t hw_grid_back(const uint32_t *from, const uint32_t *to, const uint32_t *prev, const uint32_t *at,
                      const hw_rect_t *r) {
    uint32_t back = 0;
    for (uint32_t i = 0; i < HW_GRID_N; i++) {
        if (in_rect(i, r) && dist(from[i], to[i]) >= VISIBLE) {
            back += dist(at[i], from[i]) + VISIBLE <= dist(prev[i], from[i]) ? 1u : 0u;
        }
    }
    return back;
}

bool hw_motion(const char *key, const uint32_t *shares, uint32_t n, uint32_t differ, uint32_t points, uint32_t back,
               bool ended) {
    char k[80];
    char v[96];
    uint32_t used = 0;
    for (uint32_t i = 0; i < n && used + 6u < sizeof v; i++) {
        used += (uint32_t)snprintf(v + used, sizeof v - used, i == 0u ? "%lu" : " %lu", (unsigned long)shares[i]);
    }
    (void)snprintf(k, sizeof k, "%s.shares", key);
    hw_put(k, v);
    (void)snprintf(k, sizeof k, "%s.differ_permille", key);
    const uint32_t d = hw_measure(k, points > 0u ? differ * 1000u / points : 0u);
    uint32_t between = 0;
    for (uint32_t i = 1; i + 1u < n; i++) {
        between += shares[i] > BETWEEN_LO && shares[i] < BETWEEN_HI ? 1u : 0u;
    }
    const char *why = "";
    if (d < DIFFER_MIN) {
        why = "the old and the new picture look the same: nothing visibly changed";
    } else if (!ended) {
        why = "the change did not reach its end (stalled frames or its time ran out)";
    } else if (shares[0] > START_MAX) {
        why = "the change's first frame already showed the new picture";
    } else if (shares[n - 1u] < 1000u - START_MAX) {
        why = "the change's last frame did not show the new picture";
    } else if (between * 3u < n - 2u) {
        why = "no gradual change: the new picture appeared as a cut";
    }
    (void)snprintf(k, sizeof k, "%s.moved", key);
    hw_verdict(k, why[0] == '\0', why);
    (void)snprintf(k, sizeof k, "%s.back_steps", key);
    const bool monotone = hw_measure(k, back) == 0u;
    (void)snprintf(k, sizeof k, "%s.monotone", key);
    hw_verdict(k, monotone, "points went visibly back towards the old picture between samples: a flicker");
    const bool ok = why[0] == '\0' && monotone;
    s_n.moving++;
    s_n.still += ok ? 0u : 1u;
    return ok;
}

void hw_sense_report(void) {
    hw_put_u("c3.sense.listened", s_n.listened);
    hw_put_u("c3.sense.unheard", s_n.unheard);
    hw_put_u("c3.sense.looked", s_n.looked);
    hw_put_u("c3.sense.unseen", s_n.unseen);
    hw_put_u("c3.sense.moving", s_n.moving);
    hw_put_u("c3.sense.still", s_n.still);
}
