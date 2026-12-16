// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Format facts: the PSMF stream is whole 2048-byte packs cut into pack groups, one per IDR picture, each
// group's first pack opening with its system header and AU table (analysis note A-7 sections 3.1 to 3.3).
// The movie's reads and the ring's feed (video_int.h us_video_reads_t; resources.md section 3): the asset read in
// chunks through the loader into the staged buffers, each posted while a buffer is free with the stream class's
// deadline (when the ring would run dry at the movie's mean byte rate), all landing on one word in their order; mpeg's
// feed copying the next packs from the landed reads into the ring (the main thread's copy, no file IO), noting each
// pack group it passes (where a restart after a sleep may begin) and waiting when the frames drawn keep too many.

#include <stddef.h>

#include "base/us_assert.h"
#include "gen/us_formats.h"
#include "gen/us_vram.h"
#include "loader/loader.h"
#include "sys/sys.h"
#include "video/video_int.h"

#define CHUNK  US_BUDGET_IO_CHUNK_BYTES
#define STAGED US_BUDGET_VIDEO_STAGED_CHUNKS
#define PACKET US_MPEG_PACKET_BYTES
#define GROUPS US_VIDEO_GROUPS

_Static_assert(STAGED >= 2u, "a chunk read while the ring takes from another");
_Static_assert(CHUNK % PACKET == 0u && CHUNK % US_FORMATS_META_SECTOR == 0u, "a chunk is whole packs");

// ---- the reads ------------------------------------------------------------------------------------------------------

uint32_t us_video_reads_landed(const us_video_reads_t *r) {
    return US_LOAD_ACQ(&r->ends) - r->base;
}

// The reply every read of the movie names.
static us_loader_reply_t reply(us_video_reads_t *r) {
    return (us_loader_reply_t){.ring = NULL, .landed = &r->ends};
}

void us_video_reads_begin(us_video_reads_t *r, us_pack_asset_t asset, uint32_t tag) {
    r->asset = asset;
    r->tag = tag;
    r->base = US_LOAD_ACQ(&r->ends);
    r->start = r->end = r->from = 0;
    r->chunks = 1; // the first read: the headers and the stream's first packs
    r->posted = r->used = r->cursor = 0;
    r->duration_us = 0;
    r->groups = 0;
    us_video_reads_post(r);
}

// The groups from group `g`: the feed's next pack is its first.
static void groups_from(us_video_reads_t *r, us_video_group_t g) {
    r->group_head = 0;
    r->groups = 0;
    r->group_next = g.frame;
    r->fed = g.pack;
}

void us_video_reads_stream(us_video_reads_t *r, uint32_t start, uint32_t end, int64_t duration_us) {
    r->start = start;
    r->end = end;
    r->from = start;
    r->chunks = (end + CHUNK - 1u) / CHUNK;
    r->duration_us = duration_us;
    groups_from(r, (us_video_group_t){0, 0});
}

void us_video_reads_restart(us_video_reads_t *r, us_video_group_t g) {
    US_ASSERT(us_video_reads_landed(r) == r->posted);
    r->from = r->start + g.pack * PACKET;
    const uint32_t first = r->from / CHUNK;
    r->base = US_LOAD_ACQ(&r->ends) - first; // the next read to land is `first`
    r->posted = r->used = first;
    r->cursor = 0;
    groups_from(r, g);
    us_video_reads_post(r);
}

bool us_video_reads_cancel(us_video_reads_t *r) {
    return us_loader_cancel(r->tag, reply(r));
}

// Read i's bytes of the asset: chunk i, the stream's end the last one's end (the asset's end before the header is
// known).
static uint32_t read_end(const us_video_reads_t *r, uint32_t i) {
    const uint32_t limit = r->end != 0u ? r->end : r->asset.size;
    const uint64_t e = (uint64_t)(i + 1u) * CHUNK;
    return e < limit ? (uint32_t)e : limit;
}

// The first byte of read i the feed takes: the chunk's, or `from` in the chunk that holds it.
static uint32_t read_from(const us_video_reads_t *r, uint32_t i) {
    const uint32_t lo = i * CHUNK;
    return lo > r->from ? lo : r->from;
}

// The stream packs read i holds for the feed.
static uint32_t read_packs(const us_video_reads_t *r, uint32_t i) {
    const uint32_t lo = read_from(r, i);
    const uint32_t hi = read_end(r, i);
    return hi > lo ? (hi - lo) / PACKET : 0u;
}

uint32_t us_video_reads_staged(const us_video_reads_t *r) {
    uint32_t n = 0;
    for (uint32_t i = r->used; i < us_video_reads_landed(r); i++) {
        n += read_packs(r, i) - (i == r->used ? r->cursor : 0u);
    }
    return n;
}

bool us_video_reads_all_fed(const us_video_reads_t *r) {
    return r->used == r->chunks;
}

