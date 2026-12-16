// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// snd on macOS (snd_port.h; ADR-0063): null audio. Every firmware call is recorded and succeeds unless a
// test made it fail (snd_host.h); a decode writes silence, so the host build's mixer reads defined samples,
// or what a test's model of the decoder writes;
// the SAS adds nothing to a grain and reports the envelopes a test set and the end flags a test set, with those of
// its end-flag model when that is on (a voice's release reaching silence, a one-shot's last sample: T-HW-REG's PSP
// results); an output only counts the grain.

#include "snd/host/snd_host.h"

#include <stddef.h>

#include "base/us_assert.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "snd/snd_port.h"

// MP3 contexts the host tells apart (snd's decoders and a test's own): more is a failed US_ASSERT.
#define CONTEXTS 8u

// A voice in the end-flag model (us_snd_host_model): what the SAS core plays, as its calls that succeeded set it.
typedef struct model_voice_t {
    bool sounding;    // keyed on and not ended yet
    bool loop;        // it follows its blocks' loop flags: it never runs out of samples
    bool releasing;   // keyed off: its envelope falls by `rate` a sample
    uint32_t rate;    // the release rate last set
    uint32_t samples; // a one-shot's samples not mixed yet
    uint32_t height;  // the envelope while it falls: full height at the key-off (an attack still rising is lower, so
                      // the model's end comes at the latest by the release's own time)
} model_voice_t;

typedef struct host_t {
    int32_t fail[US_SND_HOST_CALLS];
    uint32_t fail_times[US_SND_HOST_CALLS]; // the calls left that fail (0: every one)
    const void *ctx[CONTEXTS];              // the MP3 contexts seen, in the order first seen
    uint32_t since[CONTEXTS];               // each one's decodes since its last init
    us_snd_host_record_t rec;
    uint32_t ended;
    uint32_t envelope[US_BUDGET_SND_SAS_VOICES];
    us_snd_host_voice_t voice[US_BUDGET_SND_SAS_VOICES];
    us_snd_host_decoder_t decoder;
    bool model;                                 // the end-flag model's flags are reported
    uint32_t model_ended;                       // the flags the model raised (bit v: voice v)
    uint32_t model_grain;                       // the SAS core's grain, as initialised
    model_voice_t mv[US_BUDGET_SND_SAS_VOICES]; // the model's voices
} host_t;

static host_t s;

// ---- the switches (snd_host.h) ---------------------------------------------------------------------

void us_snd_host_reset(void) {
    s = (host_t){0};
}

void us_snd_host_set_decoder(us_snd_host_decoder_t decoder) {
    s.decoder = decoder;
}

void us_snd_host_fail(us_snd_host_call_t call, int32_t code) {
    if (call < US_SND_HOST_CALLS) {
        s.fail[call] = code;
    }
}

void us_snd_host_fail_times(us_snd_host_call_t call, uint32_t times) {
    if (call < US_SND_HOST_CALLS) {
        s.fail_times[call] = times;
    }
}

void us_snd_host_set_ended(uint32_t flags) {
    s.ended = flags;
}

void us_snd_host_model(bool on) {
    s.model = on;
}

void us_snd_host_set_envelope(uint32_t voice, uint32_t height) {
    if (voice < US_BUDGET_SND_SAS_VOICES) {
        s.envelope[voice] = height;
    }
}

const us_snd_host_record_t *us_snd_host_record(void) {
    return &s.rec;
}

us_snd_host_voice_t us_snd_host_voice(uint32_t voice) {
    return voice < US_BUDGET_SND_SAS_VOICES ? s.voice[voice] : (us_snd_host_voice_t){0};
}

// Records a call and returns its result: the code a test set, else 0.
static int32_t call(us_snd_host_call_t c) {
    if (s.rec.calls < US_SND_HOST_LOG) {
        s.rec.log[s.rec.calls] = c;
    }
    s.rec.calls++;
    const int32_t rc = s.fail[c];
    if (s.fail_times[c] != 0u) {
        s.fail_times[c]--;
        if (s.fail_times[c] == 0u) {
            s.fail[c] = 0; // its last failing call
        }
    }
    return rc;
}

// The slot of MP3 context `ctx`, taken on its first call.
static uint32_t ctx_slot(const void *ctx) {
    uint32_t i = 0;
    while (i < CONTEXTS && s.ctx[i] != NULL && s.ctx[i] != ctx) {
        i++;
    }
    US_ASSERT(i < CONTEXTS);
    s.ctx[i] = ctx;
    return i;
}

