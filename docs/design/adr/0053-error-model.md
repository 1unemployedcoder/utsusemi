<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0053: Error codes from a spec; three severities; asserts kept in release

Status: accepted · Date: 2026-11-29 · Governs: `base`, `spec/errors.toml`, `ui` error screen

## Context
Errors must reach the player in plain words and developers with a code and a place.

## Options
errno-style integers; a generated catalogue with severities.

## Decision
The catalogue; `US_MUST_CHECK`; every non-void firmware result checked (C-ERR-4); `US_ASSERT` fatal in release; a crash record on the card; button names in messages from the system setting.

## Reason
One model on both sides; no silent corruption.

## Revisit if
—
