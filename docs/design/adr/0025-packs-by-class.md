<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0025: Pack files split by class, each with an index

Status: accepted (H3f) · Date: 2026-11-29 · Governs: `pack`, `psp.pack`, `[pack]` · Invariants: INV-DATA-2

## Context
FAT32 limits the file size; re-copying one huge file is slow; a playthrough order buys little and branches defeat it (resources.md §2).

## Options
One package file in playthrough order; one pack per class, split into parts below the FAT32 limit, with dense indices.

## Decision
Packs by class.

## Reason
A change re-copies only its class; every asset is one array access; the FAT32 limit is met by construction.

## Revisit if
Open-file limits or open time become a problem.
