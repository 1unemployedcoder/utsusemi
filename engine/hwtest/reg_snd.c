// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: the VAG block layout (byte 0 filter and shift, byte 1 the loop flags, 28 four-bit samples low nibble
// first) of converter/src/utsusemi/psp/vag.py; snd.c's linear envelope, which moves by its rate once per sample (a
// fade of n samples has the rate (full height - 1) / n + 1).
// The regression probes of snd on the PSP (testing.md T-HW-REG; records 191, 204): snd driven from the main thread
// with the mixer halted, as the snd smoke drives it in PPSSPP, but measuring what only the PSP can answer: the
// voice-end flag against the computed end, the envelope's per-sample pace in an attack and a release, and the
// decoded PCM read through the cache after snd's invalidate (a buffer the CPU had cached before the decode).

#include <stdio.h>
#include <string.h>

#include "base/base.h"
#include "gen/us_budget.h"
#include "hw.h"
#include "snd/snd.h"
#include "sys/sys.h"

#define GRAIN      US_BUDGET_AUDIO_GRAIN_SAMPLES
#define BLOCK      28u // samples per ADPCM block
#define TONE_BLKS  315u
#define LOOP_BLKS  10u
#define FADE       4096u // samples: four grains
#define MP3_FRAMES 24u

enum { FLAG_LOOP_END = 1, FLAG_REPEAT = 2, FLAG_LOOP_START = 4 };

static struct {
    us_dma_buf_t grain;
    us_dma_buf_t tone;
    us_dma_buf_t loop;
    bool made;
} s;

// One sine period per block at filter 0, shift 1: a sample is its nibble times 2048.
us_dma_buf_t hw_snd_clip(uint32_t blocks, bool loop) {
    const us_dma_buf_t b = hw_take(blocks * 16u);
    uint8_t *p = b.ptr;
    for (uint32_t k = 0; k < blocks; k++, p += 16) {
        const bool last = k + 1u == blocks;
        p[0] = 1u;
        p[1] = (uint8_t)(loop ? FLAG_REPEAT | (k == 0u ? FLAG_LOOP_START : 0) | (last ? FLAG_LOOP_END : 0)
                              : (last ? FLAG_LOOP_END : 0));
        for (uint32_t i = 0; i < BLOCK; i++) {
            const int32_t sn = us_base_sin((uint32_t)(((uint64_t)i << 32) / BLOCK));
            const int32_t n = (7 * sn + (sn >= 0 ? 32768 : -32768)) / 65536;
            const uint8_t nib = (uint8_t)((uint32_t)n & 0xFu);
            p[2u + i / 2u] = (uint8_t)((i % 2u) != 0u ? p[2u + i / 2u] | (uint8_t)(nib << 4) : nib);
        }
    }
    return b;
}

static void make(void) {
    if (!s.made) {
        s.tone = hw_snd_clip(TONE_BLKS, false);
        s.loop = hw_snd_clip(LOOP_BLKS, true);
        s.made = true;
    }
}

bool hw_snd_grain(void) {
    if (s.grain.ptr == NULL) {
        s.grain = hw_take(GRAIN * 4u); // kept for the run
    }
    memset(s.grain.ptr, 0, GRAIN * 4u);
    const bool ok = us_snd_sas_mix(&s.grain, 0) == US_OK;
    return us_snd_out_write(&s.grain, 0) == US_OK && ok;
}

bool hw_snd_tone_check(const char *key) {
    make();
    const us_snd_voice_t v = {s.tone, s.tone.bytes, false, US_SND_VOLUME_MAX, US_SND_VOLUME_MAX, 0u};
    bool ok = us_snd_voice_start(0, &v) == US_OK;
    const uint32_t want = (TONE_BLKS * BLOCK + GRAIN - 1u) / GRAIN; // the grain the clip ends in
    uint32_t got = 0;
    for (uint32_t g = 1; g <= want + 4u && got == 0u; g++) {
        ok = hw_snd_grain() && ok;
        got = (us_snd_voice_ended() & 1u) != 0u ? g : 0u;
        hw_tick();
    }
    char k[64];
    (void)snprintf(k, sizeof k, "%s.end_grain", key);
    hw_put_u(k, got);
    (void)snprintf(k, sizeof k, "%s.computed_grain", key);
    hw_put_u(k, want);
    (void)snprintf(k, sizeof k, "%s.ended_off_by_grains", key);
    const uint32_t off = hw_measure(k, got == 0u ? 99u : (got > want ? got - want : want - got));
    hw_verdict(key, ok && off <= 1u, "the voice-end flag came more than a grain off the clip's computed end");
    return ok && off <= 1u;
}

static uint32_t envelope(uint32_t voice) {
    uint32_t h = 0;
    return us_snd_voice_envelope(voice, &h) == US_OK ? h : 0u;
}

