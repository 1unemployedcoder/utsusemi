<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0090: Asset identity by archive, entry and content

Status: accepted (critic C-27) · Date: 2026-11-29 · Governs: `bgi`, `[key.asset]`, `[unit.asset_key]` · Invariants: INV-DATA-7

## Context
Saves need asset identities that survive builds; an identity by name alone would accept a changed picture, says nothing about entries shadowed by an earlier archive or entry of their lookup group, and does not exist for derived assets.

## Options
Name only; name plus content hash, with derived assets named by kind, parameters and sources.

## Decision
The latter; a shadowed entry resolves to the one BGI loads, by the archive order recorded in the profile (measured on the project's reference engine, OpenBGI with this repository's patches, run as a black box, not on BGI itself); shadowed copies are not packed.

## Reason
One key, one content; every asset the package contains has a stable identity.

## Revisit if
—
