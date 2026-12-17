// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: audio.md sections 2 to 6 (layout R's grain, the degrade rule, the ramps), the audio ops'
// docs in spec/bytecode.toml, converter/src/utsusemi/ir/mixer.py (the runtime's mixer as the converter
// simulates it: a play replaces its channel's sound at once, the degrade rule's order, `sas_steps`).
// The mixer's state and its grain: main's commands through the SPSC ring, the channels and their level
// ramps, the degrade rule, the order of a grain (commands, the clips' volume steps, the streams' reads, decodes and
// mix, the SAS, the output, the clock), the counters main reads, the readers of each clip buffer tag, and the
// suspend and resume (audio.md section 8). Streams are stream.c's, clips clip.c's.

#include "audio/audio.h"

#include <stddef.h>

#include "audio/audio_int.h"
#include "base/us_assert.h"
#include "diag/diag.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "gen/us_ops.h"
#include "mem/mem.h"
#include "pack/pack.h"
#include "snd/snd.h"
#include "sys/sys.h"

#define MUSIC_N   US_LIMIT_MUSIC_CHANNELS
#define SE_N      US_LIMIT_SE_CHANNELS
#define VOICE_N   US_LIMIT_VOICE_CHANNELS
#define CHANS     (MUSIC_N + SE_N + VOICE_N + 1u)
#define STREAMS   US_BUDGET_AUDIO_STREAM_DECODERS_MAX
#define VOICES    US_BUDGET_SND_SAS_VOICES
#define RATE      US_BUDGET_AUDIO_MIX_RATE_HZ
#define CMDS      256u // commands between two grains: far more than a frame's ops post, skip mode included
#define FIFO_SIZE (US_AUDIO_FIFO_SLOTS * US_SND_MP3_PCM_BYTES)
#define TAGS      US_BUDGET_AUDIO_CLIP_TAGS
#define PARKED_US 1000u // the parked thread's sleep between looks at the resume word
// A grain's time in microseconds, rounded down: a grain processed in longer is late (INV-TIME-5).
#define GRAIN_US ((uint32_t)((uint64_t)US_AUDIO_GRAIN * 1000000u / RATE))

_Static_assert(CHANS <= 64u, "the end mask holds one bit per channel");
_Static_assert(STREAMS <= 255u && VOICES <= 255u && CHANS <= 255u && TAGS <= 255u, "slots, voices, channels, tags");
_Static_assert(US_BUDGET_AUDIO_STREAM_META_BYTES % US_DMA_ALIGN == 0u, "a header slot is whole granules");

// What main asks; applied in order at the start of the next grain.
typedef enum cmd_kind_t {
    CMD_PLAY = 0,
    CMD_VOLUME = 1,
    CMD_STOP = 2,
    CMD_STOP_ALL = 3,
    CMD_MASTERS = 4,
    CMD_REPLAY = 5,
    CMD_REPLAY_STOP = 6,
} cmd_kind_t;

// The backlog's replay channel (audio.md section 7).
#define REPLAY_CHAN (MUSIC_N + SE_N + US_BUDGET_AUDIO_BACKLOG_VOICE_CHANNEL)

typedef struct cmd_t {
    uint32_t kind;
    uint32_t chan;  // the channel table index
    uint32_t level; // PLAY, VOLUME: the level; MASTERS: music's
    uint32_t ms;    // PLAY: the fade; VOLUME: the time; STOP: the fade; MASTERS: SE's level
    int32_t pan;    // PLAY: the pan; MASTERS: voice's level
    us_audio_sound_t sound;
} cmd_t;

static struct {
    // main's, set at boot before the thread starts
    us_mem_ring_t cmds;           // main produces, the audio thread consumes
    us_dma_buf_t a_fifo[STREAMS]; // owner: main
    us_dma_buf_t a_out;           // owner: main
    int32_t *a_acc;               // owner: main
    uint32_t a_halt;              // owner: main
    uint32_t a_ask;               // owner: main
    uint32_t a_posted[TAGS];      // owner: main
    // the audio thread's
    uint32_t a_halted;       // owner: audio
    uint32_t a_out_at;       // owner: audio
    uint32_t a_master[3];    // owner: audio
    uint32_t a_fin[CHANS];   // owner: audio
    uint32_t a_taken[TAGS];  // owner: audio
    uint32_t a_voices[TAGS]; // owner: audio
    uint32_t a_parked;       // owner: audio
    // each channel's play that sounded last and its grain, stored before it (us_audio_sounded)
    uint32_t a_snd_play[CHANS];  // owner: audio
    uint32_t a_snd_grain[CHANS]; // owner: audio
    // each stream slot's landing word: one more for each of its reads that ends (loader.h)
    uint32_t a_landed[STREAMS]; // owner: loader
    us_audio_counts_t n;
    us_audio_chan_t chan[CHANS];
    us_audio_strm_t strm[STREAMS];
    us_audio_voice_t voice[VOICES];
    uint32_t ended_play[CHANS];
} s;