// The voice a SAS call names; the firmware refuses one beyond its voices, so the host stops the test.
static us_snd_host_voice_t *voice_of(uint32_t voice) {
    US_ASSERT(voice < US_BUDGET_SND_SAS_VOICES);
    return &s.voice[voice];
}

// ---- the SRC channel -------------------------------------------------------------------------------

int32_t us_snd_port_src_reserve(uint32_t grain, uint32_t rate_hz) {
    s.rec.grain = grain;
    s.rec.rate_hz = rate_hz;
    const int32_t rc = call(US_SND_HOST_SRC_RESERVE);
    s.rec.src_reserved = rc >= 0 ? 1u : s.rec.src_reserved;
    return rc;
}

int32_t us_snd_port_src_release(void) {
    const int32_t rc = call(US_SND_HOST_SRC_RELEASE);
    s.rec.src_reserved = rc >= 0 ? 0u : s.rec.src_reserved;
    return rc;
}

int32_t us_snd_port_src_output(const void *pcm) {
    s.rec.last_pcm = pcm;
    const int32_t rc = call(US_SND_HOST_SRC_OUTPUT);
    s.rec.outputs += rc >= 0 ? 1u : 0u;
    return rc;
}

// ---- MP3 -------------------------------------------------------------------------------------------

int32_t us_snd_port_mp3_need_mem(void *ctx) {
    s.rec.last_ctx = ctx;
    return call(US_SND_HOST_MP3_NEED_MEM);
}

int32_t us_snd_port_mp3_edram_get(void *ctx) {
    s.rec.last_ctx = ctx;
    const int32_t rc = call(US_SND_HOST_MP3_EDRAM_GET);
    s.rec.edram_held += rc >= 0 ? 1u : 0u;
    return rc;
}

int32_t us_snd_port_mp3_init(void *ctx) {
    s.rec.last_ctx = ctx;
    s.since[ctx_slot(ctx)] = 0; // a fresh decoder: no frame in its bit reservoir
    return call(US_SND_HOST_MP3_INIT);
}

int32_t us_snd_port_mp3_edram_release(void *ctx) {
    s.rec.last_ctx = ctx;
    const int32_t rc = call(US_SND_HOST_MP3_EDRAM_RELEASE);
    // a failed release is the stale context of a sleep: its memory is gone either way
    s.rec.edram_held -= s.rec.edram_held > 0u ? 1u : 0u;
    return rc;
}

int32_t us_snd_port_mp3_decode(void *ctx, const void *frame, uint32_t bytes, void *pcm) {
    s.rec.last_ctx = ctx;
    s.rec.last_frame = frame;
    s.rec.last_frame_bytes = bytes;
    s.rec.last_pcm = pcm;
    const uint32_t since = s.since[ctx_slot(ctx)]++;
    int32_t rc = call(US_SND_HOST_MP3_DECODE);
    if (rc >= 0) {
        int16_t *x = pcm;
        for (uint32_t i = 0; i < US_SND_MP3_PCM_BYTES / 2u; i++) {
            x[i] = 0;
        }
        if (s.decoder != NULL) {
            rc = s.decoder(ctx, frame, bytes, x, since);
        }
        s.rec.decodes += rc >= 0 ? 1u : 0u;
    }
    return rc;
}

// ---- the SAS core ----------------------------------------------------------------------------------

int32_t us_snd_port_sas_init(void *core, uint32_t grain, uint32_t voices, uint32_t rate_hz) {
    s.rec.core = core;
    s.rec.grain = grain;
    s.rec.rate_hz = rate_hz;
    s.rec.sas_voices = voices;
    for (uint32_t v = 0; v < US_BUDGET_SND_SAS_VOICES; v++) {
        s.voice[v] = (us_snd_host_voice_t){0};
        s.mv[v] = (model_voice_t){0}; // a core initialised, or one a failed init left: no voice sounds
    }
    s.model_ended = 0;
    s.model_grain = grain;
    return call(US_SND_HOST_SAS_INIT);
}

int32_t us_snd_port_sas_set_voice(void *core, uint32_t voice, const void *adpcm, uint32_t bytes, bool loop) {
    (void)core;
    us_snd_host_voice_t *v = voice_of(voice);
    v->adpcm = adpcm;
    v->bytes = bytes;
    v->loop = loop;
    return call(US_SND_HOST_SAS_SET_VOICE);
}

