<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0069: Reading modes, waits and the effect gate in `play`

Status: accepted · Date: 2026-11-29 · Governs: `play`, ops `MODE`, `WAIT*`, `TIMER_BASE` · Invariants: INV-SCR-2, INV-SCR-7, INV-SCR-8, INV-TIME-4

## Context
BGI has skip, auto, click-ended waits, a config effect gate and scene overrides.

## Options
Per-op handling; one table of wait kinds against modes (script.md §5).

## Decision
The table; the effect gate as one function (skipping, or the player can act with effects off and no force); in skip, audio fades collapse and pacing follows a measured header constant.

## Reason
One place defines how every wait behaves in every mode, testable on the host.

## Revisit if
—