// ---- channels --------------------------------------------------------------------------------------

// The channel table index of a family's channel, asserted in range.
static uint32_t chan_of(us_audio_family_t family, uint32_t channel) {
    switch (family) {
    case US_AUDIO_MUSIC:
        US_ASSERT(channel < MUSIC_N);
        return channel;
    case US_AUDIO_SE:
        US_ASSERT(channel < SE_N);
        return MUSIC_N + channel;
    case US_AUDIO_VOICE:
        US_ASSERT(channel < VOICE_N);
        return MUSIC_N + SE_N + channel;
    case US_AUDIO_MOVIE:
        US_ASSERT(channel == 0u);
        return MUSIC_N + SE_N + VOICE_N;
    }
    US_ASSERT(false);
    return 0;
}

// The family of channel table index `ci`, and its channel within the family.
static us_audio_family_t family_of(uint32_t ci, uint32_t *index) {
    if (ci < MUSIC_N) {
        *index = ci;
        return US_AUDIO_MUSIC;
    }
    if (ci < MUSIC_N + SE_N) {
        *index = ci - MUSIC_N;
        return US_AUDIO_SE;
    }
    if (ci < MUSIC_N + SE_N + VOICE_N) {
        *index = ci - MUSIC_N - SE_N;
        return US_AUDIO_VOICE;
    }
    *index = 0;
    return US_AUDIO_MOVIE;
}

// The master level a channel's family plays at (a movie's sound with music).
US_THREADS(audio)
static uint32_t master_of(const us_audio_chan_t *ch) {
    if (ch->family == (uint8_t)US_AUDIO_SE) {
        return s.a_master[1];
    }
    return ch->family == (uint8_t)US_AUDIO_VOICE ? s.a_master[2] : s.a_master[0];
}

// Play `play` of channel `ci` no longer holds memory: its count of finished plays moves up to it.
US_THREADS(audio)
static void finish(uint32_t ci, uint32_t play) {
    if (play > s.a_fin[ci]) {
        US_STORE_REL(&s.a_fin[ci], play);
    }
}

// Play `play` of channel `ci` sounded its start sample at the first sample of grain `grain` (us_audio_sounded); a
// play that sounded already keeps its grain (a resume's re-seek sounds it again).
US_THREADS(audio)
static void sounded(uint32_t ci, uint32_t play, uint32_t grain) {
    if (s.a_snd_play[ci] != play) {
        US_STORE_REL(&s.a_snd_grain[ci], grain);
        US_STORE_REL(&s.a_snd_play[ci], play);
    }
}

// Stops the channel's sound at once: a stream's decoder is free now, a clip's voices fall silent in the next
// mix (their end flags finish the play).
US_THREADS(audio)
static void stop_now(uint32_t ci) {
    us_audio_chan_t *ch = &s.chan[ci];
    if (ch->kind == (uint8_t)US_AUDIO_KIND_STREAM) {
        us_audio_strm_t *st = &s.strm[ch->slot];
        st->active = 0;
        us_audio_reads_leave(&st->reads); // its reads still out end at once (the feed posts the cancels)
        finish(ci, st->play);
    } else if (ch->kind == (uint8_t)US_AUDIO_KIND_CLIP) {
        us_audio_clip_stop(s.voice, ch, 0, &s.n);
    }
    ch->kind = (uint8_t)US_AUDIO_KIND_NONE;
    ch->tail = 0;
}

// The degrade rule (audio.md section 2, INV-AUD-3): every decoder busy, the stream of the lowest level now stops
// (ties: the family music, SE, movie, then the lowest channel; ir.mixer's order); its slot is returned.
US_THREADS(audio)
static uint32_t degrade(void) {
    uint32_t best = 0;
    uint64_t best_key = UINT64_MAX;
    for (uint32_t i = 0; i < STREAMS; i++) {
        const us_audio_chan_t *ch = &s.chan[s.strm[i].chan];
        const uint64_t level = (uint64_t)(uint32_t)us_audio_ramp_at(&ch->ramp, ch->ramp.done);
        const uint64_t key = level << 16u | (uint64_t)ch->family << 8u | ch->index;
        if (key < best_key) {
            best_key = key;
            best = i;
        }
    }
    stop_now(s.strm[best].chan);
    US_AUDIO_BUMP(s.n.c_degrade);
    return best;
}

