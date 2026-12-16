<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0087: A residency stall commits the step and holds the clocks

Status: accepted (critic C-10) · Date: 2026-11-29 · Governs: `play`, `render`, `cache` · Invariants: INV-SCR-9

## Context
"Stop the VM before the op that needs the asset" cannot be implemented: residency is known only after the step ran, and steps have side effects.

## Options
Roll back the step; pre-scan ops for assets before running them; commit the step, keep the last fully resident frame on screen, hold the clocks until delivery.

## Decision
Commit and hold (script.md §8).

## Reason
One mechanism for skip and for late preloads, no rollback machinery, side effects exactly once, never a missing picture.

## Revisit if
Logged stalls in normal reading show the preload plan needs a different lead.
