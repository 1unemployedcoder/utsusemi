<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0035: Movie aspect chosen per movie at the framing review

Status: accepted (H12; the default, ruling LR-144) · Date: 2026-11-29 · Governs: `psp.h264`, `ir.plan`, `[asset.movie].crop`

## Context
The movies are four by three; a crop may cut content.

## Options
Crop a wide band, stretch the whole frame, or fit with bars, per movie.

## Decision
The converter supports all three. The owner's default (ruling LR-144): crop, the band at the frame's middle; per movie
he moves the band or stretches the frame (or fits it) at the framing review, after viewing.

## Reason
Taste, decided with the material in front of him: the movies are decorative, and nothing important is lost to a crop.

## Revisit if
—
