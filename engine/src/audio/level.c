// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: audio.md section 6 (per-sample stream ramps, the SAS volume steps of at most 1/64 of full
// scale per grain where the time allows, ruling W4-R8), converter/src/utsusemi/ir/mixer.py `sas_steps`.
// The mixer's level arithmetic: a ramp's level after k steps, a side's gain, and the times of fades and ramps in
// samples and in grains, all in 32 bits (the audio thread calls no 64-bit division helper).

#include "audio/audio_int.h"
#include "gen/us_budget.h"

#define RATE US_BUDGET_AUDIO_MIX_RATE_HZ
// The longest fade or ramp time taken as it is (about 70 minutes; a longer one is this long), so the times'
// arithmetic stays in 32 bits.
#define MS_MAX (1u << 22u)

_Static_assert(RATE % 100u == 0u && (uint64_t)MS_MAX * (RATE / 100u) < UINT32_MAX, "the times' arithmetic");

// A long ramp's position is taken in steps of 2^sh samples, its span below 2^14 of them: the level then moves
// by at most 1/64 of a level unit per step (inaudible), and the product stays in 32 bits.
int32_t us_audio_ramp_at(const us_audio_ramp_t *r, uint32_t k) {
    if (r->span == 0u || k >= r->span) {
        return r->to;
    }
    uint32_t sh = 0;
    while ((r->span >> sh) >= (1u << 14u)) {
        sh++;
    }
    return r->from + (r->to - r->from) * (int32_t)(k >> sh) / (int32_t)(r->span >> sh);
}

int32_t us_audio_gain_q15(int32_t level_q8, uint32_t master, uint32_t bal) {
    const uint32_t lm = ((uint32_t)level_q8 * master) >> 8u;
    return (int32_t)((lm * bal) >> 9u);
}

uint32_t us_audio_samples_of(uint32_t ms) {
    const uint32_t t = ms < MS_MAX ? ms : MS_MAX;
    return t * (RATE / 1000u) + (t * (RATE % 1000u) + 500u) / 1000u;
}

uint32_t us_audio_grains_of(uint32_t ms) {
    const uint32_t t = ms < MS_MAX ? ms : MS_MAX;
    const uint32_t per = US_AUDIO_GRAIN * 10u; // a grain in ms, times RATE / 100
    const uint32_t n = (t * (RATE / 100u) + per - 1u) / per;
    return n == 0u ? 1u : n;
}
