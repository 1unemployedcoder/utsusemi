<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0054: Watchdog thread in release builds

Status: accepted · Date: 2026-11-29 · Governs: `diag`, `app` · Invariants: INV-SYS-5

## Context
The bench's watchdog returned to the XMB with breadcrumbs (system.md §7).

## Options
None; a watchdog at the highest priority with a generous awake timeout.

## Decision
The watchdog, kept in release.

## Reason
A crash record and a return to the XMB beat a frozen PSP.

## Revisit if
—
