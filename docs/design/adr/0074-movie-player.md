<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0074: Movies played on the main thread, synced to the audio clock

Status: accepted · Date: 2026-11-29 · Governs: `video`, op `MOVIE`

## Context
A movie frame's decode is short against the movie's frame time; the scene is hidden during movies.

## Options
A video thread; the main loop drives the movie, the loader feeds the ring, frames shown on the audio clock.

## Decision
The main loop; the media arena shared with fx's particles and rain (never run during a movie), never with the picture cache.

## Reason
The proven Stage 0 structure; no reload after the movie.

## Revisit if
—