US_THREADS(audio)
static bool play_stream(const cmd_t *c, us_audio_chan_t *ch) {
    uint32_t slot = STREAMS;
    for (uint32_t i = 0; i < STREAMS && slot == STREAMS; i++) {
        slot = s.strm[i].active == 0u ? i : STREAMS;
    }
    if (slot == STREAMS) {
        slot = degrade();
    }
    us_audio_strm_t *st = &s.strm[slot];
    us_audio_strm_start(st, &c->sound.mp3);
    st->active = 1;
    st->chan = (uint8_t)c->chan;
    st->play = ch->plays;
    ch->kind = (uint8_t)US_AUDIO_KIND_STREAM;
    ch->slot = (uint8_t)slot;
    const int32_t to = (int32_t)(c->level << 8u);
    ch->ramp = (us_audio_ramp_t){c->ms != 0u ? 0 : to, to, us_audio_samples_of(c->ms), 0};
    return true;
}

// A clip's fade-in (audio.md section 6, INV-AUD-6): from silence it rises on the voices' ADSR attack over its
// time, smooth per sample, whatever its steepness (ruling W4-R7; Check 3 item 7c: the owner heard the attack
// smoother than per-grain steps, ruling LR-148).
US_THREADS(audio)
static bool play_clip(const cmd_t *c, us_audio_chan_t *ch, uint32_t grain) {
    const int32_t to = (int32_t)(c->level << 8u);
    const uint32_t attack = c->ms != 0u ? us_audio_samples_of(c->ms) : 0u;
    ch->ramp = (us_audio_ramp_t){to, to, 0, 0};
    ch->clip = c->sound.clip;
    if (!us_audio_clip_start(s.voice, ch, ch->clip.start_block, attack, grain, master_of(ch), s.a_voices, &s.n)) {
        return false;
    }
    ch->kind = (uint8_t)US_AUDIO_KIND_CLIP;
    ch->dirty = ch->ramp.span != 0u ? 1u : 0u;
    return true;
}

US_THREADS(audio)
static void apply_play(const cmd_t *c, uint32_t grain) {
    us_audio_chan_t *ch = &s.chan[c->chan];
    stop_now(c->chan);
    uint32_t index = 0;
    ch->plays++;
    ch->id = (uint8_t)c->chan;
    ch->family = (uint8_t)family_of(c->chan, &index);
    ch->index = (uint8_t)index;
    ch->asset = c->sound.asset;
    const int32_t pan =
        c->pan<-(int32_t)US_AUDIO_LEVEL_FULL ? -(int32_t)US_AUDIO_LEVEL_FULL : c->pan>(int32_t) US_AUDIO_LEVEL_FULL
            ? (int32_t)US_AUDIO_LEVEL_FULL
            : c->pan;
    ch->bal[0] = pan > 0 ? US_AUDIO_LEVEL_FULL - (uint32_t)pan : US_AUDIO_LEVEL_FULL;
    ch->bal[1] = pan < 0 ? US_AUDIO_LEVEL_FULL - (uint32_t)-pan : US_AUDIO_LEVEL_FULL;
    const bool ok = c->sound.stream ? play_stream(c, ch) : play_clip(c, ch, grain);
    if (!ok) {
        ch->kind = (uint8_t)US_AUDIO_KIND_NONE;
        finish(c->chan, ch->plays);
    } else if (!c->sound.stream) {
        sounded(c->chan, ch->plays, grain); // keyed on before this grain's mix: its first sample is the grain's
    }
    const uint32_t tag = c->sound.stream ? 0u : c->sound.clip.tag;
    if (tag != 0u) { // after its voices are counted, so main never sees the play neither posted nor reading
        US_STORE_REL(&s.a_taken[tag - 1u], s.a_taken[tag - 1u] + 1u);
    }
}

US_THREADS(audio)
static void apply_volume(const cmd_t *c) {
    us_audio_chan_t *ch = &s.chan[c->chan];
    if (ch->kind == (uint8_t)US_AUDIO_KIND_NONE || ch->tail != 0u) {
        return;
    }
    const int32_t now = us_audio_ramp_at(&ch->ramp, ch->ramp.done);
    const int32_t to = (int32_t)(c->level << 8u);
    if (ch->kind == (uint8_t)US_AUDIO_KIND_STREAM) {
        ch->ramp = (us_audio_ramp_t){now, to, us_audio_samples_of(c->ms), 0};
    } else {
        // every other change of a clip steps once per grain by its share, steeper than the cap where its time
        // demands, so it ends on time; an instant one in its pickup grain (ruling W4-R8)
        ch->ramp = (us_audio_ramp_t){now, to, us_audio_grains_of(c->ms), 0};
        ch->dirty = 1;
    }
}

