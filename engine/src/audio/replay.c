// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: audio.md sections 5 and 7 (the reserved replay slot, the backlog's voice replay on the backlog
// voice channel), ruling LR-28 (us_audio_replay), spec/formats.toml [asset.clip], loader.h (a landing word: reads
// on one word land in the order posted).
// The backlog's replay on the audio thread: the replay slot and its header granule, and the steps of one replay:
// once no voice plays the channel (nothing reads the slot any more), the voice's header, then its blocks into the
// slot, each read on the loader's audio ring as needed now; then the clip to play.

#include "audio/audio_int.h"
#include "base/us_assert.h"
#include "diag/diag.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "loader/loader.h"

#define VOICES US_BUDGET_SND_SAS_VOICES

// A replay's steps: none, waiting for the channel's voices to end, its header read, its blocks read.
enum { STEP_NONE = 0, STEP_IDLE = 1, STEP_HEAD = 2, STEP_BLOCKS = 3 };

// The replay's state; its reads land on its own word (set here: a constant, written by no thread).
static struct {
    us_dma_buf_t r_slot;      // owner: main
    us_dma_buf_t r_head;      // owner: main
    uint32_t r_step;          // owner: audio
    us_audio_reads_t r_reads; // owner: audio (a new tag for every replay, its landing word r_landed)
    uint32_t r_seq;           // owner: audio
    uint32_t r_blocks;        // owner: audio
    us_pack_asset_t r_asset;  // owner: audio
    uint32_t r_landed;        // owner: loader
} s = {.r_reads = {.landed = &s.r_landed}};

us_err_t us_audio_replay_init(us_mem_arena_t *arena) {
    us_err_t err = us_mem_arena_take_dma(arena, US_BUDGET_AUDIO_REPLAY_SLOT_BYTES, &s.r_slot);
    return err == US_OK ? us_mem_arena_take_dma(arena, US_DMA_ALIGN, &s.r_head) : err;
}

us_dma_buf_t us_audio_replay_slot(void) {
    return s.r_slot;
}

void us_audio_replay_begin(const us_pack_asset_t *asset) {
    us_audio_reads_leave(&s.r_reads); // the last replay's reads still out end at once (each step posts the cancels)
    s.r_reads.tag++;
    s.r_asset = *asset;
    s.r_step = STEP_IDLE;
}

// Posts one read: `bytes` at `offset` of the voice into `dst`; false when the loader's ring is full.
US_THREADS(audio)
static bool read(uint32_t offset, uint32_t bytes, const us_dma_buf_t *dst, us_audio_counts_t *n) {
    us_loader_req_t r;
    r.asset = s.r_asset;
    r.offset = offset;
    r.bytes = bytes;
    r.dst = *dst;
    r.dst_offset = 0;
    r.head = bytes;
    r.pool = NULL;
    r.chain = NULL;
    r.first_block = 0;
    r.deadline_us = 0;
    r.cls = US_LOADER_NOW; // the player asked: needed now, after the streams' refills
    r.tag = s.r_reads.tag;
    r.reply.ring = NULL;
    r.reply.landed = &s.r_landed;
    if (!us_loader_submit_audio(&r)) {
        return false;
    }
    s.r_seq = s.r_reads.posted++;
    US_AUDIO_BUMP(n->c_refills);
    return true;
}

bool us_audio_replay_step(const us_audio_voice_t *voices, uint32_t chan, us_audio_clip_t *out, us_audio_counts_t *n) {
    us_audio_reads_cancel(&s.r_reads);
    const bool landed = (int32_t)(US_LOAD_ACQ(&s.r_landed) - s.r_seq) > 0;
    if (s.r_step == STEP_IDLE) {
        for (uint32_t v = 0; v < VOICES; v++) {
            if (voices[v].busy != 0u && voices[v].chan == chan) {
                return false; // the slot may still be read
            }
        }
        s.r_step = read(0, (uint32_t)sizeof(us_asset_clip_t), &s.r_head, n) ? STEP_HEAD : STEP_IDLE;
    } else if (s.r_step == STEP_HEAD && landed) {
        us_asset_clip_t h;
        us_asset_clip_read(s.r_head.ptr, &h);
        const uint64_t bytes = (uint64_t)h.blocks * US_FORMATS_ASSET_CLIP_ADPCM_BLOCK_BYTES;
        if (h.blocks == 0u || bytes > s.r_slot.bytes || bytes + sizeof(us_asset_clip_t) > s.r_asset.size) {
            US_AUDIO_BUMP(n->c_bad); // a voice the slot cannot hold: the converter's slot size says none is
            us_diag_log("audio: replay voice", US_E_PACK_ASSET, (int32_t)s.r_asset.id);
            s.r_step = STEP_NONE;
            return false;
        }
        s.r_blocks = h.blocks;
        s.r_step = read((uint32_t)sizeof(us_asset_clip_t), (uint32_t)bytes, &s.r_slot, n) ? STEP_BLOCKS : STEP_HEAD;
    } else if (s.r_step == STEP_BLOCKS && landed) {
        out->left = s.r_slot;
        out->right.ptr = NULL;
        out->right.bytes = 0;
        out->blocks = s.r_blocks;
        out->loop = false;
        out->tag = 0;
        out->start_block = 0;
        s.r_step = STEP_NONE;
        return true;
    }
    return false;
}
