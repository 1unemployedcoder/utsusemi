<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0078: Game pans and zooms as layer transforms, separate from the camera

Status: accepted · Date: 2026-11-29 · Governs: `scene`, ops `XFORM`, `TINT`, `CAMERA`

## Context
The game pans and zooms the background with darkness changes; the port's camera frames the wide screen.

## Options
Fold game motion into the camera; layer transforms for the game and the camera op for framing.

## Decision
Separate.

## Reason
Framing never alters game motion; both compose in `render`.

## Revisit if
—
