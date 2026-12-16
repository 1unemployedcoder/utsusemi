<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0043: Bust-shots and sprites are one object type

Status: accepted (amended by a main-loop ruling of the converter's wave three: an object may carry one outgoing picture) · Date: 2026-11-29 · Governs: `scene`, ops `OBJ_*`, `BG_*`

## Context
BGI has bust-shot slots (perspective z) and sprites (priorities) with mostly the same properties.
When a bust-shot is set up at a new placement over a picture it shows, the game's procedure lets the old picture fade out where it stands while the new one comes in (the judgement of the set-up command, from the game's own decompiled procedure); which picture is shown is known only at run time, on some sites differently per path.

## Options
Two runtime types; one object table with a sort key, z mapped to scale by the converter.

## Decision
One table; its size is BGI's own maxima (ADR-0083).
An object may carry one outgoing picture: an `OBJ_SET` with the flag `fade_out_shown`, applied to an object that shows a picture, keeps that picture as the object's outgoing layer, at its transform, opacity and sort key, fading out linearly over the op's fade and freed at its end; the converter decides per site whether the flag applies (render.md section 2).

## Reason
Fewer concepts, one draw path; BGI's distinction is a front-end detail.
The outgoing layer is path-independent (the runtime knows what is shown; the converter does not on every path), bounded by construction (one per object, no index to allocate) and meaning-level (the runtime compares no placements); a converter-made second object would need the old picture at conversion, which differs per path on some sites.

## Revisit if
—
