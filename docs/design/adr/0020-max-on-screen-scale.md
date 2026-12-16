<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0020: Pictures stored at their largest on-screen scale, capped at native resolution

Status: accepted (H3a; amended after critic C-06) · Date: 2026-11-29 · Governs: `ir.scale`, `psp.texture`, `render` · Invariants: INV-GPU-6

## Context
Bust-shots are drawn nearer than the screen and sprites far nearer (render.md §10 lists sites magnified well beyond the source resolution); a flat canvas-scale store would blur them, and storing the true maximum would not fit the pool.

## Options
Flat canvas scale; the true maximum; the largest shown scale capped at native resolution with a chain of halvings.

## Decision
The cap at native resolution, magnification beyond it by the GE (as the original engine magnifies its pictures), and a variant chain so every other draw minifies by at most a half. Perspective z maps to scale by both branches of render.md §2 (the far branch pending analysis note A-1). Resampling: premultiplied `Lanczos-3` in gamma space. A picture whose variants do not fit beside a frame's working set stores each level of its chain as the region the frames drawing from that level show, a crop chain (resources.md §5).

## Reason
Crisp where the source has detail, honest about what it lacks, and bounded in memory; the working set counts every variant drawn.

## Revisit if
The owner prefers a softer or sharper look (Q5), or a magnified site does not fit the working set even with its crop chain.
