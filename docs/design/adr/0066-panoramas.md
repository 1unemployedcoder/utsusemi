<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0066: Panoramas as tiled pictures, only visible tiles drawn

Status: accepted · Date: 2026-11-29 · Governs: `render`, op `OBJ_SCROLL`

## Context
Panoramas far wider than the GE's texture limit.

## Options
Pre-cut strips as separate assets; one tiled picture with endless wrap.

## Decision
One tiled picture.

## Reason
The tile pool handles it; no special asset kind.

## Revisit if
—
