<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0041: Double display lists, one frame of GE latency

Status: accepted · Date: 2026-11-29 · Governs: `gpu`, `render`, `app`

## Context
CPU work and GE work must both fit one vblank (architecture.md §6).

## Options
Build then draw serially; build each frame while the GE draws the previous one.

## Decision
Overlap, with two display lists and a GE completion fence that also releases cache blocks (ADR-0057).

## Reason
Overlaps CPU and GE; one frame of input latency is invisible for a visual novel.

## Revisit if
—
