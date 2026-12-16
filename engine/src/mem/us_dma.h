// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The buffer type every CPU-device exchange goes through (docs/design/style.md C-MEM-2, ADR-0039,
// INV-GPU-4): a range of RAM that starts on a DMA granule and spans whole granules, so cache
// maintenance of it never touches a neighbour's line. Only mem makes one (us_mem_arena_take_dma, the
// blocks of a us_mem_pool_t); sys keeps the data cache coherent for it in both directions
// (us_sys_dma_to_device, us_sys_dma_from_device).

#ifndef US_DMA_H
#define US_DMA_H

#include <stdint.h>

#include "base/us_compiler.h"
#include "gen/us_budget.h"

// The alignment and size granule of a us_dma_buf_t in bytes: the Allegrex data-cache line
// (spec/modules.toml runtime.mem.params.dma_align_bytes).
#define US_DMA_ALIGN US_BUDGET_MEM_DMA_ALIGN_BYTES

// A device-shared buffer: `ptr` is a multiple of US_DMA_ALIGN and so is `bytes` (both asserted where
// mem makes one). Plain data any thread may pass on; the memory's owner is the module that took it.
typedef struct us_dma_buf_t {
    void *ptr;      // the first byte
    uint32_t bytes; // the length, a multiple of US_DMA_ALIGN, at least one granule
} us_dma_buf_t;

#endif // US_DMA_H