US_THREADS(audio)
static void apply_stop(const cmd_t *c) {
    us_audio_chan_t *ch = &s.chan[c->chan];
    if (ch->kind == (uint8_t)US_AUDIO_KIND_NONE || ch->tail != 0u) {
        return;
    }
    if (c->ms == 0u) {
        stop_now(c->chan);
        return;
    }
    ch->tail = 1;
    const int32_t now = us_audio_ramp_at(&ch->ramp, ch->ramp.done);
    if (ch->kind == (uint8_t)US_AUDIO_KIND_STREAM) {
        ch->ramp = (us_audio_ramp_t){now, 0, us_audio_samples_of(c->ms), 0};
    } else {
        // a clip's fade-out is its voices' release, smooth per sample (audio.md section 6); the volume holds
        ch->ramp = (us_audio_ramp_t){now, now, 0, 0};
        ch->dirty = 0;
        us_audio_clip_stop(s.voice, ch, us_audio_samples_of(c->ms), &s.n);
    }
}

US_THREADS(audio)
static void apply_commands(uint32_t grain) {
    const cmd_t *c;
    while ((c = us_mem_ring_peek(&s.cmds)) != NULL) {
        switch (c->kind) {
        case CMD_PLAY:
            apply_play(c, grain);
            break;
        case CMD_VOLUME:
            apply_volume(c);
            break;
        case CMD_STOP:
            apply_stop(c);
            break;
        case CMD_STOP_ALL:
            for (uint32_t i = 0; i < CHANS; i++) {
                stop_now(i);
            }
            break;
        case CMD_REPLAY: // the backlog channel's sound stops now; the replay's reads wait for its voices' ends
            stop_now(REPLAY_CHAN);
            us_audio_replay_begin(&c->sound.mp3.asset);
            break;
        case CMD_REPLAY_STOP: // its reads cancelled, its voice silent at once
            if (us_audio_replay_end()) {
                stop_now(REPLAY_CHAN);
            }
            break;
        default: // CMD_MASTERS
            s.a_master[0] = c->level;
            s.a_master[1] = c->ms;
            s.a_master[2] = (uint32_t)c->pan;
            for (uint32_t i = 0; i < CHANS; i++) {
                s.chan[i].dirty = s.chan[i].kind == (uint8_t)US_AUDIO_KIND_CLIP ? 1u : 0u;
            }
            break;
        }
        us_mem_ring_release(&s.cmds);
    }
}

// The backlog's replay, once its voice's blocks have landed in the replay slot (replay.c): played on its channel
// at full level, replacing what the channel plays.
US_THREADS(audio)
static void replay(uint32_t grain) {
    us_audio_clip_t clip;
    if (!us_audio_replay_step(s.voice, REPLAY_CHAN, &clip, &s.n)) {
        return;
    }
    cmd_t c;
    c.kind = CMD_PLAY;
    c.chan = REPLAY_CHAN;
    c.level = US_AUDIO_LEVEL_FULL;
    c.ms = 0;
    c.pan = 0;
    c.sound.asset = 0;
    c.sound.stream = false;
    c.sound.clip = clip;
    apply_play(&c, grain);
    us_audio_replay_playing(s.chan[REPLAY_CHAN].kind == (uint8_t)US_AUDIO_KIND_CLIP ? s.chan[REPLAY_CHAN].plays : 0u);
}

// ---- the grain -------------------------------------------------------------------------------------

// Each clip's volume ramp takes its step of this grain, and every changed volume goes to its voices before
// the SAS mixes (the first step lands in the grain that picks the command up).
US_THREADS(audio)
static void step_clips(void) {
    for (uint32_t i = 0; i < CHANS; i++) {
        us_audio_chan_t *ch = &s.chan[i];
        if (ch->kind != (uint8_t)US_AUDIO_KIND_CLIP || ch->tail != 0u) {
            continue;
        }
        if (ch->ramp.done < ch->ramp.span) {
            ch->ramp.done++;
            ch->dirty = 1;
        }
        if (ch->dirty != 0u) {
            us_audio_clip_volumes(ch, master_of(ch), &s.n);
            ch->dirty = 0;
        }
    }
}

