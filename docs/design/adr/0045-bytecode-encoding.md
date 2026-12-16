<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0045: Word-aligned bytecode with one word per operand

Status: accepted · Date: 2026-11-29 · Governs: `spec/bytecode.toml`, `vm`, `gen` · Invariants: INV-DATA-5

## Context
The script is paged per unit (ADR-0085); MIPS prefers aligned loads.

## Options
Byte-packed variable-length operands; a word header with opcode and count, one word per operand.

## Decision
Words.

## Reason
Trivial generated decoding and validation, aligned loads, readable hex dumps; the size cost is covered by the script arena floor.

## Revisit if
The script arena floor squeezes the picture pool.
