<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0065: Particles and rain updated on the CPU, drawn by the GE

Status: accepted · Date: 2026-11-29 · Governs: `fx`, ops `PARTICLES*`, `RAIN`

## Context
Floating lights and rain (one site with a mask); BGI removes both at every full-screen transition after its snapshot.

## Options
Pre-rendered sequences; a bounded number of seeded particles and streaks updated on the CPU and drawn as sprites, the rain mask culled on the CPU.

## Decision
The latter; their removal is staged in the commit batch.

## Reason
Cheap, endless without data, and keeps destination alpha free.

## Revisit if
The pixel oracle shows a different look (parameters, not mechanism).
