// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: audio.md sections 3, 4, 6 and 7 (a stereo clip as two voices, SAS loops on whole blocks,
// volumes and the ADSR attack and release, the SAS end flag as a check of the computed end), formats
// asset.clip (blocks of 28 samples in 16 bytes).
// The SAS voices of the clips: a clip's start on free voices (several voices may play one buffer: the loop
// pool's one buffer per looping asset, ADR-0024), a one-shot from a later block (a load's, a resume's), its volumes
// per side from its level, master and balance, its stop with a release, and the end flags that free voices, finish
// plays and count down the voices reading each buffer tag (INV-AUD-2's check).

#include <stddef.h>

#include "audio/audio_int.h"
#include "base/us_assert.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "snd/snd.h"

#define VOICES        US_BUDGET_SND_SAS_VOICES
#define BLOCK_BYTES   US_FORMATS_ASSET_CLIP_ADPCM_BLOCK_BYTES
#define BLOCK_SAMPLES US_FORMATS_ASSET_CLIP_ADPCM_BLOCK_SAMPLES

// A Q8 level times a master times a balance is 2^32 at full; full volume is 2^12.
_Static_assert(US_SND_VOLUME_MAX == 1u << 12u, "the volume's shift below");

// A side's SAS volume (0..US_SND_VOLUME_MAX) of a Q8 level, a master and a balance.
US_THREADS(audio)
static uint32_t sas_volume(int32_t level_q8, uint32_t master, uint32_t bal) {
    const uint32_t lm = ((uint32_t)level_q8 * master) >> 8u;
    return (lm * bal) >> 12u;
}

// The volumes per side of the channel's voice `v` now: a mono clip's voice plays both sides, a stereo clip's
// left voice the left side only and its right voice the right side.
US_THREADS(audio)
static void volumes(const us_audio_chan_t *ch, uint32_t v, uint32_t master, uint32_t *left, uint32_t *right) {
    const int32_t level = us_audio_ramp_at(&ch->ramp, ch->ramp.done);
    const uint32_t l = sas_volume(level, master, ch->bal[0]);
    const uint32_t r = sas_volume(level, master, ch->bal[1]);
    *left = ch->voices == 2u && v == 1u ? 0u : l;
    *right = ch->voices == 2u && v == 0u ? 0u : r;
}

// Whether voice `v` plays the channel's current play.
US_THREADS(audio)
static bool plays_for(const us_audio_voice_t *v, const us_audio_chan_t *ch) {
    return v->busy != 0u && v->chan == ch->id && v->play == ch->plays;
}

// The blocks of a DMA granule: a one-shot started past its first block starts on a granule (C-MEM-2).
#define GRANULE_BLOCKS (US_DMA_ALIGN / BLOCK_BYTES)

