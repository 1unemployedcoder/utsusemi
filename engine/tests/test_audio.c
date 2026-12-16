// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module audio, its streams and its grain (audio.c, stream.c) over snd's null audio with a
// model of the MP3 decoder and synthetic streams read through the real loader (audio_fixture.h): the header's
// read, the ring's refills in the plan's order with the dry-ring deadline (INV-TIME-2), sample-exact starts, ends,
// loops and positions (INV-AUD-1), per-sample gain ramps, pan and masters, the degrade rule (INV-AUD-3), underruns
// and their diag count, the recovery from decode errors, a header the mixer cannot use, suspend and resume
// (audio.md section 8), the audio clock, late grains (INV-TIME-5), the thread body, and the misuse that stops the
// program. The clips are test_audio_clip.c's.

#include <stdint.h>
#include <string.h>

#include "audio/audio.h"
#include "audio_fixture.h"
#include "diag/diag.h"
#include "us_test.h"
#include "us_test_death.h"

#define OUT_GRAINS 1400u
#define SETTLE     2u // grains from a play to its first sample: its header's read, then its chunks' (instant reads)

static int16_t s_out[OUT_GRAINS * GRAIN];

// The left channel of `grains` grains into s_out from grain `from`.
static void run_at(uint32_t from, uint32_t grains) {
    for (uint32_t g = from; g < from + grains && g < OUT_GRAINS; g++) {
        grain(s_out + (size_t)g * GRAIN);
    }
}

static void run(uint32_t grains) {
    run_at(0, grains);
}

// Plays `snd` and runs the grains before its first sample, which must be silent.
static void start(us_audio_family_t family, uint32_t ch, const us_audio_sound_t *snd, uint32_t level, uint32_t fade,
                  int32_t pan) {
    us_audio_play(family, ch, snd, level, fade, pan);
    run(SETTLE);
    bool silent = true;
    for (uint32_t i = 0; i < SETTLE * GRAIN; i++) {
        silent = silent && s_out[i] == 0;
    }
    US_TEST_CHECK(silent);
}

// The stream's sample the output's j-th is, from `from`: from .. loop_end - 1, then loop_start .. loop_end - 1 over
// and over (no loop: from .. total - 1, then silence).
static int16_t want_at(uint32_t j, uint32_t from, uint32_t total, uint32_t loop_start, uint32_t loop_end) {
    const uint32_t at = from + j;
    if (loop_start == UINT32_MAX) {
        return at < total ? sample_value(at) : 0;
    }
    return sample_value(at < loop_end ? at : loop_start + (at - loop_end) % (loop_end - loop_start));
}

// Whether s_out[0 .. n) is the stream from sample `from` (want_at); the first sample that is not, or n.
static uint32_t first_wrong_from(uint32_t n, uint32_t from, uint32_t total, uint32_t loop_start, uint32_t loop_end) {
    for (uint32_t j = 0; j < n; j++) {
        const int16_t want = want_at(j, from, total, loop_start, loop_end);
        if (s_out[j] != want) {
            (void)printf("sample %u: %d, want %d\n", j, s_out[j], want);
            return j;
        }
    }
    return n;
}

static uint32_t first_wrong(uint32_t n, uint32_t total, uint32_t loop_start, uint32_t loop_end) {
    return first_wrong_from(n, 0, total, loop_start, loop_end);
}

