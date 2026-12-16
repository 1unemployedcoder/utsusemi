<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0005: Premultiplied `8888` by default; `T8` only where lossless

Status: accepted (Stage 2 step one, H6) · Date: 2026-11-29 · Governs: `psp.texture`, `render` · Invariants: INV-CONV-4

## Context
Swizzled `8888` from RAM met the full-transition budget in Stage 0; `T8` is cheaper to fetch but quantises (render.md §3.3, §10).

## Options
`T8` everywhere; `8888` everywhere; `8888` with `T8` only for pictures whose exact colour count fits a palette.

## Decision
The last, with premultiplied alpha. `DXT` never.

## Reason
Palette quantisation bands gradients and soft edges; premultiplied storage keeps bilinear scaling free of colour fringes; lossless `T8` costs nothing in quality.

## Revisit if
A frame over budget would be fixed by a lossy but invisible `T8` (the owner sees an A/B on the PSP first).
