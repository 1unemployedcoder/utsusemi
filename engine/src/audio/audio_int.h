// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// What the parts of audio share (not a public header): the channel, the level ramp, the stream decoder slot
// with its ring, its header slot, its feed and decode plans and its PCM FIFO (stream.c), the SAS voice (clip.c)
// and the counters the audio thread keeps. Every field here is the audio thread's (a slot's landing word the
// loader's): audio.c's state owns them and passes them in by pointer.

#ifndef US_AUDIO_INT_H
#define US_AUDIO_INT_H

#include <stdbool.h>
#include <stdint.h>

#include "audio/audio.h"
#include "gen/us_budget.h"
#include "mem/mem.h"
#include "mem/us_dma.h"
#include "snd/snd.h"

// Samples per grain, and the grain's stereo 16-bit bytes.
#define US_AUDIO_GRAIN       US_BUDGET_AUDIO_GRAIN_SAMPLES
#define US_AUDIO_GRAIN_BYTES (US_AUDIO_GRAIN * 4u)
// A level in the ramps' fixed point: the op's level times 256 (Q8), so a ramp's intermediate levels are exact
// enough for a per-sample gain.
#define US_AUDIO_Q8_FULL (US_AUDIO_LEVEL_FULL << 8u)
// The decoded frames one stream's PCM FIFO holds: at a loop's jump a slot partly mixed, the old segment's short end
// (its last frame), the re-entry frame's short piece (a loop from the first sample keeps only what the decoder's
// delay leaves of frame 0), and a whole frame, so the FIFO reaches a grain's samples whatever the plan drops.
#define US_AUDIO_FIFO_SLOTS 4u
// The chunks of a stream ring, each one loader read of whole frames (audio.md section 5).
#define US_AUDIO_RING_CHUNKS US_BUDGET_AUDIO_STREAM_RING_CHUNKS
#define US_AUDIO_CHUNK_BYTES (US_BUDGET_AUDIO_STREAM_RING_BYTES / US_AUDIO_RING_CHUNKS)

// Adds one to a counter the audio thread owns, published for the readers' acquire loads.
#define US_AUDIO_BUMP(field) US_STORE_REL(&(field), (field) + 1u)

// What a channel holds.
typedef enum us_audio_kind_t {
    US_AUDIO_KIND_NONE = 0,
    US_AUDIO_KIND_STREAM = 1,
    US_AUDIO_KIND_CLIP = 2,
} us_audio_kind_t;

// A level moving linearly from `from` to `to` (Q8) over `span` steps, `done` of them taken: samples for a
// stream (per-sample gain), grains for a clip (a SAS volume step per grain); span 0 holds `to`.
typedef struct us_audio_ramp_t {
    int32_t from;
    int32_t to;
    uint32_t span;
    uint32_t done;
} us_audio_ramp_t;

// One channel of a family.
typedef struct us_audio_chan_t {
    uint8_t kind;         // us_audio_kind_t
    uint8_t tail;         // fading out to its stop: no volume change applies
    uint8_t id;           // its index in the channel table
    uint8_t family;       // us_audio_family_t (the degrade rule's tie order, the master)
    uint8_t index;        // the channel within its family
    uint8_t slot;         // a stream's decoder slot
    uint8_t voices;       // a clip's voices: 1 (mono) or 2 (stereo)
    uint8_t voice[2];     // a clip's SAS voices: left (or mono), right
    uint8_t dirty;        // a clip's volumes need setting before the next SAS mix
    uint32_t plays;       // plays applied on the channel: the current play's number
    uint32_t asset;       // the current sound's asset id (logs)
    uint32_t bal[2];      // the balance per side, 0..US_AUDIO_LEVEL_FULL (the pan)
    us_audio_ramp_t ramp; // the level
    us_audio_clip_t clip; // a clip's buffers (a resume re-keys them)
    uint32_t block;       // a clip's block position at a suspend (a resume re-keys it there)
} us_audio_chan_t;

