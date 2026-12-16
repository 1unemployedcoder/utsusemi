<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0046: Specs in TOML, code generated and committed

Status: accepted · Date: 2026-11-29 · Governs: `spec/*.toml`, `tools/codegen.py`, `gen` · Invariants: INV-ARCH-4

## Context
The runtime and the converter must agree on ops, formats, errors and VRAM.

## Options
JSON; YAML (an extra dependency); TOML (stdlib, comments). Generated code committed or built.

## Decision
TOML; generated files committed; the gate regenerates and diffs them.

## Reason
Readable with comments, no dependency; committed output is visible to agents and reviewers.

## Revisit if
—
