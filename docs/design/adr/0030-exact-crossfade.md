<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0030: Bust-shot cross-fades: exact GE composites, an approximation only over the GE budget

Status: accepted; class C on the GE by the owner's decision; constants from Check 3 item two (branch 2B) · Date: 2026-11-29 · Governs: `fx`, `ir.xfade`, op `OBJ_XFADE`, `[unit.pair]` · Invariants: INV-GPU-7

## Context
The cross-fade is the most common visual command. BGI mixes the two pictures with an alpha-weighted mix, equal to a premultiplied lerp (analysis note A-2). The GE cannot write an alpha texture with normal draws, nor a computed alpha; "new over old" errs at soft edges even for identical silhouettes. It can write a computed coverage as colour, multiply the frame by it and add premultiplied colour (render.md §5's coverage band).

## Options
GE approximation everywhere; CPU lerp of whole sprites; per pair: a GE composite for identical alpha, a composition of the difference box otherwise — on the CPU into a RAM texture (the first design: a CPU and byte budget per frame, the excess to the approximation) or on the GE through the coverage band — the approximation only where a frame exceeds its budget.

## Decision
The per-pair classes of render.md §9, recorded in the unit's pair table keyed by (old, new) asset: identical alpha by a GE composite that draws each picture once, differing alpha by the GE coverage composite of the difference box (outside it the same composite); pairs normalised to one scale lattice and a common frame; a fade during a fade forces the first to its end; the approximation only for a frame the converter finds over the GE budget (its remedy, the largest saving first) and for an unforeseen pair, which is logged. The op names the new picture's origin, so two pictures of different sizes are aligned at their own origins as BGI aligns them and the object takes the new origin at the fade's end. The budget is the GE's per frame in both Check 3 branches; only the constants change.

## Reason
Exact for expression and pose changes, without CPU time or composition buffers, and never wrong silently; the CPU box would have moved most pose changes to the approximation on its estimated rate.

## Revisit if
Check 3 item two (the composites' rounding and cost; reverse subtract, colour factors and the texture function's clamp on the PSP).
