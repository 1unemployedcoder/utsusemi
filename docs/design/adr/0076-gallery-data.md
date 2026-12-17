<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0076: Gallery and replay definitions extracted by the converter

Status: accepted (amended for the gallery's build: its unlocks read the seen registry's command bits) · Date: 2026-11-29 · Governs: `ui`, `bgi.lower`, `bgi.gallery`, `psp.uigallery`

## Context
Gallery and replay setup scenarios register thumbnails by running scenario code from the title.

## Options
Run those units on the PSP with gallery ops; evaluate them statically into UI data.

## Decision
Static evaluation; the runtime gallery reads the seen registries. A picture is seen once an original command that
shows it has run: the definition lists, per picture, the commands of the lowered game whose ops show it, and the
runtime reads their bits in the seen registry of ADR-0075, which the system record already keeps, rather than a
registry of pictures of its own. The viewer's pictures are derived pictures of their sources at the canvas scale,
drawn as the interface's art is.

## Reason
No gallery ops in the language; the data is static. The original's registry of seen names is filled by the very
commands that show the pictures, so their own seen bits say the same, with no marking at run time and no new state
to save; a record a player already has unlocks what it already showed.

## Revisit if
A registration depends on state the converter cannot evaluate.
