<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0004: Canvas at three-eighths scale with a screen-size camera, framed per shot

Status: accepted (owner «Кадр 16:9 + камера»; Stage 2 step one, H4) · Date: 2026-11-29 · Governs: `scene`, `render`, `ir.framing`, op `CAMERA` · Invariants: INV-GPU-6, INV-SCR-10

## Context
The source is four by three; the screen is sixteen by nine. The canvas scale equals the effective scale of the Steins;Gate PSP port (skeptic H4); render.md §1 gives the sizes.

## Options
Letterbox the whole frame; crop with a camera per picture; crop with a camera per shot (between full-screen transitions), chosen from the union of faces and text regions ahead.

## Decision
A camera per shot, with modes fixed, pan (approved) and fit (owner-chosen frames). At a shot boundary the camera change is staged and applied with the commit's batch (ADR-0044).

## Reason
The owner chose the wide frame with a camera to avoid bars; a camera that jumps inside a shot, or before the snapshot of a transition, would be visible. The camera is kept apart from game motion (ADR-0078).

## Revisit if
The framing review finds too many shots whose faces cannot share one window; text-bearing frames follow ADR-0026.
