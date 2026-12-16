// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Boot arenas, the seal and the block pool (mem.h).

#include "mem/mem.h"

#include <stddef.h>

#include "base/us_assert.h"

// A pool link that marks a taken block: no block index reaches it (us_mem_pool_init caps the count).
#define TAKEN 0xFFFEu

static struct {
    uint32_t mem_sealed; // owner: main
} s;

static bool is_pow2(uint32_t v) {
    return v != 0u && (v & (v - 1u)) == 0u;
}

void us_mem_arena_init(us_mem_arena_t *arena, void *base, uint32_t bytes) {
    US_ASSERT(base != NULL || bytes == 0u);
    *arena = (us_mem_arena_t){.base = base, .size = bytes, .used = 0};
}

us_err_t us_mem_arena_take(us_mem_arena_t *arena, uint32_t bytes, uint32_t align, void **out) {
    US_ASSERT(is_pow2(align));
    *out = NULL;
    if (us_mem_sealed()) {
        return US_E_MEM_SEALED;
    }
    // the padding that aligns the address, not the offset: the region itself may start unaligned
    const uintptr_t at = (uintptr_t)arena->base + arena->used;
    const uint32_t pad = (uint32_t)((align - (at & (align - 1u))) & (align - 1u));
    const uint32_t left = arena->size - arena->used;
    if (pad > left || bytes > left - pad) {
        return US_E_MEM_BUDGET;
    }
    *out = arena->base + arena->used + pad;
    arena->used += pad + bytes;
    return US_OK;
}

us_err_t us_mem_arena_take_dma(us_mem_arena_t *arena, uint32_t bytes, us_dma_buf_t *out) {
    *out = (us_dma_buf_t){.ptr = NULL, .bytes = 0};
    if (bytes == 0u || bytes > UINT32_MAX - (US_DMA_ALIGN - 1u)) {
        return US_E_MEM_BUDGET;
    }
    const uint32_t rounded = (bytes + US_DMA_ALIGN - 1u) & ~(US_DMA_ALIGN - 1u);
    void *p = NULL;
    const us_err_t err = us_mem_arena_take(arena, rounded, US_DMA_ALIGN, &p);
    if (err == US_OK) {
        *out = (us_dma_buf_t){.ptr = p, .bytes = rounded};
    }
    return err;
}

uint32_t us_mem_arena_left(const us_mem_arena_t *arena) {
    return arena->size - arena->used;
}

void us_mem_seal(void) {
    US_STORE_REL(&s.mem_sealed, 1u);
}

bool us_mem_sealed(void) {
    return US_LOAD_ACQ(&s.mem_sealed) != 0u;
}

void us_mem_pool_init(us_mem_pool_t *pool, void *base, uint32_t bytes, uint32_t block_bytes, uint16_t *links,
                      uint32_t links_count) {
    US_ASSERT(block_bytes != 0u && block_bytes % US_DMA_ALIGN == 0u);
    US_ASSERT((uintptr_t)base % US_DMA_ALIGN == 0u);
    uint32_t blocks = bytes / block_bytes;
    if (blocks > links_count) {
        blocks = links_count;
    }
    if (blocks > TAKEN) {
        blocks = TAKEN; // indices 0 .. TAKEN - 1: neither the taken mark nor US_MEM_POOL_NONE is a block
    }
    *pool = (us_mem_pool_t){.base = base,
                            .block_bytes = block_bytes,
                            .blocks = blocks,
                            .free_count = blocks,
                            .free_head = blocks != 0u ? 0u : US_MEM_POOL_NONE,
                            .links = links};
    for (uint32_t i = 0; i < blocks; i++) {
        links[i] = (uint16_t)(i + 1u < blocks ? i + 1u : US_MEM_POOL_NONE);
    }
}

uint32_t us_mem_pool_take(us_mem_pool_t *pool) {
    const uint32_t block = pool->free_head;
    if (block == US_MEM_POOL_NONE) {
        return US_MEM_POOL_NONE;
    }
    pool->free_head = pool->links[block];
    pool->links[block] = TAKEN;
    pool->free_count--;
    return block;
}

void us_mem_pool_give(us_mem_pool_t *pool, uint32_t block) {
    US_ASSERT(block < pool->blocks && pool->links[block] == TAKEN);
    pool->links[block] = (uint16_t)pool->free_head;
    pool->free_head = block;
    pool->free_count++;
}

us_dma_buf_t us_mem_pool_block(const us_mem_pool_t *pool, uint32_t block) {
    US_ASSERT(block < pool->blocks);
    return (us_dma_buf_t){.ptr = pool->base + (uintptr_t)block * pool->block_bytes, .bytes = pool->block_bytes};
}
