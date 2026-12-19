<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0088: Picture sources: the EN version where it differs only by text; mosaic differences decided by the owner

Status: accepted (critic C-09); mosaic policy decided by the owner on the status date: EN; review cases refined by the converter-rework critic · Date: 2026-11-29 · Governs: `bgi` picture classification, `profiles/subahibi/pictures.json`

## Context
The read is in English, but many captions, cards, CGs and UI pictures carry Japanese text; some EN pictures also differ by mosaic.

## Options
Always JP; always EN; classify each difference automatically.

## Decision
Classify without viewing: identical → JP; text-only difference → EN, except in event and special CGs, where a text-like difference is listed for review (no measure here tells text from redrawn line art); mosaic difference — a mosaic in the JP picture and none in the EN one — → the EN version (the owner's decision of the status date, choice «Английские без мозаики»), listed with counts; a class that changes when any threshold of the classification moves to either end of its range (every threshold has one in this stability rule), a size difference the two overlap alignments do not agree on, an EN picture with a mosaic signal, an EN picture of other dimensions that does not fit a placement the timeline shows (`placement`), and any other difference → listed for review, the JP picture until the owner decides; an EN picture of other dimensions that the port's own interface lays out is settled by that layout (`placement_recheck`, an automatic re-check, not for the owner's eye: the picture of the copy the interface draws, else the JP picture); the choice recorded per picture in the profile. The owner decides the listed pictures on the picture-review page: his choice is recorded in the picture's row beside the class and the reason, marked as his, and goes over both from then on, whatever a later classification says.

## Reason
English text where the read is English; the content policy stays with the owner.

## Revisit if
The automatic classification leaves many pictures unclassified (then a review list, still without viewing explicit content).
