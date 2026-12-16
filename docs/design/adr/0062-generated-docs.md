<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0062: Facts generated; decision records without numbers

Status: accepted (owner decision on generated facts) · Date: 2026-11-29 · Governs: `tools/gendocs.py`, `docs/generated/`, `tools/lint.py cite`, `tools/lint.py adr`

## Context
Hand-copied facts rot; PLAN.md asks for decision records without numbers.

## Options
Review discipline; generation plus checks in the gate.

## Decision
Generation from specs, code and result files; citations pinned to their result file; an uncited-number detector over design prose; no numbers in decision records.

## Reason
The owner's decision; the gate keeps it true without anyone watching.

## Revisit if
—
