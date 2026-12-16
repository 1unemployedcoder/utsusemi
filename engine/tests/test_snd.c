// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module snd (its shared logic, snd.c, over the host platform's null audio and its
// switches, snd/host/snd_host.h): the order of the firmware calls at boot, resume and voice start, firmware
// failures into us_err_t with the raw code kept, the data-cache maintenance of every buffer snd hands to the
// firmware (INV-GPU-4), the envelope rates of a fade's length, and the misuse that stops the program. What
// only the firmware shows (decoded samples, a stale cache line, the envelope's real pace) is the PPSSPP
// smoke's (engine/tests/psp/snd/) and T-HW-REG's.

#include <stdint.h>
#include <string.h>

#include "base/us_compiler.h"
#include "gen/us_budget.h"
#include "mem/mem.h"
#include "mem/us_dma.h"
#include "snd/host/snd_host.h"
#include "snd/snd.h"
#include "sys/host/sys_host.h"
#include "sys/sys.h"
#include "us_test.h"
#include "us_test_death.h"

#define DECODERS    US_BUDGET_AUDIO_STREAM_DECODERS_MAX
#define GRAIN_BYTES ((uint32_t)(US_BUDGET_AUDIO_GRAIN_SAMPLES * 4u))

// snd's arena, and the buffers the tests hand it, as boot would carve them
static US_ALIGNED(64) uint8_t s_arena_mem[US_BUDGET_SND_BYTES];
static US_ALIGNED(64) uint8_t s_bufs_mem[65536];
static us_mem_arena_t s_bufs;

static void fill(void *p, uint32_t bytes, uint8_t value) {
    uint8_t *b = p;
    for (uint32_t i = 0; i < bytes; i++) {
        b[i] = value;
    }
}

// Starts snd on a fresh arena whose bytes are not zero (boot memory is not), with every switch reset.
static us_err_t start(void) {
    us_snd_host_reset();
    us_sys_host_reset();
    fill(s_arena_mem, sizeof s_arena_mem, 0xA5);
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_arena_mem, sizeof s_arena_mem);
    return us_snd_init(&a);
}

// A device buffer of `bytes` from the test's own region, filled with `value`.
static us_dma_buf_t buffer(uint32_t bytes, uint8_t value) {
    us_dma_buf_t b = {NULL, 0};
    if (us_mem_arena_take_dma(&s_bufs, bytes, &b) == US_OK) {
        fill(b.ptr, b.bytes, value);
    }
    return b;
}

static bool logged(uint32_t at, us_snd_host_call_t call) {
    const us_snd_host_record_t *r = us_snd_host_record();
    return at < r->calls && at < US_SND_HOST_LOG && r->log[at] == call;
}

static bool all_zero(const void *p, uint32_t bytes) {
    const uint8_t *b = p;
    for (uint32_t i = 0; i < bytes; i++) {
        if (b[i] != 0u) {
            return false;
        }
    }
    return true;
}

// Boot: the SAS core on its zeroed state, then each decoder on its zeroed context (CheckNeedMem, GetEDRAM,
// Init), then the SRC channel, at the grain, rate and voices of the manifest.
static void test_init(void) {
    US_TEST_CHECK(start() == US_OK);
    const us_snd_host_record_t *r = us_snd_host_record();
    US_TEST_CHECK(r->calls == 2u + 3u * DECODERS);
    US_TEST_CHECK(logged(0, US_SND_HOST_SAS_INIT) && logged(r->calls - 1u, US_SND_HOST_SRC_RESERVE));
    bool order = true;
    for (uint32_t d = 0; d < DECODERS; d++) {
        order = order && logged(1u + 3u * d, US_SND_HOST_MP3_NEED_MEM) &&
                logged(2u + 3u * d, US_SND_HOST_MP3_EDRAM_GET) && logged(3u + 3u * d, US_SND_HOST_MP3_INIT);
    }
    US_TEST_CHECK(order);
    US_TEST_CHECK(r->grain == US_BUDGET_AUDIO_GRAIN_SAMPLES && r->rate_hz == US_BUDGET_AUDIO_MIX_RATE_HZ);
    US_TEST_CHECK(r->sas_voices == US_BUDGET_SND_SAS_VOICES && r->edram_held == DECODERS);
    // the state and the contexts come from the arena, on granules, zeroed before the firmware sees them
    US_TEST_CHECK(r->core == s_arena_mem && all_zero(r->core, US_BUDGET_SND_SAS_CORE_BYTES));
    US_TEST_CHECK((uintptr_t)r->last_ctx % US_DMA_ALIGN == 0u &&
                  all_zero(r->last_ctx, US_BUDGET_SND_MP3_CONTEXT_BYTES));
    US_TEST_CHECK(us_snd_last_firmware_code() == 0);
}

