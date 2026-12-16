<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0012: One destination-alpha owner per frame, by a forced-end rule

Status: accepted (H8; amended after critic C-01; moving masked sprites on the GE by the owner's decision) · Date: 2026-11-29 · Governs: `scene`, `render`, `fx`, `ir.masks`, op `OBJ_MASK` · Invariants: INV-GPU-1

## Context
The alpha byte is one channel; BGI also uses masks for sprites in screen coordinates, and rule transitions run with masked sprites on screen (skeptic H8). The first design proved one owner per frame on the converter's auto timeline and treated a second owner as fatal; a fast click could make that happen (critic C-01).

## Options
Sequence several users per frame; prove exclusivity on a timeline and fail at run time otherwise; make exclusivity a rule of op order.

## Decision
Op order: a newer owner (`COMMIT_RULE` or `BG_RULE`) forces the older to its end state before it starts. Static masked sprites are baked offline; moving ones are composed on the GE through a coverage band, a grey buffer the frame is multiplied by before the premultiplied colour is added, so they use no destination alpha (render.md §5); the rain mask culls on the CPU. A mask is fixed to the canvas and scales the sprite's alpha (analysis note A-5); it applies to pictures without alpha too, taken as opaque (owner's decision), a conscious difference from the reference player, which draws those unmasked.

## Reason
Correct for every click timing, deterministic, never fatal; with BGI's blocking restored (ADR-0086) a forced end is rare and logged.

## Revisit if
A future effect needs destination alpha in the same frame as a rule transition.
