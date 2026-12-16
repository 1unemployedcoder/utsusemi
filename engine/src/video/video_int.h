// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// What the parts of video share (not a public header): the movie clock and the schedule's rules (video_sched.c, pure,
// host-tested against a synthetic clock), the PSMF header's picture size, the pack that opens a pack group, and the
// movie's reads and the ring's feed (video_feed.c).

#ifndef US_VIDEO_INT_H
#define US_VIDEO_INT_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "gen/us_budget.h"
#include "mem/us_dma.h"
#include "mpeg/mpeg.h"
#include "pack/pack.h"

// One vblank in microseconds (spec/modules.toml runtime.gpu.params.vblank_hz).
#define US_VIDEO_VBLANK_US ((int64_t)(1000000.0f / US_BUDGET_GPU_VBLANK_HZ))
// A frame drawn in a vblank's display list shows two vblanks after that vblank began: the GE draws the list in the
// next vblank and its buffer is shown from the one after (ADR-0041's one frame of latency, gpu.h us_gpu_frame_end).
#define US_VIDEO_LATENCY_US (2 * US_VIDEO_VBLANK_US)

// The movie clock (video.md section 2): movie time in microseconds, 0 when the movie's first sample plays. On the
// audio clock (a track): audio counts the samples output in whole grains, so each reading bounds when the movie's
// sample 0 played on the system clock: the grain before the reading has started by now, the grain from it has not
// (while the clock moves). The bounds tighten reading by reading; the movie time is
// the system time since their middle. A reading outside them (the audio clock ahead, or behind after a drift)
// starts them anew from it; a clock that stopped for two grains bounds nothing from below, so the movie goes on at
// the system's pace until it moves again. Without a track, the system clock.
typedef struct us_video_clock_t {
    bool track;          // on the audio clock
    uint64_t start;      // track: the audio clock's sample at which the movie's sample 0 plays (modulo 2^64)
    int64_t zero;        // no track: the system time of movie time 0, us (before boot for a restart late in a movie)
    int64_t lo;          // track: the system time movie sample 0 played at, us: after this
    int64_t hi;          // ... and no later than this
    uint64_t seen_clock; // track: the audio clock's value read last
    uint64_t seen_us;    // track: the system time it was first read
} us_video_clock_t;

// Starts `c` on the audio clock: movie sample 0 plays at audio sample `start`; `clock` is the audio clock now, at
// system time `now_us`.
US_THREADS(main)
void us_video_clock_audio(us_video_clock_t *c, uint64_t start, uint64_t clock, uint64_t now_us);

// Starts `c` on the system clock: movie time 0 is system time `zero_us`.
US_THREADS(main)
void us_video_clock_system(us_video_clock_t *c, int64_t zero_us);

// The movie time at system time `now_us`, the audio clock reading `clock` (ignored without a track); negative before
// the movie's start.
US_THREADS(main)
int64_t us_video_clock_us(us_video_clock_t *c, uint64_t clock, uint64_t now_us);

// Frame k's time on the movie clock at `fps_num` / `fps_den` frames per second (fps_num > 0).
US_THREADS(any)
int64_t us_video_due_us(uint32_t k, uint32_t fps_num, uint32_t fps_den);

// The track's sample at frame k's time (its sample 0 plays at movie time 0), at the mixer's rate.
US_THREADS(any)
uint32_t us_video_sample_of(uint32_t k, uint32_t fps_num, uint32_t fps_den);

// Whether a frame due at `due_us` drawn now, so shown at movie time `flip_us`, shows at the vblank nearest its time:
// the first vblank no earlier than half a vblank before it (video.md section 2).
US_THREADS(any)
bool us_video_due(int64_t flip_us, int64_t due_us);

// A distribution of values in microseconds (the movie statistics': each picture's decode time, each frame's |A/V
// offset|) counted in spec/modules.toml runtime.video.params stats_bins bins of stats_bin_us, a larger value in the
// last, with the largest value seen: its 99th percentile without keeping a movie's samples.
typedef struct us_video_hist_t {
    uint32_t bin[US_BUDGET_VIDEO_STATS_BINS];
    uint32_t n;   // values counted
    uint32_t max; // the largest
} us_video_hist_t;

// Counts `us` in `h`.
US_THREADS(any)
void us_video_hist_add(us_video_hist_t *h, uint32_t us);

// The 99th percentile of `h` by nearest rank (the value at rank ceil(0.99 n), as Check 3's statistics take it) bounded
// from above: the last microsecond of that value's bin, or the largest value when that is less or the value lies in
// the last bin; 0 for no value.
US_THREADS(any)
uint32_t us_video_hist_p99(const us_video_hist_t *h);

// The picture size a PSMF header gives (analysis note A-7 section 3.2: the magic, then the first stream entry's width
// and height in 16-pixel units) into `*w`, `*h`; false when `header` is not a PSMF header or its picture is empty or
// wider or taller than the screen.
US_THREADS(any)
bool us_video_psmf_size(const uint8_t *header, uint32_t *w, uint32_t *h);