// Every boot failure is fatal with its own code; the firmware's raw code is kept.
static void test_init_failures(void) {
    us_snd_host_reset();
    us_sys_host_fail(US_SYS_HOST_MODULE, -0x1234);
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_arena_mem, sizeof s_arena_mem);
    US_TEST_CHECK(us_snd_init(&a) == US_E_MODULE_LOAD && us_snd_host_record()->calls == 0u);
    us_sys_host_reset();
    us_mem_arena_init(&a, s_arena_mem, 1024u); // smaller than the SAS core's state
    US_TEST_CHECK(us_snd_init(&a) == US_E_MEM_BUDGET);
    const us_snd_host_call_t calls[] = {US_SND_HOST_SAS_INIT, US_SND_HOST_MP3_NEED_MEM, US_SND_HOST_MP3_EDRAM_GET,
                                        US_SND_HOST_SRC_RESERVE};
    for (uint32_t i = 0; i < sizeof calls / sizeof calls[0]; i++) {
        us_snd_host_reset();
        us_snd_host_fail(calls[i], -0x800 - (int32_t)i);
        us_mem_arena_init(&a, s_arena_mem, sizeof s_arena_mem);
        US_TEST_CHECK(us_snd_init(&a) == US_E_CODEC_INIT && us_snd_last_firmware_code() == -0x800 - (int32_t)i);
    }
    // an init that fails gives the Media Engine memory back, and its code (not the release's) is reported
    us_snd_host_reset();
    us_snd_host_fail(US_SND_HOST_MP3_INIT, -0x480);
    us_snd_host_fail(US_SND_HOST_MP3_EDRAM_RELEASE, -0x999);
    us_mem_arena_init(&a, s_arena_mem, sizeof s_arena_mem);
    US_TEST_CHECK(us_snd_init(&a) == US_E_CODEC_INIT && us_snd_last_firmware_code() == -0x480);
    const us_snd_host_record_t *r = us_snd_host_record();
    US_TEST_CHECK(r->edram_held == 0u && logged(4, US_SND_HOST_MP3_EDRAM_RELEASE) && r->calls == 5u);
}

// Resume (audio.md section 8): every decoder released and reopened on a zeroed context, then the SAS core
// from a zeroed state; a release a stale context refuses is kept and passed over.
static void test_resume(void) {
    US_TEST_CHECK(start() == US_OK);
    us_snd_host_reset();
    fill(s_arena_mem, US_BUDGET_SND_SAS_CORE_BYTES, 0x5A); // the SAS state a session left
    us_snd_host_fail(US_SND_HOST_MP3_EDRAM_RELEASE, -0x480);
    US_TEST_CHECK(us_snd_resume() == US_OK && us_snd_last_firmware_code() == -0x480);
    const us_snd_host_record_t *r = us_snd_host_record();
    US_TEST_CHECK(r->calls == DECODERS + 3u * DECODERS + 1u && logged(r->calls - 1u, US_SND_HOST_SAS_INIT));
    bool order = true;
    for (uint32_t d = 0; d < DECODERS; d++) {
        order =
            order && logged(d, US_SND_HOST_MP3_EDRAM_RELEASE) && logged(DECODERS + 3u * d, US_SND_HOST_MP3_NEED_MEM);
    }
    US_TEST_CHECK(order && all_zero(s_arena_mem, US_BUDGET_SND_SAS_CORE_BYTES));
    us_snd_host_reset();
    us_snd_host_fail(US_SND_HOST_MP3_EDRAM_GET, -0x7F0003);
    US_TEST_CHECK(us_snd_resume() == US_E_CODEC_INIT && us_snd_last_firmware_code() == -0x7F0003);
    us_snd_host_reset();
    us_snd_host_fail(US_SND_HOST_SAS_INIT, -0x101);
    US_TEST_CHECK(us_snd_resume() == US_E_CODEC_INIT && us_snd_last_firmware_code() == -0x101);
}

