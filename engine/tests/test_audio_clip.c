// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module audio, its clips (clip.c, clipmem.c, the clip side of audio.c) over snd's null
// audio and its records (audio_fixture.h): the clip allocator's first fit, a clip's start on its voices (mono,
// stereo, pan, masters), the volume ramps of audio.md section 6 (INV-AUD-6: steps within 1/64 of full scale
// where the time allows, steeper steps and instant changes that keep their time, the ADSR attack of every
// fade-in from silence, the release of a fade-out), a voice's start in the grain after its command (INV-AUD-5),
// the end flags against the computed end (INV-AUD-2), replacement, voice shortage, the readers of a buffer tag, a
// one-shot's start at a block, the loop pool and the replay slot, the clips' suspend and resume (audio.md section
// 8), and misuse.

#include <stdint.h>
#include <string.h>

#include "audio/audio.h"
#include "audio_fixture.h"
#include "us_test.h"
#include "us_test_death.h"

#define FULL_VOL US_SND_VOLUME_MAX
#define GRANULE  US_BUDGET_AUDIO_CLIP_GRANULE_BYTES

// What snd's envelope rate is for a fade of n samples (snd.c: rounded up, so the fade ends within its time).
static uint32_t rate_of(uint32_t n) {
    return n <= 1u ? US_SND_ENVELOPE_MAX : (US_SND_ENVELOPE_MAX - 1u) / n + 1u;
}

// The clip region hands out the lowest free run of granules that holds a buffer; a freed run joins its free
// neighbours; a full region says so.
static void first_fit(void) {
    us_dma_buf_t a;
    us_dma_buf_t b;
    us_dma_buf_t c;
    us_dma_buf_t d;
    us_dma_buf_t e;
    US_TEST_CHECK(us_audio_clip_alloc(100, &a) && a.bytes == 2u * GRANULE && (uintptr_t)a.ptr % GRANULE == 0u);
    US_TEST_CHECK(us_audio_clip_alloc(10u * GRANULE, &b) && (uint8_t *)b.ptr == (uint8_t *)a.ptr + a.bytes);
    US_TEST_CHECK(us_audio_clip_alloc(GRANULE, &c) && (uint8_t *)c.ptr == (uint8_t *)b.ptr + b.bytes);
    us_audio_clip_free(&b);
    US_TEST_CHECK(us_audio_clip_alloc(4u * GRANULE, &d) && d.ptr == b.ptr); // into the hole
    US_TEST_CHECK(us_audio_clip_alloc(7u * GRANULE, &e) && (uint8_t *)e.ptr == (uint8_t *)c.ptr + c.bytes); // past it
    us_audio_clip_free(&a);
    us_audio_clip_free(&d);
    us_dma_buf_t f;
    US_TEST_CHECK(us_audio_clip_alloc(12u * GRANULE, &f) && f.ptr == a.ptr); // a's run and the hole, joined
    const uint32_t used = 12u * GRANULE + c.bytes + e.bytes;
    us_dma_buf_t rest;
    US_TEST_CHECK(us_audio_clip_alloc(US_BUDGET_AUDIO_CLIP_REGION_BYTES - used, &rest));
    us_dma_buf_t none;
    US_TEST_CHECK(!us_audio_clip_alloc(1, &none) && none.ptr == NULL && none.bytes == 0u);
    us_audio_clip_free(&c);
    US_TEST_CHECK(us_audio_clip_alloc(1, &none) && none.ptr == c.ptr);
    US_TEST_CHECK(!us_audio_clip_alloc(US_BUDGET_AUDIO_CLIP_REGION_BYTES + 1u, &none));
}

