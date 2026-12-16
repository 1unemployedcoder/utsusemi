// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: the MP3 decoder's life (a zeroed context; CheckNeedMem, GetEDRAM, Init; ReleaseEDRAM when Init
// fails and on close; Init again resets it) and its DMA (the frame written back, the PCM invalidated) from
// the MP3 codec's facts (provenance.md PF-12); the SAS voice set-up order (voice, pitch,
// volume, envelope, key-on) and the linear envelope moving by its rate once per sample (a release rate of
// 0x00100000 lasts about 1024 samples) from bench/src/avsys.c and avsys.h (own; P-3 audit: clean); a
// codec context and the SAS state lost in a sleep and re-created (Stage 0 check2, audio.md section 8).
// The logic of snd.h both platforms share: the order of the firmware calls, their results into us_err_t
// (the raw code kept), the data-cache maintenance of every buffer handed to the firmware (C-MEM-2,
// INV-GPU-4), the envelope rates of a fade's length. The platform calls are snd_port.h's.

#include "snd/snd.h"

#include <stddef.h>

#include "base/us_assert.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "snd/snd_port.h"
#include "sys/sys.h"

// One codec context per stream the mixer decodes at once (audio.md section 2).
#define DECODERS US_BUDGET_AUDIO_STREAM_DECODERS_MAX
// us_snd_term's waits for the SRC channel's last grain: a millisecond each, two grains in all
#define SRC_RELEASE_WAIT_US 1000u
#define SRC_RELEASE_TRIES   (2u * US_BUDGET_AUDIO_GRAIN_SAMPLES * 1000u / US_BUDGET_AUDIO_MIX_RATE_HZ)
// The bytes of one grain: the mixer's grain of stereo 16-bit samples.
#define GRAIN_BYTES (US_BUDGET_AUDIO_GRAIN_SAMPLES * 4u)

_Static_assert(US_BUDGET_SND_SAS_VOICES <= 32u, "the end flags hold one bit per voice");
_Static_assert(GRAIN_BYTES % US_DMA_ALIGN == 0u, "a grain spans whole DMA granules");
_Static_assert(US_SND_MP3_PCM_BYTES == US_SND_MP3_SAMPLES * 4u, "a decoded frame is stereo 16-bit");
_Static_assert(US_SND_MP3_PCM_BYTES % US_DMA_ALIGN == 0u, "a decoded frame spans whole DMA granules");

static struct {
    // The last failing firmware result; any thread may store one, a 32-bit store is atomic on both
    // platforms, and the latest wins, so it carries no owner.
    int32_t last_code;
    // Set once boot has taken the memory below and the firmware is up; the release store publishes `core`
    // and `ctx` to the audio thread, which reads them only after an acquire load of it.
    uint32_t ready;                // owner: main
    us_dma_buf_t core;             // owner: main
    us_dma_buf_t ctx[DECODERS];    // owner: main
    uint32_t edram_held[DECODERS]; // owner: main
    uint32_t src_held;             // owner: main; the SRC channel is reserved
} s;

// Keeps a failing firmware result for the log; true when `code` is a failure.
static bool failed(int32_t code) {
    if (code < 0) {
        US_STORE_REL(&s.last_code, code);
        return true;
    }
    return false;
}

// The first byte of `bytes` at `offset` in `buf`, asserted inside it.
static uint8_t *at(const us_dma_buf_t *buf, uint32_t offset, uint32_t bytes) {
    US_ASSERT(buf->ptr != NULL && offset <= buf->bytes && bytes <= buf->bytes - offset);
    return (uint8_t *)buf->ptr + offset;
}

static uint32_t round_up_granule(uint32_t n) {
    return (n + US_DMA_ALIGN - 1u) & ~(US_DMA_ALIGN - 1u);
}

// The rate of a linear envelope phase that covers the full height in at most `samples` samples: the
// envelope moves by the rate once per sample, so rounding up ends the fade within its time, never after it
// (INV-AUD-6); 0 or 1 sample is a jump.
static uint32_t envelope_rate(uint32_t samples) {
    if (samples <= 1u) {
        return US_SND_ENVELOPE_MAX;
    }
    return (US_SND_ENVELOPE_MAX - 1u) / samples + 1u;
}

// The SAS core with every voice silent: its state zeroed first, so an init after a sleep starts from the
// state the first one did.
US_THREADS(main)
static int32_t sas_start(void) {
    uint32_t *w = s.core.ptr;
    for (uint32_t i = 0; i < s.core.bytes / 4u; i++) {
        w[i] = 0u;
    }
    return us_snd_port_sas_init(s.core.ptr, US_BUDGET_AUDIO_GRAIN_SAMPLES, US_BUDGET_SND_SAS_VOICES,
                                US_BUDGET_AUDIO_MIX_RATE_HZ);
}