// INV-GPU-4: a frame's granules are written back before the decode and the PCM range is invalidated after
// it, failure or not; the decoder gets the frame and the PCM where they are.
static void test_decode(void) {
    US_TEST_CHECK(start() == US_OK);
    const us_dma_buf_t in = buffer(2048, 0x11);
    const us_dma_buf_t pcm = buffer(2u * US_SND_MP3_PCM_BYTES, 0x55);
    US_TEST_CHECK(us_snd_mp3_decode(1, &in, 100, 417, &pcm, US_SND_MP3_PCM_BYTES) == US_OK);
    const us_snd_host_record_t *r = us_snd_host_record();
    US_TEST_CHECK(r->last_frame == (const uint8_t *)in.ptr + 100 && r->last_frame_bytes == 417u);
    US_TEST_CHECK(r->last_pcm == (const uint8_t *)pcm.ptr + US_SND_MP3_PCM_BYTES && r->decodes == 1u);
    US_TEST_CHECK(all_zero(r->last_pcm, US_SND_MP3_PCM_BYTES) && !all_zero(pcm.ptr, US_SND_MP3_PCM_BYTES));
    us_sys_host_dma_t d = us_sys_host_dma();
    US_TEST_CHECK(d.writebacks == 1u && d.invalidates == 1u && d.last_writeback == 0u);
    US_TEST_CHECK(d.last_ptr == r->last_pcm && d.last_bytes == US_SND_MP3_PCM_BYTES);
    // a frame flush against the buffer's end: its granules end there too
    US_TEST_CHECK(us_snd_mp3_decode(0, &in, 2048u - 418u, 418, &pcm, 0) == US_OK);
    us_snd_host_fail(US_SND_HOST_MP3_DECODE, -0x20);
    US_TEST_CHECK(us_snd_mp3_decode(2, &in, 0, 417, &pcm, 0) == US_E_AUDIO_DECODE);
    d = us_sys_host_dma();
    US_TEST_CHECK(d.invalidates == 3u && us_snd_last_firmware_code() == -0x20);
    // a reset initialises the decoder's own context again
    us_snd_host_fail(US_SND_HOST_MP3_INIT, -0x30);
    US_TEST_CHECK(us_snd_mp3_reset(3) == US_E_AUDIO_DECODE && us_snd_last_firmware_code() == -0x30);
    us_snd_host_fail(US_SND_HOST_MP3_INIT, 0);
    const void *ctx3 = r->last_ctx;
    US_TEST_CHECK(us_snd_mp3_reset(3) == US_OK && r->last_ctx == ctx3 && logged(r->calls - 1u, US_SND_HOST_MP3_INIT));
}

// The envelope's rate for a fade of n samples: it reaches the full height within n samples and no rate one
// smaller would, so a fade ends on time and not before (audio.md section 6); 0 and 1 sample are a jump.
static void test_envelope_rates(void) {
    US_TEST_CHECK(start() == US_OK);
    const us_dma_buf_t clip = buffer(160, 0);
    us_snd_voice_t v = {clip, 160, false, US_SND_VOLUME_MAX, US_SND_VOLUME_MAX, 0};
    bool exact = true;
    const uint32_t lengths[] = {0, 1, 2, 3, 1024, 2048, 3000, 44100, 44101, 1323000, 0x3FFFFFFFu, 0x40000000u};
    for (uint32_t i = 0; i < sizeof lengths / sizeof lengths[0]; i++) {
        const uint64_t n = lengths[i] < 1u ? 1u : lengths[i];
        v.attack_samples = lengths[i];
        exact = exact && us_snd_voice_start(4, &v) == US_OK && us_snd_voice_stop(4, lengths[i]) == US_OK;
        const us_snd_host_voice_t h = us_snd_host_voice(4);
        exact = exact && h.attack == h.release && (uint64_t)h.attack * n >= US_SND_ENVELOPE_MAX;
        exact = exact && (uint64_t)(h.attack - 1u) * n < US_SND_ENVELOPE_MAX;
    }
    US_TEST_CHECK(exact);
    v.attack_samples = 2048;
    US_TEST_CHECK(us_snd_voice_start(4, &v) == US_OK && us_snd_host_voice(4).attack == 0x80000u);
    US_TEST_CHECK(us_snd_voice_stop(4, 0) == US_OK && us_snd_host_voice(4).release == US_SND_ENVELOPE_MAX);
}

