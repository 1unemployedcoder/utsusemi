// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Memory without a heap (ADR-0039, INV-MEM-1): boot arenas that hand out memory until us_mem_seal and
// never after it, the block pool the cache keeps its pictures in, and the single-producer single-consumer
// rings threads talk through (C-THR-2). mem owns no memory itself: an arena or a pool covers a region its
// caller got at boot (a partition block from sys, or a static buffer in a host test).

#ifndef US_MEM_H
#define US_MEM_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "mem/us_dma.h"

// ---- arenas ----------------------------------------------------------------------------------------

// One module's boot arena (its spec/modules.toml ram_bytes): a region handed out front to back.
typedef struct us_mem_arena_t {
    uint8_t *base; // the region's first byte
    uint32_t size; // the region's length
    uint32_t used; // bytes handed out, alignment padding included
} us_mem_arena_t;

// Makes `arena` cover the `bytes` bytes at `base`. Boot, main thread.
US_THREADS(main)
void us_mem_arena_init(us_mem_arena_t *arena, void *base, uint32_t bytes);

// Takes `bytes` bytes aligned to `align` (a power of two, asserted) from `arena` into `*out`. Errors:
// US_E_MEM_SEALED after us_mem_seal (INV-MEM-1), US_E_MEM_BUDGET when the arena has no room (the module
// takes more than its manifest budget); on an error `*out` is NULL and the arena is unchanged. Boot, main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_mem_arena_take(us_mem_arena_t *arena, uint32_t bytes, uint32_t align, void **out);

// As us_mem_arena_take, for a buffer a device shares (C-MEM-2): `bytes` rounded up to whole US_DMA_ALIGN
// granules, aligned to one; `*out` is the buffer (zero on an error). Boot, main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_mem_arena_take_dma(us_mem_arena_t *arena, uint32_t bytes, us_dma_buf_t *out);

// The bytes `arena` has not handed out (the boot log compares them with the manifest). Any thread.
US_THREADS(any)
uint32_t us_mem_arena_left(const us_mem_arena_t *arena);

// Ends boot allocation: every later us_mem_arena_take and us_mem_arena_take_dma fails with
// US_E_MEM_SEALED, on every arena (INV-MEM-1). Called once by the application when boot is done.
US_THREADS(main)
void us_mem_seal(void);

// Whether us_mem_seal has run (sys refuses partition allocations after it too). Any thread.
US_THREADS(any)
bool us_mem_sealed(void);

// ---- the block pool --------------------------------------------------------------------------------

// No block: what us_mem_pool_take returns when every block is taken.
#define US_MEM_POOL_NONE 0xFFFFu

// Fixed-size blocks over one region, taken and given back in O(1) (resources.md section 4: one tile per
// 64 KiB block, no external fragmentation). The pool keeps its free list in caller-provided links, never in
// the blocks themselves: a block is a DMA target, and a CPU write into it could be written back over what
// a device later put there.
typedef struct us_mem_pool_t {
    uint8_t *base;        // block 0
    uint32_t block_bytes; // the size of every block
    uint32_t blocks;      // the number of blocks
    uint32_t free_count;  // blocks not taken
    uint32_t free_head;   // the first free block, US_MEM_POOL_NONE when none
    uint16_t *links;      // per block: the next free block, or the taken mark
} us_mem_pool_t;

// Makes `pool` cut the `bytes` bytes at `base` into blocks of `block_bytes` (a multiple of US_DMA_ALIGN;
// `base` aligned to it; both asserted), as many as fit and `links` has entries for, at most
// US_MEM_POOL_NONE - 1; every block starts free. Boot, main.
US_THREADS(main)
void us_mem_pool_init(us_mem_pool_t *pool, void *base, uint32_t bytes, uint32_t block_bytes, uint16_t *links,
                      uint32_t links_count);

// Takes a free block: its index, or US_MEM_POOL_NONE when every block is taken. Main (the cache).
US_THREADS(main)
uint32_t us_mem_pool_take(us_mem_pool_t *pool);

// Gives a taken block back. Giving a block that is not taken is a failed US_ASSERT. Main (the cache).
US_THREADS(main)
void us_mem_pool_give(us_mem_pool_t *pool, uint32_t block);

// The memory of block `block` (an index below the pool's blocks, asserted) as a device buffer. Any thread.
US_THREADS(any)
us_dma_buf_t us_mem_pool_block(const us_mem_pool_t *pool, uint32_t block);

// ---- rings -----------------------------------------------------------------------------------------

// A single-producer single-consumer ring of fixed-size records: one ring per producer/consumer pair,
// no lock (C-THR-2). The producer claims a slot, fills it and publishes it; the consumer peeks at the
// oldest published slot, copies or uses it and releases it. Records are copied by the caller as typed
// structs, so the ring calls no library function and runs on any thread. The two counters run free
// (their difference is the fill), each written by one side only and read by the other with acquire.
typedef struct us_mem_ring_t {
    uint8_t *slots;      // capacity slots of slot_bytes each
    uint32_t slot_bytes; // the record size
    uint32_t mask;       // capacity - 1 (the capacity is a power of two)
    uint32_t head;       // records released: written by the consumer only
    uint32_t tail;       // records published: written by the producer only
} us_mem_ring_t;

// Makes `ring` hold `capacity` (a power of two) records of `slot_bytes` (the record's sizeof) in `slots`
// (8-byte aligned, capacity * slot_bytes bytes, from the owner's arena); all asserted. Boot, main, before
// either side runs.
US_THREADS(main)
void us_mem_ring_init(us_mem_ring_t *ring, void *slots, uint32_t slot_bytes, uint32_t capacity);

// Producer: the slot to fill next, or NULL when the ring is full. Claiming again before publishing returns
// the same slot. The producer's thread only.
US_THREADS(any)
void *us_mem_ring_claim(us_mem_ring_t *ring);

// Producer: publishes the claimed slot; the consumer may see it from now on (release ordering). Only after
// a claim that returned a slot (asserted). The producer's thread only.
US_THREADS(any)
void us_mem_ring_publish(us_mem_ring_t *ring);

// Consumer: the oldest published record, or NULL when there is none. The consumer's thread only.
US_THREADS(any)
const void *us_mem_ring_peek(us_mem_ring_t *ring);

// Consumer: releases the record us_mem_ring_peek returned; its slot may be claimed again. Only when a
// record is there (asserted). The consumer's thread only.
US_THREADS(any)
void us_mem_ring_release(us_mem_ring_t *ring);

// The records published and not yet released, as either side sees it at the call. Any thread.
US_THREADS(any)
uint32_t us_mem_ring_count(const us_mem_ring_t *ring);

#endif // US_MEM_H
