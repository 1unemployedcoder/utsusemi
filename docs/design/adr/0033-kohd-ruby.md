<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0033: Ruby laid out offline for KoHD and the JP fallback

Status: accepted (H11) · Date: 2026-11-29 · Governs: `ir.layout`

## Context
The KoHD translation keeps the original's ruby commands, with non-ASCII readings (adjudication), but beside
English lines: their bases (the Japanese base, or an untranslated word) occur in no line of the translation
(the alignment's data, checked during the converter rework). The Japanese fallback lines carry their own ruby
over bases they contain.

## Options
Drop ruby; lay it out above its base text at the small size, for any language.

## Decision
Lay it out above its base wherever the line holds the base; a fan-translated line's leftover ruby, whose
base its line does not hold, is not shown (an adaptation, listed in `subsystems/text.md` §3).

## Reason
A ruby belongs over its base, and the leftover ones have none to sit over; layout is offline, so the runtime
needs nothing new.

## Revisit if
—
