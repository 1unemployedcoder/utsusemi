<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0016: PPSSPP's software renderer as the gate's GPU stand-in; dither off

Status: accepted (Stage 0; H13) · Date: 2026-11-29 · Governs: the gate, `gpu` · Invariants: INV-GPU-3

## Context
PPSSPP's software renderer matched most PSP readback CRCs, its hardware backends far fewer; dither changes the output on the PSP (render.md §3.3; CLAUDE.md).

## Options
Trust any PPSSPP backend; use the software renderer in the gate, a hardware regression EBOOT for PSP-only techniques, dither disabled.

## Decision
The latter.

## Reason
The only measured parity; dither would add noise and break it.

## Revisit if
A PPSSPP release changes the software renderer's output (the golden CRCs of T-SMOKE would show it).