// A stream's grain came up short (its ring ran dry: silence, US_E_AUDIO_UNDERRUN): counted, in diag too, and the
// first grain of each run logged.
US_THREADS(audio)
static void dry(us_audio_strm_t *st) {
    US_AUDIO_BUMP(s.n.c_underruns);
    us_diag_count(US_DIAG_UNDERRUNS, 1);
    if (st->dry == 0u) {
        us_diag_log("audio: stream ring dry", US_E_AUDIO_UNDERRUN, (int32_t)st->asset.id);
    }
    st->dry = 1;
}

// Every stream posts its reads, decodes and adds grain `grain` into the accumulator; the PCM is it saturated.
US_THREADS(audio)
static void mix_streams(int16_t *pcm, uint32_t grain, uint64_t now_us) {
    int32_t *acc = s.a_acc;
    // through a volatile pointer, so the compiler cannot make the loop a libc memset (C-THR-4: no libc here)
    volatile int32_t *zero = acc;
    for (uint32_t i = 0; i < 2u * US_AUDIO_GRAIN; i++) {
        zero[i] = 0;
    }
    for (uint32_t i = 0; i < STREAMS; i++) {
        us_audio_strm_t *st = &s.strm[i];
        if (!us_audio_strm_feed(st, i, now_us, &s.n)) {
            stop_now(st->chan); // a header it cannot use: the stream stops (audio.md section 9)
            continue;
        }
        if (st->active == 0u) {
            continue;
        }
        if (!us_audio_strm_fill(st, i, &s.a_fifo[i], &s.n)) {
            stop_now(st->chan); // a second decode error: the stream is muted for good (audio.md section 9)
            continue;
        }
        const us_audio_chan_t *ch = &s.chan[st->chan];
        const bool was = st->started != 0u;
        const uint32_t mixed = us_audio_strm_mix(st, &s.a_fifo[i], acc, ch, master_of(ch));
        if (!was && mixed != 0u) {
            sounded(st->chan, st->play, grain); // its first mixed sample is its start sample, at the grain's first
        }
        if (mixed < US_AUDIO_GRAIN && st->ended == 0u && was) {
            dry(st); // its frames are late: silence, and it goes on where it was
        } else {
            st->dry = 0;
        }
    }
    for (uint32_t i = 0; i < 2u * US_AUDIO_GRAIN; i++) {
        const int32_t v = acc[i];
        pcm[i] = (int16_t)(v > INT16_MAX ? INT16_MAX : (v < INT16_MIN ? INT16_MIN : v));
    }
}

// After the mix: the streams' ramps move on by the grain (a stream's fade-in waits for its first sample, which
// its header's and first chunk's reads delay: README "Streams and the loader"); a fade-out that reached silence
// and a stream that played its last sample stop; clips whose voices all ended free their channel.
US_THREADS(audio)
static void advance(uint32_t grain) {
    for (uint32_t i = 0; i < CHANS; i++) {
        us_audio_chan_t *ch = &s.chan[i];
        if (ch->kind != (uint8_t)US_AUDIO_KIND_STREAM) {
            continue;
        }
        const us_audio_strm_t *st = &s.strm[ch->slot];
        const uint32_t left = ch->ramp.span - (ch->ramp.done < ch->ramp.span ? ch->ramp.done : ch->ramp.span);
        if (st->started != 0u || ch->tail != 0u) {
            ch->ramp.done += left < US_AUDIO_GRAIN ? left : US_AUDIO_GRAIN;
        }
        if ((ch->tail != 0u && left <= US_AUDIO_GRAIN) || (st->ended != 0u && st->fifo_count == 0u)) {
            stop_now(i);
        }
    }
    const uint64_t ended = us_audio_clip_ended(s.voice, grain, s.ended_play, s.a_voices, &s.n);
    for (uint32_t i = 0; i < CHANS; i++) {
        if ((ended >> i & 1u) == 0u) {
            continue;
        }
        finish(i, s.ended_play[i]);
        us_audio_chan_t *ch = &s.chan[i];
        if (ch->kind == (uint8_t)US_AUDIO_KIND_CLIP && ch->plays == s.ended_play[i]) {
            ch->kind = (uint8_t)US_AUDIO_KIND_NONE;
            ch->tail = 0;
        }
        us_audio_replay_ended(i == REPLAY_CHAN ? s.ended_play[i] : 0u);
    }
}

// ---- suspend and resume (audio.md section 8) ------------------------------------------------------

// Parks the thread: each clip's block position is recorded (a stream's position is kept as it plays).
US_THREADS(audio)
static void park(uint32_t grain) {
    for (uint32_t i = 0; i < CHANS; i++) {
        us_audio_chan_t *ch = &s.chan[i];
        if (ch->kind == (uint8_t)US_AUDIO_KIND_CLIP) {
            const us_audio_voice_t *v = &s.voice[ch->voice[0]];
            ch->block = (grain - v->grain) * US_AUDIO_GRAIN / US_FORMATS_ASSET_CLIP_ADPCM_BLOCK_SAMPLES;
        }
    }
}

