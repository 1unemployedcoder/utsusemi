<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0084: Design for the eDRAM size the stand-in models; measure the larger one

Status: accepted (critic C-24) · Date: 2026-11-29 · Governs: `spec/vram.toml`, `gpu`, Check 3 item nine

## Context
The PSP's GE can be given a larger eDRAM on models other than the first one (`pspge.h`, `sceGeEdramSetSize`); PPSSPP reports and models only the smaller size, and every Stage 0 GE measurement and the software-renderer parity used it. The first design assumed the smaller size without a record.

## Options
Design for the larger size (the gate's stand-in could not render it; patching our PPSSPP build would diverge from upstream and from the measured parity); carry one map per size; design for the smaller size and measure the larger as a reserve.

## Decision
The smaller size, one map; Check 3 item nine records whether the larger size works on the owner's PSP under ARK-4.

## Reason
Since banding made every effect fit (ADR-0042), the larger size would remove no fallback today; carrying two maps would be machinery without a user.

## Revisit if
A future effect does not fit the smaller map and item nine passed.