// A voice starts in the order of the SAS set-up, its blocks written back first (INV-GPU-4, audio.md section
// 5); a refused call stops the start there with its code kept.
static void test_voice_start(void) {
    US_TEST_CHECK(start() == US_OK);
    us_snd_host_reset();
    us_sys_host_reset();
    const us_dma_buf_t clip = buffer(4096, 0x33);
    const us_snd_voice_t v = {clip, 16u * 100u, true, 0x800u, 0x400u, 0};
    US_TEST_CHECK(us_snd_voice_start(31, &v) == US_OK);
    const us_snd_host_call_t order[] = {US_SND_HOST_SAS_SET_VOICE,  US_SND_HOST_SAS_SET_PITCH,
                                        US_SND_HOST_SAS_SET_VOLUME, US_SND_HOST_SAS_SET_LINEAR,
                                        US_SND_HOST_SAS_SET_RATES,  US_SND_HOST_SAS_KEY_ON};
    bool in_order = us_snd_host_record()->calls == 6u;
    for (uint32_t i = 0; i < 6u; i++) {
        in_order = in_order && logged(i, order[i]);
    }
    US_TEST_CHECK(in_order);
    const us_snd_host_voice_t h = us_snd_host_voice(31);
    US_TEST_CHECK(h.adpcm == clip.ptr && h.bytes == 1600u && h.loop && h.left == 0x800u && h.right == 0x400u);
    US_TEST_CHECK(h.attack == US_SND_ENVELOPE_MAX && h.release == US_SND_ENVELOPE_MAX && h.key_ons == 1u);
    const us_sys_host_dma_t d = us_sys_host_dma();
    US_TEST_CHECK(d.writebacks == 1u && d.last_writeback == 1u && d.last_ptr == clip.ptr && d.last_bytes == 1600u);
    us_snd_host_reset();
    us_snd_host_fail(US_SND_HOST_SAS_SET_PITCH, -0x4212);
    US_TEST_CHECK(us_snd_voice_start(0, &v) == US_E_AUDIO_DECODE && us_snd_last_firmware_code() == -0x4212);
    US_TEST_CHECK(us_snd_host_record()->calls == 2u && us_snd_host_voice(0).key_ons == 0u);
}

// Volume, stop, the end flags and the envelope: each one call, each failure kept.
static void test_voice_calls(void) {
    US_TEST_CHECK(start() == US_OK);
    us_snd_host_reset();
    US_TEST_CHECK(us_snd_voice_volume(7, 0, US_SND_VOLUME_MAX) == US_OK);
    US_TEST_CHECK(us_snd_host_voice(7).left == 0u && us_snd_host_voice(7).right == US_SND_VOLUME_MAX);
    US_TEST_CHECK(us_snd_voice_stop(7, 4096) == US_OK && us_snd_host_voice(7).release == 0x40000u);
    US_TEST_CHECK(logged(1, US_SND_HOST_SAS_SET_RELEASE) && logged(2, US_SND_HOST_SAS_KEY_OFF));
    us_snd_host_set_ended(0x80000005u);
    US_TEST_CHECK(us_snd_voice_ended() == 0x80000005u);
    uint32_t height = 1;
    us_snd_host_set_envelope(9, 0x20000000u);
    US_TEST_CHECK(us_snd_voice_envelope(9, &height) == US_OK && height == 0x20000000u);
    us_snd_host_fail(US_SND_HOST_SAS_ENVELOPE, -0x10);
    US_TEST_CHECK(us_snd_voice_envelope(9, &height) == US_E_AUDIO_DECODE && height == 0u);
    us_snd_host_fail(US_SND_HOST_SAS_SET_VOLUME, -0x18);
    US_TEST_CHECK(us_snd_voice_volume(7, 1, 1) == US_E_AUDIO_DECODE && us_snd_last_firmware_code() == -0x18);
    us_snd_host_fail(US_SND_HOST_SAS_SET_RELEASE, -0x19);
    US_TEST_CHECK(us_snd_voice_stop(7, 0) == US_E_AUDIO_DECODE && us_snd_host_voice(7).key_offs == 1u);
}