// After us_snd_resume (every SAS voice silent and free): each clip still playing is keyed on again at its block, a
// fade-out's is let go (its play finishes), and each stream re-seeks to its position.
US_THREADS(audio)
static void unpark(uint32_t grain) {
    for (uint32_t v = 0; v < VOICES; v++) {
        us_audio_voice_t *vv = &s.voice[v];
        if (vv->busy != 0u && vv->tag != 0u) {
            US_STORE_REL(&s.a_voices[vv->tag - 1u], s.a_voices[vv->tag - 1u] - 1u);
        }
        vv->busy = 0;
    }
    for (uint32_t i = 0; i < CHANS; i++) {
        us_audio_chan_t *ch = &s.chan[i];
        if (ch->kind != (uint8_t)US_AUDIO_KIND_CLIP) {
            continue;
        }
        if (ch->tail != 0u || !us_audio_clip_start(s.voice, ch, ch->block, 0, grain, master_of(ch), s.a_voices, &s.n)) {
            ch->kind = (uint8_t)US_AUDIO_KIND_NONE;
            ch->tail = 0;
            finish(i, ch->plays);
            continue;
        }
        ch->dirty = 1;
    }
    for (uint32_t i = 0; i < STREAMS; i++) {
        if (s.strm[i].active != 0u && !us_audio_strm_reseek(&s.strm[i], i)) {
            US_AUDIO_BUMP(s.n.c_decode);
            stop_now(s.strm[i].chan);
        }
    }
}

// Acts on the suspend or resume main asked for; true while the thread is parked (the grain does nothing).
US_THREADS(audio)
static bool parked(uint32_t grain) {
    const uint32_t ask = US_LOAD_ACQ(&s.a_ask);
    const uint32_t parked_at = s.a_parked;
    if ((ask & 1u) == 0u && ask != parked_at) {
        park(grain);
        US_STORE_REL(&s.a_parked, ask);
        return true;
    }
    if ((ask & 1u) != 0u && (parked_at & 1u) == 0u && parked_at != 0u) {
        unpark(grain);
        US_STORE_REL(&s.a_parked, ask);
        return false;
    }
    return (ask & 1u) == 0u && ask != 0u;
}

void us_audio_grain(void) {
    const uint64_t t0 = us_sys_time_us();
    const uint32_t grain = s.n.c_grains;
    const uint32_t at = s.a_out_at * US_AUDIO_GRAIN_BYTES;
    if (parked(grain)) {
        return;
    }
    apply_commands(grain);
    replay(grain);
    step_clips();
    mix_streams((int16_t *)s.a_out.ptr + (size_t)s.a_out_at * 2u * US_AUDIO_GRAIN, grain, t0);
    if (us_snd_sas_mix(&s.a_out, at) != US_OK) {
        US_AUDIO_BUMP(s.n.c_decode); // the grain still goes out with its streams
    }
    advance(grain);
    const uint64_t took = us_sys_time_us() - t0;
    if (took > GRAIN_US) {
        US_AUDIO_BUMP(s.n.c_late);
    }
    if (took > s.n.c_max_us) {
        US_STORE_REL(&s.n.c_max_us, took > UINT32_MAX ? UINT32_MAX : (uint32_t)took);
    }
    if (us_snd_out_write(&s.a_out, at) != US_OK) {
        US_AUDIO_BUMP(s.n.c_decode);
    }
    s.a_out_at ^= 1u;
    US_AUDIO_BUMP(s.n.c_grains);
}

void us_audio_thread(void *arg) {
    (void)arg;
    while (US_LOAD_ACQ(&s.a_halt) == 0u) {
        us_audio_grain();
        if (us_audio_parked()) {
            us_sys_sleep_us(PARKED_US); // nothing plays while the PSP sleeps: no grain to output
        }
    }
    US_STORE_REL(&s.a_halted, 1u);
}

// ---- main's side -----------------------------------------------------------------------------------

