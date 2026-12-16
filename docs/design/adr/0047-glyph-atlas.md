<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0047: `T4` glyph atlases of exactly the used glyphs

Status: accepted · Date: 2026-11-29 · Governs: `psp.atlas`, `text`

## Context
The Stage 0 transition frame used a `T4` atlas within budget (render.md §3.3).

## Options
Pre-rendered page bitmaps; `T8` atlases; `T4` atlases with a baked shadow set.

## Decision
`T4` with a baked shadow set; glyphs at whole-pixel positions.

## Reason
Small, fast, enough anti-aliasing at reading sizes; compact pages.

## Revisit if
The owner sees edge banding at the Stage 3 review (then `T8`, same mechanism).