// INV-GPU-4: the grain is written back before the SAS mixes into it and again before the channel plays it;
// both reach the firmware at the grain's place.
static void test_grain(void) {
    US_TEST_CHECK(start() == US_OK);
    us_sys_host_reset();
    const us_dma_buf_t g = buffer(2u * GRAIN_BYTES, 0);
    const void *second = (const uint8_t *)g.ptr + GRAIN_BYTES;
    US_TEST_CHECK(us_snd_sas_mix(&g, GRAIN_BYTES) == US_OK && us_snd_host_record()->last_pcm == second);
    us_sys_host_dma_t d = us_sys_host_dma();
    US_TEST_CHECK(d.writebacks == 1u && d.last_ptr == second && d.last_bytes == GRAIN_BYTES);
    US_TEST_CHECK(us_snd_out_write(&g, GRAIN_BYTES) == US_OK && us_snd_host_record()->outputs == 1u);
    d = us_sys_host_dma();
    US_TEST_CHECK(d.writebacks == 2u && d.invalidates == 0u && d.last_ptr == second);
    us_snd_host_fail(US_SND_HOST_SAS_MIX, -0x16);
    US_TEST_CHECK(us_snd_sas_mix(&g, 0) == US_E_AUDIO_DECODE && us_snd_last_firmware_code() == -0x16);
    us_snd_host_fail(US_SND_HOST_SRC_OUTPUT, -0x26);
    US_TEST_CHECK(us_snd_out_write(&g, 0) == US_E_AUDIO_DECODE && us_snd_host_record()->outputs == 1u);
}

// Mixes `n` grains into `g`: whether every mix succeeded.
static bool mix(const us_dma_buf_t *g, uint32_t n) {
    bool ok = true;
    for (uint32_t i = 0; i < n; i++) {
        ok = us_snd_sas_mix(g, 0) == US_OK && ok;
    }
    return ok;
}

// The end-flag model's ends (test_end_model): voices 0 and 4 one-shots of 2800 samples, 1 to 3 looping; after the
// first grain voice 2 stopped at once, voice 3 over four grains, one-shot 4 over a second.
static void model_ends(const us_dma_buf_t *g, const us_snd_voice_t *once, const us_snd_voice_t *loop) {
    bool ok = us_snd_voice_start(0, once) == US_OK && us_snd_voice_start(1, loop) == US_OK;
    ok = ok && us_snd_voice_start(2, loop) == US_OK && us_snd_voice_start(3, loop) == US_OK;
    ok = ok && us_snd_voice_start(4, once) == US_OK && mix(g, 1);
    US_TEST_CHECK(ok && us_snd_voice_ended() == 0u);
    ok = us_snd_voice_stop(2, 0) == US_OK && us_snd_voice_stop(3, 4096) == US_OK;
    ok = ok && us_snd_voice_stop(4, US_BUDGET_AUDIO_MIX_RATE_HZ) == US_OK;
    US_TEST_CHECK(ok && mix(g, 1) && us_snd_voice_ended() == 0x04u); // the stop at once: in the next grain
    US_TEST_CHECK(mix(g, 1) && us_snd_voice_ended() == 0x15u); // both one-shots in the grain of their 2800th sample
    US_TEST_CHECK(mix(g, 1) && us_snd_voice_ended() == 0x15u); // the release of 4096 samples not yet silent
    US_TEST_CHECK(mix(g, 1) && us_snd_voice_ended() == 0x1Du); // ... silent in its fourth grain
    US_TEST_CHECK(mix(g, 195) && (us_snd_voice_ended() & 0x02u) == 0u); // a looping voice keyed on never ends
}

