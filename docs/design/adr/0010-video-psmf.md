<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0010: Movies as H.264 at screen size in PSMF through our muxer

Status: accepted (Stage 0 Check 2) · Date: 2026-11-29 · Governs: `video`, `mpeg`, `psp.h264`, `psp.psmf` · Invariants: INV-SYS-2

## Context
The movies are MPEG-1 at source size; the Media Engine decodes H.264. Path A (our PSMF through user-mode `sceMpeg`) played the Stage 0 test movies without a lost frame (video.md §1).

## Options
Path A; path B (raw NAL through the VSH library); software decoding.

## Decision
Path A with the Stage 0 x264 settings; audio as a separate MP3 stream through the mixer; the source frame rate kept.

## Reason
Proven on the owner's PSP, user mode, A/V within a frame.

## Revisit if
Check 3 item five shows real content failing at every reasonable bitrate.
