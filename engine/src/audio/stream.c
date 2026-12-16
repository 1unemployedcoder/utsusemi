// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: audio.md sections 1, 2, 4 and 5 (the decoder delay, the priming frames a seek decodes and
// drops, loops laid out in decode order, the frame index, the stream ring of three chunks refilled through the
// loader's audio ring with the dry-ring deadline), spec/formats.toml [asset.stream] and the layout
// converter/src/utsusemi/psp/mp3.py writes (the header, the index - a u32 offset per group of frames, then a padding
// bit per frame -, the frames from data_offset), loader.h (the landing word: reads on one word land in the order
// posted), Stage 0's loop seek (bench/src/audiotest.c test_raw: two priming frames without a decoder reset are
// bit-exact at a loop's jump), the cold decode (bench/src/codectest.c: a reset decoder holds no bit reservoir, and the
// PSP's decoder refuses a frame whose main data starts in frames it has not decoded since; PPSSPP's tolerates it) and
// the seek after a reset whose priming frames' results are ignored (Stage 0's audio.raw.k2_reset, T-HW-REG's
// reg.mp3.seek: the target bit-exact on the PSP).
// A stream decoder slot: the header and frame index read into the slot's header buffer, the feed that reads the
// stream's frames into the ring's chunks in plan order, the decode plan of which frame to decode next and which
// decoded samples to keep (sample-exact starts and loops, INV-AUD-1), the decodes into the PCM FIFO, and the mix of
// its samples into the grain at per-sample linear gains (audio.md section 6).

#include <stddef.h>

#include "audio/audio_int.h"
#include "base/us_assert.h"
#include "diag/diag.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "loader/loader.h"
#include "snd/snd.h"

#define SPF         US_SND_MP3_SAMPLES
#define PRIMING     US_BUDGET_AUDIO_MP3_PRIMING_FRAMES
#define EVERY       US_FORMATS_ASSET_STREAM_INDEX_EVERY_FRAMES
#define FRAME_BYTES US_BUDGET_AUDIO_MP3_FRAME_BYTES
#define SLOTS       US_AUDIO_FIFO_SLOTS
#define CHUNKS      US_AUDIO_RING_CHUNKS
#define CHUNK       US_AUDIO_CHUNK_BYTES
#define NO_LOOP     UINT32_MAX // asset.stream loop_start of a stream that does not loop
#define Q15_ONE     32768
// A frame's play time in microseconds, rounded down: the deadline of a chunk is the time the frames before it play.
#define FRAME_US ((uint32_t)((uint64_t)SPF * 1000000u / US_BUDGET_AUDIO_MIX_RATE_HZ))

_Static_assert(SPF <= UINT16_MAX, "a FIFO slot's sample positions fit 16 bits");
_Static_assert(CHUNK % US_DMA_ALIGN == 0u && CHUNK <= US_BUDGET_IO_CHUNK_BYTES, "a chunk is one read of granules");
_Static_assert(CHUNKS <= 255u, "the chunk count fits a byte");

// ---- the plans (INV-AUD-1) -------------------------------------------------------------------------

// The frames of the segment that keeps the decoded samples [from, to) (a decoded sample is the stream's sample
// plus its delay): from PRIMING frames before the frame that holds `from` (or frame 0, whose decoder needs no
// history) to the frame that holds to - 1, or the asset's last frame when the decoder's delay runs past it.
US_THREADS(audio)
static void segment(const us_audio_strm_t *st, uint32_t from, uint32_t to, uint32_t *first, uint32_t *last) {
    const uint32_t f = from / SPF;
    const uint32_t l = (to - 1u) / SPF;
    *first = f > PRIMING ? f - PRIMING : 0u;
    *last = l < st->nframes ? l : st->nframes - 1u;
}

// The end of the samples a segment from the start or a loop pass keeps: the loop's end, or the stream's end.
US_THREADS(audio)
static uint32_t span_end(const us_audio_strm_t *st) {
    return st->loops != 0u ? st->loop_end : st->total;
}

// Plans the decoder's segment that keeps the decoded samples [from, to): it decodes its frames, drops every sample
// before `from` (the priming frames' among them) and keeps to - from.
US_THREADS(audio)
static void plan(us_audio_strm_t *st, uint32_t from, uint32_t to) {
    uint32_t first = 0;
    segment(st, from, to, &first, &st->last);
    st->next = first;
    st->discard = from - first * SPF;
    st->keep = to - from;
}

