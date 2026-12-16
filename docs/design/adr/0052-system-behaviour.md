<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0052: HOME, sleep, dialogs and card removal handled at frame boundaries

Status: accepted · Date: 2026-11-29 · Governs: `app`, `sys`, `io`, `loader`, `audio` · Invariants: INV-SYS-2, INV-SYS-3, INV-SYS-4, INV-SYS-6, INV-SYS-7, INV-SYS-9

## Context
Callbacks run on their own thread at any time; the Stage 0 reader survived sleep by closing and reopening files and holding a power lock during reads.

## Options
Act inside the callbacks; set flags and act at the next frame boundary in a fixed order.

## Decision
Flags and a fixed order (system.md §2–§5): file IO on the loader thread, the clock re-asserted after resume, dialogs drawn over a redrawn scene with the clocks held, a power tick while the game plays by itself.

## Reason
No race with the frame, the loader or audio; testable order.

## Revisit if
—
