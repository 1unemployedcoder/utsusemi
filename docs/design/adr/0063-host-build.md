<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0063: A host build of layers zero to four

Status: accepted · Date: 2026-11-29 · Governs: every layer-one module's `host/` implementation · Invariants: INV-SCR-4

## Context
Most logic needs fast tests, and the trace oracle needs our VM on the Mac.

## Options
Tests only on the PSP and PPSSPP; a host platform implementation (files, virtual clock, null audio, recording GPU).

## Decision
A host platform; nothing else may be host-specific.

## Reason
Two present users (host tests, trace oracle); the GE recorder makes renderer rules testable without hardware.

## Revisit if
—