// The attack and the release of FADE samples, grain by grain, against the linear envelope snd sets.
static void envelope_pace(void) {
    const uint32_t rate = (US_SND_ENVELOPE_MAX - 1u) / FADE + 1u;
    const us_snd_voice_t v = {s.loop, s.loop.bytes, true, US_SND_VOLUME_MAX, US_SND_VOLUME_MAX, FADE};
    bool ok = us_snd_voice_start(1, &v) == US_OK;
    uint32_t h[FADE / GRAIN + 1u];
    for (uint32_t g = 0; g <= FADE / GRAIN; g++) {
        ok = hw_snd_grain() && ok;
        h[g] = envelope(1);
    }
    // the pace in thousandths of the model's: the first grain's rise over GRAIN samples at the rate
    const uint32_t pace = (uint32_t)((uint64_t)h[0] * 1000u / ((uint64_t)GRAIN * rate));
    hw_put_u("reg.snd.attack.h_grain1", h[0]);
    hw_put_u("reg.snd.attack.h_grain3", h[FADE / GRAIN - 2u]);
    hw_put_u("reg.snd.attack.h_grain4", h[FADE / GRAIN - 1u]);
    const uint32_t m = hw_measure("reg.snd.attack.pace_permille", pace);
    const bool full = h[FADE / GRAIN - 1u] == US_SND_ENVELOPE_MAX || h[FADE / GRAIN] == US_SND_ENVELOPE_MAX;
    hw_verdict("reg.snd.attack", ok && full && m >= 950u && m <= 1050u,
               "the attack's pace is off the per-sample model by more than 5 % or did not reach full height in time");
    ok = us_snd_voice_stop(1, FADE) == US_OK;
    uint32_t ended_at = 0;
    for (uint32_t g = 1; g <= FADE / GRAIN + 2u && ended_at == 0u; g++) {
        ok = hw_snd_grain() && ok;
        ended_at = (us_snd_voice_ended() & 2u) != 0u ? g : 0u;
    }
    hw_put_u("reg.snd.release.ended_grain", ended_at);
    const uint32_t r = hw_measure("reg.snd.release.ended_grain_late", ended_at == 0u || ended_at > FADE / GRAIN + 1u);
    hw_verdict("reg.snd.release", ok && r == 0u, "the release did not end within its time and a grain");
}

// The decoded frames of bgm_a.mp3 read after snd's invalidate equal a decode into a buffer never cached.
static void pcm_invalidate(void) {
    us_dma_buf_t file;
    uint32_t bytes = 0;
    if (!hw_file_load("bgm_a.mp3", &file, &bytes)) {
        hw_skip("reg.snd.pcm_invalidate", "bgm_a.mp3 is not beside the EBOOT");
        return;
    }
    const us_dma_buf_t pcm = hw_take(US_SND_MP3_PCM_BYTES);
    uint32_t ref[MP3_FRAMES];
    uint32_t bad = 0;
    bool ok = true;
    for (uint32_t pass = 0; pass < 2u; pass++) {
        ok = us_snd_mp3_reset(0) == US_OK && ok;
        uint32_t off = 0;
        const uint8_t *p = file.ptr;
        for (uint32_t f = 0; f < MP3_FRAMES && off + 4u <= bytes; f++) {
            const uint32_t n = US_BUDGET_AUDIO_MP3_FRAME_BYTES + ((p[off + 2u] >> 1) & 1u);
            if (pass == 1u) {
                // the CPU writes the buffer, writes it back, then reads it: its lines are cached and stale after the
                // decode unless snd drops them
                memset(pcm.ptr, 0xA5, US_SND_MP3_PCM_BYTES);
                us_sys_dma_to_device(&pcm, 0, pcm.bytes);
                volatile uint32_t sink = us_base_crc32(0u, pcm.ptr, US_SND_MP3_PCM_BYTES);
                (void)sink;
            }
            ok = us_snd_mp3_decode(0, &file, off, n, &pcm, 0) == US_OK && ok;
            const uint32_t crc = us_base_crc32(0u, pcm.ptr, US_SND_MP3_PCM_BYTES);
            if (pass == 0u) {
                ref[f] = crc;
            } else {
                bad += crc != ref[f] ? 1u : 0u;
            }
            off += n;
        }
    }
    const uint32_t m = hw_measure("reg.snd.pcm_invalidate.bad_frames", bad);
    hw_verdict("reg.snd.pcm_invalidate", ok && m == 0u, "a frame read after the decode was not the decoder's output");
}

void hw_reg_snd(void) {
    hw_audio_halt();
    if (!hw_snd_start()) {
        hw_skip("reg.snd", "snd init failed (c3.load.snd_init)");
        return;
    }
    make();
    hw_stage("reg snd re-init");
    // every voice silent and free, the decoders fresh: also the re-init path a resume takes
    hw_put("reg.snd.reinit", us_err_name(us_snd_resume()));
    hw_stage("reg snd end flag");
    (void)hw_snd_tone_check("reg.snd.end_flag");
    hw_stage("reg snd envelope");
    envelope_pace();
    hw_stage("reg snd pcm invalidate");
    pcm_invalidate();
    hw_flush();
}
