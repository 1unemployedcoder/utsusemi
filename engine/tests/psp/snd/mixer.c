// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: audio.md sections 5, 7 and 8 (the stream ring refilled through the loader, the clip region,
// the backlog replay, suspend and resume), the synthetic package of `utsusemi convert --synthetic` (its music is MP3
// streams, its sound effects and voices short looping ADPCM clips).
// The snd smoke's audio part: the mixer on the firmware's calls with the real io, pack and loader over the synthetic
// package beside the EBOOT, driven on the main thread (a pass of the loader before every grain): a looping stream
// read through its ring's refills and decoded over several passes, then stopped; a clip read into the clip region
// and keyed on, stopped to its end flag; the backlog replay of a voice to its end; and a stream re-seeked after a
// suspend and a resume (us_snd_resume), played on and stopped.
// Each check is written pass or fail, key audio.<check>.

#include "mixer.h"

#include <stdio.h>

#include "audio/audio.h"
#include "base/us_assert.h"
#include "diag/diag.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "io/io.h"
#include "loader/loader.h"
#include "mem/mem.h"
#include "pack/pack.h"
#include "snd/snd.h"
#include "sys/sys.h"

#define SYS_BYTES (256u << 10) // pack's index, the loader's rings and queue, diag's rings

static struct {
    FILE *out;
    int failures;
} a;

static int check(const char *key, int ok) {
    if (a.out != NULL) {
        (void)fprintf(a.out, "audio.%s=%s\n", key, ok ? "pass" : "fail");
        (void)fflush(a.out);
    }
    a.failures += ok ? 0 : 1;
    return ok;
}

static void put(const char *key, long v) {
    if (a.out != NULL) {
        (void)fprintf(a.out, "audio.%s=%ld\n", key, v);
        (void)fflush(a.out);
    }
}

// One grain after the loader has read what it can (its thread's work, on the main thread here).
static void grain(void) {
    for (uint32_t n = 0; n < 64u && us_loader_step(); n++) {
    }
    us_audio_grain();
}

// Runs `n` grains.
static void grains(uint32_t n) {
    for (uint32_t g = 0; g < n; g++) {
        grain();
    }
}

// Runs grains until the channel's plays reach `plays` finished, at most `max`; the grains run.
static uint32_t until_finished(us_audio_family_t f, uint32_t ch, uint32_t plays, uint32_t max) {
    uint32_t g = 0;
    while (g < max && us_audio_finished(f, ch) < plays) {
        grain();
        g++;
    }
    return g;
}

// The first asset of class `cls` whose index entry says it is a clip (meta != 0) or a stream (meta 0).
static uint32_t first_of(uint32_t cls, int clip) {
    for (uint32_t i = 0; i < us_pack_count(cls); i++) {
        us_pack_asset_t pa;
        if (us_pack_locate(US_PACK_ID(cls, i), &pa) == US_OK && (pa.meta != 0u) == (clip != 0)) {
            return US_PACK_ID(cls, i);
        }
    }
    return 0;
}

// Reads clip `id`'s header and blocks into a clip region buffer (boot's synchronous reads: the smoke has no thread).
static int load_clip(uint32_t id, us_audio_clip_t *clip, us_dma_buf_t head) {
    us_pack_asset_t pa;
    us_asset_clip_t h;
    if (us_pack_locate(id, &pa) != US_OK || us_pack_read(&pa, 0, &head, 0, 32) != US_OK) {
        return 0;
    }
    us_asset_clip_read(head.ptr, &h);
    const uint32_t bytes = h.blocks * US_FORMATS_ASSET_CLIP_ADPCM_BLOCK_BYTES;
    if (!us_audio_clip_alloc(bytes, &clip->left)) {
        return 0;
    }
    for (uint32_t at = 0; at < bytes; at += US_IO_CHUNK_BYTES) {
        const uint32_t n = bytes - at < US_IO_CHUNK_BYTES ? bytes - at : US_IO_CHUNK_BYTES;
        if (us_pack_read(&pa, 32u + at, &clip->left, at, n) != US_OK) {
            return 0;
        }
    }
    clip->blocks = h.blocks;
    clip->loop = h.loop_start_block != UINT32_MAX;
    clip->tag = 1;
    return 1;
}

