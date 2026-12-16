<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0027: Recreate codec contexts and re-seek on resume

Status: accepted (H5-resume) · Date: 2026-11-29 · Governs: `audio`, `snd`, `loader` · Invariants: INV-SYS-2

## Context
After sleep the old codec context fails and re-initialisation works; the Stage 0 test re-initialised only after a failure and saw one decode error and one late buffer (audio.md §8).

## Options
Re-init on the first error; recreate everything before the first decode after resume.

## Decision
Recreate every context, re-init SAS, refill and re-seek every stream (the loader thread reopens the packs) before the first decode.

## Reason
No error and no glitch; sample-exact seek hides the restart.

## Revisit if
—
