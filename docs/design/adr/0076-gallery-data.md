<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0076: Gallery and replay definitions extracted by the converter

Status: accepted · Date: 2026-11-29 · Governs: `ui`, `bgi.lower`

## Context
Gallery and replay setup scenarios register thumbnails by running scenario code from the title.

## Options
Run those units on the PSP with gallery ops; evaluate them statically into UI data.

## Decision
Static evaluation; the runtime gallery reads the seen registries.

## Reason
No gallery ops in the language; the data is static.

## Revisit if
A registration depends on state the converter cannot evaluate.
