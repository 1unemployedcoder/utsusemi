<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0044: Staged scene changes as explicit batches with a two-frame commit

Status: accepted (amended after critic C-11) · Date: 2026-11-29 · Governs: `scene`, ops `BG_SET`, `COMMIT_*`, `CAMERA`, `staged` flags · Invariants: INV-SCR-1, INV-SCR-10

## Context
BGI stages bust-shot changes and reveals them with a full-screen transition or a commit command; the snapshot must show the old state.

## Options
Resolve staging into immediate ops; a pending batch in the scene applied by commit ops.

## Decision
A pending batch. The commit protocol of render.md §3.1: the frame that executes the commit draws the old state and copies the snapshot; the next frame applies the batch — camera and particle/rain removal included. A full-screen transition may first clear the scene below a sort key, as BGI's does: those objects are freed at once and their staged changes other than set-ups dropped. A commit during a transition forces it to its end; a click during a commit wait is discarded.

## Reason
Staged changes can wait across messages; the batch keeps the meaning, saves can hold it, and the renderer never draws it early or snapshots the wrong state.

## Revisit if
—
