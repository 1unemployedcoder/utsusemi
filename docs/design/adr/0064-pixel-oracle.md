<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0064: A pixel oracle against the reference player

Status: accepted (H2a) · Date: 2026-11-29 · Governs: T-PIX, a new OpenBGI patch that dumps frames · Invariants: INV-GPU-5, INV-SCR-1

## Context
The trace oracle shares the census interpretation with the compiler.

## Options
Trust the trace; write a host renderer; compare our EBOOT's frames in PPSSPP software with OpenBGI's frames at the same script times.

## Decision
The comparison: camera-cropped, window masked, named exclusions (testing.md §4).

## Reason
Independent of the lowering; uses the stand-in proven against the PSP.

## Revisit if
OpenBGI is found wrong for an effect (then that effect is judged on the PSP by eye).