// INV-AUD-6: a clip without a fade starts at its volume and its envelope at full height at once.
static void starts(void) {
    const us_audio_sound_t m = make_clip(40, false, false);
    us_audio_play(US_AUDIO_SE, 0, &m, US_AUDIO_LEVEL_FULL, 0, 0);
    grain(NULL);
    const us_snd_host_voice_t v = us_snd_host_voice(0);
    US_TEST_CHECK(v.key_ons == 1u && v.adpcm == m.clip.left.ptr && v.bytes == 40u * 16u && !v.loop);
    US_TEST_CHECK(v.left == FULL_VOL && v.right == FULL_VOL && v.attack == US_SND_ENVELOPE_MAX);
    // a stereo clip plays on two voices, left and right, started in the same grain; the pan attenuates the
    // right side; a master scales its family's clips from the next grain
    const us_audio_sound_t st = make_clip(40, true, true);
    us_audio_play(US_AUDIO_SE, 1, &st, US_AUDIO_LEVEL_FULL, 0, -128);
    grain(NULL);
    const us_snd_host_voice_t l = us_snd_host_voice(1);
    const us_snd_host_voice_t r = us_snd_host_voice(2);
    US_TEST_CHECK(l.adpcm == st.clip.left.ptr && r.adpcm == st.clip.right.ptr && l.loop && r.loop);
    US_TEST_CHECK(l.left == FULL_VOL && l.right == 0u && r.left == 0u && r.right == FULL_VOL / 2u);
    us_audio_masters(US_AUDIO_LEVEL_FULL, 128, US_AUDIO_LEVEL_FULL);
    grain(NULL);
    US_TEST_CHECK(us_snd_host_voice(0).left == FULL_VOL / 2u && us_snd_host_voice(2).right == FULL_VOL / 4u);
    // a second play of the looping asset shares its buffer (one loop-pool buffer per asset, ADR-0024)
    us_audio_play(US_AUDIO_MUSIC, 4, &st, 64, 0, 0);
    grain(NULL);
    US_TEST_CHECK(us_snd_host_voice(3).adpcm == st.clip.left.ptr && us_snd_host_voice(3).left == FULL_VOL / 4u);
}

// INV-AUD-6: a fade-in from silence that steps of 1/64 per grain could not finish in its time rises on the
// voices' ADSR attack over its samples, at its volume from the start (ruling W4-R7).
static void fade_in_steep(void) {
    const us_audio_sound_t m = make_clip(4000, false, true);
    us_audio_play(US_AUDIO_MUSIC, 0, &m, US_AUDIO_LEVEL_FULL, 100, 0); // 5 grains: steps of 1/5 > 1/64
    grain(NULL);
    const us_snd_host_voice_t v = us_snd_host_voice(0);
    US_TEST_CHECK(v.attack == rate_of(4410) && v.left == FULL_VOL && v.right == FULL_VOL);
}

// INV-AUD-6: a fade-in from silence whose time would allow steps of 1/64 per grain rises on the voices' ADSR
// attack too, over its samples, at its volume from the start: smooth per sample (Check 3 item 7c: the owner heard
// the attack smoother than the per-grain steps; ruling LR-148).
static void fade_in_slow(void) {
    const us_audio_sound_t m = make_clip(4000, false, true);
    us_audio_play(US_AUDIO_MUSIC, 0, &m, US_AUDIO_LEVEL_FULL, 3000, 0); // 130 grains: steps of 1/130 < 1/64
    grain(NULL);
    const us_snd_host_voice_t v = us_snd_host_voice(0);
    US_TEST_CHECK(v.attack == rate_of(132300) && v.left == FULL_VOL && v.right == FULL_VOL);
    grain(NULL);
    US_TEST_CHECK(us_snd_host_voice(0).left == FULL_VOL); // no per-grain steps on top of the attack
}

// INV-AUD-6: a change steeper than 1/64 per grain steps by its share once per grain and ends on time; an
// instant one applies in the grain that picks it up; a fade-out is the voices' release and holds the volume.
static void steep_and_instant(void) {
    const us_audio_sound_t m = make_clip(4000, false, true);
    us_audio_play(US_AUDIO_MUSIC, 0, &m, US_AUDIO_LEVEL_FULL, 0, 0);
    grain(NULL);
    us_audio_volume(US_AUDIO_MUSIC, 0, 0, 100); // 5 grains
    const uint32_t want[5] = {3276, 2457, 1638, 819, 0};
    bool steps = true;
    for (uint32_t g = 0; g < 5u; g++) {
        grain(NULL);
        steps = steps && us_snd_host_voice(0).left == want[g] && us_snd_host_voice(0).right == want[g];
    }
    US_TEST_CHECK(steps);
    us_audio_volume(US_AUDIO_MUSIC, 0, 64, 0);
    grain(NULL);
    US_TEST_CHECK(us_snd_host_voice(0).left == FULL_VOL / 4u);
    us_audio_stop(US_AUDIO_MUSIC, 0, 500);
    grain(NULL);
    US_TEST_CHECK(us_snd_host_voice(0).key_offs == 1u && us_snd_host_voice(0).release == rate_of(22050));
    us_audio_volume(US_AUDIO_MUSIC, 0, US_AUDIO_LEVEL_FULL, 0); // a fading-out clip keeps its volume
    grain(NULL);
    US_TEST_CHECK(us_snd_host_voice(0).left == FULL_VOL / 4u && us_audio_finished(US_AUDIO_MUSIC, 0) == 0u);
    us_snd_host_set_ended(1u); // the release reached silence
    grain(NULL);
    US_TEST_CHECK(us_audio_finished(US_AUDIO_MUSIC, 0) == 1u && us_audio_stats().end_flag_misses == 0u);
}

