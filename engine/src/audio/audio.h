// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The mixer thread body of layout R (ADR-0008, audio.md sections 2 to 6): per grain it applies the commands
// main posted, decodes each stream's MP3 frames in its plan's order (sample-exact starts and loops, INV-AUD-1),
// mixes the streams with per-sample gain ramps, lets the SAS add the clips' voices (volume steps, the ADSR
// attack of a short fade-in, the release of a fade-out: INV-AUD-6), outputs the grain and advances the audio
// clock. A stream that starts with every decoder busy stops the stream of the lowest gain (the degrade rule,
// INV-AUD-3). Main talks to it through one SPSC command ring; it answers through single-writer counters (the clock,
// each channel's finished plays, the statistics). A clip plays from buffers the caller keeps unchanged while the mixer
// reads them (us_audio_clip_readers); a stream plays from the package: the audio thread reads its header and frame
// index into its decoder's slot and refills the decoder's stream ring through the loader's audio ring in the plan's
// order, each refill due when the ring would run dry (audio.md section 5, INV-TIME-2). A suspend parks the thread with
// every sound's position kept; a resume re-keys the clips and re-seeks the streams there (audio.md section 8,
// ADR-0027).

#ifndef US_AUDIO_H
#define US_AUDIO_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "loader/loader.h"
#include "mem/mem.h"
#include "mem/us_dma.h"

// A channel family: the ops' channel families (spec/bytecode.toml limits) and a movie's sound.
typedef enum us_audio_family_t {
    US_AUDIO_MUSIC = 0, // MUS_PLAY and its ops: music_channels channels
    US_AUDIO_SE = 1,    // SE_PLAY and its ops: se_channels channels
    US_AUDIO_VOICE = 2, // VOICE_PLAY and its ops: voice_channels channels
    US_AUDIO_MOVIE = 3, // a movie's own stream: one channel
} us_audio_family_t;

// The full level of an op's `level` operand (spec/bytecode.toml type level, range [0, 256]).
#define US_AUDIO_LEVEL_FULL 256u

// A SAS clip ready to play: its VAG blocks resident (formats asset.clip), unchanged while the mixer reads them.
// Several plays may share one buffer (one loop-pool buffer per looping asset, ADR-0024): the SAS only reads it.
typedef struct us_audio_clip_t {
    us_dma_buf_t left;    // the mono clip's, or a stereo clip's left channel's, blocks from the first byte
    us_dma_buf_t right;   // a stereo clip's right channel's blocks (its partner), or {NULL, 0} for a mono clip
    uint32_t blocks;      // ADPCM blocks per channel (asset.clip blocks), within each buffer
    bool loop;            // the clip loops (asset.clip loop_start_block set: its blocks carry the loop flags)
    uint32_t tag;         // its buffers' tag, 1 .. US_BUDGET_AUDIO_CLIP_TAGS (us_audio_clip_readers), or 0: untracked
    uint32_t start_block; // a one-shot starts at this block, taken down to a whole DMA granule (a load, a resume);
                          // a looping clip always starts at its first block (README "Resume")
} us_audio_clip_t;

// An MP3 stream to play (formats asset.stream): where it lives in the package, and the sample to start at (0: its
// first; a load's or a resume's position: a looping stream's position past its loop end is taken into the loop).
// The audio thread reads the asset's header and frame index and then its frames through the loader.
typedef struct us_audio_stream_t {
    us_pack_asset_t asset;
    uint32_t start_sample;
} us_audio_stream_t;

// What a play plays: a clip (stream false) or a stream; `asset` is its id, for the logs.
typedef struct us_audio_sound_t {
    uint32_t asset;
    bool stream;
    us_audio_clip_t clip;
    us_audio_stream_t mp3;
} us_audio_sound_t;

// The mixer's counters, each written by the audio thread only and read with acquire (diag logs them).
typedef struct us_audio_stats_t {
    uint32_t grains;          // grains output: the audio clock in grains
    uint32_t underruns;       // grains a playing stream lacked samples for: silence (US_E_AUDIO_UNDERRUN)
    uint32_t late_grains;     // grains processed in more than a grain's time (INV-TIME-5; US_E_AUDIO_UNDERRUN)
    uint32_t max_grain_us;    // the longest grain's processing time, microseconds
    uint32_t decode_errors;   // US_E_AUDIO_DECODE of a decode, reset, voice call, mix or output
    uint32_t degrade_stops;   // streams the degrade rule stopped (INV-AUD-3)
    uint32_t voice_shortages; // clips not played for want of a free SAS voice
    uint32_t end_flag_misses; // one-shot clips whose SAS end flag came more than a grain off their end
    uint32_t refills;         // stream reads posted on the loader's audio ring (headers and chunks)
    uint32_t bad_streams;     // streams whose header or frame index the mixer could not use: stopped, logged
} us_audio_stats_t;