// The mixer's state at boot, before the audio thread starts (a boot again, as the host harnesses do, starts over):
// every channel, decoder slot, voice and counter at its start.
US_THREADS(main)
static void reset(void) {
    for (uint32_t i = 0; i < CHANS; i++) {
        s.chan[i] = (us_audio_chan_t){0};
        s.a_fin[i] = 0;
        s.a_snd_play[i] = 0;
        s.a_snd_grain[i] = 0;
        s.ended_play[i] = 0;
    }
    for (uint32_t i = 0; i < STREAMS; i++) {
        s.strm[i] = (us_audio_strm_t){0};
        s.a_landed[i] = 0;
    }
    for (uint32_t v = 0; v < VOICES; v++) {
        s.voice[v] = (us_audio_voice_t){0};
    }
    for (uint32_t t = 0; t < TAGS; t++) {
        s.a_posted[t] = 0;
        s.a_taken[t] = 0;
        s.a_voices[t] = 0;
    }
    s.n = (us_audio_counts_t){0};
    s.a_halt = 0;
    s.a_ask = 0;
}

us_err_t us_audio_init(us_mem_arena_t *arena) {
    void *slots = NULL;
    void *acc = NULL;
    reset();
    us_err_t err = us_mem_arena_take(arena, CMDS * (uint32_t)sizeof(cmd_t), 8u, &slots);
    for (uint32_t i = 0; i < STREAMS && err == US_OK; i++) {
        err = us_mem_arena_take_dma(arena, FIFO_SIZE, &s.a_fifo[i]);
        if (err == US_OK) {
            err = us_mem_arena_take_dma(arena, US_BUDGET_AUDIO_STREAM_RING_BYTES, &s.strm[i].ring);
        }
        if (err == US_OK) {
            err = us_mem_arena_take_dma(arena, US_BUDGET_AUDIO_STREAM_META_BYTES, &s.strm[i].meta);
        }
        s.strm[i].reads.landed = &s.a_landed[i];
    }
    if (err == US_OK) {
        err = us_mem_arena_take_dma(arena, 2u * US_AUDIO_GRAIN_BYTES, &s.a_out);
    }
    if (err == US_OK) {
        err = us_mem_arena_take(arena, 2u * US_AUDIO_GRAIN * (uint32_t)sizeof(int32_t), 8u, &acc);
    }
    if (err == US_OK) {
        err = us_audio_clipmem_init(arena);
    }
    if (err == US_OK) {
        err = us_audio_replay_init(arena);
    }
    if (err != US_OK) {
        return err;
    }
    us_mem_ring_init(&s.cmds, slots, (uint32_t)sizeof(cmd_t), CMDS);
    s.a_acc = acc;
    us_audio_masters(US_AUDIO_LEVEL_FULL, US_AUDIO_LEVEL_FULL, US_AUDIO_LEVEL_FULL);
    return US_OK;
}

void us_audio_halt(void) {
    US_STORE_REL(&s.a_halt, 1u);
}

bool us_audio_halted(void) {
    return US_LOAD_ACQ(&s.a_halted) != 0u;
}

// The suspend and resume word: its count goes up by one per ask, its low bit says resume (1) or suspend (0).
US_THREADS(main)
static void ask(uint32_t resume) {
    US_STORE_REL(&s.a_ask, (((s.a_ask >> 1u) + 1u) << 1u) | resume);
}

void us_audio_suspend(void) {
    ask(0u);
}

bool us_audio_parked(void) {
    const uint32_t p = US_LOAD_ACQ(&s.a_parked);
    return p != 0u && (p & 1u) == 0u;
}

void us_audio_resume(void) {
    ask(1u);
}

US_THREADS(main)
static cmd_t *claim(uint32_t kind, uint32_t chan);

void us_audio_post_replay(const us_pack_asset_t *asset) {
    cmd_t *c = claim(asset != NULL ? CMD_REPLAY : CMD_REPLAY_STOP, REPLAY_CHAN);
    if (asset != NULL) {
        c->sound.mp3.asset = *asset;
    }
    us_mem_ring_publish(&s.cmds);
}

bool us_audio_clip_readers(uint32_t tag) {
    US_ASSERT(tag >= 1u && tag <= TAGS);
    // taken before the voices: apply_play counts a play's voices before it publishes the play as taken
    const uint32_t taken = US_LOAD_ACQ(&s.a_taken[tag - 1u]);
    const uint32_t voices = US_LOAD_ACQ(&s.a_voices[tag - 1u]);
    return s.a_posted[tag - 1u] != taken || voices != 0u;
}

// The next command slot, its fields cleared but `kind` and `chan`; the ring never fills while the thread runs.
US_THREADS(main)
static cmd_t *claim(uint32_t kind, uint32_t chan) {
    cmd_t *c = us_mem_ring_claim(&s.cmds);
    US_ASSERT(c != NULL);
    *c = (cmd_t){.kind = kind, .chan = chan};
    return c;
}

