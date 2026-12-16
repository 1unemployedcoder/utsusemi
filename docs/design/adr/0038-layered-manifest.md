<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0038: Layered modules with a machine-checked manifest

Status: accepted · Date: 2026-11-29 · Governs: `spec/modules.toml`, `tools/lint.py deps` · Invariants: INV-ARCH-2, INV-ARCH-3, INV-ARCH-4

## Context
The owner asked for an architecture where everything exists for a reason and agents work easily.

## Options
Architecture as prose; a manifest (layers, deps, threads, budgets, licence, ADR, callbacks, exemptions) the gate checks.

## Decision
The manifest: six runtime layers, explicit same-layer edges, two platform implementations, two named exemptions (architecture.md §2).

## Reason
A described architecture drifts; a checked one does not; the manifest also generates budgets and docs.

## Revisit if
—