// ---- boot and the thread -----------------------------------------------------------------------------

// Takes the mixer's buffers from `arena` (audio's, of runtime.audio.ram_bytes): the command ring, each stream
// decoder's PCM FIFO, stream ring and slot for the header and frame index, the two output grains, the mix
// accumulator, the clip region and the loop pool with their maps of granules, and the replay slot. snd must be up
// (us_snd_init), and the loader (us_loader_init) before the first stream plays. Errors:
// US_E_MEM_BUDGET, US_E_MEM_SEALED (the arena). Boot, main, once, before the thread starts.
US_THREADS(main)
US_MUST_CHECK us_err_t us_audio_init(us_mem_arena_t *arena);

// The audio thread's body (spec/modules.toml [meta.threads] us_audio entry): runs grains, each blocking in the
// output until the hardware takes it, until us_audio_halt; `arg` is unused. Audio.
US_THREADS(audio)
void us_audio_thread(void *arg);

// One grain of the mixer: the commands posted since the last, the streams' reads and decodes, the mix, the clips'
// volume steps, the SAS, the output, the clock; parked (us_audio_suspend) it does nothing. The thread body's step;
// the host tests drive it directly. Audio.
US_THREADS(audio)
void us_audio_grain(void);

// Asks the thread to return after its current grain (the exit path, system.md section 4). Main.
US_THREADS(main)
void us_audio_halt(void);

// Whether the thread has returned after us_audio_halt. Any thread.
US_THREADS(any)
bool us_audio_halted(void);

// ---- suspend and resume (audio.md section 8, ADR-0027) -----------------------------------------------

// Asks the thread to park after its grain: it records each stream's sample position and each clip's block
// position and outputs nothing until us_audio_resume (system.md section 3, suspend step 1). Main.
US_THREADS(main)
void us_audio_suspend(void);

// Whether the thread has parked since the last us_audio_suspend (main then suspends the loader). Any thread.
US_THREADS(any)
bool us_audio_parked(void);

// Asks the parked thread to go on after a resume, once us_snd_resume has re-created the codec contexts and the SAS
// core: before its first decode it re-keys every clip at its recorded block and re-seeks every stream to its
// recorded sample, refilling its ring through the loader (system.md section 3, resume step 3). Main.
US_THREADS(main)
void us_audio_resume(void);

// ---- commands (main -> audio; each applies at the start of the next grain, INV-AUD-5) ----------------

// Plays `sound` on channel `channel` of `family`, replacing its sound at once: from silence up to `level`
// (0..US_AUDIO_LEVEL_FULL) over `fade_ms` (0: at once), panned by `pan` (-256 left .. 0 centre .. 256 right,
// clamped; the far side attenuated linearly). A stream that finds every decoder busy stops the stream of the
// lowest level (ties: music, SE, movie, then the lowest channel), logged (INV-AUD-3). Each play has a number:
// the channel's count of plays (us_audio_finished). The command ring never fills while the thread runs (a
// full ring is a failed US_ASSERT); a channel out of range too. Main.
US_THREADS(main)
void us_audio_play(us_audio_family_t family, uint32_t channel, const us_audio_sound_t *sound, uint32_t level,
                   uint32_t fade_ms, int32_t pan);

// Ramps the playing sound of the channel to `level` over `time_ms` (0: at once); nothing on a silent channel
// or one fading out. A stream ramps per sample; a clip steps once per grain by its share (audio.md section 6,
// INV-AUD-6). Main.
US_THREADS(main)
void us_audio_volume(us_audio_family_t family, uint32_t channel, uint32_t level, uint32_t time_ms);

// Fades the channel's sound out over `fade_ms` and stops it (0: at once); a clip fades on its voices' ADSR
// release. Nothing on a silent channel or one already fading out. Main.
US_THREADS(main)
void us_audio_stop(us_audio_family_t family, uint32_t channel, uint32_t fade_ms);

// Stops every channel at once (a session's end). Main.
US_THREADS(main)
void us_audio_stop_all(void);

// Sets the config's master levels (0..US_AUDIO_LEVEL_FULL) of music (a movie's sound with it), SE and voice;
// they apply from the next grain. Main.
US_THREADS(main)
void us_audio_masters(uint32_t music, uint32_t se, uint32_t voice);

