<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0037: `b5c9493c052f25d7` English from the KoHD translation by cross-file alignment

Status: accepted (adjudication) · Date: 2026-11-29 · Governs: `bgi.align` · Invariants: INV-DATA-8

## Context
`b5c9493c052f25d7` is a KoHD scene-replay file whose lines and voices occur in `fd29ee12a979cb69` (adjudication).

## Options
Treat it as JP-only; align it to `fd29ee12a979cb69` (voice ID first, then line hash in `fd29ee12a979cb69` order).

## Decision
Align it; the remaining lines follow the JP-fallback rule; data-check asserts the verified counts.

## Reason
The owner chose the KoHD fan translation; this was a converter gap, not a fork.

## Revisit if
—
