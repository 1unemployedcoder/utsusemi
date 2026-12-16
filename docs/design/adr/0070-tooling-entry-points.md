<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0070: Python tools, two make entry points, JSON everywhere

Status: accepted · Date: 2026-11-29 · Governs: `tools/`, converter CLI

## Context
Agents and humans need one fast check, one gate, and machine-readable results.

## Options
Shell scripts with prose output; Python tools behind `make quick` / `make check`, each with `--json`, each rule with seeded-violation fixtures.

## Decision
The latter; shell only orchestrates.

## Reason
Testable tools, clear errors with rule IDs, checks that are proven to fire.

## Revisit if
—
