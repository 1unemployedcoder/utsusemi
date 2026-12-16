<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0024: SAS loops by resampling the loop body to whole ADPCM blocks

Status: accepted (designer's choice, H3e) · Date: 2026-11-29 · Governs: `ir.route`, `psp.vag` · Invariants: INV-AUD-1

## Context
SAS loops jump on whole ADPCM blocks; most looping sound effects have other loop lengths (skeptic H3e).

## Options
Route all loops to MP3 streams (sample-exact); pad the intro to a block boundary and resample the loop body to the nearest whole number of blocks, encoding the loop-start block against the loop end's history.

## Decision
The second, for loops routed to SAS (the short loops the music op plays among them, ADR-0023); longer loops are streams anyway. A looping clip's buffer is one per asset in the loop pool, shared by every voice playing it under a reference count, since the original layers one short loop on several channels at once (the main loop's ruling on part B of wave four).

## Reason
The pitch error is inaudible (audio.md §4); the first option would exceed the measured decoder concurrency.

## Revisit if
The owner hears a pitch or seam problem (Check 3 item seven).