// The package's sound is what the converter wrote and re-read; a sound outside its format is a bug (US_ASSERT):
// a clip's blocks inside its buffers, its tag in range; a stream's asset not empty (its header is checked on the
// audio thread when it lands: a stream whose header cannot be used stops, logged).
US_THREADS(main)
static void check_sound(const us_audio_sound_t *sound) {
    if (!sound->stream) {
        const us_audio_clip_t *c = &sound->clip;
        const uint64_t bytes = (uint64_t)c->blocks * US_FORMATS_ASSET_CLIP_ADPCM_BLOCK_BYTES;
        US_ASSERT(c->left.ptr != NULL && c->blocks != 0u && bytes <= c->left.bytes && c->tag <= TAGS);
        US_ASSERT(c->right.ptr == NULL || bytes <= c->right.bytes);
        return;
    }
    US_ASSERT(sound->mp3.asset.size >= (uint32_t)sizeof(us_asset_stream_t));
}

void us_audio_play(us_audio_family_t family, uint32_t channel, const us_audio_sound_t *sound, uint32_t level,
                   uint32_t fade_ms, int32_t pan) {
    US_ASSERT(level <= US_AUDIO_LEVEL_FULL);
    check_sound(sound);
    cmd_t *c = claim(CMD_PLAY, chan_of(family, channel));
    c->level = level;
    c->ms = fade_ms;
    c->pan = pan;
    c->sound = *sound;
    if (!sound->stream && sound->clip.tag != 0u) {
        s.a_posted[sound->clip.tag - 1u]++;
    }
    us_mem_ring_publish(&s.cmds);
}

void us_audio_volume(us_audio_family_t family, uint32_t channel, uint32_t level, uint32_t time_ms) {
    US_ASSERT(level <= US_AUDIO_LEVEL_FULL);
    cmd_t *c = claim(CMD_VOLUME, chan_of(family, channel));
    c->level = level;
    c->ms = time_ms;
    us_mem_ring_publish(&s.cmds);
}

void us_audio_stop(us_audio_family_t family, uint32_t channel, uint32_t fade_ms) {
    cmd_t *c = claim(CMD_STOP, chan_of(family, channel));
    c->ms = fade_ms;
    us_mem_ring_publish(&s.cmds);
}

void us_audio_stop_all(void) {
    (void)claim(CMD_STOP_ALL, 0);
    us_mem_ring_publish(&s.cmds);
}

void us_audio_masters(uint32_t music, uint32_t se, uint32_t voice) {
    US_ASSERT(music <= US_AUDIO_LEVEL_FULL && se <= US_AUDIO_LEVEL_FULL && voice <= US_AUDIO_LEVEL_FULL);
    cmd_t *c = claim(CMD_MASTERS, 0);
    c->level = music;
    c->ms = se;
    c->pan = (int32_t)voice;
    us_mem_ring_publish(&s.cmds);
}

// ---- answers ---------------------------------------------------------------------------------------

uint64_t us_audio_clock_samples(void) {
    return (uint64_t)US_LOAD_ACQ(&s.n.c_grains) * US_AUDIO_GRAIN;
}

uint32_t us_audio_finished(us_audio_family_t family, uint32_t channel) {
    return US_LOAD_ACQ(&s.a_fin[chan_of(family, channel)]);
}

uint64_t us_audio_sounded(us_audio_family_t family, uint32_t channel, uint32_t play) {
    const uint32_t ci = chan_of(family, channel);
    const uint32_t before = US_LOAD_ACQ(&s.a_snd_play[ci]);
    const uint32_t grain = US_LOAD_ACQ(&s.a_snd_grain[ci]);
    const uint32_t after = US_LOAD_ACQ(&s.a_snd_play[ci]); // the same play on both sides: the grain is its own
    return play != 0u && before == play && after == play ? (uint64_t)grain * US_AUDIO_GRAIN : UINT64_MAX;
}

us_audio_stats_t us_audio_stats(void) {
    return (us_audio_stats_t){
        .grains = US_LOAD_ACQ(&s.n.c_grains),
        .underruns = US_LOAD_ACQ(&s.n.c_underruns),
        .late_grains = US_LOAD_ACQ(&s.n.c_late),
        .max_grain_us = US_LOAD_ACQ(&s.n.c_max_us),
        .decode_errors = US_LOAD_ACQ(&s.n.c_decode),
        .degrade_stops = US_LOAD_ACQ(&s.n.c_degrade),
        .voice_shortages = US_LOAD_ACQ(&s.n.c_shortage),
        .end_flag_misses = US_LOAD_ACQ(&s.n.c_end_misses),
        .refills = US_LOAD_ACQ(&s.n.c_refills),
        .bad_streams = US_LOAD_ACQ(&s.n.c_bad),
    };
}
