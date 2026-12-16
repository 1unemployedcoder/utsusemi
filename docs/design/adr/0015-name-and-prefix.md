<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0015: The `us_` prefix and module-named symbols

Status: accepted · Date: 2026-11-29 · Governs: all runtime code (C-NAME-1)

## Context
C has one global namespace shared with PSPSDK and libc; the engine is named Utsusemi (owner).

## Options
No prefix; `ut_`; `us_<module>_` for public symbols and `US_<MODULE>_` for macros.

## Decision
The last.

## Reason
Never clashes with the SDK, keeps lines short, and the module in the name tells an agent where a symbol lives; `ut` reads as "unit test" in many codebases.

## Revisit if
Never.
