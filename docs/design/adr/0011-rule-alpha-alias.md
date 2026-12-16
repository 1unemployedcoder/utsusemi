<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0011: Rule transitions by writing the mask into the alpha byte through the sixteen-bit alias

Status: accepted (Stage 0) · Date: 2026-11-29 · Governs: `fx`, `render`, ops `COMMIT_RULE`, `BG_RULE` · Invariants: INV-GPU-1, INV-GPU-2

## Context
Normal draws never write the frame buffer's alpha byte; commercial titles write it by reading the frame as a sixteen-bit surface and drawing the mask through a ramp palette (PLAN.md «Переход по маске»).

## Options
The alias pass; one pass per stencil bit; CPU mask composition.

## Decision
The alias pass in strips, before any colour draw of the frame; the snapshot composited by destination alpha.

## Reason
Exact on every pixel and cheap (render.md §3.3).

## Revisit if
The soft-edge banding check (Check 3 item seven) fails: then dithering in the ramp palette, same pass.
