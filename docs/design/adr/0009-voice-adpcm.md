<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0009: Voices as SAS ADPCM at the source rate, mono

Status: accepted as default (H5-voice); owner listening test in Check 3 item seven · Date: 2026-11-29 · Governs: `audio`, `psp.vag`, op `VOICE_PLAY` · Invariants: INV-AUD-2, INV-AUD-4, INV-AUD-5

## Context
All voices are at the full source rate (adjudication; `budget.py` assumed half); the card has room (resources.md §2).

## Options
ADPCM at half rate; ADPCM at the source rate through SAS; MP3 voices on stream decoders.

## Decision
ADPCM at the source rate. Auto mode uses a computed voice end (`start + duration` on the session clock), the SAS end flag only as a check.

## Reason
Keeps the source quality; voices do not take stream decoders; a computed end makes the PSP, PPSSPP and the host agree exactly.

## Revisit if
The owner hears ADPCM artefacts in the blind A/B; then MP3 voices after Check 3 item ten.
