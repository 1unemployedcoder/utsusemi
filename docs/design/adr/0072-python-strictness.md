<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0072: ruff and mypy strict for the converter

Status: accepted · Date: 2026-11-29 · Governs: `style.md` §5

## Context
The converter's correctness depends on data shapes across many passes.

## Options
Lint only; lint plus strict types.

## Decision
Lint plus strict types.

## Reason
Types document the IR for agents and catch shape errors before a long conversion.

## Revisit if
—
