<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0059: Reproducible conversion

Status: accepted · Date: 2026-11-29 · Governs: converter, `common.run`, `tools/versions.toml` · Invariants: INV-CONV-1, INV-CONV-2

## Context
Packages are large and rebuilt often; diffs and bug reports need identical outputs for identical inputs.

## Options
Best effort; byte-identical outputs with pinned tools and a manifest.

## Decision
Byte-identical: sorted iteration, seeded RNGs, no timestamps, single-threaded x264, pinned tools refused on mismatch, a manifest of all inputs; builds compared under different hash seeds; an encode cache keyed by input content.

## Reason
Incremental deploys by hash, bisectable regressions, fast rebuilds that cannot drift.

## Revisit if
An external tool cannot be made deterministic.