// Opens decoder `d` on its zeroed context; the Media Engine memory goes back when the init fails.
US_THREADS(main)
static int32_t mp3_open(uint32_t d) {
    uint32_t *w = s.ctx[d].ptr;
    for (uint32_t i = 0; i < US_BUDGET_SND_MP3_CONTEXT_BYTES / 4u; i++) {
        w[i] = 0u;
    }
    int32_t rc = us_snd_port_mp3_need_mem(w);
    if (rc < 0) {
        return rc;
    }
    rc = us_snd_port_mp3_edram_get(w);
    if (rc < 0) {
        return rc;
    }
    s.edram_held[d] = 1u;
    rc = us_snd_port_mp3_init(w);
    if (rc < 0) {
        // the init's code is the one reported; the release's own result adds nothing to it
        (void)us_snd_port_mp3_edram_release(w);
        s.edram_held[d] = 0u;
    }
    return rc;
}

// Closes decoder `d`: gives its Media Engine memory back if it holds any. After a sleep the release may
// fail (the context is stale); the code is kept and the decoder counts as closed.
US_THREADS(main)
static void mp3_close(uint32_t d) {
    if (s.edram_held[d] != 0u) {
        (void)failed(us_snd_port_mp3_edram_release(s.ctx[d].ptr));
        s.edram_held[d] = 0u;
    }
}

// Opens every decoder; the first failure's code.
US_THREADS(main)
static int32_t mp3_open_all(void) {
    for (uint32_t d = 0; d < DECODERS; d++) {
        const int32_t rc = mp3_open(d);
        if (rc < 0) {
            return rc;
        }
    }
    return 0;
}

us_err_t us_snd_init(us_mem_arena_t *arena) {
    // boot calls it once; a host test may start snd again on a fresh arena
    US_STORE_REL(&s.ready, 0u);
    s.src_held = 0u;
    us_err_t err = us_sys_module_load(US_SYS_MODULE_AVCODEC);
    if (err == US_OK) {
        err = us_sys_module_load(US_SYS_MODULE_SASCORE);
    }
    if (err == US_OK) {
        err = us_mem_arena_take_dma(arena, US_BUDGET_SND_SAS_CORE_BYTES, &s.core);
    }
    for (uint32_t d = 0; d < DECODERS && err == US_OK; d++) {
        err = us_mem_arena_take_dma(arena, US_BUDGET_SND_MP3_CONTEXT_BYTES, &s.ctx[d]);
    }
    if (err != US_OK) {
        return err;
    }
    if (failed(sas_start()) || failed(mp3_open_all()) ||
        failed(us_snd_port_src_reserve(US_BUDGET_AUDIO_GRAIN_SAMPLES, US_BUDGET_AUDIO_MIX_RATE_HZ))) {
        return US_E_CODEC_INIT;
    }
    s.src_held = 1u;
    US_STORE_REL(&s.ready, 1u);
    return US_OK;
}

us_err_t us_snd_term(void) {
    US_STORE_REL(&s.ready, 0u);
    for (uint32_t d = 0; d < DECODERS; d++) {
        mp3_close(d);
    }
    if (s.src_held == 0u) {
        return US_OK;
    }
    int32_t rc = us_snd_port_src_release();
    for (uint32_t i = 0; rc < 0 && i < SRC_RELEASE_TRIES; i++) {
        us_sys_sleep_us(SRC_RELEASE_WAIT_US);
        rc = us_snd_port_src_release();
    }
    if (failed(rc)) {
        return US_E_CODEC_INIT;
    }
    s.src_held = 0u;
    return US_OK;
}

us_err_t us_snd_resume(void) {
    US_ASSERT(US_LOAD_ACQ(&s.ready) != 0u);
    for (uint32_t d = 0; d < DECODERS; d++) {
        mp3_close(d);
    }
    if (failed(mp3_open_all()) || failed(sas_start())) {
        return US_E_CODEC_INIT;
    }
    return US_OK;
}

int32_t us_snd_last_firmware_code(void) {
    return US_LOAD_ACQ(&s.last_code);
}

// ---- the SRC channel -------------------------------------------------------------------------------

us_err_t us_snd_out_write(const us_dma_buf_t *buf, uint32_t offset) {
    US_ASSERT(US_LOAD_ACQ(&s.ready) != 0u);
    us_sys_dma_to_device(buf, offset, GRAIN_BYTES);
    return failed(us_snd_port_src_output(at(buf, offset, GRAIN_BYTES))) ? US_E_AUDIO_DECODE : US_OK;
}

// ---- MP3 decoders ----------------------------------------------------------------------------------

us_err_t us_snd_mp3_reset(uint32_t decoder) {
    US_ASSERT(US_LOAD_ACQ(&s.ready) != 0u && decoder < DECODERS);
    return failed(us_snd_port_mp3_init(s.ctx[decoder].ptr)) ? US_E_AUDIO_DECODE : US_OK;
}

