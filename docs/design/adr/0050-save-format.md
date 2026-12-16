<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0050: Save records of keys and canvas units, restored exactly with two named exceptions

Status: accepted (amended after critic C-02, C-16, C-23) · Date: 2026-11-29 · Governs: `save`, `[save.*]` · Invariants: INV-SCR-3, INV-DATA-3, INV-SYS-1, INV-SYS-8

## Context
Saves must survive re-conversion and restore the moment exactly.

## Options
A snapshot of runtime memory; a versioned record of keys and values whose sections each owning module writes through a writer interface.

## Decision
The record, with generations for A/B selection. Exceptions on load: the line's voice restarts from its beginning (a voice resumed mid-word is useless) and particle/rain fields restart from their parameters (their positions carry no story).

## Reason
Independent of memory layout and bytecode; exact where it matters; `save` depends on no subsystem.

## Revisit if
—