// When the ring would run dry: now plus the stream's time of the bytes buffered (the ring's and the staged), at the
// movie's mean byte rate (the stream class's deadline, loader.h).
static uint64_t dry_at(const us_video_reads_t *r) {
    const uint64_t now = us_sys_time_us();
    if (!us_mpeg_is_open()) { // the headers, needed now
        return now;
    }
    const uint64_t bytes = r->end - r->start;
    if (bytes == 0u || r->duration_us <= 0) {
        return now;
    }
    const uint32_t free = us_mpeg_ring_free();
    const uint64_t in_ring = free < US_BUDGET_VIDEO_RING_PACKETS ? US_BUDGET_VIDEO_RING_PACKETS - free : 0u;
    return now + (in_ring + us_video_reads_staged(r)) * PACKET * (uint64_t)r->duration_us / bytes;
}

void us_video_reads_post(us_video_reads_t *r) {
    while (r->posted < r->chunks && r->posted - r->used < STAGED) {
        const uint32_t i = r->posted;
        const uint32_t at = i * CHUNK;
        const us_loader_req_t q = {.asset = r->asset,
                                   .offset = at,
                                   .bytes = read_end(r, i) - at,
                                   .dst = r->chunk[i % STAGED],
                                   .head = read_end(r, i) - at,
                                   .deadline_us = dry_at(r),
                                   .cls = US_LOADER_STREAM,
                                   .tag = r->tag,
                                   .reply = reply(r)};
        if (!us_loader_submit(&q)) {
            return; // the request ring is full: the next frame posts it
        }
        r->posted++;
    }
}

// ---- the pack groups ------------------------------------------------------------------------------------------------

// The pack the feed copies next: one that opens a pack group (A-7 section 3.3) is noted with its first frame; false
// when the groups kept are as many as there is room for (the feed waits for the frames drawn to pass one).
static bool note_group(us_video_reads_t *r, const uint8_t *pack) {
    uint32_t aus = 0;
    if (!us_video_group_start(pack, &aus)) {
        return true;
    }
    if (r->groups == GROUPS) {
        return false;
    }
    r->group[(r->group_head + r->groups) % GROUPS] = (us_video_group_t){.pack = r->fed, .frame = r->group_next};
    r->groups++;
    r->group_next += aus;
    return true;
}

void us_video_groups_prune(us_video_reads_t *r, uint32_t drawn) {
    while (r->groups >= 2u && r->group[(r->group_head + 1u) % GROUPS].frame <= drawn) {
        r->group_head = (r->group_head + 1u) % GROUPS;
        r->groups--;
    }
}

us_video_group_t us_video_groups_restart(const us_video_reads_t *r, uint32_t drawn, us_video_group_t base) {
    us_video_group_t at = base;
    for (uint32_t i = 0; i < r->groups; i++) {
        const us_video_group_t g = r->group[(r->group_head + i) % GROUPS];
        if (g.frame <= drawn) {
            at = g;
        }
    }
    return at;
}

// ---- the feed -------------------------------------------------------------------------------------------------------

// Copies `bytes` from `src` to `dst` (the main thread's copy; the compiler may make it the C library's).
static void copy(uint8_t *dst, const uint8_t *src, size_t bytes) {
    for (size_t i = 0; i < bytes; i++) {
        dst[i] = src[i];
    }
}

// mpeg's feed: the next stream packs from the reads that have landed, in order, each pack group noted as it passes.
static uint32_t feed(void *ctx, uint8_t *dst, uint32_t packets) {
    us_video_reads_t *r = ctx;
    uint32_t copied = 0;
    while (copied < packets && r->used < us_video_reads_landed(r)) {
        if (r->cursor == read_packs(r, r->used)) { // a read with no pack of the stream left
            r->used++;
            r->cursor = 0;
            continue;
        }
        const uint32_t at = read_from(r, r->used) - r->used * CHUNK + r->cursor * PACKET;
        const uint8_t *src = (const uint8_t *)r->chunk[r->used % STAGED].ptr + at;
        if (!note_group(r, src)) {
            break;
        }
        copy(dst + (size_t)copied * PACKET, src, PACKET);
        copied++;
        r->fed++;
        r->cursor++;
        if (r->cursor == read_packs(r, r->used)) {
            r->used++;
            r->cursor = 0;
        }
    }
    return copied;
}

us_mpeg_setup_t us_video_reads_setup(us_video_reads_t *r, us_dma_buf_t ring, us_dma_buf_t memory) {
    return (us_mpeg_setup_t){.ring = ring,
                             .packets = US_BUDGET_VIDEO_RING_PACKETS,
                             .memory = memory,
                             .stride_px = US_VRAM_STRIDE_PX,
                             .feed = feed,
                             .ctx = r};
}
