<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0003: Everything that can be prepared on the Mac is prepared on the Mac

Status: accepted (Stage 2 step one, H3) · Date: 2026-11-29 · Governs: converter, package · Invariants: INV-DATA-2, INV-CONV-3

## Context
The PSP's RAM, CPU and card speed are small (architecture.md §8, resources.md §1); the Mac has none of these limits.

## Options
Decode, lay out and analyse on the PSP; or decode, scale, swizzle, encode, lay out text, plan preloads and check budgets per frame on the Mac.

## Decision
The Mac. The runtime only draws, mixes and sequences prepared data; BGI constants arrive as data.

## Reason
Every offline step removes CPU time, memory and a failure mode from the PSP and becomes checkable before it reaches the device.

## Revisit if
A step's output depends on player input the converter cannot enumerate (none known).
