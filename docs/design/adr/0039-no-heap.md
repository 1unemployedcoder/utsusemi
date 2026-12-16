<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0039: No general-purpose heap after boot; arenas sized by the manifest and at boot

Status: accepted (amended after critic C-05, C-16, C-18; ruling LR-301: the pool capped at the planned pool) · Date: 2026-11-29 · Governs: `mem`, `sys`, every module · Invariants: INV-MEM-1, INV-MEM-4, INV-GPU-4

## Context
Small RAM, long sessions, mixed asset sizes; the free block layout after the libc heap is not known in advance.

## Options
`malloc`/`free`; a single block carved at build time; one partition allocation per arena, the pool taken at boot from the largest block left, never larger than the pool the converter plans for, against a converter-computed floor.

## Decision
The last; `us_mem_seal()` after boot; newlib keeps a small heap for its internals only and is called only from the main thread. Buffers shared with devices are a typed `us_dma_buf_t` whose cache maintenance (both directions) is owned by `sys`.

## Reason
No fragmentation and no mid-session allocation failure; no contiguity assumed across arenas; coherence enforced by the type.

## Revisit if
—
