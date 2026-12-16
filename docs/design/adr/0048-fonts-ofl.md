<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0048: OFL fonts only, pinned by hash

Status: accepted; faces are the owner's choice (Q1) · Date: 2026-11-29 · Governs: font pack, `LICENSES/`, `tools/versions.toml`

## Context
The engine is MIT; fonts ship in the package; large files stay out of the repository.

## Options
Proprietary fonts; SIL OFL.

## Decision
OFL only; one Latin face, one CJK face; fetched by setup from a pinned URL and checked by hash.

## Reason
Redistributable with MIT code; reproducible builds.

## Revisit if
—
