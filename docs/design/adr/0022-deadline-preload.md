<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0022: Deadline-based preload

Status: accepted (H3c) · Date: 2026-11-29 · Governs: `ir.preload`, `loader`, `cache`, `play`, op `PRELOAD` · Invariants: INV-MEM-3, INV-IO-1, INV-TIME-2

## Context
"Lines ahead" hints fail in skip mode; picture and unit loads take tens of milliseconds (resources.md §1).

## Options
Lines-ahead hints; hints in bytes and deadlines with a deadline-ordered loader.

## Decision
Bytes and deadlines, for pictures, clips and unit blocks; residency requested for the end-of-step state; a miss becomes a residency stall (ADR-0087).

## Reason
Works for reading and for skip; states replaced within a step are never loaded.

## Revisit if
Check 3 item eight shows tile reads far below the planning throughput.
