// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module mem (C-TEST-1): arenas and their seal (INV-MEM-1), device buffers, the block
// pool, and the SPSC rings, single-threaded and across two real threads.

#include <pthread.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#include "base/us_compiler.h"
#include "mem/mem.h"
#include "mem/us_dma.h"
#include "us_test.h"
#include "us_test_death.h"

static US_ALIGNED(64) uint8_t s_region[1u << 16u];

static void test_arena(void) {
    us_mem_arena_t a;
    void *p = NULL;
    void *q = NULL;
    // a region that starts off the granule: alignment is of the address, not of the offset
    us_mem_arena_init(&a, s_region + 1, 1000);
    US_TEST_CHECK(us_mem_arena_take(&a, 10, 1, &p) == US_OK && p == s_region + 1);
    US_TEST_CHECK(us_mem_arena_take(&a, 4, 16, &q) == US_OK && (uintptr_t)q % 16u == 0u && q == s_region + 16);
    US_TEST_CHECK(us_mem_arena_left(&a) == 1000u - 19u);
    // no room: an error, no memory, the arena unchanged
    US_TEST_CHECK(us_mem_arena_take(&a, 982, 1, &p) == US_E_MEM_BUDGET && p == NULL);
    US_TEST_CHECK(us_mem_arena_left(&a) == 981u);
    US_TEST_CHECK(us_mem_arena_take(&a, 981, 1, &p) == US_OK && us_mem_arena_left(&a) == 0u);
    US_TEST_CHECK(us_mem_arena_take(&a, 0, 1, &p) == US_OK); // nothing fits nothing
    // padding that alone exceeds what is left
    us_mem_arena_init(&a, s_region + 1, 8);
    US_TEST_CHECK(us_mem_arena_take(&a, 1, 64, &p) == US_E_MEM_BUDGET && us_mem_arena_left(&a) == 8u);
}

static void test_dma(void) {
    us_mem_arena_t a;
    us_dma_buf_t b;
    us_mem_arena_init(&a, s_region + 3, 1000);
    // a device buffer starts on a granule and spans whole granules (C-MEM-2)
    US_TEST_CHECK(us_mem_arena_take_dma(&a, 100, &b) == US_OK);
    US_TEST_CHECK((uintptr_t)b.ptr % US_DMA_ALIGN == 0u && b.bytes == 128u && b.ptr == s_region + 64);
    US_TEST_CHECK(us_mem_arena_take_dma(&a, 64, &b) == US_OK && b.bytes == 64u && b.ptr == s_region + 192);
    US_TEST_CHECK(us_mem_arena_take_dma(&a, 0, &b) == US_E_MEM_BUDGET && b.ptr == NULL && b.bytes == 0u);
    US_TEST_CHECK(us_mem_arena_take_dma(&a, 1000, &b) == US_E_MEM_BUDGET && b.ptr == NULL);
    US_TEST_CHECK(us_mem_arena_take_dma(&a, UINT32_MAX, &b) == US_E_MEM_BUDGET);
}

static us_mem_pool_t s_pool;
static uint16_t s_links[8];

static void pool_give_twice(void) {
    const uint32_t blk = us_mem_pool_take(&s_pool);
    us_mem_pool_give(&s_pool, blk);
    us_mem_pool_give(&s_pool, blk);
}

static void pool_give_free(void) {
    us_mem_pool_give(&s_pool, 0); // never taken
}

static void pool_odd_block(void) {
    us_mem_pool_init(&s_pool, s_region, sizeof s_region, 100, s_links, 8);
}

static void test_pool(void) {
    // 64 KiB of region in 16 KiB blocks: four blocks
    us_mem_pool_init(&s_pool, s_region, sizeof s_region, 16384, s_links, 8);
    US_TEST_CHECK(s_pool.blocks == 4u && s_pool.free_count == 4u);
    uint32_t got[4];
    bool distinct = true;
    for (int i = 0; i < 4; i++) {
        got[i] = us_mem_pool_take(&s_pool);
        const us_dma_buf_t b = us_mem_pool_block(&s_pool, got[i]);
        distinct = distinct && got[i] < 4u && b.bytes == 16384u && b.ptr == s_region + (size_t)got[i] * 16384u;
        for (int j = 0; j < i; j++) {
            distinct = distinct && got[j] != got[i];
        }
    }
    US_TEST_CHECK(distinct);
    US_TEST_CHECK(us_mem_pool_take(&s_pool) == US_MEM_POOL_NONE && s_pool.free_count == 0u);
    us_mem_pool_give(&s_pool, got[2]);
    US_TEST_CHECK(s_pool.free_count == 1u && us_mem_pool_take(&s_pool) == got[2]);
    // the links bound the blocks: two links, two blocks, whatever the region holds
    us_mem_pool_init(&s_pool, s_region, sizeof s_region, 16384, s_links, 2);
    US_TEST_CHECK(s_pool.blocks == 2u);
    // a block given twice, a block never taken, a block size off the granule: failed US_ASSERTs
    us_mem_pool_init(&s_pool, s_region, sizeof s_region, 16384, s_links, 8);
    const us_test_death_t twice = us_test_death(pool_give_twice, true, false);
    US_TEST_CHECK(twice.hook_calls == 1 && twice.err == US_E_ASSERT && strcmp(twice.file, "mem.c") == 0);
    const us_test_death_t never = us_test_death(pool_give_free, true, false);
    US_TEST_CHECK(never.hook_calls == 1 && never.err == US_E_ASSERT && !never.returned);
    const us_test_death_t odd = us_test_death(pool_odd_block, true, false);
    US_TEST_CHECK(odd.hook_calls == 1 && odd.err == US_E_ASSERT && !odd.returned);
}

