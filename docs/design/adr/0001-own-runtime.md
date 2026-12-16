<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0001: Own runtime instead of porting the BGI machine

Status: accepted (Stage 2 step one, adjudication H1) · Date: 2026-11-29 · Governs: the whole runtime · Invariants: INV-ARCH-1

## Context
The game is BGI bytecode whose commands are handlers in the game's own system programs. OpenBGI re-implements the machine and renders in software at the source resolution.

## Options
Port the BGI machine (VM and system programs) to the PSP; or write an own runtime that executes a meaning-level language produced offline, keeping OpenBGI as an offline oracle.

## Decision
The own runtime.

## Reason
The measured cost of a trivial per-pixel CPU pass on the PSP (skeptic report H1, bench key `b6.333.b.cpu_us`) puts software compositing of source-size layers an order of magnitude over the frame budget, so the renderer must be written for the GE in either option. A port would also have to patch the game's own bytecode for English layout and the PSP screen, and would make the runtime GPL like OpenBGI, against the owner's «MIT везде».

## Revisit if
Never for this game; another game whose logic runs unmodified on a portable engine would get its own record.