// INV-AUD-5: a voice posted before a grain is keyed on in that grain, before the SAS mixes it.
static void voice_latency(void) {
    const us_audio_sound_t m = make_clip(400, false, false);
    us_audio_play(US_AUDIO_VOICE, 0, &m, US_AUDIO_LEVEL_FULL, 0, 0);
    us_snd_host_reset();
    grain(NULL);
    const us_snd_host_record_t *r = us_snd_host_record();
    uint32_t key_on = UINT32_MAX;
    uint32_t mix = UINT32_MAX;
    for (uint32_t i = 0; i < r->calls && i < US_SND_HOST_LOG; i++) {
        key_on = r->log[i] == US_SND_HOST_SAS_KEY_ON && key_on == UINT32_MAX ? i : key_on;
        mix = r->log[i] == US_SND_HOST_SAS_MIX && mix == UINT32_MAX ? i : mix;
    }
    US_TEST_CHECK(key_on < mix && mix != UINT32_MAX && r->log[r->calls - 1u] == US_SND_HOST_SRC_OUTPUT);
}

// INV-AUD-2: a one-shot's end flag within a grain of its computed end is the end; later, a miss is counted;
// either way the voice is free and the play finished.
static void end_flags(void) {
    const us_audio_sound_t m = make_clip(100, false, false); // 2800 samples: its last in its third grain
    us_audio_play(US_AUDIO_SE, 0, &m, US_AUDIO_LEVEL_FULL, 0, 0);
    grain(NULL);
    grain(NULL);
    us_snd_host_set_ended(1u);
    grain(NULL);
    us_snd_host_set_ended(0u);
    US_TEST_CHECK(us_audio_finished(US_AUDIO_SE, 0) == 1u && us_audio_stats().end_flag_misses == 0u);
    us_audio_play(US_AUDIO_SE, 0, &m, US_AUDIO_LEVEL_FULL, 0, 0); // voice 0 again, free now
    for (uint32_t g = 0; g < 5u; g++) {
        grain(NULL);
    }
    US_TEST_CHECK(us_snd_host_voice(0).key_ons == 2u && us_audio_finished(US_AUDIO_SE, 0) == 1u);
    us_snd_host_set_ended(1u);
    grain(NULL);
    us_snd_host_set_ended(0u);
    US_TEST_CHECK(us_audio_finished(US_AUDIO_SE, 0) == 2u && us_audio_stats().end_flag_misses == 1u);
}

// A play replaces its channel's clip at once (its voices keyed off with no release) on other voices; the old
// play finishes when its voices end.
static void replaces(void) {
    const us_audio_sound_t m = make_clip(4000, false, true);
    us_audio_play(US_AUDIO_SE, 2, &m, US_AUDIO_LEVEL_FULL, 0, 0);
    grain(NULL);
    us_audio_play(US_AUDIO_SE, 2, &m, 128, 0, 0);
    grain(NULL);
    US_TEST_CHECK(us_snd_host_voice(0).key_offs == 1u && us_snd_host_voice(0).release == US_SND_ENVELOPE_MAX);
    US_TEST_CHECK(us_snd_host_voice(1).key_ons == 1u && us_snd_host_voice(1).left == FULL_VOL / 2u);
    US_TEST_CHECK(us_audio_finished(US_AUDIO_SE, 2) == 0u);
    us_snd_host_set_ended(1u);
    grain(NULL);
    us_snd_host_set_ended(0u);
    US_TEST_CHECK(us_audio_finished(US_AUDIO_SE, 2) == 1u);
    us_audio_stop_all();
    grain(NULL);
    US_TEST_CHECK(us_snd_host_voice(1).key_offs == 1u);
}

