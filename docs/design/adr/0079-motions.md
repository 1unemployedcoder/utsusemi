<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0079: Shakes, quakes and sways as the game's own waveforms from parameters

Status: accepted (amended by analysis note A-9 and the main loop's ruling on the shakes) · Date: 2026-11-29 · Governs: `scene`, ops `SHAKE`, `SHAKE_STOP`, `QUAKE`, `SWAY`

## Context
Several commands shake the scene, the window or one object, quake the whole screen with presets, or sway an object's picture.
Analysis note A-9 and the game's own procedures show three distinct mechanisms: the game's segment shake (per-tick offsets
between random turning points, decaying per segment, optionally in depth), the engine's quake (a triangle wave or a random
corner path), and the sway (a travelling sine skew of the picture's rows, a distortion rather than an offset).

## Options
Baked offset tracks; one parametric motion op with kinds; one parametric op per mechanism, presets expanded by the converter.

## Decision
One op per mechanism with the game's parameters: `SHAKE` (with `SHAKE_STOP`), `QUAKE`, `SWAY`; the converter expands the presets
and writes the game's constants (tick, unit, projection distance) as operands. Random turns and corners draw from a generator
with the original's rule, seeded per op from the site key.

## Reason
Disjoint operand sets the generated decoder can range-check, one meaning per operand; the same waveform the game computes,
evaluated at the runtime's vblank instants; a per-op seed keeps runs deterministic and lets a save resume a running shake
exactly, where the original's boot-clock seed reproduces nothing anyway (an adaptation listed for the trace and pixel oracles).

## Revisit if
T-TRACE or T-PIX shows a shape that differs from the reference beyond the listed adaptations.
