<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0057: Uncompressed tiles with gutters in a pool of fixed blocks

Status: accepted (amended after critic C-08, C-18) · Date: 2026-11-29 · Governs: `cache`, `psp.texture`, `[meta].block` · Invariants: INV-MEM-3, INV-MEM-6, INV-GPU-9

## Context
Mixed picture sizes in one pool; the card has room; bilinear sampling across tile borders needs neighbouring texels.

## Options
Compressed assets inflated on the PSP; contiguous textures in a general allocator; pre-tiled pictures, one tile per fixed block, uncompressed, each tile with a one-texel gutter.

## Decision
The last; a block returns to the loader only after the GE fence of the last list that samples it.

## Reason
No fragmentation, constant-time allocation, one read per tile, no seams at any scale or sub-pixel offset, no torn textures.

## Revisit if
Card space or read throughput (Check 3 item eight) becomes the limit.