// With every voice busy a clip does not play, counted, and its play is finished at once.
static void shortage(void) {
    const us_audio_sound_t st = make_clip(40, true, true);
    for (uint32_t c = 0; c < US_LIMIT_MUSIC_CHANNELS; c++) {
        us_audio_play(US_AUDIO_MUSIC, c, &st, US_AUDIO_LEVEL_FULL, 0, 0);
    }
    for (uint32_t c = 0; c < 4u; c++) {
        us_audio_play(US_AUDIO_SE, c, &st, US_AUDIO_LEVEL_FULL, 0, 0);
    }
    grain(NULL);
    US_TEST_CHECK(us_audio_stats().voice_shortages == 0u);
    us_audio_play(US_AUDIO_SE, 4, &st, US_AUDIO_LEVEL_FULL, 0, 0);
    grain(NULL);
    US_TEST_CHECK(us_audio_stats().voice_shortages == 1u && us_audio_finished(US_AUDIO_SE, 4) == 1u);
}

// A clip's buffer tag counts the plays that may read it: posted and not taken by the thread yet, or with a voice
// that has not ended; a play that finds no voice reads nothing (us_audio_clip_readers, audio.md section 5: a buffer
// is given back only once nothing reads it).
static void readers(void) {
    us_audio_sound_t m = make_clip(100, true, false);
    m.clip.tag = 7;
    US_TEST_CHECK(!us_audio_clip_readers(7));
    us_audio_play(US_AUDIO_VOICE, 0, &m, US_AUDIO_LEVEL_FULL, 0, 0);
    US_TEST_CHECK(us_audio_clip_readers(7)); // posted, not taken
    grain(NULL);
    US_TEST_CHECK(us_audio_clip_readers(7) && !us_audio_clip_readers(8)); // two voices read it
    us_snd_host_set_ended(1u);                                            // the left voice ends first
    grain(NULL);
    US_TEST_CHECK(us_audio_clip_readers(7));
    us_snd_host_set_ended(3u);
    grain(NULL);
    us_snd_host_set_ended(0u);
    US_TEST_CHECK(!us_audio_clip_readers(7) && us_audio_finished(US_AUDIO_VOICE, 0) == 1u);
    const us_audio_sound_t o = make_clip(4, true, true); // no voice free (16 stereo loops): the play reads nothing
    for (uint32_t c = 0; c < US_BUDGET_SND_SAS_VOICES / 2u; c++) {
        us_audio_play(c < 12u ? US_AUDIO_MUSIC : US_AUDIO_SE, c < 12u ? c : c - 12u, &o, 1, 0, 0);
    }
    grain(NULL);
    us_audio_play(US_AUDIO_VOICE, 0, &m, US_AUDIO_LEVEL_FULL, 0, 0);
    grain(NULL);
    US_TEST_CHECK(!us_audio_clip_readers(7) && us_audio_stats().voice_shortages >= 1u);
}

// A one-shot started at a block plays from the granule at or before it; a looping clip starts at its first block.
static void start_blocks(void) {
    us_audio_sound_t m = make_clip(100, false, false);
    m.clip.start_block = 10; // granules hold 4 blocks: block 8
    us_audio_play(US_AUDIO_SE, 0, &m, US_AUDIO_LEVEL_FULL, 0, 0);
    grain(NULL);
    US_TEST_CHECK(us_snd_host_voice(0).adpcm == (uint8_t *)m.clip.left.ptr + (size_t)8u * 16u);
    US_TEST_CHECK(us_snd_host_voice(0).bytes == 92u * 16u);
    us_audio_sound_t l = make_clip(100, false, true);
    l.clip.start_block = 10;
    us_audio_play(US_AUDIO_SE, 1, &l, US_AUDIO_LEVEL_FULL, 0, 0);
    grain(NULL);
    US_TEST_CHECK(us_snd_host_voice(1).adpcm == l.clip.left.ptr && us_snd_host_voice(1).bytes == 100u * 16u);
}