bool us_audio_clip_start(us_audio_voice_t *voices, us_audio_chan_t *ch, uint32_t block, uint32_t attack_samples,
                         uint32_t grain, uint32_t master, uint32_t *tag_voices, us_audio_counts_t *n) {
    const us_audio_clip_t *clip = &ch->clip;
    const uint32_t need = clip->right.ptr != NULL ? 2u : 1u;
    uint32_t got = 0;
    for (uint32_t v = 0; v < VOICES && got < need; v++) {
        if (voices[v].busy == 0u) {
            ch->voice[got++] = (uint8_t)v;
        }
    }
    if (got < need) {
        US_AUDIO_BUMP(n->c_shortage);
        return false;
    }
    ch->voices = (uint8_t)need;
    // a looping clip starts at its first block (README "Resume"); a one-shot at a granule at or before `block`
    const uint32_t from = clip->loop || block >= clip->blocks ? 0u : block / GRANULE_BLOCKS * GRANULE_BLOCKS;
    // the voice's last sample is in this grain plus its samples less one, in grains (both voices start in the
    // same grain, so a stereo clip's sides stay sample-aligned); its position counts from its first block
    const uint32_t end_grain = grain + ((clip->blocks - from) * BLOCK_SAMPLES - 1u) / US_AUDIO_GRAIN;
    const uint32_t at = grain - from * BLOCK_SAMPLES / US_AUDIO_GRAIN;
    for (uint32_t i = 0; i < need; i++) {
        const us_dma_buf_t *b = i == 0u ? &clip->left : &clip->right;
        us_snd_voice_t sv = {{(uint8_t *)b->ptr + (size_t)from * BLOCK_BYTES, b->bytes - from * BLOCK_BYTES},
                             (clip->blocks - from) * BLOCK_BYTES,
                             clip->loop,
                             0,
                             0,
                             attack_samples};
        volumes(ch, i, master, &sv.left, &sv.right);
        if (us_snd_voice_start(ch->voice[i], &sv) != US_OK) {
            US_AUDIO_BUMP(n->c_decode);
            if (i == 0u) {
                return false;
            }
            // the left voice already plays: it stops at once, and its end flag finishes the play
            ch->voices = 1;
            ch->tail = 1;
            voices[ch->voice[0]].stopped = 1;
            if (us_snd_voice_stop(ch->voice[0], 0) != US_OK) {
                US_AUDIO_BUMP(n->c_decode);
            }
            return true;
        }
        us_audio_voice_t *vv = &voices[ch->voice[i]];
        vv->busy = 1;
        vv->chan = ch->id;
        vv->stopped = 0;
        vv->loops = clip->loop ? 1u : 0u;
        vv->tag = (uint8_t)clip->tag;
        vv->play = ch->plays;
        vv->end_grain = end_grain;
        vv->grain = at;
        if (clip->tag != 0u) {
            US_STORE_REL(&tag_voices[clip->tag - 1u], tag_voices[clip->tag - 1u] + 1u);
        }
    }
    return true;
}

void us_audio_clip_volumes(const us_audio_chan_t *ch, uint32_t master, us_audio_counts_t *n) {
    for (uint32_t i = 0; i < ch->voices && i < 2u; i++) {
        uint32_t left = 0;
        uint32_t right = 0;
        volumes(ch, i, master, &left, &right);
        if (us_snd_voice_volume(ch->voice[i], left, right) != US_OK) {
            US_AUDIO_BUMP(n->c_decode);
        }
    }
}

void us_audio_clip_stop(us_audio_voice_t *voices, const us_audio_chan_t *ch, uint32_t release_samples,
                        us_audio_counts_t *n) {
    for (uint32_t i = 0; i < ch->voices && i < 2u; i++) {
        us_audio_voice_t *v = &voices[ch->voice[i]];
        if (!plays_for(v, ch)) {
            continue; // it ended already (and may play another channel's clip by now)
        }
        v->stopped = 1;
        if (us_snd_voice_stop(ch->voice[i], release_samples) != US_OK) {
            US_AUDIO_BUMP(n->c_decode);
        }
    }
}

uint64_t us_audio_clip_ended(us_audio_voice_t *voices, uint32_t grain, uint32_t *ended_play, uint32_t *tag_voices,
                             us_audio_counts_t *n) {
    const uint32_t flags = us_snd_voice_ended();
    uint64_t mask = 0;
    for (uint32_t v = 0; v < VOICES; v++) {
        us_audio_voice_t *vv = &voices[v];
        if (vv->busy == 0u || (flags >> v & 1u) == 0u) {
            continue;
        }
        vv->busy = 0;
        if (vv->tag != 0u) {
            US_STORE_REL(&tag_voices[vv->tag - 1u], tag_voices[vv->tag - 1u] - 1u); // the SAS reads its buffer no more
        }
        // a one-shot's end flag agrees with its computed end within one grain (INV-AUD-2); auto mode never waits
        // for the flag, so a miss is only counted
        if (vv->stopped == 0u && vv->loops == 0u && (grain < vv->end_grain || grain > vv->end_grain + 1u)) {
            US_AUDIO_BUMP(n->c_end_misses);
        }
        bool more = false;
        for (uint32_t w = 0; w < VOICES; w++) {
            more = more || (voices[w].busy != 0u && voices[w].chan == vv->chan && voices[w].play == vv->play);
        }
        if (!more) {
            const uint64_t bit = (uint64_t)1u << vv->chan;
            ended_play[vv->chan] =
                (mask & bit) != 0u && ended_play[vv->chan] > vv->play ? ended_play[vv->chan] : vv->play;
            mask |= bit;
        }
    }
    return mask;
}
