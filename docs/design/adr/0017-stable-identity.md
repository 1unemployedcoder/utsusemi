<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0017: Stable keys for everything that outlives a build

Status: accepted (H2c; amended after critic C-02) · Date: 2026-11-29 · Governs: `vm`, `save`, `text`, `bgi.lower`, `[key.*]` · Invariants: INV-DATA-3, INV-SCR-5

## Context
Saves, the seen registry, the backlog and global flags must survive re-conversion. The first design keyed ops by a sub-index and a file-table index and stored converter-chosen units (stored scale, curve index, page id), which a re-layout or a re-framing would break.

## Options
Store bytecode positions and build ids; store keys that depend only on the source.

## Decision
Site key = (file-name hash, JP revision, source offset, op kind), at most one resumable op per source command; asset keys and curve keys; scales and positions in canvas units; pages rebuilt at load from the resume key.

## Reason
Nothing the converter decides can change a key; a changed JP revision is detected instead of silently mapped. T-SAVE-XBUILD proves it across builds.

## Revisit if
The owner updates his game copy to another revision (a mapping tool would get its own record).
