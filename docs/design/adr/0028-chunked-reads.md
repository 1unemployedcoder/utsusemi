<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0028: Loader reads in chunks of one cache block at most

Status: accepted (H5-io) · Date: 2026-11-29 · Governs: `loader`, `io` · Invariants: INV-TIME-1, INV-TIME-2

## Context
Large random reads can take tens of milliseconds (resources.md §1); a stream refill must not wait behind one.

## Options
Whole-asset reads; chunks no larger than one cache block with re-prioritisation between chunks.

## Decision
Chunks; reads land directly in their destination; one request ring per producer (main, audio).

## Reason
The worst refill wait is one chunk; a chunk equals a cache block, so pictures need no staging copy.

## Revisit if
Check 3 item eight shows small reads much slower than large ones.