// The loop pool is a first fit of its own beside the clip region; the replay slot is a buffer of its own, of the
// longest voice's blocks (audio.md section 5).
static void loop_pool_and_replay(void) {
    us_dma_buf_t a;
    us_dma_buf_t b;
    us_dma_buf_t c;
    US_TEST_CHECK(us_audio_loop_alloc(US_BUDGET_AUDIO_LOOP_POOL_BYTES / 2u, &a));
    US_TEST_CHECK(us_audio_loop_alloc(US_BUDGET_AUDIO_LOOP_POOL_BYTES / 2u, &b) && !us_audio_loop_alloc(1, &c));
    us_audio_loop_free(&a);
    US_TEST_CHECK(us_audio_loop_alloc(GRANULE, &c) && c.ptr == a.ptr);
    us_dma_buf_t clip;
    US_TEST_CHECK(us_audio_clip_alloc(GRANULE, &clip)); // the clip region is untouched by the pool
    const us_dma_buf_t r = us_audio_replay_slot();
    US_TEST_CHECK(r.bytes == US_BUDGET_AUDIO_REPLAY_SLOT_BYTES && (uintptr_t)r.ptr % GRANULE == 0u);
    const uintptr_t lo = (uintptr_t)r.ptr;
    const uintptr_t hi = lo + r.bytes;
    US_TEST_CHECK((uintptr_t)clip.ptr + clip.bytes <= lo || (uintptr_t)clip.ptr >= hi);
    US_TEST_CHECK((uintptr_t)a.ptr + (uintptr_t)2u * a.bytes <= lo || (uintptr_t)a.ptr >= hi);
}

// Suspend and resume (audio.md section 8): a one-shot playing is keyed on again after the SAS's re-init at its
// block (a granule at or before it), a looping clip from its first block, and a clip fading out is let go: its
// play finishes and its tag reads nothing.
static void clips_resume(void) {
    us_audio_sound_t m = make_clip(4000, false, false);
    us_audio_sound_t l = make_clip(400, false, true);
    us_audio_sound_t f = make_clip(4000, false, true);
    f.clip.tag = 3;
    us_audio_play(US_AUDIO_VOICE, 0, &m, US_AUDIO_LEVEL_FULL, 0, 0);
    us_audio_play(US_AUDIO_MUSIC, 0, &l, US_AUDIO_LEVEL_FULL, 0, 0);
    us_audio_play(US_AUDIO_SE, 0, &f, US_AUDIO_LEVEL_FULL, 0, 0);
    for (uint32_t g = 0; g < 10u; g++) {
        grain(NULL);
    }
    us_audio_stop(US_AUDIO_SE, 0, 1000);
    grain(NULL);
    us_audio_suspend();
    grain(NULL);
    US_TEST_CHECK(us_audio_parked() && us_snd_resume() == US_OK);
    us_audio_resume();
    grain(NULL);
    // re-keyed on the re-initialised SAS (the host's voice records start again) in channel order: music 0's loop on
    // voice 0 from its first block, voice 0's one-shot on voice 1 (11 grains of 1024 samples are 402 blocks of 28:
    // from the granule at block 400); the fade-out on no voice
    const uint8_t *at400 = (const uint8_t *)m.clip.left.ptr + (size_t)400u * 16u;
    US_TEST_CHECK(us_snd_host_voice(0).key_ons == 1u && us_snd_host_voice(0).adpcm == l.clip.left.ptr);
    US_TEST_CHECK(us_snd_host_voice(1).key_ons == 1u && us_snd_host_voice(1).adpcm == at400);
    US_TEST_CHECK(us_snd_host_voice(2).key_ons == 0u);
    US_TEST_CHECK(us_audio_finished(US_AUDIO_SE, 0) == 1u && !us_audio_clip_readers(3));
    US_TEST_CHECK(us_audio_finished(US_AUDIO_VOICE, 0) == 0u && us_audio_finished(US_AUDIO_MUSIC, 0) == 0u);
}

