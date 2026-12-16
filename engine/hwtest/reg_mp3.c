// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: audio.md sections 1 and 5 as engine/src/audio/stream.c states them (a seek resets the decoder
// and decodes runtime.audio.params.mp3_priming_frames frames before the first it keeps; a loop's jump decodes them
// without a reset), formats.toml [asset.stream] (the header, the frames from data_offset).
// The MP3 regression probes on the PSP (testing.md T-HW-REG; rulings LR-8, LR-13), through snd's decoder 0 with the
// mixer halted: a synthetic MP3 beside the EBOOT decoded whole from its first frame is the reference; a seek (a reset,
// then the priming frames before the target) and a loop's seam (no reset, the priming frames before the loop's start
// right after the loop's end) must give the reference's frames bit for bit from the target on, and the priming that
// suffices is recorded. A mono stream of the package (the converter writes mono where a sound's channels are equal)
// decodes to what the mixer reads: stereo samples with both channels equal (snd's open point).

#include <stdio.h>
#include <string.h>

#include "base/base.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "hw.h"
#include "pack/pack.h"
#include "snd/snd.h"

#define FRAMES   120u // frames of the reference
#define PRIMING  US_BUDGET_AUDIO_MP3_PRIMING_FRAMES
#define CHECKED  4u  // frames compared from a target on
#define LOOP_END 80u // the loop's last frame decoded before its jump
#define LOOP_TO  20u // the frame the loop jumps back to
#define MONO_MAX 48u // frames of a mono stream decoded
#define READ_MAX 65536u

static const uint32_t k_seek[3] = {17u, 50u, 93u};

static struct {
    us_dma_buf_t file;
    uint32_t frames;
    uint32_t off[FRAMES];
    uint32_t size[FRAMES];
    uint32_t crc[FRAMES];
    us_dma_buf_t pcm;
} s;

static bool decode(const us_dma_buf_t *in, uint32_t off, uint32_t size) {
    return us_snd_mp3_decode(0u, in, off, size, &s.pcm, 0u) == US_OK;
}

static uint32_t crc(void) {
    return us_base_crc32(0u, s.pcm.ptr, US_SND_MP3_PCM_BYTES);
}

// Frames [first, target + CHECKED) decoded after a reset (`reset`), or straight on: whether target .. target +
// CHECKED - 1 decode and equal the reference (a priming frame's own result does not count).
static bool from(uint32_t first, uint32_t target, bool reset) {
    if (reset && us_snd_mp3_reset(0u) != US_OK) {
        return false;
    }
    bool same = true;
    for (uint32_t f = first; f < target + CHECKED; f++) {
        const bool decoded = decode(&s.file, s.off[f], s.size[f]); // a priming frame may lack its bit reservoir
        same = same && (f < target || (decoded && crc() == s.crc[f]));
    }
    return same;
}

static bool load(void) {
    uint32_t bytes = 0;
    if (!hw_file_load("bgm_a.mp3", &s.file, &bytes)) {
        return false;
    }
    uint32_t at = 0;
    for (s.frames = 0; s.frames < FRAMES && at + 4u <= bytes; s.frames++) {
        const uint32_t n = hw_mp3_frame_len((const uint8_t *)s.file.ptr + at);
        if (n == 0u || at + n > bytes) {
            break;
        }
        s.off[s.frames] = at;
        s.size[s.frames] = n;
        at += n;
    }
    return s.frames == FRAMES;
}

static void seek_and_seam(void) {
    hw_stage("reg mp3 reference");
    if (!load()) {
        hw_skip("reg.mp3.seek", "bgm_a.mp3 missing or short beside the EBOOT");
        return;
    }
    bool ok = us_snd_mp3_reset(0u) == US_OK;
    for (uint32_t f = 0; f < FRAMES && ok; f++) {
        ok = decode(&s.file, s.off[f], s.size[f]);
        s.crc[f] = crc();
    }
    hw_put("reg.mp3.reference", ok ? "decoded" : "a frame failed");
    // the precondition: the stream decoded again from its first frame after a reset is the reference
    const bool again = ok && from(0u, 0u, true) && from(0u, CHECKED * 4u, true);
    hw_put("reg.mp3.repeat", again ? "the same frames after a reset" : "differs after a reset");
    // a seek: the decoder reset, PRIMING frames before the target; and the least priming that is exact
    uint32_t exact = 0;
    uint32_t least = 0;
    for (uint32_t i = 0; i < 3u && ok; i++) {
        exact += from(k_seek[i] - PRIMING, k_seek[i], true) ? 1u : 0u;
        uint32_t p = 0;
        while (p <= PRIMING + 2u && !from(k_seek[i] - p, k_seek[i], true)) {
            p++;
        }
        least = p > least ? p : least;
        hw_tick();
    }
    hw_put_u("reg.mp3.seek.least_priming", least);
    hw_put_u("reg.mp3.seek.priming", PRIMING);
    const uint32_t seek_bad = hw_measure("reg.mp3.seek.bad_targets", ok ? 3u - exact : 3u);
    hw_verdict("reg.mp3.seek", seek_bad == 0u,
               "after a reset, the priming frames audio decodes before a seek's target do not make it bit-exact");
    // a loop's seam: on to the loop's end, then back to its start without a reset
    hw_stage("reg mp3 loop seam");
    bool seam = ok && from(0u, LOOP_END - CHECKED + 1u, true);
    seam = seam && from(LOOP_TO - PRIMING, LOOP_TO, false);
    const uint32_t seam_bad = hw_measure("reg.mp3.loop_seam.bad", seam ? 0u : 1u);
    hw_verdict("reg.mp3.loop_seam", seam_bad == 0u,
               "the frames after a loop's jump (priming without a reset) differ from the stream decoded straight");
}