// Whether `pack` (one PSMF pack of the stream) opens a pack group (analysis note A-7 section 3.3: the system header
// right after the pack header, then the group's AU table, whose access unit count goes to `*aus`). Each group begins
// with an IDR picture in its first pack (section 3.1), so the decoder can start there: a restart after a sleep does.
US_THREADS(any)
bool us_video_group_start(const uint8_t *pack, uint32_t *aus);

// ---- the movie's reads and the ring's feed (video_feed.c) ---------------------------------------------------------

// The pack groups the feed has passed and the frames drawn have not: far more than the ring holds at a movie's rates
// (one group per IDR, a second or more of pictures); a feed that meets one more waits for the frames drawn.
#define US_VIDEO_GROUPS 16u

// A pack group: its first pack, counted from the stream's first, and its first frame.
typedef struct us_video_group_t {
    uint32_t pack;
    uint32_t frame;
} us_video_group_t;

// The movie's reads (resources.md section 3): the asset read in chunks into the staged buffers, read i holding the
// asset's chunk i (read 0: the movie's header and the PSMF header, then the stream's first packs), posted while a
// buffer is free with the stream class's deadline (when the ring would run dry), landing on one word in their order;
// the ring fed from them through mpeg's feed, which notes each pack group it passes. video.c's state holds it.
typedef struct us_video_reads_t {
    us_dma_buf_t chunk[US_BUDGET_VIDEO_STAGED_CHUNKS]; // read i lands in chunk[i % staged]
    uint32_t ends;                                     // owner: loader (the reads that ended, counted from boot)
    uint32_t base;         // `ends` less the reads before the (re)start's first: landed = ends - base
    us_pack_asset_t asset; // the movie
    uint32_t tag;          // its reads' loader tag
    uint32_t start;        // the stream's first byte in the asset (0 before the header is read)
    uint32_t end;          // one past its last (0 before: the asset's end)
    uint32_t from;         // the first byte the feed takes: the stream's, or a restart group's first pack's
    uint32_t chunks;       // the movie's reads
    uint32_t posted;       // the next read to post
    uint32_t used;         // the next read to feed from
    uint32_t cursor;       // packs of read `used` fed, from its first byte at or after `from`
    int64_t duration_us;   // the stream's time (the deadlines' rate; 0 before the header)
    us_video_group_t group[US_VIDEO_GROUPS];
    uint32_t group_head; // the oldest group kept
    uint32_t groups;     // groups kept
    uint32_t group_next; // the first frame of the next group the feed meets
    uint32_t fed;        // the stream's pack the feed copies next
} us_video_reads_t;

// Starts the reads of movie `asset` under loader tag `tag`: the first read, of the headers, is posted. Main.
US_THREADS(main)
void us_video_reads_begin(us_video_reads_t *r, us_pack_asset_t asset, uint32_t tag);

// The header is read: the stream lies in bytes [start, end) of the asset and plays for `duration_us`; the feed takes
// it from its first pack (group 0, frame 0). Main.
US_THREADS(main)
void us_video_reads_stream(us_video_reads_t *r, uint32_t start, uint32_t end, int64_t duration_us);

// A restart after a sleep from pack group `g`: the reads from the chunk holding its first pack, the feed from that
// pack, the groups from it. No read of the movie may be in flight (asserted). Main.
US_THREADS(main)
void us_video_reads_restart(us_video_reads_t *r, us_video_group_t g);

// The reads landed: the index of the next read to land. Main.
US_THREADS(main)
uint32_t us_video_reads_landed(const us_video_reads_t *r);

// Posts the movie's next reads while a staged chunk is free. Main.
US_THREADS(main)
void us_video_reads_post(us_video_reads_t *r);

// The packs landed and not yet in the ring. Main.
US_THREADS(main)
uint32_t us_video_reads_staged(const us_video_reads_t *r);

// Whether every pack of the stream is in the ring. Main.
US_THREADS(main)
bool us_video_reads_all_fed(const us_video_reads_t *r);

// Posts the cancel of the movie's reads; false when the loader's ring is full (try again). Main.
US_THREADS(main)
bool us_video_reads_cancel(us_video_reads_t *r);

// The decoder's setup over `ring` and `memory`, its feed taking the next packs from `r`'s landed reads in order (the
// `feed` of spec/modules.toml [meta.callbacks] mpeg_feed). Main.
US_THREADS(main)
us_mpeg_setup_t us_video_reads_setup(us_video_reads_t *r, us_dma_buf_t ring, us_dma_buf_t memory);

// The groups wholly behind frame `drawn` go: the latest group at or before it stays (a restart's point). Main.
US_THREADS(main)
void us_video_groups_prune(us_video_reads_t *r, uint32_t drawn);

// Where a restart after a sleep begins: the latest group the feed noted at or before frame `drawn`, else `base` (the
// (re)start's own group: a stream whose packs carry no group to note restarts there). Main.
US_THREADS(main)
us_video_group_t us_video_groups_restart(const us_video_reads_t *r, uint32_t drawn, us_video_group_t base);

#endif // US_VIDEO_INT_H
