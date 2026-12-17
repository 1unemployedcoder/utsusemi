<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0049: Backlog as keys plus a page store

Status: accepted · Date: 2026-11-29 · Governs: `text`, `save`, op `BACKLOG_ADD` · Invariants: INV-TXT-1

## Context
The backlog shows past pages with voice replay; pages of popped units must stay viewable.

## Options
Keep all text resident; a bounded ring of keys plus a page store, saved as keys.

## Decision
The ring; an entry keeps every voice its line's messages took and replays them in turn, as the original's backlog
does (the owner's decision, PLAN.md); replays use the reserved replay slot on the line-voice channel (audio.md §7).

## Reason
Bounded memory; survives saves and re-conversion.

## Revisit if
—