// A mono stream of the package: its first frames decoded, the loudest one's channels compared.
static void mono(void) {
    if (!hw_pkg_need("reg.mp3.mono")) {
        return;
    }
    hw_stage("reg mp3 mono");
    const uint32_t classes[3] = {US_ASSET_CLASS_SE, US_ASSET_CLASS_MUSIC, US_ASSET_CLASS_MOVIE};
    uint32_t id = 0;
    us_asset_stream_t h;
    for (uint32_t c = 0; c < 3u && id == 0u; c++) {
        for (uint32_t i = 0; i < us_pack_count(classes[c]) && id == 0u; i++) {
            const uint32_t a = US_PACK_ID(classes[c], i);
            id = hw_pkg_stream(a, &h) && h.channels == 1u ? a : 0u;
        }
    }
    if (id == 0u) {
        hw_skip("reg.mp3.mono", "the package holds no mono stream");
        return;
    }
    const uint32_t size = hw_pkg_size(id);
    const uint32_t bytes = size - h.data_offset < READ_MAX ? size - h.data_offset : READ_MAX;
    const uint32_t mark = hw_mark();
    const us_dma_buf_t in = hw_take(READ_MAX);
    if (!hw_pkg_read(id, h.data_offset, &in, bytes) || us_snd_mp3_reset(0u) != US_OK) {
        hw_skip("reg.mp3.mono", "its frames could not be read");
        hw_release(mark);
        return;
    }
    uint32_t at = 0;
    uint32_t frames = 0;
    uint32_t errors = 0;
    uint32_t unequal = 0;
    uint64_t loudest = 0;
    for (; frames < MONO_MAX && at + 4u <= bytes; frames++) {
        const uint32_t n = hw_mp3_frame_len((const uint8_t *)in.ptr + at);
        if (n == 0u || at + n > bytes) {
            break;
        }
        errors += decode(&in, at, n) ? 0u : 1u;
        const int16_t *pcm = s.pcm.ptr;
        uint64_t energy = 0;
        uint32_t diff = 0;
        for (uint32_t k = 0; k < US_SND_MP3_SAMPLES; k++) {
            energy += (uint64_t)((int32_t)pcm[2u * k] * pcm[2u * k]);
            diff += pcm[2u * k] != pcm[2u * k + 1u] ? 1u : 0u;
        }
        if (energy > loudest) {
            loudest = energy;
            unequal = diff;
        }
        at += n;
    }
    hw_put_u("reg.mp3.mono.frames", frames);
    hw_put_u("reg.mp3.mono.decode_errors", errors);
    hw_put_u("reg.mp3.mono.loudest_energy_k", (uint32_t)(loudest / 1000u));
    const uint32_t bad = hw_measure("reg.mp3.mono.unequal_samples", loudest == 0u ? US_SND_MP3_SAMPLES : unequal);
    hw_put("reg.mp3.mono.layout", loudest == 0u ? "undecided: every frame silent"
                                                : (bad == 0u ? "stereo, both channels equal" : "not stereo pairs"));
    hw_verdict("reg.mp3.mono", bad == 0u && errors == 0u && frames > 0u,
               "a mono frame does not decode to stereo samples with equal channels (the mixer reads stereo)");
    hw_release(mark);
}

void hw_reg_mp3(void) {
    if (!hw_snd_start()) {
        hw_skip("reg.mp3", "snd init failed (c3.load.snd_init)");
        return;
    }
    if (s.pcm.ptr == NULL) {
        s.pcm = hw_take(US_SND_MP3_PCM_BYTES);
    }
    const uint32_t mark = hw_mark();
    seek_and_seam();
    hw_release(mark);
    mono();
}
