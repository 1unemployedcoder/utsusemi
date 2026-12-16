<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0082: Player configuration

Status: accepted · Date: 2026-11-29 · Governs: `ui`, `[save.system].config`

## Context
The original config has text speed, auto wait, skip unread, effects on/off, volumes and per-character voice mutes.

## Options
Keep all; trim.

## Decision
Keep those that change the reading (effects on by default) plus the button layout; drop PC-only settings.

## Reason
Faithful where it matters on a PSP.

## Revisit if
The owner asks for more or fewer at the Stage 3 review.
