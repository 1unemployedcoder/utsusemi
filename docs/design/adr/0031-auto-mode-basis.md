<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0031: Auto-mode delay from the displayed text's bytes

Status: accepted (designer's choice, H11) · Date: 2026-11-29 · Governs: `play`, `ir.layout`, `MSG.auto_bytes`, the header auto table

## Context
BGI's delay is proportional to the Shift-JIS byte count of the line (script.md §6); the port shows English.

## Options
JP byte counts; the displayed text's bytes with the same formula.

## Decision
Displayed bytes; the formula's constants are header data; oracle runs use JP counts.

## Reason
The delay models the reading time of what is read; on the whole game the English byte count is close to the Japanese one, so the average pacing holds (script.md §6).

## Revisit if
The owner finds auto mode too fast or slow (the constant is data).