// The feed's segment for the same samples: the frames it reads next.
US_THREADS(audio)
static void feed_plan(us_audio_strm_t *st, uint32_t from, uint32_t to) {
    segment(st, from, to, &st->fnext, &st->flast);
    st->fed = 0;
}

// Both plans from the stream's position: a looping stream's position past its loop's end is taken into the loop
// (a load's), a position at or past the end of one that does not loop leaves nothing to play.
US_THREADS(audio)
static void plans_from_pos(us_audio_strm_t *st) {
    if (st->loops != 0u && st->pos >= st->loop_end) {
        st->pos = st->loop_start + (st->pos - st->loop_start) % (st->loop_end - st->loop_start);
    }
    if (st->pos >= span_end(st)) {
        st->ended = 1;
        st->fed = 1;
        return;
    }
    plan(st, st->pos + st->delay, span_end(st) + st->delay);
    feed_plan(st, st->pos + st->delay, span_end(st) + st->delay);
}

// The frames a decoder reset before frame st->next leaves without their bit reservoir: the priming frames of a seek
// past the stream's first frames (frame 0 needs none, and the frames after it follow it).
US_THREADS(audio)
static uint8_t cold_after_reset(const us_audio_strm_t *st) {
    return st->next > 0u ? (uint8_t)PRIMING : 0u;
}

void us_audio_strm_start(us_audio_strm_t *st, const us_audio_stream_t *src) {
    us_audio_reads_leave(&st->reads); // the slot's last stream's reads, still out
    st->reads.tag++;
    st->asset = src->asset;
    st->pos = src->start_sample;
    st->headed = 0;
    st->asked = 0;
    st->ended = 0;
    st->started = 0;
    st->errors = 0;
    st->mute = 0;
    st->cold = 0;
    st->dry = 0;
    st->fed = 0;
    st->chunks = 0;
    st->head = 0;
    st->cbytes = 0;
    st->cdone = 0;
    st->fifo_head = 0;
    st->fifo_count = 0;
}

// ---- the frame index -------------------------------------------------------------------------------

// Frame k's length: FRAME_BYTES and its padding bit (audio.md section 4).
US_THREADS(audio)
static uint32_t frame_bytes(const us_audio_strm_t *st, uint32_t k) {
    const uint8_t *bits = st->index + (size_t)4u * st->groups;
    return FRAME_BYTES + ((uint32_t)bits[k >> 3u] >> (k & 7u) & 1u);
}

// Frame k's offset from the frames' start: its group's offset plus the frames before it in the group.
US_THREADS(audio)
static uint32_t frame_offset(const us_audio_strm_t *st, uint32_t k) {
    uint32_t off = us_le32(st->index + (size_t)4u * (k / EVERY));
    for (uint32_t i = k / EVERY * EVERY; i < k; i++) {
        off += frame_bytes(st, i);
    }
    return off;
}

// Reads the landed header and frame index (formats asset.stream); false when they cannot be used: another rate
// (INV-AUD-4), no frames, an index past the header buffer or the bytes read, a loop outside the samples, frames past
// the asset's end.
US_THREADS(audio)
static bool take_header(us_audio_strm_t *st) {
    us_asset_stream_t h;
    const uint8_t *m = st->meta.ptr;
    const uint32_t have = st->asset.size < st->meta.bytes ? st->asset.size : st->meta.bytes;
    if (have < (uint32_t)sizeof(us_asset_stream_t)) {
        return false;
    }
    us_asset_stream_read(m, &h);
    const uint32_t groups = (h.frames + EVERY - 1u) / EVERY;
    const uint64_t index_end = (uint64_t)h.index_offset + 4u * (uint64_t)groups + ((uint64_t)h.frames + 7u) / 8u;
    if (h.rate != US_BUDGET_AUDIO_MIX_RATE_HZ || h.frames == 0u || h.index_offset < sizeof(us_asset_stream_t) ||
        index_end > have || h.data_offset < index_end || h.data_offset > st->asset.size) {
        return false;
    }
    if (h.loop_start != NO_LOOP && (h.loop_start >= h.loop_end || h.loop_end > h.total_samples)) {
        return false;
    }
    st->index = m + h.index_offset;
    st->groups = groups;
    st->nframes = h.frames;
    st->data = h.data_offset;
    const uint64_t frames_end =
        (uint64_t)h.data_offset + frame_offset(st, h.frames - 1u) + frame_bytes(st, h.frames - 1u);
    if (frames_end > st->asset.size) {
        return false;
    }
    st->delay = h.decoder_delay;
    st->loops = h.loop_start != NO_LOOP ? 1u : 0u;
    st->loop_start = h.loop_start;
    st->loop_end = h.loop_end;
    st->total = h.total_samples;
    return true;
}

