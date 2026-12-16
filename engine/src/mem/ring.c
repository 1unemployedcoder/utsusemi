// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Single-producer single-consumer rings (mem.h): two free-running counters, each written by one side.
// A side reads its own counter plainly (no other thread writes it) and the other side's with acquire, and
// publishes its own with release, so a record's bytes are visible before the counter that hands it over.

#include <stddef.h>

#include "base/us_assert.h"
#include "mem/mem.h"

void us_mem_ring_init(us_mem_ring_t *ring, void *slots, uint32_t slot_bytes, uint32_t capacity) {
    US_ASSERT(capacity != 0u && (capacity & (capacity - 1u)) == 0u && capacity <= 0x80000000u);
    US_ASSERT(slot_bytes != 0u && (uintptr_t)slots % 8u == 0u);
    *ring = (us_mem_ring_t){.slots = slots, .slot_bytes = slot_bytes, .mask = capacity - 1u, .head = 0, .tail = 0};
}

void *us_mem_ring_claim(us_mem_ring_t *ring) {
    const uint32_t tail = ring->tail;
    if (tail - US_LOAD_ACQ(&ring->head) > ring->mask) {
        return NULL; // full: capacity records are waiting
    }
    return ring->slots + (uintptr_t)(tail & ring->mask) * ring->slot_bytes;
}

void us_mem_ring_publish(us_mem_ring_t *ring) {
    const uint32_t tail = ring->tail;
    US_ASSERT(tail - US_LOAD_ACQ(&ring->head) <= ring->mask);
    US_STORE_REL(&ring->tail, tail + 1u);
}

const void *us_mem_ring_peek(us_mem_ring_t *ring) {
    const uint32_t head = ring->head;
    if (US_LOAD_ACQ(&ring->tail) == head) {
        return NULL;
    }
    return ring->slots + (uintptr_t)(head & ring->mask) * ring->slot_bytes;
}

void us_mem_ring_release(us_mem_ring_t *ring) {
    const uint32_t head = ring->head;
    US_ASSERT(US_LOAD_ACQ(&ring->tail) != head);
    US_STORE_REL(&ring->head, head + 1u);
}

uint32_t us_mem_ring_count(const us_mem_ring_t *ring) {
    const uint32_t head = US_LOAD_ACQ(&ring->head);
    return US_LOAD_ACQ(&ring->tail) - head;
}
