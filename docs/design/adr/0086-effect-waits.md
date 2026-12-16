<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0086: BGI's blocking restored; effect lifetimes and conflicts defined by op order

Status: accepted (critic C-01 blocker; amended by analysis note A-8: object effects conflict per property; by main-loop rulings of the converter's wave three: the outgoing layer; the commands that wait in their own op) · Date: 2026-11-29 · Governs: `bgi.lower`, `scene`, `play`, op `WAIT_FX`, `bgi-coverage.toml` `blocks` · Invariants: INV-SCR-11, INV-GPU-1, INV-SCR-10, INV-MEM-2

## Context
Many BGI commands block for their duration, by a wait argument or always; the first design lowered them to non-waiting ops, so the next line showed during a fade, and its per-frame safety proofs held only for the auto timeline while the runtime failed fatally on a fast click.
BGI animates an object's path, rotation, level and picture as separate tweens that run together (a bust-shot moves on one curve while it fades linearly or cross-fades; A-8 §2.2).

## Options
A wait flag on every timed op; one `WAIT_FX target` op emitted after each blocking command, generalising the object wait; and for conflicts: timeline proofs, or rules of op order.

## Decision
`WAIT_FX` after every blocking command (from the coverage map's `blocks`), not clickable unless the judgement says so, ended by skip and the effect gate; a wait that ends leaves its effect at the end state. Conflicts — a new effect on a running target (for an object: a new effect that drives a property a running effect of the object drives; each property `tween_props` names and the picture is separate, so effects on different properties run together; an object's outgoing layer (ADR-0043) is an effect on its picture property, ended by the object's next picture change or its free), a second destination-alpha owner, a commit during a transition, a background change during another — force the older effect to its end. VRAM is one static allocation (ADR-0042).

Exception: a command whose original procedure waits in its own steps waits in its own op instead of a `WAIT_FX` — the window commands, a bust-shot commit's `COMMIT_NOW`, and an effect layer's removal, which holds nothing when its layer is not shown (the original's procedure tests the layer before its fixed waits).

## Reason
Timing equals BGI's; correctness no longer depends on how fast the player clicks; nothing is fatal; the vocabulary grows by no op (the object wait was generalised).

## Revisit if
T-TRACE shows a command blocking differently from its `blocks` entry.