// The backlog's replay (ruling LR-28): the voice is read into the replay slot and played on the backlog voice
// channel, replacing the line's voice there once its voice has ended; a second replay replaces the first; an id that
// is not a voice clip is refused.
static void replay(void) {
    const uint32_t a = make_voice(500);
    const uint32_t b = make_voice(200);
    fx_boot();
    const us_audio_sound_t line = make_clip(4000, false, false);
    us_audio_play(US_AUDIO_VOICE, US_BUDGET_AUDIO_BACKLOG_VOICE_CHANNEL, &line, US_AUDIO_LEVEL_FULL, 0, 0);
    grain(NULL);
    US_TEST_CHECK(us_audio_replay(US_PACK_ID(US_ASSET_CLASS_VOICE, a)) == US_OK);
    for (uint32_t g = 0; g < 4u; g++) { // the line's voice is keyed off, its end flag not come: nothing is read yet
        grain(NULL);
    }
    US_TEST_CHECK(us_snd_host_voice(0).key_offs == 1u && us_audio_finished(US_AUDIO_VOICE, 0) == 0u);
    US_TEST_CHECK(us_snd_host_voice(1).key_ons == 0u && us_audio_stats().refills == 0u);
    us_snd_host_set_ended(1u); // its end flag: the slot is free to read into
    grain(NULL);
    us_snd_host_set_ended(0u);
    for (uint32_t g = 0; g < 3u; g++) { // the header's read, the blocks' read, the play
        grain(NULL);
    }
    const us_dma_buf_t slot = us_audio_replay_slot();
    const us_snd_host_voice_t v = us_snd_host_voice(0);
    bool same = v.adpcm == slot.ptr && v.bytes == 500u * 16u && v.key_ons == 2u;
    for (uint32_t i = 0; same && i < v.bytes; i++) {
        same = ((const uint8_t *)slot.ptr)[i] == voice_byte(a, i);
    }
    US_TEST_CHECK(same && us_audio_finished(US_AUDIO_VOICE, 0) == 1u);
    US_TEST_CHECK(us_audio_replay(US_PACK_ID(US_ASSET_CLASS_VOICE, b)) == US_OK);
    grain(NULL);
    us_snd_host_set_ended(1u);
    grain(NULL);
    us_snd_host_set_ended(0u);
    for (uint32_t g = 0; g < 3u; g++) {
        grain(NULL);
    }
    US_TEST_CHECK(us_snd_host_voice(0).bytes == 200u * 16u && ((const uint8_t *)slot.ptr)[7] == voice_byte(b, 7));
    US_TEST_CHECK(us_audio_replay(US_PACK_ID(US_ASSET_CLASS_MUSIC, 0)) == US_E_PACK_ASSET);
    US_TEST_CHECK(us_audio_replay(US_PACK_ID(US_ASSET_CLASS_VOICE, 9)) == US_E_PACK_ASSET);
}

// Whether the backlog's replay asked last still sounds or is read (us_audio_replay_sounding: the backlog view starts
// an entry's next voice once it has ended, the original's 250 ms after, census 3bff02683e192e35:100-116): from the ask
// through its reads and its play until its voice's end flag; a replay replaced sounds on as the new one; one whose
// voice cannot be read ends at once; a play of the channel's own (a line's voice) stops it and ends it (the next
// test).
static void replay_sounding(void) {
    const uint32_t a = make_voice(300);
    const uint32_t b = make_voice(200);
    fx_boot();
    US_TEST_CHECK(!us_audio_replay_sounding());
    US_TEST_CHECK(us_audio_replay(US_PACK_ID(US_ASSET_CLASS_VOICE, a)) == US_OK);
    US_TEST_CHECK(us_audio_replay_sounding() && "asked: read and played from now");
    for (uint32_t g = 0; g < 4u; g++) { // the header's read, the blocks' read, the play
        grain(NULL);
    }
    US_TEST_CHECK(us_snd_host_voice(0).adpcm == us_audio_replay_slot().ptr && us_snd_host_voice(0).bytes == 300u * 16u);
    US_TEST_CHECK(us_audio_replay_sounding() && "its voice plays");
    us_snd_host_set_ended(1u); // its voice's end flag
    grain(NULL);
    us_snd_host_set_ended(0u);
    US_TEST_CHECK(!us_audio_replay_sounding() && "its voice has ended");
    // a replay replaced while it plays: the new one sounds until its own end
    US_TEST_CHECK(us_audio_replay(US_PACK_ID(US_ASSET_CLASS_VOICE, a)) == US_OK);
    for (uint32_t g = 0; g < 4u; g++) {
        grain(NULL);
    }
    US_TEST_CHECK(us_audio_replay(US_PACK_ID(US_ASSET_CLASS_VOICE, b)) == US_OK);
    grain(NULL);
    us_snd_host_set_ended(1u); // the replaced one's end flag (keyed off)
    grain(NULL);
    us_snd_host_set_ended(0u);
    US_TEST_CHECK(us_audio_replay_sounding() && "the replaced replay's end is not the new one's");
    for (uint32_t g = 0; g < 3u; g++) {
        grain(NULL);
    }
    US_TEST_CHECK(us_snd_host_voice(0).bytes == 200u * 16u && us_audio_replay_sounding());
}

