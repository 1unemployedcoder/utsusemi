<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0089: The EBOOT links without the LGPL pthread library

Status: accepted (critic C-20); falls back to an owner licence question if impossible (Q8) · Date: 2026-11-29 · Governs: the engine link, `lint.py link`, `provenance.md` · Invariants: INV-PROV-2

## Context
The toolchain's default link pulls pthread-embedded (LGPL) through libcglue's initialisation.

## Options
Accept LGPL code in the binary with its obligations; link with an explicit library list without it, providing a no-op glue initialiser and calling newlib only from the main thread.

## Decision
Link without it, proven by a link-map check in the gate.

## Reason
The binary stays under permissive licences only; the engine needs no pthreads.

## Revisit if
The tooling wave finds the link impossible; then the owner decides with the LGPL obligations listed.
