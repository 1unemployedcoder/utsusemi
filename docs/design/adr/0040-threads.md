<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0040: Five threads with fixed priorities; no video thread

Status: accepted · Date: 2026-11-29 · Governs: `sys`, `app`, `architecture.md` §5

## Context
Stage 0 proved the watchdog, callback, audio and reader priorities on the PSP.

## Options
More threads (render, video, decode workers) or the minimum.

## Decision
Watchdog, callbacks, audio, loader, main; one SPSC ring per producer/consumer pair; every file open after boot — including the reopen after resume — on the loader; movies decoded on main.

## Reason
Each thread has a reason; a movie frame's ME decode fits the movie's frame time while the scene is hidden.

## Revisit if
A measured frame shows main waiting for something a thread could hide.
