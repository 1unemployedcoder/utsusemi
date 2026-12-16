<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0061: Profile text hashes keyed by unpublished game bytes

Status: accepted (amended after critic C-03) · Date: 2026-11-29 · Governs: `bgi.align`, profile · Invariants: INV-DATA-4

## Context
Unkeyed hashes of short lines can be inverted by brute force; the first fix derived the key from an archive hash the profile itself published.

## Options
Longer hashes; dropping short lines; HMAC keyed by a hash of the JP scenario bytes themselves, with only a check value published.

## Decision
The last (profile.md §3), with a test that the key cannot be derived from anything in the repository.

## Reason
Owners of the game can verify; nobody else learns anything.

## Revisit if
—
