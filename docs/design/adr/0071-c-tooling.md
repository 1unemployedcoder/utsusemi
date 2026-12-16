<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0071: clang-format, clang-tidy on the host build, psp-gcc warnings and its analyzer

Status: accepted · Date: 2026-11-29 · Governs: `style.md` §3

## Context
Two compilers; clang-tidy cannot easily parse PSPSDK.

## Options
One tool everywhere; each tool where it works, plus project rules in `lint.py` (call-graph thread checks, stack budgets, firmware results).

## Decision
Each tool where it works; the PSP-only clang-tidy gap is stated.

## Reason
Maximum checking without false confidence.

## Revisit if
clang-tidy parses the PSP build.
