<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0036: A hardware regression EBOOT outside the gate

Status: accepted (H13) · Date: 2026-11-29 · Governs: `engine/hwtest/`, T-HW-REG · Invariants: INV-GPU-3, INV-GPU-4, INV-AUD-1, INV-AUD-2

## Context
Some techniques behave differently in PPSSPP (the in-place filter, dither, cache staleness).

## Options
Trust PPSSPP; a PSP-run EBOOT writing CRCs and measurements compared with values recorded on the PSP.

## Decision
The EBOOT, built by the gate, run by the owner before releases and after changes to `gpu`, `fx`, `render`, `audio`, `snd`, `sys`.

## Reason
The only way to catch PSP-only behaviour; the bench pattern is proven.

## Revisit if
—
