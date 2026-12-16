<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0083: An object table of BGI's own maxima

Status: accepted (critic C-07) · Date: 2026-11-29 · Governs: `scene`, `[limits].objects` · Invariants: INV-DATA-5

## Context
The first design sized the bust-shot slots from one command's observed range and would have refused the game: other commands address higher slots (bytecode.toml `[limits]` cites the census ranges), and BGI's motion command addresses the slots and sprites as one range.

## Options
A converter-side allocation of live slots with a proven maximum; a table of BGI's own slot and sprite maxima.

## Decision
The table of BGI's maxima.

## Reason
Simplest and needs no proof; the table is small and lives once.

## Revisit if
—
