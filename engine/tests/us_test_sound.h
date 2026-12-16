// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The sound side of the session harnesses (C-TEST-1; synthetic data only, G-DATA-1): snd's null audio and the
// mixer booted on arenas of their own, and a grain per frame with a model of the SAS's end flags on snd's host
// records: a voice ends when its blocks have played (a one-shot) or in the grain after it is keyed off, so the clip
// loads the session lets go are given back as on the PSP (us_audio_clip_readers).

#ifndef US_TEST_SOUND_H
#define US_TEST_SOUND_H

#include <stdbool.h>
#include <stdint.h>

#include "audio/audio.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "mem/mem.h"
#include "snd/host/snd_host.h"
#include "snd/snd.h"
#include "us_test.h"

static US_ALIGNED(64) uint8_t s_ts_snd_region[US_BUDGET_SND_BYTES];
static US_ALIGNED(64) uint8_t s_ts_audio_region[US_BUDGET_AUDIO_BYTES + (64u << 10u)]; // the host's wider commands

// The model's view of each SAS voice: the key-ons and key-offs it has seen, the grain of its last key-on, ended.
typedef struct us_test_sas_t {
    uint32_t ons[US_BUDGET_SND_SAS_VOICES];
    uint32_t offs[US_BUDGET_SND_SAS_VOICES];
    uint32_t from[US_BUDGET_SND_SAS_VOICES];
    uint32_t ended;
    uint32_t grains;
} us_test_sas_t;

static us_test_sas_t s_ts;

// Boots snd's null audio and the mixer; false on a failure.
static inline bool us_test_sound_boot(void) {
    us_snd_host_reset();
    s_ts = (us_test_sas_t){0};
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_ts_snd_region, sizeof s_ts_snd_region);
    if (us_snd_init(&a) != US_OK) {
        return false;
    }
    us_mem_arena_init(&a, s_ts_audio_region, sizeof s_ts_audio_region);
    return us_audio_init(&a) == US_OK;
}

// One grain of the mixer, the SAS's end flags set first by the model.
static inline void us_test_sound_grain(void) {
    for (uint32_t v = 0; v < US_BUDGET_SND_SAS_VOICES; v++) {
        const us_snd_host_voice_t hv = us_snd_host_voice(v);
        const uint32_t bit = 1u << v;
        if (hv.key_ons != s_ts.ons[v]) {
            s_ts.ons[v] = hv.key_ons;
            s_ts.from[v] = s_ts.grains;
            s_ts.ended &= ~bit;
        }
        const uint32_t samples =
            hv.bytes / US_FORMATS_ASSET_CLIP_ADPCM_BLOCK_BYTES * US_FORMATS_ASSET_CLIP_ADPCM_BLOCK_SAMPLES;
        const bool out = !hv.loop && (s_ts.grains - s_ts.from[v]) * US_BUDGET_AUDIO_GRAIN_SAMPLES >= samples;
        if (hv.key_offs != s_ts.offs[v] || out) {
            s_ts.offs[v] = hv.key_offs;
            s_ts.ended |= hv.key_ons != 0u ? bit : 0u;
        }
    }
    us_snd_host_set_ended(s_ts.ended);
    us_audio_grain();
    s_ts.grains++;
}

#endif // US_TEST_SOUND_H