// The counters of us_audio_stats_t, as the audio thread keeps them.
typedef struct us_audio_counts_t {
    uint32_t c_grains;     // owner: audio
    uint32_t c_underruns;  // owner: audio
    uint32_t c_late;       // owner: audio
    uint32_t c_max_us;     // owner: audio
    uint32_t c_decode;     // owner: audio
    uint32_t c_degrade;    // owner: audio
    uint32_t c_shortage;   // owner: audio
    uint32_t c_end_misses; // owner: audio
    uint32_t c_refills;    // owner: audio
    uint32_t c_bad;        // owner: audio
} us_audio_counts_t;

// The reads one requester of the audio thread posts on one landing word (a stream slot's, the replay's): each start
// takes a new tag for its reads; the tags whose reads a stop or a start left behind and whose cancels are not posted
// yet run from `old` to `upto` (tags rise by one a start: the range is whole), posted in order as the loader's audio
// ring has room (us_audio_reads_cancel), so no cancel is lost to a full ring or to a later stop or start.
typedef struct us_audio_reads_t {
    uint32_t *landed; // the landing word: the loader writes it, the audio thread reads it
    uint32_t posted;  // reads posted on it since boot
    uint32_t tag;     // the current reads' tag
    uint32_t old;     // the oldest tag left behind whose cancel is not posted yet
    uint32_t upto;    // the newest such tag
    uint8_t cancel;   // tags old .. upto are still to cancel
} us_audio_reads_t;

// A chunk of a stream ring: whole frames, contiguous in the asset (never across a loop's jump), read by one
// request on the slot's landing word.
typedef struct us_audio_chunk_t {
    uint32_t first; // its first frame
    uint32_t count; // its frames
    uint32_t seq;   // its read's number on the landing word: landed once the word passes it
} us_audio_chunk_t;

// One stream decoder slot: the stream's place in the package, its header and frame index (read into the slot's
// header buffer), its ring of chunks the loader fills in the feed's order, its decode plan (which frame next and
// which of its samples to keep: INV-AUD-1), its position, and its PCM FIFO (one decoded frame per slot, mixed from
// `begin` to `end`). The feed and the decode plan walk the same segments: the first from the start sample, then
// the loop's over and over.
typedef struct us_audio_strm_t {
    uint8_t active;
    uint8_t chan;           // the channel table index it plays for
    uint8_t loops;          // it loops: after its loop end it plays from its loop start
    uint8_t ended;          // no frame is left to decode
    uint8_t started;        // it has mixed samples (an empty FIFO after this is an underrun)
    uint8_t errors;         // decode errors since its start
    uint8_t mute;           // frames still to decode as silence (the priming after a reset an error made)
    uint8_t cold;           // frames still to decode after a reset whose bit reservoir the decoder may lack
    uint8_t headed;         // its header and frame index have landed and hold: the plans run
    uint8_t asked;          // its header's read is posted
    uint8_t dry;            // its last grain came up short (the first grain of an underrun is logged)
    uint8_t fed;            // the feed has posted every frame of its plan
    uint8_t chunks;         // the ring's chunks holding, or being read for, frames not yet decoded
    uint8_t head;           // the chunk the decoder reads
    uint32_t play;          // its channel's play number
    us_audio_reads_t reads; // its reads on the slot's landing word: a new tag for every start and resume
    uint32_t meta_seq;
    us_pack_asset_t asset;
    us_dma_buf_t ring;    // the slot's stream ring
    us_dma_buf_t meta;    // the slot's header buffer
    const uint8_t *index; // the frame index: a u32 per group of frames, then one padding bit per frame
    uint32_t data;        // the frames' offset in the asset (asset.stream data_offset)
    uint32_t nframes;
    uint32_t groups;
    uint32_t delay; // decoded samples before the stream's first sample
    uint32_t loop_start;
    uint32_t loop_end;
    uint32_t total;
    uint32_t pos;     // the stream's sample the next mixed one is
    uint32_t next;    // the next frame to decode
    uint32_t last;    // the last frame of the current segment
    uint32_t discard; // decoded samples to drop before the next kept one
    uint32_t keep;    // samples left to keep in the current segment
    uint32_t fnext;   // the feed's next frame to read
    uint32_t flast;   // the last frame of the feed's segment
    uint32_t cbytes;  // bytes of the head chunk decoded
    uint32_t cdone;   // frames of the head chunk decoded
    us_audio_chunk_t chunk[US_AUDIO_RING_CHUNKS];
    uint32_t fifo_head;
    uint32_t fifo_count;
    uint16_t begin[US_AUDIO_FIFO_SLOTS];
    uint16_t end[US_AUDIO_FIFO_SLOTS];
    uint8_t silent[US_AUDIO_FIFO_SLOTS];
} us_audio_strm_t;