// The end-flag model's rates, key-ons and inits (test_end_model), after model_ends: voice 1 still plays its loop.
static void model_rates(const us_dma_buf_t *g, const us_snd_voice_t *loop) {
    // a stop at once after a long fade-out's stop: the release rate last set applies from the next grain
    bool ok = us_snd_voice_stop(1, 30u * US_BUDGET_AUDIO_MIX_RATE_HZ) == US_OK && mix(g, 1);
    US_TEST_CHECK(ok && (us_snd_voice_ended() & 0x02u) == 0u);
    ok = us_snd_voice_stop(1, 0) == US_OK && mix(g, 1);
    US_TEST_CHECK(ok && (us_snd_voice_ended() & 0x02u) != 0u);
    // a key-on clears its voice's flag at once, and the voice plays on
    US_TEST_CHECK(us_snd_voice_start(2, loop) == US_OK && us_snd_voice_ended() == 0x1Bu);
    US_TEST_CHECK(mix(g, 1) && us_snd_voice_ended() == 0x1Bu);
    // a refused key-off leaves the voice playing
    us_snd_host_fail(US_SND_HOST_SAS_KEY_OFF, -0x20);
    US_TEST_CHECK(us_snd_voice_stop(2, 0) == US_E_AUDIO_DECODE && mix(g, 1) && us_snd_voice_ended() == 0x1Bu);
    us_snd_host_fail(US_SND_HOST_SAS_KEY_OFF, 0);
    // an init of the core (a resume): every voice silent, no flag; the flags a test sets still add
    US_TEST_CHECK(us_snd_resume() == US_OK && us_snd_voice_ended() == 0u);
    us_snd_host_set_ended(0x100u);
    US_TEST_CHECK(us_snd_voice_ended() == 0x100u);
}

// The host SAS's end-flag model (snd_host.h us_snd_host_model), the PSP's flags as T-HW-REG measured them (a
// one-shot's in the grain of its last sample, a release's in the grain it reaches silence): off by default; on, a
// key-off ends a voice once its release reaches silence (at once: in the next grain; over n samples: in the grain of
// its n-th sample, at the rate last set, so a stop at once after a fade-out's stop ends it at once), a one-shot ends in
// the grain of its last sample (before a longer release ends), a looping voice keyed on never ends, a key-on clears its
// voice's flag and an init of the core (a resume) every flag. The product path's stopped loops end by it
// (converter/tests/test_product_path.py).
static void test_end_model(void) {
    US_TEST_CHECK(start() == US_OK);
    const us_dma_buf_t g = buffer(GRAIN_BYTES, 0);
    const us_dma_buf_t clip = buffer(16u * 100u, 0);
    const us_snd_voice_t once = {clip, 16u * 100u, false, US_SND_VOLUME_MAX, US_SND_VOLUME_MAX, 0}; // 2800 samples
    const us_snd_voice_t loop = {clip, 16u * 10u, true, US_SND_VOLUME_MAX, US_SND_VOLUME_MAX, 0};
    US_TEST_CHECK(us_snd_voice_start(0, &once) == US_OK && mix(&g, 4) && us_snd_voice_ended() == 0u); // off
    US_TEST_CHECK(start() == US_OK);
    us_snd_host_model(true);
    model_ends(&g, &once, &loop);
    model_rates(&g, &loop);
}

// ---- misuse stops the program (child processes) ----------------------------------------------------

static us_dma_buf_t s_in;
static us_dma_buf_t s_pcm;

static uint32_t s_decodes_before;

// Reports the stop only when no decode reached the platform first: a PCM range is checked before the
// decoder writes it, not after (else the child traps unreported and the case fails).
static void hook_if_not_decoded(const us_panic_t *p) {
    if (us_snd_host_record()->decodes == s_decodes_before) {
        us_test_death_hook(p);
    }
}

static void pcm_off_granule(void) {
    s_decodes_before = us_snd_host_record()->decodes;
    us_panic_set_hook(hook_if_not_decoded);
    (void)us_snd_mp3_decode(0, &s_in, 0, 417, &s_pcm, 32);
}

static void pcm_past_end(void) {
    s_decodes_before = us_snd_host_record()->decodes;
    us_panic_set_hook(hook_if_not_decoded);
    (void)us_snd_mp3_decode(0, &s_in, 0, 417, &s_pcm, US_SND_MP3_PCM_BYTES + US_DMA_ALIGN);
}

static void frame_past_end(void) {
    (void)us_snd_mp3_decode(0, &s_in, 1000, 417, &s_pcm, 0);
}

static void decoder_out_of_range(void) {
    (void)us_snd_mp3_decode(DECODERS, &s_in, 0, 417, &s_pcm, 0);
}

static void voice_out_of_range(void) {
    (void)us_snd_voice_volume(US_BUDGET_SND_SAS_VOICES, 0, 0);
}

static void volume_too_loud(void) {
    (void)us_snd_voice_volume(0, US_SND_VOLUME_MAX + 1u, 0);
}