// ---- clip memory (main) ------------------------------------------------------------------------------

// Takes a buffer for a clip's blocks of `bytes` (not 0), rounded up to whole runtime.audio.params.
// clip_granule_bytes, from the clip region of runtime.audio.params.clip_region_bytes: the lowest free run of
// granules that holds it (first fit, ruling W4-R19), into `*out`. False, `*out` empty, when no free run holds
// it (the converter's capacity check finds none on the package's plan; the caller logs it). Main.
US_THREADS(main)
bool us_audio_clip_alloc(uint32_t bytes, us_dma_buf_t *out);

// Gives back a buffer us_audio_clip_alloc took, once nothing reads it (us_audio_clip_readers of its tag, or every
// play reading it finished: us_audio_finished). A buffer it did not take, or one given back twice, is a failed
// US_ASSERT. Main.
US_THREADS(main)
void us_audio_clip_free(const us_dma_buf_t *buf);

// As us_audio_clip_alloc, from the loop pool of runtime.audio.params.loop_pool_bytes (one buffer per looping
// asset, shared by every voice that plays it: audio.md section 5), first fit in the same granules. Main.
US_THREADS(main)
bool us_audio_loop_alloc(uint32_t bytes, us_dma_buf_t *out);

// As us_audio_clip_free, for a buffer of the loop pool. Main.
US_THREADS(main)
void us_audio_loop_free(const us_dma_buf_t *buf);

// The reserved replay slot (runtime.audio.params.replay_slot_bytes, the longest voice's blocks): the backlog's
// voice replay reads its voice into it and plays it on the backlog voice channel, never touching the clip region
// (audio.md sections 5 and 7). Main.
US_THREADS(main)
us_dma_buf_t us_audio_replay_slot(void);

// Whether a play posted with clip tag `tag` (1 .. US_BUDGET_AUDIO_CLIP_TAGS) may still read its buffers: one posted
// that the thread has not taken yet, or one whose voices have not all ended. Main.
US_THREADS(main)
bool us_audio_clip_readers(uint32_t tag);

// The backlog's voice replay (audio.md section 7, ruling LR-28): stops whatever plays on the backlog voice channel
// (runtime.audio.params.backlog_voice_channel; the line's voice too), and once no voice reads the replay slot the
// audio thread reads voice clip `voice_asset`'s header and blocks into it through the loader's audio ring and
// plays it there at full level; a replay asked while one is read replaces it. A stereo voice replays its left
// channel on both sides (README "Replay"). Errors: US_E_PACK_ASSET when `voice_asset` is not a voice clip of the
// package. Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_audio_replay(uint32_t voice_asset);

// Whether the replay us_audio_replay asked last still sounds: its voice is being read, or plays and has not ended
// (its end flag), and no later play of the backlog voice channel has stopped it. A replay a later one replaced has
// ended; one whose voice cannot be read ends without a play. The backlog view starts an entry's next voice once the
// one before has ended (text.md section 6). Main.
US_THREADS(main)
bool us_audio_replay_sounding(void);

// Stops the backlog's replay (the backlog view closing: the original stops its voices as its view closes, census
// 3bff02683e192e35:217): one still being read never plays, one playing falls silent at once; nothing when none
// sounds (us_audio_replay_sounding). Main.
US_THREADS(main)
void us_audio_replay_stop(void);

// ---- answers (audio -> any thread) -------------------------------------------------------------------

// The audio clock: samples output since boot, at runtime.audio.params.mix_rate_hz. Any thread.
US_THREADS(any)
uint64_t us_audio_clock_samples(void);

// How many plays of the channel are finished: their voices ended or their decoder freed, so the SAS and the
// decoder no longer read their memory (plays finish in their order). Any thread.
US_THREADS(any)
uint32_t us_audio_finished(us_audio_family_t family, uint32_t channel);

// The audio clock's sample (us_audio_clock_samples) at which play `play` of the channel (its number: the channel's
// count of plays, as us_audio_finished counts them) sounded its start sample: the first sample of the grain that
// first mixed a stream's samples (once its header's and first frames' reads have landed, however late) or that keyed
// a clip's voices on; a resume's re-seek does not move it. UINT64_MAX until then, for play 0, and once a later play
// of the channel has sounded (a movie's picture starts its clock here, ruling LR-42). Any thread.
US_THREADS(any)
uint64_t us_audio_sounded(us_audio_family_t family, uint32_t channel, uint32_t play);

// The mixer's counters. Any thread.
US_THREADS(any)
us_audio_stats_t us_audio_stats(void);

#endif // US_AUDIO_H