int audio_smoke(FILE *out, const char *dir) {
    a.out = out;
    a.failures = 0;
    void *sys_mem = NULL;
    void *audio_mem = NULL;
    us_mem_arena_t sa;
    us_mem_arena_t aa;
    US_ASSERT(us_sys_mem_alloc(SYS_BYTES, &sys_mem) == US_OK);
    US_ASSERT(us_sys_mem_alloc(US_BUDGET_AUDIO_BYTES, &audio_mem) == US_OK);
    us_mem_arena_init(&sa, sys_mem, SYS_BYTES);
    us_mem_arena_init(&aa, audio_mem, US_BUDGET_AUDIO_BYTES);
    char root[256];
    (void)snprintf(root, sizeof root, "%s/", dir);
    const us_err_t pe = us_pack_init(&sa, root);
    const us_err_t le = pe == US_OK ? us_loader_init(&sa) : pe;
    const us_err_t ae = le == US_OK ? us_audio_init(&aa) : le;
    put("boot_err", (long)ae);
    if (!check("boot", ae == US_OK)) {
        return a.failures;
    }
    us_dma_buf_t head;
    US_ASSERT(us_mem_arena_take_dma(&sa, US_DMA_ALIGN, &head) == US_OK);
    // a looping stream from its header's read through its ring's refills over several passes (each pass's frames a
    // chunk of their own), no underrun, no decode error; stopped, its play finishes
    us_audio_sound_t snd = {.asset = first_of(US_ASSET_CLASS_MUSIC, 0), .stream = true};
    int ok = snd.asset != 0u && us_pack_locate(snd.asset, &snd.mp3.asset) == US_OK;
    if (ok) {
        us_audio_play(US_AUDIO_MUSIC, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
        grains(120);
        us_audio_stop(US_AUDIO_MUSIC, 0, 0);
    }
    const uint32_t g1 = ok ? until_finished(US_AUDIO_MUSIC, 0, 1, 10) : 0u;
    us_audio_stats_t st = us_audio_stats();
    put("stream_refills", (long)st.refills);
    put("stream_underruns", (long)st.underruns);
    put("stream_decode_errors", (long)st.decode_errors);
    put("stream_stop_grains", (long)g1);
    check("stream",
          ok && g1 < 10u && st.refills >= 4u && st.underruns == 0u && st.decode_errors == 0u && st.bad_streams == 0u);
    // a clip of the clip region keyed on, stopped, and its end flag: the play finishes, its buffer read no more
    us_audio_sound_t clip = {.asset = first_of(US_ASSET_CLASS_SE, 1)};
    ok = clip.asset != 0u && load_clip(clip.asset, &clip.clip, head);
    if (ok) {
        us_audio_play(US_AUDIO_SE, 0, &clip, US_AUDIO_LEVEL_FULL, 0, 0);
        grains(8);
        us_audio_stop(US_AUDIO_SE, 0, 20);
    }
    const uint32_t g2 = ok ? until_finished(US_AUDIO_SE, 0, 1, 100) : 0u;
    check("clip", ok && g2 < 100u && !us_audio_clip_readers(1) && us_audio_stats().voice_shortages == 0u);
    // the backlog replay: the voice read into the replay slot (two reads) and played once to its end
    const uint32_t voice = first_of(US_ASSET_CLASS_VOICE, 1);
    const uint32_t refills = us_audio_stats().refills;
    ok = voice != 0u && us_audio_replay(voice) == US_OK;
    const uint32_t g3 = ok ? until_finished(US_AUDIO_VOICE, US_BUDGET_AUDIO_BACKLOG_VOICE_CHANNEL, 1, 200) : 0u;
    put("replay_grains", (long)g3);
    check("replay", ok && g3 < 200u && us_audio_stats().refills == refills + 2u && us_audio_stats().bad_streams == 0u);
    // a stream parked mid-way, the codec contexts and the SAS re-created, re-seeked and played on, then stopped
    const uint32_t before = us_audio_stats().refills;
    if (snd.asset != 0u) {
        us_audio_play(US_AUDIO_MUSIC, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
        grains(8);
        us_audio_suspend();
        grain();
    }
    ok = snd.asset != 0u && us_audio_parked() && us_snd_resume() == US_OK;
    us_audio_resume();
    if (ok) {
        grains(60);
        us_audio_stop(US_AUDIO_MUSIC, 0, 0);
    }
    const uint32_t g4 = ok ? until_finished(US_AUDIO_MUSIC, 0, 2, 10) : 0u;
    st = us_audio_stats();
    put("resume_refills", (long)(st.refills - before));
    check("resume", ok && g4 < 10u && !us_audio_parked() && st.refills > before + 2u && st.decode_errors == 0u &&
                        st.underruns == 0u);
    put("late_grains", (long)st.late_grains);
    put("max_grain_us", (long)st.max_grain_us);
    return a.failures;
}
