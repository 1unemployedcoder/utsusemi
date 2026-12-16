<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0058: Converter as front end per engine, engine-neutral middle, PSP back end

Status: accepted (amended after critic C-26) · Date: 2026-11-29 · Governs: converter packages · Invariants: INV-ARCH-1

## Context
Only the BGI front end may know BGI; the middle needs target facts (glyph metrics, tile geometry, cost constants).

## Options
One BGI-specific pipeline; front end, neutral middle and back end, the middle importing the back end; the same with the target facts passed in through a protocol the middle declares.

## Decision
The last: `ir.target.TargetFacts` implemented by `psp`, the passes in the order of converter.md §3.

## Reason
The checks and encoders stay engine-neutral and the dependency direction is lint-checked.

## Revisit if
—
