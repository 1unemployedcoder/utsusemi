<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0085: Script and text paged per unit, following the call stack

Status: accepted (critic C-05; PLAN.md «Бюджеты», adjudication H3f) · Date: 2026-11-29 · Governs: `vm`, `text`, `[script.*]`, `[unit.*]`, op `PRELOAD` · Invariants: INV-MEM-4, INV-MEM-6

## Context
The first design kept the whole script resident within a budget the census already exceeds, against PLAN.md's «сценарий текущей главы» and the adjudication's split by chapter.

## Options
Resident script; per chapter; per unit (scenario file) — bytecode, sites, pages, asset keys and cross-fade and diffusion tables in one block — loaded on CALL and freed on RET.

## Decision
Per unit, in an arena whose two ends are each a stack that follows the call stack (ADR-0018's push, tail and terminal calls), with the blocks read ahead between them, each level's on the end its own block is not at, a stack in the order read (a `CALL` enters its callee's block where it lies; ruling LR-102's remedy), and a block read by a level for the level its `CALL` will enter (`PRELOAD_FOR`) lying on the reader's own end, which that `CALL` hands over (ruling LR-188); the converter computes the arena floor over every path the whole-game replay walks and preloads the callee's block; sites only for the ops with a site kind (all ops in oracle builds).

## Reason
The finest grain the call structure gives, a bounded arena computed per game, and no special loading path: a unit block is an asset.

## Revisit if
A call chain's blocks exceed what the pool can spare.
