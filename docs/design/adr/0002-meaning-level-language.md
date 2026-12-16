<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0002: A meaning-level script language compiled offline

Status: accepted (Stage 2 step one, H2) · Date: 2026-11-29 · Governs: `vm`, `play`, `spec/bytecode.toml` · Invariants: INV-DATA-5, INV-SCR-4

## Context
Control flow in the game is trivial (a few hundred jumps and no indirect calls in the whole census) and Stage 1 established the meaning of every command.

## Options
Interpret BGI tokens on the PSP; compile to engine primitives (blits, raw timers); compile to meaning-level ops ("show page", "cross-fade object", "commit through mask").

## Decision
Meaning-level ops (`spec/bytecode.toml`); conditions as `JUMP_IF a cmp b` over tagged values, no expression stack.

## Reason
The runtime stays free of BGI and readable; the converter can adapt (camera, layout, routing) while keeping intent; the trace oracle compares meanings. Primitive-level output would bake BGI's timing code into data.

## Revisit if
A command cannot be expressed without a BGI-specific op (that op then gets its own record and a meaning-level name).
