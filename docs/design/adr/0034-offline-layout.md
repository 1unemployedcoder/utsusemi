<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0034: Pagination and positioning offline; the runtime draws positioned glyphs

Status: accepted (PLAN.md step five; H11) · Date: 2026-11-29 · Governs: `ir.layout`, `text`, ops `PAGE`, `MSG`, `WINDOW_*` · Invariants: INV-CONV-3

## Context
Long English lines, many font changes, cursor placements and NVL switches (text.md §2–§3).

## Options
Runtime layout with a font engine; offline layout with the shipped atlas metrics into pages of glyphs at whole-pixel positions.

## Decision
Offline; JP coordinates mapped proportionally, the EN script's own position wins where it differs; merged and split lines follow the n:m rule of text.md §3.

## Reason
Every page is checked for overflow on the Mac and the runtime cannot lay out differently; no font engine on the PSP.

## Revisit if
—
