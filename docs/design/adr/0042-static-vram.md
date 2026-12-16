<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0042: One static VRAM allocation

Status: accepted (amended after critic C-01, C-14, C-24) · Date: 2026-11-29 · Governs: `vram`, `spec/vram.toml` · Invariants: INV-MEM-2, INV-GPU-8

## Context
The first design shared regions between effects through a table of configurations checked per frame on a timeline, and fatal at run time otherwise; that made VRAM depend on click timing.

## Options
A VRAM allocator; fixed regions with configurations; one fixed allocation in which every effect has its own space.

## Decision
One fixed allocation: the snapshot, two blur bands, the magnify rectangle and the filter band each have their own space; only the snapshot lives across frames.

## Reason
Banding the blur and the fallback filter made every combination fit, so there is nothing to choose, check or fail; dialogs and sleep can cost at most a transition's snapshot.

## Revisit if
A new effect does not fit (then ADR-0084's larger eDRAM is the reserve).
