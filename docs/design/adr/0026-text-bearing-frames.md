<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0026: Text-bearing full frames: camera modes now, the owner decides with counts

Status: accepted (H4-text: deferred with a trigger) · Date: 2026-11-29 · Governs: `ir.framing`, op `CAMERA`, `[asset.movie].crop`

## Context
Date cards, captions, title cards and text-bearing CGs can lose text under the wide crop.

## Options
Always crop; fit with bars on those shots; pan.

## Decision
The camera supports all three; the default follows the owner's choice of crop without bars (the CLANNAD PSP precedent); the converter counts the pictures whose text cannot fit one static window, and the owner decides them at the framing review.

## Reason
The fork is the owner's taste; the mechanism must not pre-empt it.

## Revisit if
The counts show one rule fits a whole class.
