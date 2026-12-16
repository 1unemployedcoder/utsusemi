<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0067: BF_Movie backgrounds as frame-sequence pictures

Status: accepted · Date: 2026-11-29 · Governs: `render`, op `BG_SEQ`

## Context
Two full-screen BF_Movie sequences, one use.

## Options
H.264 during a scene (Media Engine contention with audio decoding, unmeasured); frames as tiled pictures resident during use.

## Decision
Frames as pictures.

## Reason
No unmeasured Media Engine load during scene rendering; RAM has room for one sequence.

## Revisit if
—