// ---- the feed --------------------------------------------------------------------------------------

// Whether read `seq` of the slot's landing word has landed (the word counts the slot's reads in posting order).
US_THREADS(audio)
static bool has_landed(const us_audio_strm_t *st, uint32_t seq) {
    return (int32_t)(US_LOAD_ACQ(st->reads.landed) - seq) > 0;
}

// Posts one read on the loader's audio ring: `bytes` at `offset` of the stream's asset into `dst` at `at`, due at
// `deadline_us`; its number on the landing word, or UINT32_MAX when the ring is full.
US_THREADS(audio)
static uint32_t post(us_audio_strm_t *st, uint32_t offset, uint32_t bytes, const us_dma_buf_t *dst, uint32_t at,
                     uint64_t deadline_us, us_audio_counts_t *n) {
    us_loader_req_t r;
    r.asset = st->asset;
    r.offset = offset;
    r.bytes = bytes;
    r.dst = *dst;
    r.dst_offset = at;
    r.head = bytes;
    r.pool = NULL;
    r.chain = NULL;
    r.first_block = 0;
    r.deadline_us = deadline_us;
    r.cls = US_LOADER_STREAM;
    r.tag = st->reads.tag;
    r.reply.ring = NULL;
    r.reply.landed = st->reads.landed;
    if (!us_loader_submit_audio(&r)) {
        return UINT32_MAX;
    }
    US_AUDIO_BUMP(n->c_refills);
    return st->reads.posted++;
}

// The frames in the ring not decoded yet.
US_THREADS(audio)
static uint32_t buffered(const us_audio_strm_t *st) {
    uint32_t f = 0;
    for (uint32_t i = 0; i < st->chunks; i++) {
        f += st->chunk[(st->head + i) % CHUNKS].count;
    }
    return f - st->cdone;
}

// Posts the next chunk: the feed's next frames that fit a chunk, up to its segment's last; then the feed moves on
// to the loop's segment, or has fed every frame. False when the loader's ring is full.
US_THREADS(audio)
static bool feed_chunk(us_audio_strm_t *st, uint64_t now_us, us_audio_counts_t *n) {
    const uint32_t first = st->fnext;
    const uint32_t offset = frame_offset(st, first);
    uint32_t bytes = 0;
    uint32_t k = first;
    while (k <= st->flast && bytes + frame_bytes(st, k) <= CHUNK) {
        bytes += frame_bytes(st, k);
        k++;
    }
    const uint32_t c = (st->head + st->chunks) % CHUNKS;
    const uint32_t ahead_us = buffered(st) * FRAME_US; // at most the ring's frames: 32 bits
    const uint64_t due = now_us + ahead_us;
    const uint32_t seq = post(st, st->data + offset, bytes, &st->ring, c * CHUNK, due, n);
    if (seq == UINT32_MAX) {
        return false;
    }
    st->chunk[c] = (us_audio_chunk_t){first, k - first, seq};
    st->chunks++;
    st->fnext = k;
    if (k > st->flast) {
        if (st->loops != 0u) {
            feed_plan(st, st->loop_start + st->delay, st->loop_end + st->delay);
        } else {
            st->fed = 1;
        }
    }
    return true;
}

bool us_audio_strm_feed(us_audio_strm_t *st, uint32_t decoder, uint64_t now_us, us_audio_counts_t *n) {
    us_audio_reads_cancel(&st->reads);
    if (st->active == 0u) {
        return true;
    }
    if (st->asked == 0u) {
        const uint32_t bytes = st->asset.size < st->meta.bytes ? st->asset.size : st->meta.bytes;
        st->meta_seq = post(st, 0, bytes, &st->meta, 0, now_us, n);
        st->asked = st->meta_seq != UINT32_MAX ? 1u : 0u;
        return true;
    }
    if (st->headed == 0u) {
        if (!has_landed(st, st->meta_seq)) {
            return true;
        }
        if (!take_header(st)) {
            US_AUDIO_BUMP(n->c_bad);
            us_diag_log("audio: stream header", US_E_AUDIO_DECODE, (int32_t)st->asset.id);
            return false;
        }
        st->headed = 1;
        plans_from_pos(st);
        if (us_snd_mp3_reset(decoder) != US_OK) { // a start decodes from a fresh decoder; a loop's jump does not
            US_AUDIO_BUMP(n->c_decode);
            return false;
        }
        st->cold = cold_after_reset(st);
    }
    while (st->chunks < CHUNKS && st->fed == 0u && feed_chunk(st, now_us, n)) {
    }
    return true;
}

