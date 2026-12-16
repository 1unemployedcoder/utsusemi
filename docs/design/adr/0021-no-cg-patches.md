<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0021: No CG base plus patches

Status: accepted (H3b: a simplification with the same result) · Date: 2026-11-29 · Governs: `psp.texture`

## Context
PLAN.md proposed storing CG variants as a base plus patches.

## Options
Base plus patches; every variant as a full picture.

## Decision
Full pictures.

## Reason
The card has room; the RAM peak is driven by sprites; patches add failure modes (swizzle-block alignment, palette mismatch) for no visible gain.

## Revisit if
The card budget becomes tight.