// ... and the line's voice played on the channel stops it, its end flag ending the replay; a replay whose voice cannot
// be read ends without a play; a refused id asks nothing.
static void replay_sounding_ends(void) {
    const uint32_t b = make_voice(200);
    const uint32_t c = make_voice(10);
    put32((uint8_t *)(uintptr_t)s_fx.voice[c].bytes + 4, 1000); // its header claims more blocks than it holds
    fx_boot();
    US_TEST_CHECK(us_audio_replay(US_PACK_ID(US_ASSET_CLASS_VOICE, b)) == US_OK);
    for (uint32_t g = 0; g < 4u; g++) {
        grain(NULL);
    }
    US_TEST_CHECK(us_snd_host_voice(0).bytes == 200u * 16u && us_audio_replay_sounding());
    const us_audio_sound_t line = make_clip(40, false, false);
    us_audio_play(US_AUDIO_VOICE, US_BUDGET_AUDIO_BACKLOG_VOICE_CHANNEL, &line, US_AUDIO_LEVEL_FULL, 0, 0);
    grain(NULL);
    us_snd_host_set_ended(1u);
    grain(NULL);
    us_snd_host_set_ended(0u);
    US_TEST_CHECK(!us_audio_replay_sounding() && "stopped by the channel's own play");
    // a voice whose blocks the replay cannot read: it ends without a play (once the line's voice it stopped has ended)
    US_TEST_CHECK(us_audio_replay(US_PACK_ID(US_ASSET_CLASS_VOICE, c)) == US_OK);
    grain(NULL);
    us_snd_host_set_ended(UINT32_MAX);
    grain(NULL);
    us_snd_host_set_ended(0u);
    US_TEST_CHECK(us_audio_replay_sounding());
    for (uint32_t g = 0; g < 3u; g++) {
        grain(NULL);
    }
    US_TEST_CHECK(!us_audio_replay_sounding() && "a voice it cannot read ends it");
    // a refused id asks nothing
    US_TEST_CHECK(us_audio_replay(US_PACK_ID(US_ASSET_CLASS_VOICE, 9)) == US_E_PACK_ASSET &&
                  !us_audio_replay_sounding());
}

// The backlog view closing stops its replay (the original stops its voices as its view closes, census
// 3bff02683e192e35:217): one still being read never plays, one playing falls silent at once; with none sounding it
// asks nothing.
static void replay_stop(void) {
    const uint32_t a = make_voice(300);
    fx_boot();
    us_audio_replay_stop(); // none: nothing asked
    US_TEST_CHECK(us_audio_replay(US_PACK_ID(US_ASSET_CLASS_VOICE, a)) == US_OK);
    grain(NULL); // its header's read
    us_audio_replay_stop();
    for (uint32_t g = 0; g < 4u; g++) {
        grain(NULL);
    }
    US_TEST_CHECK(us_snd_host_voice(0).key_ons == 0u && !us_audio_replay_sounding() && "stopped while read: no play");
    US_TEST_CHECK(us_audio_replay(US_PACK_ID(US_ASSET_CLASS_VOICE, a)) == US_OK);
    for (uint32_t g = 0; g < 4u; g++) {
        grain(NULL);
    }
    US_TEST_CHECK(us_snd_host_voice(0).key_ons == 1u && us_audio_replay_sounding());
    us_audio_replay_stop();
    grain(NULL);
    US_TEST_CHECK(us_snd_host_voice(0).key_offs == 1u && !us_audio_replay_sounding() && "stopped while it plays");
}

// Starts replay `a` (a voice of many chunks) and runs until its blocks' read is posted, then holds the loader: the
// read stays queued.
static void replay_with_blocks_queued(uint32_t a) {
    US_TEST_CHECK(us_audio_replay(US_PACK_ID(US_ASSET_CLASS_VOICE, a)) == US_OK);
    grain(NULL); // its header's read
    grain(NULL); // ... landed: its blocks' read posted
    s_fx.pump_steps = 0;
}

// Whether the replay slot past `from` is as boot left it (zero): no read of an older replay landed there.
static bool slot_untouched(uint32_t from, uint32_t to) {
    const uint8_t *p = us_audio_replay_slot().ptr;
    bool zero = true;
    for (uint32_t i = from; i < to; i++) {
        zero = zero && p[i] == 0u;
    }
    return zero;
}