us_err_t us_snd_mp3_decode(uint32_t decoder, const us_dma_buf_t *in, uint32_t offset, uint32_t bytes,
                           const us_dma_buf_t *pcm, uint32_t pcm_offset) {
    US_ASSERT(US_LOAD_ACQ(&s.ready) != 0u && decoder < DECODERS && bytes != 0u);
    const uint8_t *frame = at(in, offset, bytes);
    // the PCM range is checked before the decoder writes it, not after
    uint8_t *out = at(pcm, pcm_offset, US_SND_MP3_PCM_BYTES);
    US_ASSERT(pcm_offset % US_DMA_ALIGN == 0u);
    // the frame's granules: its range rounded out, inside the buffer since the buffer is whole granules
    const uint32_t lo = offset & ~(US_DMA_ALIGN - 1u);
    us_sys_dma_to_device(in, lo, round_up_granule(offset + bytes) - lo);
    const int32_t rc = us_snd_port_mp3_decode(s.ctx[decoder].ptr, frame, bytes, out);
    us_sys_dma_from_device(pcm, pcm_offset, US_SND_MP3_PCM_BYTES);
    return failed(rc) ? US_E_AUDIO_DECODE : US_OK;
}

// ---- the SAS core ----------------------------------------------------------------------------------

// The SAS core for a call on voice `voice`, after the checks every voice call shares.
static void *voice_core(uint32_t voice) {
    US_ASSERT(US_LOAD_ACQ(&s.ready) != 0u && voice < US_BUDGET_SND_SAS_VOICES);
    return s.core.ptr;
}

us_err_t us_snd_voice_start(uint32_t voice, const us_snd_voice_t *v) {
    void *core = voice_core(voice);
    US_ASSERT(v->bytes != 0u && v->bytes % US_FORMATS_ASSET_CLIP_ADPCM_BLOCK_BYTES == 0u);
    US_ASSERT(v->left <= US_SND_VOLUME_MAX && v->right <= US_SND_VOLUME_MAX);
    const void *blocks = at(&v->adpcm, 0, v->bytes);
    us_sys_dma_to_device(&v->adpcm, 0, round_up_granule(v->bytes));
    int32_t rc = us_snd_port_sas_set_voice(core, voice, blocks, v->bytes, v->loop);
    if (rc >= 0) {
        rc = us_snd_port_sas_set_pitch(core, voice);
    }
    if (rc >= 0) {
        rc = us_snd_port_sas_set_volume(core, voice, v->left, v->right);
    }
    if (rc >= 0) {
        rc = us_snd_port_sas_set_linear(core, voice);
    }
    if (rc >= 0) {
        // a stop sets its own release before the key-off; until then a key-off falls at once
        rc = us_snd_port_sas_set_rates(core, voice, envelope_rate(v->attack_samples), US_SND_ENVELOPE_MAX);
    }
    if (rc >= 0) {
        rc = us_snd_port_sas_key_on(core, voice);
    }
    return failed(rc) ? US_E_AUDIO_DECODE : US_OK;
}

us_err_t us_snd_voice_volume(uint32_t voice, uint32_t left, uint32_t right) {
    void *core = voice_core(voice);
    US_ASSERT(left <= US_SND_VOLUME_MAX && right <= US_SND_VOLUME_MAX);
    return failed(us_snd_port_sas_set_volume(core, voice, left, right)) ? US_E_AUDIO_DECODE : US_OK;
}

us_err_t us_snd_voice_stop(uint32_t voice, uint32_t release_samples) {
    void *core = voice_core(voice);
    int32_t rc = us_snd_port_sas_set_release(core, voice, envelope_rate(release_samples));
    if (rc >= 0) {
        rc = us_snd_port_sas_key_off(core, voice);
    }
    return failed(rc) ? US_E_AUDIO_DECODE : US_OK;
}

uint32_t us_snd_voice_ended(void) {
    US_ASSERT(US_LOAD_ACQ(&s.ready) != 0u);
    return us_snd_port_sas_end_flags(s.core.ptr);
}

us_err_t us_snd_voice_envelope(uint32_t voice, uint32_t *height) {
    const int32_t h = us_snd_port_sas_envelope(voice_core(voice), voice);
    *height = h > 0 ? (uint32_t)h : 0u;
    return failed(h) ? US_E_AUDIO_DECODE : US_OK;
}

us_err_t us_snd_sas_mix(const us_dma_buf_t *buf, uint32_t offset) {
    US_ASSERT(US_LOAD_ACQ(&s.ready) != 0u);
    us_sys_dma_to_device(buf, offset, GRAIN_BYTES);
    return failed(us_snd_port_sas_mix(s.core.ptr, at(buf, offset, GRAIN_BYTES))) ? US_E_AUDIO_DECODE : US_OK;
}
