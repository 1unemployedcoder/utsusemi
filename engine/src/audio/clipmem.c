// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Behaviour: audio.md section 5 and ruling W4-R19 (the clip allocator: first fit in 64-byte granules
// over its region, the policy the converter's capacity check simulates on the game's whole plan; the loop pool of
// one buffer per looping asset).
// The clip region and the loop pool, on the main thread: each a bitmap of granules (bit set: taken); a buffer is
// the lowest free run of granules that holds it, given back whole. Clips end out of order, so a region fragments;
// the converter's simulation of this policy over every timeline is what keeps it from failing.

#include <stddef.h>

#include "audio/audio_int.h"
#include "base/us_assert.h"
#include "gen/us_budget.h"
#include "mem/mem.h"
#include "mem/us_dma.h"

#define GRANULE US_BUDGET_AUDIO_CLIP_GRANULE_BYTES

_Static_assert(GRANULE == US_DMA_ALIGN, "a clip buffer is a device buffer of whole DMA granules (C-MEM-2)");
_Static_assert(US_BUDGET_AUDIO_CLIP_REGION_BYTES % (32u * GRANULE) == 0u, "the clip region's map is whole words");
_Static_assert(US_BUDGET_AUDIO_LOOP_POOL_BYTES % (32u * GRANULE) == 0u, "the loop pool's map is whole words");

// A region of granules and its map.
typedef struct region_t {
    us_dma_buf_t rg_mem;  // owner: main
    uint32_t *rg_map;     // owner: main
    uint32_t rg_granules; // owner: main
} region_t;

static struct {
    region_t cm_clips; // the clip region
    region_t cm_loops; // the loop pool
} s;

static us_err_t region_init(region_t *r, us_mem_arena_t *arena, uint32_t bytes) {
    void *map = NULL;
    us_err_t err = us_mem_arena_take_dma(arena, bytes, &r->rg_mem);
    if (err == US_OK) {
        err = us_mem_arena_take(arena, bytes / GRANULE / 8u, 4u, &map);
    }
    if (err != US_OK) {
        return err;
    }
    r->rg_map = map;
    r->rg_granules = bytes / GRANULE;
    for (uint32_t i = 0; i < r->rg_granules / 32u; i++) {
        r->rg_map[i] = 0u;
    }
    return US_OK;
}

us_err_t us_audio_clipmem_init(us_mem_arena_t *arena) {
    us_err_t err = region_init(&s.cm_clips, arena, US_BUDGET_AUDIO_CLIP_REGION_BYTES);
    return err == US_OK ? region_init(&s.cm_loops, arena, US_BUDGET_AUDIO_LOOP_POOL_BYTES) : err;
}

// The first granule of the lowest free run of `n` granules, or the region's granules when there is none; a whole
// word free or taken is passed over at once.
US_THREADS(main)
static uint32_t first_fit(const region_t *r, uint32_t n) {
    uint32_t run = 0;
    uint32_t start = 0;
    uint32_t i = 0;
    while (i < r->rg_granules && run < n) {
        const uint32_t w = r->rg_map[i >> 5u];
        if ((i & 31u) == 0u && (w == 0u || w == UINT32_MAX)) {
            start = run == 0u && w == 0u ? i : start;
            run = w == 0u ? run + 32u : 0u;
            i += 32u;
            continue;
        }
        const bool taken = (w >> (i & 31u) & 1u) != 0u;
        start = run == 0u && !taken ? i : start;
        run = taken ? 0u : run + 1u;
        i++;
    }
    return run >= n ? start : r->rg_granules;
}

US_THREADS(main)
static bool take(region_t *r, uint32_t bytes, us_dma_buf_t *out) {
    US_ASSERT(bytes != 0u && r->rg_map != NULL);
    *out = (us_dma_buf_t){NULL, 0};
    const uint32_t n = bytes / GRANULE + (bytes % GRANULE != 0u ? 1u : 0u);
    const uint32_t at = n <= r->rg_granules ? first_fit(r, n) : r->rg_granules;
    if (at == r->rg_granules) {
        return false;
    }
    for (uint32_t i = at; i < at + n; i++) {
        r->rg_map[i >> 5u] |= 1u << (i & 31u);
    }
    *out = (us_dma_buf_t){(uint8_t *)r->rg_mem.ptr + (size_t)at * GRANULE, n * GRANULE};
    return true;
}

US_THREADS(main)
static void give(region_t *r, const us_dma_buf_t *buf) {
    const uintptr_t base = (uintptr_t)r->rg_mem.ptr;
    const uintptr_t p = (uintptr_t)buf->ptr;
    US_ASSERT(r->rg_map != NULL && p >= base && p - base < r->rg_mem.bytes && (p - base) % GRANULE == 0u);
    US_ASSERT(buf->bytes != 0u && buf->bytes % GRANULE == 0u && buf->bytes <= r->rg_mem.bytes - (p - base));
    const uint32_t at = (uint32_t)((p - base) / GRANULE);
    for (uint32_t i = at; i < at + buf->bytes / GRANULE; i++) {
        US_ASSERT((r->rg_map[i >> 5u] >> (i & 31u) & 1u) != 0u); // given back twice, or never taken
        r->rg_map[i >> 5u] &= ~(1u << (i & 31u));
    }
}

bool us_audio_clip_alloc(uint32_t bytes, us_dma_buf_t *out) {
    return take(&s.cm_clips, bytes, out);
}

void us_audio_clip_free(const us_dma_buf_t *buf) {
    give(&s.cm_clips, buf);
}

bool us_audio_loop_alloc(uint32_t bytes, us_dma_buf_t *out) {
    return take(&s.cm_loops, bytes, out);
}

void us_audio_loop_free(const us_dma_buf_t *buf) {
    give(&s.cm_loops, buf);
}
