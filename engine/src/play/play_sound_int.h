// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// What play_sound.c (the clip loads, the journal, PRELOAD and the facts of a play) and play_sound_ops.c (the
// channels, the audio ops' hand-off, the save's audio section) share: the session's sounds and their helpers.

#ifndef US_PLAY_SOUND_INT_H
#define US_PLAY_SOUND_INT_H

#include "audio/audio.h"
#include "play/play_int.h"

// The clip loads (one buffer tag each), the journal of their allocations and frees, the channels of the ops.
#define ENTRIES US_BUDGET_AUDIO_CLIP_TAGS
#define JOURNAL (2u * ENTRIES)
#define MUSIC_N US_LIMIT_MUSIC_CHANNELS
#define SE_N    US_LIMIT_SE_CHANNELS
#define CHANS   (MUSIC_N + SE_N + US_LIMIT_VOICE_CHANNELS)

// What a read of an entry reads.
enum { R_HEAD = 0, R_LEFT = 1, R_RIGHT = 2 };

// An entry's state: its header to read, its header read, its blocks being read, resident; or no room for it on
// the plan's first fit (its plays sound nothing), or a header the package should not hold.
enum { E_FREE = 0, E_HEAD = 1, E_HEADED = 2, E_READING = 3, E_READY = 4, E_NO_ROOM = 5, E_BAD = 6 };

// A clip load: a clip's buffers (its left or mono channel's, its partner's), read from the package.
typedef struct us_play_clip_t {
    uint32_t asset;       // the clip's asset id (its left channel's); 0: a free entry
    uint32_t partner;     // its right channel's asset id, 0: mono
    us_dma_buf_t buf[2];  // its blocks' buffers (left, right)
    uint32_t blocks;      // ADPCM blocks per channel
    uint32_t duration_us; // its play length (asset.clip duration_us)
    uint64_t deadline_us; // its PRELOAD's deadline on the session clock
    uint8_t state;
    uint8_t loops;      // a looping clip: its buffers in the loop pool, shared by the plays of the asset
    uint8_t pending;    // loaded by a PRELOAD and not taken by a play yet (pinned until its use)
    uint8_t keep;       // a PRELOAD keeps its buffers past the play that holds them
    uint8_t keep_asked; // such a PRELOAD came before its header said whether it loops
    uint8_t users;      // the channels playing it
    uint8_t posted;     // its header's read is posted
    uint8_t want;       // its block reads still to post: bit 1 left, bit 2 right
    uint8_t reads;      // its block reads posted and not ended
    uint8_t now;        // a play waits for it: its reads are needed now
    uint8_t freeing;    // its free is in the journal
    uint8_t cancelled;  // its reads' cancels are posted
} us_play_clip_t;

// A channel of the session's sounds (the ops' music, SE and voice channels), as the plan sees it.
typedef struct us_play_chan_t {
    uint32_t asset;  // what plays; 0: nothing
    uint32_t play;   // its play's number on the mixer's channel (us_audio_finished)
    uint64_t key;    // its asset key (the save's)
    int64_t start;   // its virtual start
    int64_t end;     // its virtual end (US_PLAY_ENDLESS: none known)
    int64_t ramp_t0; // its level moves from `from` at ramp_t0 to `to` at ramp_t1 (virtual times)
    int64_t ramp_t1;
    int32_t from;
    int32_t to;
    uint32_t start_at; // the sample (a stream) or block (a clip) it started at
    uint8_t clip;      // its clip's entry + 1; 0: a stream (or nothing)
    uint8_t tail;      // fading out to its stop
    uint8_t loops;     // it loops (a clip whose header says so)
    uint8_t pad;
} us_play_chan_t;

// A channel a load restores (formats save.game audio): what it plays, from where, at what level and ramp.
typedef struct us_play_saved_t {
    uint64_t key;     // its asset key; 0: nothing
    uint32_t pos;     // its sample position
    uint32_t ramp_ms; // its running ramp's time left
    uint16_t volume;  // its level at the save
    uint16_t target;  // its running ramp's target level
    uint32_t asset;   // its id in this package, once found (0: not yet)
    uint32_t entry;   // a clip's load + 1 while it is read
} us_play_saved_t;

#define SAVED (MUSIC_N + SE_N + 1u) // the music channels, the SE channels, the line's voice

// The session's sounds (play's arena, runtime.play.params.sound_bytes).
typedef struct us_play_snd_t {
    us_play_clip_t clip[ENTRIES];
    us_dma_buf_t heads; // a header granule per entry
    uint16_t journal[JOURNAL];
    uint32_t j_head;
    uint32_t j_count;
    us_play_chan_t chan[CHANS];
    uint32_t plays[CHANS]; // the plays posted per channel: the mixer's play numbers
    uint32_t bound;        // the entry + 1 the running op's play takes (its facts bound it); 0: none
    bool missed;           // the running op's play found its clip not resident (counted once)
    us_play_sound_stats_t stats;
    us_play_saved_t saved[SAVED]; // a load's channels still to restore
    bool restoring;               // a load's channels wait for the resumed session's first step
} us_play_snd_t;

// ---- shared helpers (play_sound.c) -------------------------------------------------------------------------------

// The channel table index of a family's channel, and back.
uint32_t us_play_snd_chan(us_audio_family_t family, uint32_t ch);
us_audio_family_t us_play_snd_family(uint32_t ci, uint32_t *ch);
// Lets entry `e` go: its free joins the journal.
void us_play_snd_let_go(us_play_snd_t *s, uint32_t e);
// A new entry for `asset` (its header read posted, its allocation in the journal); ENTRIES when none is free.
uint32_t us_play_snd_entry(us_play_t *p, uint32_t asset, uint64_t deadline_us, bool now);
// The channel's play leaves the plan (its buffers go, or stay as its asset's load when a PRELOAD keeps them).
void us_play_snd_remove(us_play_snd_t *s, us_play_chan_t *ch);
// The plays whose virtual end has come by `now` leave the plan.
void us_play_snd_expire(us_play_snd_t *s, int64_t now);
// Whether the running op's MUS_PLAY only ramps the asset already playing on its channel.
bool us_play_snd_same_music(const us_play_t *p, const us_op_mus_play_t *o, int64_t now);

#endif // US_PLAY_SOUND_INT_H
