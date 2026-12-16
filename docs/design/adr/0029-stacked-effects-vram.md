<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0029: Colour filters in place, or band by band as the fallback

Status: accepted; branch pending Check 3 item four · Date: 2026-11-29 · Governs: `fx`, `spec/vram.toml`, ops `FILTER*` · Invariants: INV-MEM-2, INV-GPU-7

## Context
A three-pass palette filter needs a source separate from its target; a full-screen target plus a snapshot does not fit next to the frame buffers. The in-place tiled filter is exact on the PSP alone but relies on the texture cache.

## Options
Branch A: the tiled in-place filter. A full-screen target with a reduced-precision snapshot (the first design's branch B). Branch B: copy one band at a time into a small region and filter it back.

## Decision
A by default; the banded B if Check 3 item four rejects A under load. The full-screen target is dropped: the band needs a fraction of the space, keeps full precision and fits beside every other effect.

## Reason
Exactness in both branches; the static VRAM map holds every combination (ADR-0042).

## Revisit if
Check 3 item four.
