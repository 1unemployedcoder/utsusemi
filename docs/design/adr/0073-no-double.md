<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0073: No double precision in the runtime

Status: accepted · Date: 2026-11-29 · Governs: `style.md` C-FLT-1

## Context
The Allegrex FPU is single precision; double is emulated in software.

## Options
Allow double; single float and fixed point only.

## Decision
No `double`; fixed point for positions, time and scales.

## Reason
Speed and determinism across the PSP and the host build.

## Revisit if
—
