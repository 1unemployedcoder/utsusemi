// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Format facts: the PSMF header's magic and its first stream entry's picture size in 16-pixel units at
// 0x08E and 0x08F (analysis note A-7 section 3.2); a pack group's first pack: the 14-byte pack header, the system
// header's start code 00 00 01 BB, the AU table's 00 00 01 BF at 32, its big-endian access unit count at data offset
// 16 (section 3.3).
// The schedule's pure parts (video.md section 2): the movie clock on the audio clock or the system clock, a frame's
// time and its track sample, the nearest-vblank rule, the PSMF header's picture size, a pack group's first pack; and
// the statistics' distributions (us_video_hist_t).

#include "gen/us_vram.h"
#include "video/video_int.h"

// The PSMF header's fields (A-7 section 3.2): the magic, the video entry's width and height in 16-pixel units.
#define PSMF_W16_AT 0x08Eu
#define PSMF_H16_AT 0x08Fu
#define PSMF_UNIT   16u
// A pack group's first pack (A-7 section 3.3): the system header after the pack header, the AU table after it.
#define GROUP_SYSTEM_AT 14u
#define GROUP_TABLE_AT  32u
#define GROUP_AUS_AT    54u // the table's start code and length (6 bytes), then its data offset 16

// One grain's samples in microseconds, and the samples of a clock reading since the movie's start in microseconds.
#define GRAIN_US ((int64_t)US_BUDGET_AUDIO_GRAIN_SAMPLES * 1000000 / (int64_t)US_BUDGET_AUDIO_MIX_RATE_HZ)

static int64_t samples_us(uint64_t clock, uint64_t start) {
    return (int64_t)(clock - start) * 1000000 / (int64_t)US_BUDGET_AUDIO_MIX_RATE_HZ;
}

// A reading `clock` at `now`: the grain before it has started (the clock counts it out), the grain from it has not.
static int64_t latest(uint64_t clock, uint64_t start, int64_t now) {
    return now - samples_us(clock, start) + GRAIN_US;
}

void us_video_clock_audio(us_video_clock_t *c, uint64_t start, uint64_t clock, uint64_t now_us) {
    const int64_t hi = latest(clock, start, (int64_t)now_us);
    *c = (us_video_clock_t){
        .track = true, .start = start, .lo = hi - GRAIN_US, .hi = hi, .seen_clock = clock, .seen_us = now_us};
}

void us_video_clock_system(us_video_clock_t *c, int64_t zero_us) {
    *c = (us_video_clock_t){.track = false, .zero = zero_us};
}

int64_t us_video_clock_us(us_video_clock_t *c, uint64_t clock, uint64_t now_us) {
    const int64_t now = (int64_t)now_us;
    if (!c->track) {
        return now - c->zero;
    }
    if (clock != c->seen_clock) {
        c->seen_clock = clock;
        c->seen_us = now_us;
    }
    const int64_t hi = latest(clock, c->start, now);
    c->hi = hi < c->hi ? hi : c->hi;
    if ((int64_t)(now_us - c->seen_us) <= 2 * GRAIN_US) { // the clock moves: the next grain is not out yet
        const int64_t lo = hi - GRAIN_US;
        c->lo = lo > c->lo ? lo : c->lo;
    }
    if (c->lo > c->hi) { // a reading outside the bounds: they start anew from it
        c->hi = hi;
        c->lo = hi - GRAIN_US;
    }
    return now - (c->lo + c->hi) / 2;
}

int64_t us_video_due_us(uint32_t k, uint32_t fps_num, uint32_t fps_den) {
    return (int64_t)((uint64_t)k * 1000000u * fps_den / fps_num);
}

uint32_t us_video_sample_of(uint32_t k, uint32_t fps_num, uint32_t fps_den) {
    return (uint32_t)((uint64_t)k * fps_den * US_BUDGET_AUDIO_MIX_RATE_HZ / fps_num);
}

bool us_video_due(int64_t flip_us, int64_t due_us) {
    return flip_us >= due_us - US_VIDEO_VBLANK_US / 2;
}

bool us_video_psmf_size(const uint8_t *header, uint32_t *w, uint32_t *h) {
    *w = 0;
    *h = 0;
    if (header[0] != 'P' || header[1] != 'S' || header[2] != 'M' || header[3] != 'F') {
        return false;
    }
    const uint32_t pw = (uint32_t)header[PSMF_W16_AT] * PSMF_UNIT;
    const uint32_t ph = (uint32_t)header[PSMF_H16_AT] * PSMF_UNIT;
    if (pw == 0u || ph == 0u || pw > US_VRAM_SCREEN_W || ph > US_VRAM_SCREEN_H) {
        return false;
    }
    *w = pw;
    *h = ph;
    return true;
}

// Whether the four bytes at `p` are the start code 00 00 01 `id`.
static bool start_code(const uint8_t *p, uint8_t id) {
    return p[0] == 0u && p[1] == 0u && p[2] == 1u && p[3] == id;
}

bool us_video_group_start(const uint8_t *pack, uint32_t *aus) {
    *aus = 0;
    if (!start_code(pack + GROUP_SYSTEM_AT, 0xBBu) || !start_code(pack + GROUP_TABLE_AT, 0xBFu)) {
        return false;
    }
    *aus = (uint32_t)pack[GROUP_AUS_AT] << 8u | (uint32_t)pack[GROUP_AUS_AT + 1u];
    return *aus != 0u;
}

void us_video_hist_add(us_video_hist_t *h, uint32_t us) {
    const uint32_t k = us / US_BUDGET_VIDEO_STATS_BIN_US;
    h->bin[k < US_BUDGET_VIDEO_STATS_BINS ? k : US_BUDGET_VIDEO_STATS_BINS - 1u]++;
    h->max = h->n == 0u || us > h->max ? us : h->max;
    h->n++;
}

uint32_t us_video_hist_p99(const us_video_hist_t *h) {
    if (h->n == 0u) {
        return 0;
    }
    const uint64_t rank = ((uint64_t)h->n * 99u + 99u) / 100u; // ceil(0.99 n), at least 1
    uint64_t seen = 0;
    uint32_t k = 0;
    while (k + 1u < US_BUDGET_VIDEO_STATS_BINS && seen + h->bin[k] < rank) {
        seen += h->bin[k];
        k++;
    }
    const uint32_t edge = (k + 1u) * US_BUDGET_VIDEO_STATS_BIN_US - 1u;
    return k + 1u == US_BUDGET_VIDEO_STATS_BINS || h->max < edge ? h->max : edge;
}