// A replay replaced while the old one's blocks are still queued: the old read is cancelled, never read into the
// slot, and the new replay plays.
static void replay_cancels_the_old_read(void) {
    const uint32_t a = make_voice(20000);
    const uint32_t b = make_voice(200);
    fx_boot();
    replay_with_blocks_queued(a);
    US_TEST_CHECK(us_audio_replay(US_PACK_ID(US_ASSET_CLASS_VOICE, b)) == US_OK);
    grain(NULL);
    s_fx.pump_steps = UINT32_MAX;
    for (uint32_t g = 0; g < 6u; g++) {
        grain(NULL);
    }
    US_TEST_CHECK(us_snd_host_voice(0).adpcm == us_audio_replay_slot().ptr && us_snd_host_voice(0).bytes == 200u * 16u);
    US_TEST_CHECK(slot_untouched(200u * 16u, 20000u * 16u)); // the old replay's blocks were never read
}

// ... and when the loader's audio ring is full as the new replay begins: the old read's cancel waits for room and is
// posted then, before the loader reaches that read (stream-class reads fill the ring and go first).
static void replay_cancel_waits_for_room(void) {
    const uint32_t a = make_voice(20000);
    const uint32_t b = make_voice(200);
    fx_boot();
    replay_with_blocks_queued(a);
    us_dma_buf_t dst = {NULL, 0};
    US_TEST_CHECK(us_mem_arena_take_dma(&s_fx.bufs, US_DMA_ALIGN, &dst) == US_OK);
    uint32_t landed = 0;
    us_loader_req_t r = {0};
    US_TEST_CHECK(us_pack_locate(US_PACK_ID(US_ASSET_CLASS_VOICE, b), &r.asset) == US_OK);
    r.bytes = 32;
    r.dst = dst;
    r.head = 32;
    r.cls = US_LOADER_STREAM;
    r.tag = 0x5EEDu;
    r.reply.landed = &landed;
    uint32_t filled = 0;
    while (us_loader_submit_audio(&r)) {
        filled++;
    }
    US_TEST_CHECK(filled > 0u);
    US_TEST_CHECK(us_audio_replay(US_PACK_ID(US_ASSET_CLASS_VOICE, b)) == US_OK);
    grain(NULL);         // the old replay's cancel finds the ring full
    s_fx.pump_steps = 1; // one loader step: the ring drained, one stream-class read read
    grain(NULL);
    s_fx.pump_steps = UINT32_MAX;
    for (uint32_t g = 0; g < 6u; g++) {
        grain(NULL);
    }
    US_TEST_CHECK(landed == filled);
    US_TEST_CHECK(us_snd_host_voice(0).adpcm == us_audio_replay_slot().ptr && us_snd_host_voice(0).bytes == 200u * 16u);
    US_TEST_CHECK(slot_untouched(200u * 16u, 20000u * 16u)); // the old replay's blocks were never read
}

// ---- misuse ----------------------------------------------------------------------------------------

static void free_twice(void) {
    us_dma_buf_t b;
    (void)us_audio_clip_alloc(GRANULE, &b);
    us_audio_clip_free(&b);
    us_audio_clip_free(&b);
}

static void free_foreign(void) {
    const us_dma_buf_t b = {s_fx.region, GRANULE};
    us_audio_clip_free(&b);
}

static void alloc_nothing(void) {
    us_dma_buf_t b;
    (void)us_audio_clip_alloc(0, &b);
}

static void misuse(void) {
    void (*const cases[])(void) = {free_twice, free_foreign, alloc_nothing};
    for (uint32_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        const us_test_death_t d = us_test_death(cases[i], true, false);
        US_TEST_CHECK(d.hook_calls == 1 && d.err == US_E_ASSERT && !d.returned && strcmp(d.file, "clipmem.c") == 0);
    }
}

int main(void) {
    isolated(first_fit);
    isolated(starts);
    isolated(fade_in_steep);
    isolated(fade_in_slow);
    isolated(steep_and_instant);
    isolated(voice_latency);
    isolated(end_flags);
    isolated(replaces);
    isolated(shortage);
    isolated(readers);
    isolated(start_blocks);
    isolated(loop_pool_and_replay);
    isolated(clips_resume);
    isolated(replay);
    isolated(replay_sounding);
    isolated(replay_sounding_ends);
    isolated(replay_stop);
    isolated(replay_cancels_the_old_read);
    isolated(replay_cancel_waits_for_room);
    isolated(misuse);
    return us_test_result("test_audio_clip");
}