static void clip_not_whole_blocks(void) {
    const us_snd_voice_t v = {s_in, 417, false, 0, 0, 0};
    (void)us_snd_voice_start(0, &v);
}

static void grain_off_granule(void) {
    (void)us_snd_out_write(&s_pcm, 32);
}

static void before_init(void) {
    us_snd_host_reset();
    us_snd_host_fail(US_SND_HOST_SRC_RESERVE, -1);
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_arena_mem, sizeof s_arena_mem);
    (void)us_snd_init(&a); // a failed boot leaves snd unstarted
    (void)us_snd_sas_mix(&s_pcm, 0);
}

// The end of a program that unloads itself (us_snd_term): every decoder's Media Engine memory and the SRC channel
// given back, the channel asked again while its last grain still plays; a second term, or one after a failed boot,
// releases only what is held.
static void test_term(void) {
    US_TEST_CHECK(start() == US_OK);
    const us_snd_host_record_t *r = us_snd_host_record();
    US_TEST_CHECK(r->edram_held == DECODERS && r->src_reserved == 1u);
    us_snd_host_fail(US_SND_HOST_SRC_RELEASE, -0x26); // the channel is still playing a grain
    us_snd_host_fail_times(US_SND_HOST_SRC_RELEASE, 2u);
    const uint32_t before = r->calls;
    US_TEST_CHECK(before <= US_SND_HOST_LOG - DECODERS - 3u); // the record holds every call checked below
    if (before > US_SND_HOST_LOG - DECODERS - 3u) {
        return;
    }
    US_TEST_CHECK(us_snd_term() == US_OK && r->edram_held == 0u && r->src_reserved == 0u);
    US_TEST_CHECK(r->calls == before + DECODERS + 3u && logged(before, US_SND_HOST_MP3_EDRAM_RELEASE));
    US_TEST_CHECK(logged(before + DECODERS, US_SND_HOST_SRC_RELEASE) && logged(r->calls - 1u, US_SND_HOST_SRC_RELEASE));
    const uint32_t again = r->calls;
    US_TEST_CHECK(us_snd_term() == US_OK && r->calls == again); // nothing held: nothing asked
    // a channel that stays held is reported with its raw code
    US_TEST_CHECK(start() == US_OK);
    us_snd_host_fail(US_SND_HOST_SRC_RELEASE, -0x77);
    US_TEST_CHECK(us_snd_term() == US_E_CODEC_INIT && us_snd_last_firmware_code() == -0x77 && r->edram_held == 0u);
    // a boot that failed at the channel holds no decoder memory and no channel
    us_snd_host_reset();
    us_snd_host_fail(US_SND_HOST_SRC_RESERVE, -1);
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_arena_mem, sizeof s_arena_mem);
    US_TEST_CHECK(us_snd_init(&a) == US_E_CODEC_INIT && r->edram_held == DECODERS);
    US_TEST_CHECK(us_snd_term() == US_OK && r->edram_held == 0u && !logged(r->calls - 1u, US_SND_HOST_SRC_RELEASE));
}

// Each misuse fails a US_ASSERT in snd or in the cache maintenance it calls.
static void test_misuse(void) {
    US_TEST_CHECK(start() == US_OK);
    s_in = buffer(1024, 0);
    s_pcm = buffer(2u * US_SND_MP3_PCM_BYTES, 0); // room for a frame off the granule, inside the buffer
    void (*const cases[])(void) = {pcm_off_granule,       pcm_past_end,       frame_past_end,
                                   decoder_out_of_range,  voice_out_of_range, volume_too_loud,
                                   clip_not_whole_blocks, grain_off_granule,  before_init};
    for (uint32_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        const us_test_death_t d = us_test_death(cases[i], true, false);
        US_TEST_CHECK(d.hook_calls == 1 && d.err == US_E_ASSERT && !d.returned);
        US_TEST_CHECK(strcmp(d.file, "snd.c") == 0 || strcmp(d.file, "sys.c") == 0);
    }
}

int main(void) {
    us_mem_arena_init(&s_bufs, s_bufs_mem, sizeof s_bufs_mem);
    test_init();
    test_init_failures();
    test_resume();
    test_decode();
    test_envelope_rates();
    test_voice_start();
    test_voice_calls();
    test_grain();
    test_end_model();
    test_term();
    test_misuse();
    return us_test_result("test_snd");
}