// One SAS voice as the mixer tracks it.
typedef struct us_audio_voice_t {
    uint8_t busy;       // keyed on and its end flag not seen yet
    uint8_t chan;       // the channel table index it plays for
    uint8_t stopped;    // keyed off by a stop (its end is not the clip's)
    uint8_t loops;      // its clip loops (it ends only by a stop)
    uint8_t tag;        // its clip's buffer tag (0: untracked)
    uint32_t play;      // its channel's play number
    uint32_t end_grain; // a one-shot's last grain, computed from its blocks (INV-AUD-2)
    uint32_t grain;     // the grain it started in, as if from its clip's first block (its position)
} us_audio_voice_t;

// ---- levels (level.c) ---------------------------------------------------------------------------------

// The ramp's level after `k` of its steps (Q8). Audio.
US_THREADS(audio)
int32_t us_audio_ramp_at(const us_audio_ramp_t *r, uint32_t k);

// A side's gain in Q15 (32768: unity) of a Q8 level, a master and a balance (both 0..US_AUDIO_LEVEL_FULL).
US_THREADS(audio)
int32_t us_audio_gain_q15(int32_t level_q8, uint32_t master, uint32_t bal);

// A time in ms as samples at the mixer's rate, rounded. Audio.
US_THREADS(audio)
uint32_t us_audio_samples_of(uint32_t ms);

// The grains a time in ms spans, rounded up, at least one (the pickup grain of an instant change): a SAS volume
// ramp steps once in each (ir.mixer sas_steps, ruling W4-R8). Audio.
US_THREADS(audio)
uint32_t us_audio_grains_of(uint32_t ms);

// ---- clip memory (clipmem.c) --------------------------------------------------------------------------

// Takes the clip region and the loop pool with their maps of granules from `arena`, every granule free. Errors:
// the arena's. Boot, main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_audio_clipmem_init(us_mem_arena_t *arena);

// ---- streams (stream.c) -------------------------------------------------------------------------------

// ---- reads (reads.c) ----------------------------------------------------------------------------------

// The current tag's reads are left behind (a stop; a start or a resume then takes the next tag): the tag joins those
// still to cancel, after any whose cancel is not posted yet (a re-seek and a stop in one grain leave two); with no
// read of the word out, there is nothing to cancel. Audio.
US_THREADS(audio)
void us_audio_reads_leave(us_audio_reads_t *r);

// Posts the cancels left behind, oldest tag first, while the loader's audio ring has room; the rest wait for the
// next call. Audio.
US_THREADS(audio)
void us_audio_reads_cancel(us_audio_reads_t *r);

// Starts `st` on `src`: a new tag for its reads (those of the slot's last stream are cancelled), its header's read
// to post; its plans start once the header lands (us_audio_strm_feed). Audio.
US_THREADS(audio)
void us_audio_strm_start(us_audio_strm_t *st, const us_audio_stream_t *src);

// Posts the slot's reads on the loader's audio ring: the cancels a stop, start or resume left, the header's read, and
// once the header has landed (checked: false when it cannot be used, the stream is then to stop, counted in `n`) the
// chunks of the ring that are free, in the feed's order, each due at `now_us` plus the time the frames before it
// play. A full ring of the loader leaves the rest for the next grain. Audio.
US_THREADS(audio)
bool us_audio_strm_feed(us_audio_strm_t *st, uint32_t decoder, uint64_t now_us, us_audio_counts_t *n);

// Re-seeks a playing stream to its position after a resume: its decoder reset, its ring refilled from there under
// a new tag. False when the decoder's reset failed (the stream is then to stop). Audio.
US_THREADS(audio)
bool us_audio_strm_reseek(us_audio_strm_t *st, uint32_t decoder);