bool us_audio_strm_reseek(us_audio_strm_t *st, uint32_t decoder) {
    if (st->headed == 0u) {
        return true; // its header's read goes on after the resume (the loader reads a stopped read again)
    }
    us_audio_reads_leave(&st->reads);
    st->reads.tag++;
    st->chunks = 0;
    st->head = 0;
    st->cbytes = 0;
    st->cdone = 0;
    st->fifo_head = 0;
    st->fifo_count = 0;
    st->started = 0; // the refill after a resume is not an underrun
    st->mute = 0;
    st->ended = 0;
    plans_from_pos(st);
    st->cold = cold_after_reset(st);
    return us_snd_mp3_reset(decoder) == US_OK; // us_snd_resume re-created it: a reset as before any start
}

// ---- the decode ------------------------------------------------------------------------------------

// Frame k's place in the ring: the head chunk's next frame, landed. False when it has not landed yet.
US_THREADS(audio)
static bool frame_at(const us_audio_strm_t *st, uint32_t k, uint32_t *offset, uint32_t *bytes) {
    if (st->chunks == 0u) {
        return false;
    }
    const us_audio_chunk_t *c = &st->chunk[st->head];
    if (!has_landed(st, c->seq)) {
        return false;
    }
    US_ASSERT(k == c->first + st->cdone); // the feed and the decode plan walk the same segments
    *offset = st->head * CHUNK + st->cbytes;
    *bytes = frame_bytes(st, k);
    return true;
}

// The decoder took frame k off the head chunk: the chunk is free again once its last frame is taken.
US_THREADS(audio)
static void consumed(us_audio_strm_t *st, uint32_t bytes) {
    st->cbytes += bytes;
    st->cdone++;
    if (st->cdone == st->chunk[st->head].count) {
        st->head = (uint8_t)((st->head + 1u) % CHUNKS);
        st->chunks--;
        st->cbytes = 0;
        st->cdone = 0;
    }
}

// The samples the FIFO holds.
US_THREADS(audio)
static uint32_t avail(const us_audio_strm_t *st) {
    uint32_t n = 0;
    for (uint32_t i = 0; i < st->fifo_count; i++) {
        const uint32_t slot = (st->fifo_head + i) % SLOTS;
        n += (uint32_t)st->end[slot] - st->begin[slot];
    }
    return n;
}

// The decoded frame in FIFO slot `slot` against the plan: the samples still to drop are dropped, the kept ones
// queued; after the segment's last frame the plan moves on to the loop's start (no decoder reset: the frames
// keep coming in decode order) or the stream has no frame left.
US_THREADS(audio)
static void take(us_audio_strm_t *st, uint32_t slot, bool silent) {
    const uint32_t drop = st->discard < SPF ? st->discard : SPF;
    const uint32_t kept = st->keep < SPF - drop ? st->keep : SPF - drop;
    st->discard -= drop;
    st->keep -= kept;
    if (kept != 0u) {
        st->begin[slot] = (uint16_t)drop;
        st->end[slot] = (uint16_t)(drop + kept);
        st->silent[slot] = silent ? 1u : 0u;
        st->fifo_count++;
    }
    st->next++;
    if (st->keep == 0u || st->next > st->last) {
        if (st->loops != 0u) {
            plan(st, st->loop_start + st->delay, st->loop_end + st->delay);
        } else {
            st->ended = 1;
        }
    }
}

// A decode error (audio.md section 9): the first resets the decoder, whose next PRIMING frames then play as
// silence while it primes again (decoded without their bit reservoir: cold); the second, or a failed reset, stops the
// stream (false).
US_THREADS(audio)
static bool recover(us_audio_strm_t *st, uint32_t decoder, us_audio_counts_t *n) {
    st->errors++;
    if (st->errors > 1u) {
        return false;
    }
    if (us_snd_mp3_reset(decoder) != US_OK) {
        US_AUDIO_BUMP(n->c_decode);
        return false;
    }
    st->mute = PRIMING;
    st->cold = PRIMING;
    return true;
}