// INV-AUD-1, INV-TIME-2: a looping stream of several chunks plays loop_start .. loop_end - 1 then loop_start,
// sample-exact, pass after pass, through refills of the ring in the plan's order (after the loop's end the next read
// starts at the re-entry frame), with the decoder's priming frames (garbage in the model) dropped at every jump.
static void loop_far(void) {
    const uint32_t total = 600000;
    const uint32_t ls = 100000;
    const uint32_t le = 500000;
    const uint32_t a = make_stream((total + 1105u) / SPF + 2u, total, ls, le);
    fx_boot();
    const us_audio_sound_t snd = stream_sound(a, 0);
    start(US_AUDIO_MUSIC, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
    run(OUT_GRAINS);
    US_TEST_CHECK(first_wrong(OUT_GRAINS * GRAIN, total, ls, le) == OUT_GRAINS * GRAIN);
    US_TEST_CHECK(s_fx.size_errors == 0u);
    US_TEST_CHECK(us_audio_stats().underruns == 0u && us_audio_stats().decode_errors == 0u);
    US_TEST_CHECK(us_audio_stats().refills > 8u); // the header, then the ring refilled chunk by chunk
}

// INV-AUD-1: a loop whose start lies in the first frames re-enters at frame 0, with fewer priming frames.
static void loop_near(void) {
    const uint32_t a = make_stream(13, 12000, 100, 9000);
    fx_boot();
    const us_audio_sound_t snd = stream_sound(a, 0);
    start(US_AUDIO_MUSIC, 2, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
    run(80);
    US_TEST_CHECK(first_wrong(80u * GRAIN, 12000, 100, 9000) == 80u * GRAIN);
}

// INV-AUD-1: a loop over the whole stream (from its first sample, as a track looped whole) re-enters at frame 0, whose
// decoded samples are nearly all the decoder's delay: the pieces at the jump still fill every grain, no underrun.
static void loop_whole(void) {
    const uint32_t total = 22050; // 0.5 s, the synthetic package's streams
    const uint32_t a = make_stream((total + 1105u) / SPF + 2u, total, 0, total);
    fx_boot();
    const us_audio_sound_t snd = stream_sound(a, 0);
    start(US_AUDIO_MUSIC, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
    run(200);
    US_TEST_CHECK(first_wrong(200u * GRAIN, total, 0, total) == 200u * GRAIN);
    US_TEST_CHECK(us_audio_stats().underruns == 0u);
}

// INV-AUD-1: a stream that does not loop plays its samples once from the first, then silence; its play is
// finished in the grain that mixes its last sample, and its decoder is free for another stream.
static void plays_once(void) {
    const uint32_t a = make_stream(7, 5000, UINT32_MAX, 0);
    fx_boot();
    const us_audio_sound_t snd = stream_sound(a, 0);
    start(US_AUDIO_MUSIC, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
    run(4);
    US_TEST_CHECK(us_audio_finished(US_AUDIO_MUSIC, 0) == 0u);
    run_at(4, 1);
    US_TEST_CHECK(us_audio_finished(US_AUDIO_MUSIC, 0) == 1u);
    run_at(5, 1);
    US_TEST_CHECK(first_wrong(6u * GRAIN, 5000, UINT32_MAX, 0) == 6u * GRAIN);
}

// INV-AUD-1: a stream started at a sample (a load's position): from there, sample-exact, though the PSP's decoder
// refuses its priming frames after the start's reset (their bit reservoir lies before them: no error, they are
// dropped); a looping stream's position past its loop's end is taken into the loop; one past the end of a stream
// that does not loop plays nothing.
static void positions(void) {
    const uint32_t a = make_stream(40, 40000, 5000, 20000);
    const uint32_t b = make_stream(10, 9000, UINT32_MAX, 0);
    fx_boot();
    us_audio_sound_t snd = stream_sound(a, 7777);
    start(US_AUDIO_MUSIC, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
    run(30);
    US_TEST_CHECK(first_wrong_from(30u * GRAIN, 7777, 40000, 5000, 20000) == 30u * GRAIN);
    US_TEST_CHECK(s_fx.cold == US_BUDGET_AUDIO_MP3_PRIMING_FRAMES && us_audio_stats().decode_errors == 0u);
    snd = stream_sound(a, 20000 + 15000 * 3 + 123); // three loop passes and 123 samples past the loop's end
    start(US_AUDIO_MUSIC, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
    run(30);
    US_TEST_CHECK(first_wrong_from(30u * GRAIN, 5123, 40000, 5000, 20000) == 30u * GRAIN);
    us_audio_stop(US_AUDIO_MUSIC, 0, 0);
    snd = stream_sound(b, 9000);
    us_audio_play(US_AUDIO_SE, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
    run(3);
    US_TEST_CHECK(us_audio_finished(US_AUDIO_SE, 0) == 1u && s_out[(size_t)2u * GRAIN] == 0);
}

// INV-AUD-1: Check 3 item 7(b)'s loop seam: a looping stream started 3 s before its loop's end plays on, sample-exact,
// across the jump back to its loop's start (no decoder reset there, so nothing is refused at the jump), with no
// decode error; the PSP's decoder refused the start's priming frames only (on the PSP the stream was silent: run 4's
// c3.load.audio.decode_errors=2, the two refusals taken for a decode error and a second one).
static void seam_after_seek(void) {
    const uint32_t total = 300000;
    const uint32_t ls = 50000;
    const uint32_t le = 250000;
    const uint32_t a = make_stream((total + 1105u) / SPF + 2u, total, ls, le);
    fx_boot();
    const uint32_t from = le - 3u * US_BUDGET_AUDIO_MIX_RATE_HZ;
    const us_audio_sound_t snd = stream_sound(a, from);
    start(US_AUDIO_MUSIC, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
    run(OUT_GRAINS);
    US_TEST_CHECK(first_wrong_from(OUT_GRAINS * GRAIN, from, total, ls, le) == OUT_GRAINS * GRAIN);
    US_TEST_CHECK(s_fx.cold == US_BUDGET_AUDIO_MP3_PRIMING_FRAMES && us_audio_stats().decode_errors == 0u);
    US_TEST_CHECK(us_audio_stats().underruns == 0u && us_audio_finished(US_AUDIO_MUSIC, 0) == 0u);
}

// A movie's track (record 244) is a stream like the others: started at the sample its movie's clock gives, it plays
// sample-exact far past its first chunk through the ring's refills, no underrun.
static void movie_track(void) {
    const uint32_t total = 600u * SPF - 2000u; // four chunks and more
    const uint32_t a = make_stream(600, total, UINT32_MAX, 0);
    fx_boot();
    const uint32_t from = 3u * SPF + 77u;
    const us_audio_sound_t snd = stream_sound(a, from);
    start(US_AUDIO_MOVIE, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
    run(500); // 500 grains: about three chunks of frames
    US_TEST_CHECK(first_wrong_from(500u * GRAIN, from, total, UINT32_MAX, 0) == 500u * GRAIN);
    US_TEST_CHECK(us_audio_stats().underruns == 0u && us_audio_stats().refills >= 4u);
}

// The clock sample a play's start sample sounded at (us_audio_sounded, ruling LR-42): a stream's is the first
// sample of the grain that mixes its start sample, however late its reads land (here held back five grains), and a
// resume's re-seek does not move it; a clip's is its key-on grain's; a later play that sounds supersedes it.
static void sounded(void) {
    const uint32_t a = make_stream(200, 200u * SPF - 2000u, UINT32_MAX, 0);
    const uint32_t b = make_stream(20, 20u * SPF - 2000u, UINT32_MAX, 0);
    fx_boot();
    const uint32_t from = 5u * SPF + 300u;
    us_audio_sound_t snd = stream_sound(a, from);
    s_fx.pump_steps = 0; // the loader reads nothing: the header and the first chunk land late
    us_audio_play(US_AUDIO_MOVIE, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
    run(5);
    US_TEST_CHECK(us_audio_sounded(US_AUDIO_MOVIE, 0, 1) == UINT64_MAX);
    US_TEST_CHECK(us_audio_sounded(US_AUDIO_MOVIE, 0, 0) == UINT64_MAX);
    s_fx.pump_steps = UINT32_MAX;
    uint32_t g = 5; // the grain that sounded it
    for (; g < 20u && us_audio_sounded(US_AUDIO_MOVIE, 0, 1) == UINT64_MAX; g++) {
        run_at(g, 1);
    }
    g--;
    US_TEST_CHECK(g > 5u && s_out[(size_t)(g - 1u) * GRAIN] == 0 && s_out[(size_t)g * GRAIN] == sample_value(from));
    US_TEST_CHECK(us_audio_sounded(US_AUDIO_MOVIE, 0, 1) == (uint64_t)g * GRAIN);
    US_TEST_CHECK(us_audio_sounded(US_AUDIO_MOVIE, 0, 2) == UINT64_MAX);
    us_audio_suspend();
    grain(NULL);
    US_TEST_CHECK(us_audio_parked() && us_snd_resume() == US_OK);
    us_audio_resume();
    run_at(20, 5); // re-seeked and sounding again: the start stays where it sounded
    US_TEST_CHECK(s_out[(size_t)24u * GRAIN] != 0 && us_audio_sounded(US_AUDIO_MOVIE, 0, 1) == (uint64_t)g * GRAIN);
    snd = stream_sound(b, 0);
    us_audio_play(US_AUDIO_MOVIE, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
    run_at(25, 1);
    US_TEST_CHECK(us_audio_sounded(US_AUDIO_MOVIE, 0, 1) == (uint64_t)g * GRAIN); // play 2 has not sounded yet
    run_at(26, 4);
    const uint64_t second = us_audio_sounded(US_AUDIO_MOVIE, 0, 2);
    US_TEST_CHECK(second != UINT64_MAX && second > (uint64_t)g * GRAIN);
    US_TEST_CHECK(us_audio_sounded(US_AUDIO_MOVIE, 0, 1) == UINT64_MAX);
    const us_audio_sound_t clip = make_clip(64, false, false);
    const uint64_t before = us_audio_clock_samples();
    us_audio_play(US_AUDIO_SE, 1, &clip, US_AUDIO_LEVEL_FULL, 0, 0);
    US_TEST_CHECK(us_audio_sounded(US_AUDIO_SE, 1, 1) == UINT64_MAX);
    run_at(30, 1);
    US_TEST_CHECK(us_audio_sounded(US_AUDIO_SE, 1, 1) == before); // keyed on in the grain that took the command
}

// A stream's level ramps per sample from its first sample: a fade-in from silence (held while its reads land), an
// instant change, a ramp from a level, a fade-out to its stop (audio.md section 6: streams ramp per sample).
static void ramps(void) {
    s_fx.constant = 16384;
    const uint32_t a = make_stream(150, 150u * SPF - 2000u, UINT32_MAX, 0);
    fx_boot();
    const us_audio_sound_t snd = stream_sound(a, 0);
    start(US_AUDIO_MUSIC, 1, &snd, US_AUDIO_LEVEL_FULL, 100, 0); // 4410 samples
    run(6);
    bool linear = s_out[0] == 0;
    for (uint32_t i = 1; i < 6u * GRAIN; i++) {
        const int32_t want = i < 4410u ? (int32_t)(16384u * i / 4410u) : 16384;
        linear = linear && s_out[i] >= s_out[i - 1u] && s_out[i] - want <= 2 && want - s_out[i] <= 2;
    }
    US_TEST_CHECK(linear && s_out[4410] == 16384);
    us_audio_volume(US_AUDIO_MUSIC, 1, 128, 0); // at once, from the grain's first sample
    grain(s_out);
    US_TEST_CHECK(s_out[0] == 8192 && s_out[GRAIN - 1u] == 8192);
    us_audio_volume(US_AUDIO_MUSIC, 1, US_AUDIO_LEVEL_FULL, 50); // 2205 samples
    run(3);
    US_TEST_CHECK(s_out[0] == 8192 && s_out[1102] >= 12284 && s_out[1102] <= 12288 && s_out[2205] == 16384);
    us_audio_stop(US_AUDIO_MUSIC, 1, 20); // 882 samples, then the stream stops
    grain(s_out);
    US_TEST_CHECK(s_out[0] == 16384 && s_out[441] >= 8190 && s_out[441] <= 8194 && s_out[882] == 0);
    US_TEST_CHECK(us_audio_finished(US_AUDIO_MUSIC, 1) == 1u);
    us_audio_volume(US_AUDIO_MUSIC, 1, US_AUDIO_LEVEL_FULL, 0); // nothing plays: nothing happens
    grain(s_out);
    US_TEST_CHECK(s_out[0] == 0 && s_out[GRAIN - 1u] == 0);
}

// The pan attenuates the far side linearly; a master scales its family from the next grain.
static void pan_and_masters(void) {
    s_fx.constant = 16384;
    const uint32_t a = make_stream(100, 100u * SPF - 2000u, UINT32_MAX, 0);
    fx_boot();
    const us_audio_sound_t snd = stream_sound(a, 0);
    start(US_AUDIO_SE, 3, &snd, US_AUDIO_LEVEL_FULL, 0, -128);
    grain(NULL);
    const int16_t *pcm = us_snd_host_record()->last_pcm;
    US_TEST_CHECK(pcm[0] == 16384 && pcm[1] == 8192);
    us_audio_masters(US_AUDIO_LEVEL_FULL, 64, US_AUDIO_LEVEL_FULL);
    grain(NULL);
    pcm = us_snd_host_record()->last_pcm;
    US_TEST_CHECK(pcm[0] == 4096 && pcm[1] == 2048);
    us_audio_masters(64, US_AUDIO_LEVEL_FULL, US_AUDIO_LEVEL_FULL); // music's master leaves SE alone
    grain(NULL);
    pcm = us_snd_host_record()->last_pcm;
    US_TEST_CHECK(pcm[0] == 16384 && pcm[1] == 8192);
}

// INV-AUD-3: with every decoder busy, a stream stops the one of the lowest level (ties: music before SE before
// the movie, then the lowest channel), counted; at most the decoders' number of streams decode. Four streams of the
// case's levels and the rest of the decoders at full level (music channels 1 and up, never the quietest).
static void degrade(void) {
    const uint32_t f = 150;
    const uint32_t s0 = make_stream(f, f * SPF - 2000u, UINT32_MAX, 0);
    fx_boot();
    const us_audio_sound_t a = stream_sound(s0, 0);
    us_audio_play(US_AUDIO_MUSIC, 3, &a, 100, 0, 0);
    us_audio_play(US_AUDIO_SE, 1, &a, 100, 0, 0);
    us_audio_play(US_AUDIO_MUSIC, 0, &a, 200, 0, 0);
    us_audio_play(US_AUDIO_SE, 0, &a, 150, 0, 0);
    _Static_assert(US_BUDGET_AUDIO_STREAM_DECODERS_MAX >= 4u && US_BUDGET_AUDIO_STREAM_DECODERS_MAX <= 6u,
                   "the case's four streams and full-level ones on music channels 1 and 2 fill every decoder");
    for (uint32_t i = 4; i < US_BUDGET_AUDIO_STREAM_DECODERS_MAX; i++) {
        us_audio_play(US_AUDIO_MUSIC, i - 3u, &a, US_AUDIO_LEVEL_FULL, 0, 0);
    }
    grain(NULL);
    US_TEST_CHECK(us_audio_stats().degrade_stops == 0u);
    us_audio_play(US_AUDIO_MOVIE, 0, &a, US_AUDIO_LEVEL_FULL, 0, 0);
    grain(NULL);
    US_TEST_CHECK(us_audio_stats().degrade_stops == 1u && us_audio_finished(US_AUDIO_MUSIC, 3) == 1u);
    US_TEST_CHECK(us_audio_finished(US_AUDIO_SE, 1) == 0u && us_audio_finished(US_AUDIO_MUSIC, 0) == 0u);
    us_audio_play(US_AUDIO_MUSIC, 5, &a, 50, 0, 0); // the new one may be the quietest: the rule counts the playing
    grain(NULL);
    US_TEST_CHECK(us_audio_stats().degrade_stops == 2u && us_audio_finished(US_AUDIO_SE, 1) == 1u);
    US_TEST_CHECK(us_audio_finished(US_AUDIO_SE, 0) == 0u && us_audio_finished(US_AUDIO_MOVIE, 0) == 0u);
    // a fade-out still decodes, and its falling level makes it the one to stop
    us_audio_stop(US_AUDIO_MOVIE, 0, 1000);
    run(40);
    US_TEST_CHECK(us_audio_finished(US_AUDIO_MOVIE, 0) == 0u);
    us_audio_play(US_AUDIO_SE, 2, &a, 10, 0, 0);
    grain(NULL);
    US_TEST_CHECK(us_audio_stats().degrade_stops == 3u && us_audio_finished(US_AUDIO_MOVIE, 0) == 1u);
    US_TEST_CHECK(us_audio_finished(US_AUDIO_MUSIC, 5) == 0u);
}

// INV-TIME-2: a refill is due when the ring would run dry, so the loader, earliest deadline first, reads each
// stream's first chunk before either's second: with only two reads after the headers, two streams started together
// (one panned left, one right) both sound in the next grain.
static void deadlines(void) {
    s_fx.constant = 16384;
    const uint32_t a = make_stream(600, 600u * SPF - 2000u, UINT32_MAX, 0); // 4 chunks
    fx_boot();
    const us_audio_sound_t snd = stream_sound(a, 0);
    us_audio_play(US_AUDIO_MUSIC, 0, &snd, US_AUDIO_LEVEL_FULL, 0, -(int32_t)US_AUDIO_LEVEL_FULL);
    us_audio_play(US_AUDIO_MUSIC, 1, &snd, US_AUDIO_LEVEL_FULL, 0, (int32_t)US_AUDIO_LEVEL_FULL);
    grain(NULL); // both post their header's read
    grain(NULL); // the headers land; each posts its three chunks, due at the ring's frames before each
    s_fx.pump_steps = 2;
    grain(NULL);
    const int16_t *pcm = us_snd_host_record()->last_pcm;
    US_TEST_CHECK(pcm[0] == 16384 && pcm[1] == 16384);
}

// Frames that have not landed play as silence and count as underruns (in diag too: the dry ring); the stream
// waits where it was and goes on from there once its refill lands.
static void underrun(void) {
    const uint32_t a = make_stream(600, 600u * SPF - 2000u, UINT32_MAX, 0); // its first chunk: 157 frames
    fx_boot();
    const us_audio_sound_t snd = stream_sound(a, 0);
    s_fx.pump_steps = 1; // the header, then one chunk
    start(US_AUDIO_MUSIC, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
    grain(s_out);        // its first chunk lands
    s_fx.pump_steps = 0; // nothing more lands
    run_at(1, 179);      // 157 frames are 176.6 grains
    uint32_t frames = 0; // the frames of the first chunk: whole frames up to a chunk's bytes
    for (uint32_t bytes = 0; bytes + FRAME_BYTES + (padded(frames) ? 1u : 0u) <= 65536u; frames++) {
        bytes += FRAME_BYTES + (padded(frames) ? 1u : 0u);
    }
    const uint32_t have = frames * SPF - 1105u;
    US_TEST_CHECK(first_wrong(have, 600u * SPF - 2000u, UINT32_MAX, 0) == have);
    US_TEST_CHECK(s_out[have] == 0 && s_out[180u * GRAIN - 1u] == 0);
    const uint32_t dry = us_audio_stats().underruns;
    US_TEST_CHECK(dry == 180u - have / GRAIN && us_diag_counter(US_DIAG_UNDERRUNS) == dry);
    US_TEST_CHECK(us_audio_finished(US_AUDIO_MUSIC, 0) == 0u);
    s_fx.pump_steps = UINT32_MAX;
    run(4); // the refills land: the next sample comes after the silence
    uint32_t j = 0;
    while (j < 4u * GRAIN && s_out[j] == 0) {
        j++;
    }
    US_TEST_CHECK(j < 4u * GRAIN && s_out[j] == sample_value(have));
}

// A decode error: the decoder is reset, the failed frame and the PRIMING frames after it play as silence (the PSP's
// decoder refuses those, their bit reservoir gone with the reset: no second error) and the stream goes on in time; a
// second error stops it (audio.md section 9).
static void decode_errors(void) {
    const uint32_t a = make_stream(150, 150u * SPF - 2000u, UINT32_MAX, 0);
    fx_boot();
    const us_audio_sound_t snd = stream_sound(a, 0);
    start(US_AUDIO_MUSIC, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
    run(3);
    us_snd_host_fail(US_SND_HOST_MP3_DECODE, -0x7F);
    uint32_t g = 3;
    while (us_audio_stats().decode_errors == 0u && g < 10u) {
        grain(s_out + (size_t)g++ * GRAIN);
    }
    us_snd_host_fail(US_SND_HOST_MP3_DECODE, 0);
    for (; g < 20u; g++) {
        grain(s_out + (size_t)g * GRAIN);
    }
    uint32_t silent = 0;
    bool in_time = true;
    for (uint32_t j = 0; j < 20u * GRAIN; j++) {
        silent += s_out[j] == 0 ? 1u : 0u;
        in_time = in_time && (s_out[j] == 0 || s_out[j] == sample_value(j));
    }
    US_TEST_CHECK(in_time && silent == (1u + US_BUDGET_AUDIO_MP3_PRIMING_FRAMES) * SPF);
    US_TEST_CHECK(us_audio_stats().decode_errors == 1u && us_audio_finished(US_AUDIO_MUSIC, 0) == 0u);
    US_TEST_CHECK(s_fx.cold == US_BUDGET_AUDIO_MP3_PRIMING_FRAMES);
    us_snd_host_fail(US_SND_HOST_MP3_DECODE, -0x7F);
    run(4);
    US_TEST_CHECK(us_audio_stats().decode_errors == 2u && us_audio_finished(US_AUDIO_MUSIC, 0) == 1u);
}

// INV-AUD-4: every PCM of the package is at the mixer's rate; a stream at another, or with a loop outside its
// samples, stops when its header lands, counted and logged (never an error screen during play: audio.md 9).
static void bad_headers(void) {
    const uint32_t a = make_stream_at(10, 5000, UINT32_MAX, 0, 48000);
    const uint32_t b = make_stream(10, 5000, 100, 6000);
    fx_boot();
    const us_audio_sound_t sa = stream_sound(a, 0);
    const us_audio_sound_t sb = stream_sound(b, 0);
    us_audio_play(US_AUDIO_MUSIC, 0, &sa, US_AUDIO_LEVEL_FULL, 0, 0);
    us_audio_play(US_AUDIO_MUSIC, 1, &sb, US_AUDIO_LEVEL_FULL, 0, 0);
    run(4);
    US_TEST_CHECK(us_audio_stats().bad_streams == 2u && us_audio_finished(US_AUDIO_MUSIC, 0) == 1u);
    US_TEST_CHECK(us_audio_finished(US_AUDIO_MUSIC, 1) == 1u && us_snd_host_record()->decodes == 0u);
}

// A stream stopped before its reads land, and another started on its decoder at once: the first one's reads are
// cancelled and the second plays its own samples from its first (reads on one landing word land in order).
static void stop_then_start(void) {
    const uint32_t a = make_stream(600, 600u * SPF - 2000u, UINT32_MAX, 0);
    const uint32_t b = make_stream(100, 100000, 3000, 90000);
    fx_boot();
    const us_audio_sound_t sa = stream_sound(a, 0);
    const us_audio_sound_t sb = stream_sound(b, 0);
    us_audio_play(US_AUDIO_MUSIC, 0, &sa, US_AUDIO_LEVEL_FULL, 0, 0);
    s_fx.pump_steps = 1;
    run(2); // a's header lands, its chunks are posted, one lands
    us_audio_stop(US_AUDIO_MUSIC, 0, 0);
    s_fx.pump_steps = UINT32_MAX;
    start(US_AUDIO_MUSIC, 0, &sb, US_AUDIO_LEVEL_FULL, 0, 0);
    run(100);
    US_TEST_CHECK(first_wrong(100u * GRAIN, 100000, 3000, 90000) == 100u * GRAIN);
}

// Suspend and resume (audio.md section 8, ADR-0027): the parked thread outputs nothing; after us_snd_resume the
// stream re-seeks to its position, refills its ring (its header is still resident: one grain of reads) and goes
// on with its next sample, sample-exact.
static void suspend_resume(void) {
    const uint32_t a = make_stream(400, 400000, 20000, 380000);
    fx_boot();
    const us_audio_sound_t snd = stream_sound(a, 0);
    start(US_AUDIO_MUSIC, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
    run(50);
    US_TEST_CHECK(first_wrong(50u * GRAIN, 400000, 20000, 380000) == 50u * GRAIN);
    us_audio_suspend();
    const uint32_t outputs = us_snd_host_record()->outputs;
    grain(NULL);
    grain(NULL);
    US_TEST_CHECK(us_audio_parked() && us_snd_host_record()->outputs == outputs);
    US_TEST_CHECK(us_snd_resume() == US_OK);
    us_audio_resume();
    run(1u + 30u);
    US_TEST_CHECK(!us_audio_parked());
    bool silent = true;
    for (uint32_t i = 0; i < GRAIN; i++) {
        silent = silent && s_out[i] == 0;
    }
    US_TEST_CHECK(silent);
    for (uint32_t j = 0; j < 30u * GRAIN; j++) {
        s_out[j] = s_out[j + GRAIN];
    }
    US_TEST_CHECK(first_wrong_from(30u * GRAIN, 50u * GRAIN, 400000, 20000, 380000) == 30u * GRAIN);
    US_TEST_CHECK(us_audio_stats().underruns == 0u && us_audio_stats().decode_errors == 0u);
    US_TEST_CHECK(s_fx.cold == US_BUDGET_AUDIO_MP3_PRIMING_FRAMES); // the re-seek's priming frames, refused
}

// Plays a stream of several chunks, then holds the loader until a refill is posted and not read; returns with it
// queued and the stream parked (a suspend), snd and audio resumed but the unpark grain not run yet.
static void parked_with_a_refill_queued(void) {
    const uint32_t a = make_stream(600, 600u * SPF - 2000u, UINT32_MAX, 0);
    (void)make_stream(20, 20u * SPF - 2000u, UINT32_MAX, 0);
    fx_boot();
    const us_audio_sound_t snd = stream_sound(a, 0);
    start(US_AUDIO_MUSIC, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
    run(10);             // its ring's chunks land and it plays
    s_fx.pump_steps = 0; // the loader reads nothing more
    const uint32_t refills = us_audio_stats().refills;
    for (uint32_t g = 0; g < 400u && us_audio_stats().refills == refills; g++) {
        grain(NULL);
    }
    US_TEST_CHECK(us_audio_stats().refills == refills + 1u); // a chunk's read, queued and not read
    us_audio_suspend();
    grain(NULL);
    US_TEST_CHECK(us_audio_parked() && us_snd_resume() == US_OK);
    us_audio_resume();
}

// A stop applied in the grain of a resume's re-seek: the re-seek left the read from before the sleep to cancel and
// the stop leaves its own tag to cancel too; both cancels are posted, so the queued read is never read.
static void stop_after_reseek_cancels_old_reads(void) {
    parked_with_a_refill_queued();
    us_audio_stop(US_AUDIO_MUSIC, 0, 0); // applied in the unpark grain, after the re-seek
    grain(NULL);
    const uint32_t reads = us_io_host_calls().reads;
    s_fx.pump_steps = UINT32_MAX;
    pump();
    US_TEST_CHECK(us_io_host_calls().reads == reads); // the read from before the sleep was cancelled, never read
}

// ... and a play on the same channel in that grain (its stop, then its start on the same slot): the old read is
// cancelled, only the new stream's header is read.
static void play_after_reseek_cancels_old_reads(void) {
    parked_with_a_refill_queued();
    const us_audio_sound_t other = stream_sound(1, 0);
    us_audio_play(US_AUDIO_MUSIC, 0, &other, US_AUDIO_LEVEL_FULL, 0, 0);
    grain(NULL);
    const uint32_t reads = us_io_host_calls().reads;
    s_fx.pump_steps = UINT32_MAX;
    pump();
    US_TEST_CHECK(us_io_host_calls().reads == reads + 1u); // the new header only: the old read was cancelled
}

// The audio clock moves by a grain per grain output; the thread body returns after us_audio_halt.
static void clock_and_thread(void) {
    US_TEST_CHECK(us_audio_clock_samples() == 0u);
    run(10);
    US_TEST_CHECK(us_audio_clock_samples() == (uint64_t)10u * GRAIN && us_audio_stats().grains == 10u);
    US_TEST_CHECK(us_snd_host_record()->outputs == 10u && us_snd_host_record()->mixes == 10u);
    US_TEST_CHECK(!us_audio_halted());
    us_audio_halt();
    us_audio_thread(NULL);
    US_TEST_CHECK(us_audio_halted() && us_audio_stats().grains == 10u);
}

// INV-TIME-5: a grain processed in more than its time is late, counted; its time is kept as the longest.
static void late_grains(void) {
    const uint32_t a = make_stream(150, 150u * SPF - 2000u, UINT32_MAX, 0);
    fx_boot();
    const us_audio_sound_t snd = stream_sound(a, 0);
    start(US_AUDIO_MUSIC, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
    s_fx.advance_us = 12000; // a decode takes 12 ms: the start's two in one grain exceed its 23.2 ms
    grain(NULL);
    US_TEST_CHECK(us_audio_stats().late_grains == 1u && us_audio_stats().max_grain_us == 24000u);
    run(8); // one decode or none per grain from now on
    US_TEST_CHECK(us_audio_stats().late_grains == 1u && us_audio_stats().max_grain_us == 24000u);
}

// ---- misuse ----------------------------------------------------------------------------------------

static void bad_channel(void) {
    us_audio_stop(US_AUDIO_SE, US_LIMIT_SE_CHANNELS, 0);
}

static void bad_level(void) {
    us_audio_volume(US_AUDIO_MUSIC, 0, US_AUDIO_LEVEL_FULL + 1u, 0);
}

static void bad_clip(void) {
    us_audio_sound_t snd = make_clip(4, false, false);
    snd.clip.blocks = 5;
    us_audio_play(US_AUDIO_SE, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
}

static void bad_tag(void) {
    us_audio_sound_t snd = make_clip(4, false, false);
    snd.clip.tag = US_BUDGET_AUDIO_CLIP_TAGS + 1u;
    us_audio_play(US_AUDIO_SE, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
}

static void empty_stream(void) {
    us_audio_sound_t snd = {.asset = 1, .stream = true};
    us_audio_play(US_AUDIO_MUSIC, 0, &snd, US_AUDIO_LEVEL_FULL, 0, 0);
}

static void full_ring(void) {
    for (uint32_t i = 0; i < 1000u; i++) {
        us_audio_stop(US_AUDIO_MUSIC, 0, 0);
    }
}

static void misuse(void) {
    void (*const cases[])(void) = {bad_channel, bad_level, bad_clip, bad_tag, empty_stream, full_ring};
    for (uint32_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        const us_test_death_t d = us_test_death(cases[i], true, false);
        US_TEST_CHECK(d.hook_calls == 1 && d.err == US_E_ASSERT && !d.returned && strcmp(d.file, "audio.c") == 0);
    }
}

int main(void) {
    isolated(loop_far);
    isolated(loop_near);
    isolated(loop_whole);
    isolated(plays_once);
    isolated(positions);
    isolated(seam_after_seek);
    isolated(movie_track);
    isolated(sounded);
    isolated(ramps);
    isolated(pan_and_masters);
    isolated(degrade);
    isolated(deadlines);
    isolated(underrun);
    isolated(decode_errors);
    isolated(bad_headers);
    isolated(stop_then_start);
    isolated(suspend_resume);
    isolated(stop_after_reseek_cancels_old_reads);
    isolated(play_after_reseek_cancels_old_reads);
    isolated(clock_and_thread);
    isolated(late_grains);
    isolated(misuse);
    return us_test_result("test_audio");
}
