<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0081: Magnify by copying the sub-rectangle and drawing it scaled

Status: accepted · Date: 2026-11-29 · Governs: `fx`, ops `MAGNIFY*`

## Context
One rectangle of the screen is magnified to the full screen, fading in.

## Options
A displacement map; copy the camera-space rectangle and draw it scaled with the level.

## Decision
Copy and scale, in its own VRAM space.

## Reason
Equivalent for a rectangle-to-screen stretch and cheap.

## Revisit if
—