bool us_audio_strm_fill(us_audio_strm_t *st, uint32_t decoder, const us_dma_buf_t *fifo, us_audio_counts_t *n) {
    while (st->headed != 0u && avail(st) < US_AUDIO_GRAIN && st->fifo_count < SLOTS && st->ended == 0u) {
        uint32_t off = 0;
        uint32_t bytes = 0;
        if (!frame_at(st, st->next, &off, &bytes)) {
            break; // not landed yet: the mix comes up short, an underrun
        }
        const uint32_t slot = (st->fifo_head + st->fifo_count) % SLOTS;
        bool silent = st->mute != 0u;
        st->mute = (uint8_t)(st->mute - (silent ? 1u : 0u));
        const bool cold = st->cold != 0u;
        st->cold = (uint8_t)(st->cold - (cold ? 1u : 0u));
        const us_err_t err = us_snd_mp3_decode(decoder, &st->ring, off, bytes, fifo, slot * US_SND_MP3_PCM_BYTES);
        consumed(st, bytes);
        if (err != US_OK && cold) {
            silent = true; // the reservoir it lacked: no error, its samples are dropped or muted ones
        } else if (err != US_OK) {
            US_AUDIO_BUMP(n->c_decode);
            if (!recover(st, decoder, n)) {
                return false;
            }
            silent = true; // what a failed decode wrote is not sound
        }
        take(st, slot, silent);
    }
    return true;
}

// ---- the mix ---------------------------------------------------------------------------------------

// Adds the FIFO's next `count` samples into acc[0 .. 2 count) with each side's gain moving linearly from
// ga[side] to gb[side] over them (Q15; the step in Q30, so the ramp is per sample).
US_THREADS(audio)
static void run(us_audio_strm_t *st, const us_dma_buf_t *fifo, int32_t *acc, uint32_t count, const int32_t ga[2],
                const int32_t gb[2]) {
    if (count == 0u) {
        return;
    }
    int32_t fl = ga[0] * Q15_ONE;
    int32_t fr = ga[1] * Q15_ONE;
    const int32_t dl = (gb[0] - ga[0]) * Q15_ONE / (int32_t)count;
    const int32_t dr = (gb[1] - ga[1]) * Q15_ONE / (int32_t)count;
    uint32_t done = 0;
    while (done < count) {
        const uint32_t slot = st->fifo_head;
        const uint32_t have = (uint32_t)st->end[slot] - st->begin[slot];
        const uint32_t piece = count - done < have ? count - done : have;
        const int16_t *pcm = (const int16_t *)fifo->ptr + (size_t)(slot * SPF + st->begin[slot]) * 2u;
        int32_t *out = acc + (size_t)2u * done;
        if (st->silent[slot] != 0u) {
            fl += dl * (int32_t)piece;
            fr += dr * (int32_t)piece;
        }
        // the gains stay non-negative; a negative product's quotient rounds toward zero, no bias
        for (size_t j = 0; j < (size_t)piece * 2u && st->silent[slot] == 0u; j += 2u) {
            out[j] += pcm[j] * (fl / Q15_ONE) / Q15_ONE;
            out[j + 1u] += pcm[j + 1u] * (fr / Q15_ONE) / Q15_ONE;
            fl += dl;
            fr += dr;
        }
        st->begin[slot] = (uint16_t)(st->begin[slot] + piece);
        done += piece;
        if (st->begin[slot] == st->end[slot]) {
            st->fifo_head = (st->fifo_head + 1u) % SLOTS;
            st->fifo_count--;
        }
    }
}

uint32_t us_audio_strm_mix(us_audio_strm_t *st, const us_dma_buf_t *fifo, int32_t *acc, const us_audio_chan_t *ch,
                           uint32_t master) {
    const uint32_t have = avail(st);
    const uint32_t n = have < US_AUDIO_GRAIN ? have : US_AUDIO_GRAIN;
    if (n == 0u) {
        return 0;
    }
    // the ramp's samples at the grain's first sample: `done`; its part in this grain ramps, the rest holds
    const us_audio_ramp_t *r = &ch->ramp;
    const uint32_t ramping = r->span > r->done ? r->span - r->done : 0u;
    const uint32_t m = ramping < n ? ramping : n;
    const int32_t l0 = us_audio_ramp_at(r, r->done);
    const int32_t l1 = us_audio_ramp_at(r, r->done + m);
    const int32_t ga[2] = {us_audio_gain_q15(l0, master, ch->bal[0]), us_audio_gain_q15(l0, master, ch->bal[1])};
    const int32_t gb[2] = {us_audio_gain_q15(l1, master, ch->bal[0]), us_audio_gain_q15(l1, master, ch->bal[1])};
    run(st, fifo, acc, m, ga, gb);
    run(st, fifo, acc + (size_t)2u * m, n - m, gb, gb);
    st->started = 1;
    st->pos += n; // the position moves with the mixed samples, into the loop past its end
    while (st->loops != 0u && st->pos >= st->loop_end) {
        st->pos -= st->loop_end - st->loop_start;
    }
    return n;
}
