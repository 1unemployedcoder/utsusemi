<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0060: Rewrite the CompressedBG v2 / BF_Movie DCT decoder clean

Status: accepted (owner's licence decision; main-loop audit) · Date: 2026-11-29 · Governs: `bgi._native` · Invariants: INV-CONV-5, INV-PROV-1

## Context
The DCT section of the converter's C extension was derived from OpenBGI (GPL).

## Options
Keep it; rewrite from GARbro (MIT) and a fact note (analysis note A-6).

## Decision
Rewrite, accepted by a byte-identical decode of every game file.

## Reason
MIT everywhere.

## Revisit if
—