int32_t us_snd_port_sas_set_pitch(void *core, uint32_t voice) {
    (void)core;
    (void)voice_of(voice);
    return call(US_SND_HOST_SAS_SET_PITCH);
}

int32_t us_snd_port_sas_set_volume(void *core, uint32_t voice, uint32_t left, uint32_t right) {
    (void)core;
    us_snd_host_voice_t *v = voice_of(voice);
    v->left = left;
    v->right = right;
    return call(US_SND_HOST_SAS_SET_VOLUME);
}

int32_t us_snd_port_sas_set_linear(void *core, uint32_t voice) {
    (void)core;
    (void)voice_of(voice);
    return call(US_SND_HOST_SAS_SET_LINEAR);
}

int32_t us_snd_port_sas_set_rates(void *core, uint32_t voice, uint32_t attack, uint32_t release) {
    (void)core;
    us_snd_host_voice_t *v = voice_of(voice);
    v->attack = attack;
    v->release = release;
    const int32_t rc = call(US_SND_HOST_SAS_SET_RATES);
    s.mv[voice].rate = rc >= 0 ? release : s.mv[voice].rate;
    return rc;
}

int32_t us_snd_port_sas_set_release(void *core, uint32_t voice, uint32_t release) {
    (void)core;
    voice_of(voice)->release = release;
    const int32_t rc = call(US_SND_HOST_SAS_SET_RELEASE);
    s.mv[voice].rate = rc >= 0 ? release : s.mv[voice].rate; // a release under way falls at it from the next sample
    return rc;
}

int32_t us_snd_port_sas_key_on(void *core, uint32_t voice) {
    (void)core;
    us_snd_host_voice_t *v = voice_of(voice);
    v->key_ons++;
    const int32_t rc = call(US_SND_HOST_SAS_KEY_ON);
    if (rc >= 0) { // it sounds from its first block, its flag clear
        model_voice_t *m = &s.mv[voice];
        m->sounding = true;
        m->loop = v->loop;
        m->releasing = false;
        m->samples = v->bytes / US_FORMATS_ASSET_CLIP_ADPCM_BLOCK_BYTES * US_FORMATS_ASSET_CLIP_ADPCM_BLOCK_SAMPLES;
        s.model_ended &= ~(1u << voice);
    }
    return rc;
}

int32_t us_snd_port_sas_key_off(void *core, uint32_t voice) {
    (void)core;
    voice_of(voice)->key_offs++;
    const int32_t rc = call(US_SND_HOST_SAS_KEY_OFF);
    model_voice_t *m = &s.mv[voice];
    if (rc >= 0 && m->sounding && !m->releasing) {
        m->releasing = true;
        m->height = US_SND_ENVELOPE_MAX;
    }
    return rc;
}

uint32_t us_snd_port_sas_end_flags(void *core) {
    (void)core;
    return s.ended | (s.model ? s.model_ended : 0u);
}

int32_t us_snd_port_sas_envelope(void *core, uint32_t voice) {
    (void)core;
    (void)voice_of(voice);
    const int32_t rc = call(US_SND_HOST_SAS_ENVELOPE);
    return rc < 0 ? rc : (int32_t)s.envelope[voice];
}

// The end-flag model's grain: every sounding voice advanced by the core's grain, and the flag of each that ended in it
// raised (a one-shot whose last sample it played, a release that reached silence in it).
static void model_mix(void) {
    const uint32_t n = s.model_grain;
    for (uint32_t v = 0; v < US_BUDGET_SND_SAS_VOICES; v++) {
        model_voice_t *m = &s.mv[v];
        if (!m->sounding) {
            continue;
        }
        bool ended = false;
        if (!m->loop) {
            ended = m->samples <= n;
            m->samples = ended ? 0u : m->samples - n;
        }
        if (m->releasing && m->rate != 0u) {
            const uint64_t fall = (uint64_t)m->rate * n;
            ended = ended || m->height <= fall;
            m->height = m->height <= fall ? 0u : m->height - (uint32_t)fall;
        }
        if (ended) {
            m->sounding = false;
            s.model_ended |= 1u << v;
        }
    }
}

int32_t us_snd_port_sas_mix(void *core, void *pcm) {
    (void)core;
    s.rec.last_pcm = pcm;
    const int32_t rc = call(US_SND_HOST_SAS_MIX);
    s.rec.mixes += rc >= 0 ? 1u : 0u;
    if (rc >= 0) {
        model_mix();
    }
    return rc;
}
