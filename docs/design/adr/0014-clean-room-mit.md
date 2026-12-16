<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0014: Clean-room runtime from specs; MIT; no work for other games now

Status: accepted (H10; owner: «MIT везде», «Utsusemi») · Date: 2026-11-29 · Governs: every module · Invariants: INV-PROV-1, INV-PROV-2, INV-ARCH-1

## Context
OpenBGI and PPSSPP are GPL; the owner wants the engine under MIT and later ported to Tsui no Sora and its remake, with no work for them now.

## Options
Reuse GPL code and license the runtime GPL; write the runtime from specs, keeping GPL code only in a separately run tool.

## Decision
From specs, with the clean-room rules L-CR-1 to L-CR-5 (GPL source pointers only in the analysis notes); no ops or layers for other engines until a census of them exists.

## Reason
The owner's licence decision; reuse is protected by the BGI-free boundary, not by speculative abstraction.

## Revisit if
The owner starts the Tsui no Sora port (a census of its engine first).
