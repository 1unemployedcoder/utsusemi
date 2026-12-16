<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0019: Curves as keyed data tables; keyframe tracks; no BGI formulas in the runtime

Status: accepted (designer's choice, H2e; amended by analysis notes A-8 and A-1, ruling N-11; the depth shake by the main loop's ruling on the shakes) · Date: 2026-11-29 · Governs: `scene`, `base`, `ir.timeline`, ops `OBJ_TWEEN`, `OBJ_TRACK`, `XFORM`, `TINT`, `FILTER`, `COMMIT_*`, the depth part of `SHAKE`

## Context
BGI animations use numbered progress, movement, rotation and scaling curves and keyframed motion; the formulas live in BGI's engine.
The analysis notes showed that not every animated value is a + (b − a)·f(u) in the value itself: a background layer's scale is eased in its reciprocal (A-8 §3.4), and a projected object's on-screen position and scale follow from its depth, so a tween that changes the depth is neither linear nor eased in canvas units (A-1 §3.4, §3.6).

## Options
Re-implement the formulas; bake per-site tracks; sampled curve tables plus keyframe track assets.
For the values that are not a lerp in canvas units: a per-tween reciprocal option; projection of a depth in the runtime; tracks sampled by the converter from the reference formulas.

## Decision
Sampled tables in the script header, each with a stable content key that saves use, sampled from the closed forms of analysis note A-8; tweens evaluate a lerp through the table, each property in its own domain.
- A layer-scale tween carries a reciprocal option (`XFORM` flag): the runtime lerps the reciprocal of the scale through the table. The zoom-through transition interpolates its scale the same way, with its curve and scales given by the op, never runtime constants.
- An object motion that a single `OBJ_TWEEN` does not reproduce (a depth change, an eased path with a differently eased fade, any value the reference computes otherwise) becomes a keyframe track the converter samples at every vblank from the reference formulas, driven by `OBJ_TRACK`; the plain tween is emitted only where the converter has checked it against those formulas at every frame of the tween.
- The runtime keeps no depth and no projection: depth is resolved to canvas position and scale by the converter.
  One narrow exception (the main loop's ruling on the shakes): a shake in depth (`SHAKE` with its depth flag) is projected by the runtime. It recovers
  the object's depth from its current scale and the op's projection distance and evaluates the projection factor at that depth
  plus the offset (`render.md` §2), adding to whatever moves the object.

## Reason
No BGI code in the runtime, tiny data, exact to the sampled shape. Per-site baking of every tween would multiply data; baking only the motions no lerp reproduces costs little, and a duration gated to zero ends a track at its last keyframe like any tween. A reciprocal lerp is exact for the layer scale by construction, so layers need no tracks. Projecting depth in the runtime would carry BGI's two-branch depth rule into the engine. The depth shake is the exception because
the converter cannot sample it: its turns are random and it may run until stopped, and a track driving the object's position and
scale would force-end any move of the object that runs meanwhile (ADR-0086); the rule travels as the op's distance, not as a
runtime constant.

## Revisit if
T-TRACE or T-PIX shows a sampled curve or a sampled track deviating from the reference at some site; or the sampled tracks' share of the script data stops being small.
