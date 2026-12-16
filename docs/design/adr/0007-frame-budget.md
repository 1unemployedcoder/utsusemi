<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0007: Sixty frames per second always, with a GE budget per frame

Status: accepted (PLAN.md «Бюджеты») · Date: 2026-11-29 · Governs: `render`, `app`, `ir.cost` · Invariants: INV-TIME-3

## Context
PLAN.md requires the full frame rate including transitions; audio DMA slows RAM-bound GE passes slightly (render.md §6).

## Options
Halve the frame rate for heavy effects; keep the full rate with a GE budget per frame, a converter cost model and remedies.

## Decision
The full rate; the cost model works over op-ordered active effects; the remedies (opaque-cell culling, a larger blur factor, the cross-fade approximation, a conversion error naming the site) apply in both Check 3 branches; the overrun policy of INV-TIME-3 is a safety net.

## Reason
The owner's bar; the converter can compute every frame's cost before the PSP sees it.

## Revisit if
Check 3 item 3 shows a real frame no remedy can bring under budget — then the owner decides with the list.