typedef struct rec_t {
    uint32_t seq;
    uint32_t check;
} rec_t;

static US_ALIGNED(8) rec_t s_slots[4];
static us_mem_ring_t s_ring;

static void ring_publish_full(void) {
    for (int i = 0; i < 5; i++) {
        (void)us_mem_ring_claim(&s_ring);
        us_mem_ring_publish(&s_ring);
    }
}

static void ring_release_empty(void) {
    us_mem_ring_release(&s_ring);
}

static void test_ring(void) {
    us_mem_ring_init(&s_ring, s_slots, sizeof(rec_t), 4);
    US_TEST_CHECK(us_mem_ring_peek(&s_ring) == NULL && us_mem_ring_count(&s_ring) == 0u);
    // start the counters just below the wrap: the free-running difference must survive it
    s_ring.head = 0xFFFFFFFEu;
    s_ring.tail = 0xFFFFFFFEu;
    uint32_t next_in = 0;
    uint32_t next_out = 0;
    bool fifo = true;
    for (int round = 0; round < 10; round++) {
        rec_t *w;
        while ((w = us_mem_ring_claim(&s_ring)) != NULL) {
            US_TEST_CHECK(us_mem_ring_claim(&s_ring) == w); // claiming again before publishing: the same slot
            *w = (rec_t){next_in, ~next_in};
            next_in++;
            us_mem_ring_publish(&s_ring);
        }
        fifo = fifo && us_mem_ring_count(&s_ring) == 4u;
        const rec_t *r;
        for (int k = 0; k < round % 4 + 1 && (r = us_mem_ring_peek(&s_ring)) != NULL; k++) {
            fifo = fifo && r->seq == next_out && r->check == ~next_out;
            next_out++;
            us_mem_ring_release(&s_ring);
        }
    }
    US_TEST_CHECK(fifo && s_ring.tail < 0x100u); // the counters wrapped
    // publishing into a full ring, releasing an empty one: failed US_ASSERTs
    us_mem_ring_init(&s_ring, s_slots, sizeof(rec_t), 4);
    const us_test_death_t full = us_test_death(ring_publish_full, true, false);
    US_TEST_CHECK(full.hook_calls == 1 && full.err == US_E_ASSERT && strcmp(full.file, "ring.c") == 0);
    us_mem_ring_init(&s_ring, s_slots, sizeof(rec_t), 4);
    const us_test_death_t empty = us_test_death(ring_release_empty, true, false);
    US_TEST_CHECK(empty.hook_calls == 1 && !empty.returned);
}

// Two threads: a producer thread publishes a numbered sequence while the main thread consumes it; every
// record arrives once, in order, with its bytes complete (the release/acquire pairing on real cores).
enum { STRESS_RECORDS = 200000 };

static void *producer(void *arg) {
    us_mem_ring_t *ring = arg;
    for (uint32_t i = 0; i < STRESS_RECORDS;) {
        rec_t *w = us_mem_ring_claim(ring);
        if (w != NULL) {
            *w = (rec_t){i, i * 2654435761u};
            us_mem_ring_publish(ring);
            i++;
        }
    }
    return NULL;
}

static void test_ring_threads(void) {
    us_mem_ring_init(&s_ring, s_slots, sizeof(rec_t), 4);
    pthread_t th;
    US_TEST_CHECK(pthread_create(&th, NULL, producer, &s_ring) == 0);
    bool ok = true;
    for (uint32_t i = 0; i < STRESS_RECORDS;) {
        const rec_t *r = us_mem_ring_peek(&s_ring);
        if (r != NULL) {
            ok = ok && r->seq == i && r->check == i * 2654435761u;
            us_mem_ring_release(&s_ring);
            i++;
        }
    }
    US_TEST_CHECK(pthread_join(th, NULL) == 0);
    US_TEST_CHECK(ok && us_mem_ring_count(&s_ring) == 0u);
}

// INV-MEM-1: after us_mem_seal no arena hands out memory, whatever room it has. Runs last: the seal is
// for the life of the process.
static void test_seal(void) {
    us_mem_arena_t a;
    void *p = s_region;
    us_dma_buf_t b = {s_region, 64};
    us_mem_arena_init(&a, s_region, sizeof s_region);
    US_TEST_CHECK(!us_mem_sealed());
    us_mem_seal();
    US_TEST_CHECK(us_mem_sealed());
    US_TEST_CHECK(us_mem_arena_take(&a, 16, 16, &p) == US_E_MEM_SEALED && p == NULL);
    US_TEST_CHECK(us_mem_arena_take_dma(&a, 64, &b) == US_E_MEM_SEALED && b.ptr == NULL && b.bytes == 0u);
    US_TEST_CHECK(us_mem_arena_left(&a) == sizeof s_region);
}

int main(void) {
    test_arena();
    test_dma();
    test_pool();
    test_ring();
    test_ring_threads();
    test_seal();
    return us_test_result("test_mem");
}
