<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0023: Audio routed by use and length

Status: accepted (H3d) · Date: 2026-11-29 · Governs: `ir.route`, `audio`, audio ops · Invariants: INV-AUD-3, INV-AUD-4

## Context
`bgm_play` plays files the archive classes as sound effects; routing by archive would keep a long sound in RAM.

## Options
Route by archive class; route by the playing op and the length.

## Decision
By use and length (audio.md §3); the runtime dispatches on the asset's format. A short loop is a SAS clip whichever op plays it, music included (the main loop's ruling on part B of wave four): the original layers short loops on several music channels, which as streams would need more decoders than the runtime has.

## Reason
RAM and decoders go where the use needs them; the runtime stays simple.

## Revisit if
A clip allocation fails at some frame (the converter fails then).