// Decodes frames into the FIFO `fifo` until it holds a grain's samples, the frames run out or the next has not
// landed; a decode error resets the decoder once (its priming frames silent) and stops the stream at the
// second (false: stopped). Counts decode errors in `n`. Audio.
US_THREADS(audio)
bool us_audio_strm_fill(us_audio_strm_t *st, uint32_t decoder, const us_dma_buf_t *fifo, us_audio_counts_t *n);

// Adds up to a grain of the FIFO's samples into `acc` (stereo int32) at the channel's per-sample gains:
// `ramp` from its `done` sample, `master` and the channel's balance `bal`; returns the samples mixed. Audio.
US_THREADS(audio)
uint32_t us_audio_strm_mix(us_audio_strm_t *st, const us_dma_buf_t *fifo, int32_t *acc, const us_audio_chan_t *ch,
                           uint32_t master);

// ---- clips (clip.c) -----------------------------------------------------------------------------------

// Starts the channel's clip (ch->clip) on free voices of `voices` for its current play in grain `grain` at the
// channel's level now, `master` and its balance, with the ADSR attack over `attack_samples` (0: none), a one-shot
// from block `block` taken down to a whole granule; each voice started counts in `tag_voices` of the clip's tag.
// False when the voices are short or the firmware refused (counted in `n`). Audio.
US_THREADS(audio)
bool us_audio_clip_start(us_audio_voice_t *voices, us_audio_chan_t *ch, uint32_t block, uint32_t attack_samples,
                         uint32_t grain, uint32_t master, uint32_t *tag_voices, us_audio_counts_t *n);

// Sets the channel's voices' volumes from its level now, `master` and its balance. Audio.
US_THREADS(audio)
void us_audio_clip_volumes(const us_audio_chan_t *ch, uint32_t master, us_audio_counts_t *n);

// Keys the channel's voices off with a release over `release_samples` (0: at once). Audio.
US_THREADS(audio)
void us_audio_clip_stop(us_audio_voice_t *voices, const us_audio_chan_t *ch, uint32_t release_samples,
                        us_audio_counts_t *n);

// Takes the SAS end flags after grain `grain`'s mix: each ended voice is free again, uncounted in `tag_voices` (a
// one-shot's end checked against its computed one, INV-AUD-2); bit c of the result: a play of channel table index
// c has ended, its number in `ended_play[c]`. Audio.
US_THREADS(audio)
uint64_t us_audio_clip_ended(us_audio_voice_t *voices, uint32_t grain, uint32_t *ended_play, uint32_t *tag_voices,
                             us_audio_counts_t *n);

// ---- the backlog's replay (replay.c) ------------------------------------------------------------------

// Takes the replay slot and its header granule from `arena`, no replay under way. Errors: the arena's. Boot, main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_audio_replay_init(us_mem_arena_t *arena);

// A replay of the voice at `asset` begins (its channel stopped by the caller): the reads of the last one still
// queued are cancelled, and it waits until no voice plays the channel; the one before has ended. Audio.
US_THREADS(audio)
void us_audio_replay_begin(const us_pack_asset_t *asset);

// Posts the backlog's replay of the voice at `asset` to the audio thread (us_audio_replay), or with NULL its stop
// (us_audio_replay_stop), in the order of main's other commands. Main.
US_THREADS(main)
void us_audio_post_replay(const us_pack_asset_t *asset);

// The replay's clip plays as the backlog channel's play `play` (0: it could not be played: it has ended). Audio.
US_THREADS(audio)
void us_audio_replay_playing(uint32_t play);

// The backlog channel's play `play` has ended (its voices' end flags; 0: another channel's): the replay's, when it is
// its clip's. Audio.
US_THREADS(audio)
void us_audio_replay_ended(uint32_t play);

// The replay under way ends (the backlog view closed): its reads still queued are cancelled, nothing more is read and
// it has ended; whether its clip was playing (the caller stops the channel). Audio.
US_THREADS(audio)
bool us_audio_replay_end(void);

// The replay's next step against the voices `voices`: once none plays channel table index `chan`, its header's read;
// then its blocks' read into the replay slot; true when they have landed, `*out` the clip to play now. Audio.
US_THREADS(audio)
bool us_audio_replay_step(const us_audio_voice_t *voices, uint32_t chan, us_audio_clip_t *out, us_audio_counts_t *n);

#endif // US_AUDIO_INT_H
