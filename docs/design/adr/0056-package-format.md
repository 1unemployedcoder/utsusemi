<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0056: Raw pack files with dense indices and sector alignment

Status: accepted · Date: 2026-11-29 · Governs: `pack`, `psp.pack`, `[pack]` · Invariants: INV-DATA-2

## Context
Tens of thousands of assets; opening a file is slow on the card (resources.md §1).

## Options
Loose files; packs with a hashed name index; packs with dense integer ids and sector-aligned data.

## Decision
Dense ids per build; asset keys for anything that outlives a build (ADR-0090).

## Reason
One open per pack, constant-time lookup, small indices.

## Revisit if
—
