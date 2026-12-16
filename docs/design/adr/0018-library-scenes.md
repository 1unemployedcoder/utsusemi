<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0018: Library scenes as script units

Status: accepted (H2d; tail and terminal calls by ruling LR-64) · Date: 2026-11-29 · Governs: `vm`, `ir.calls`, `psp.bytecode`, ops `CALL`, `RET`

## Context
Shared scenes are scenario files called from others; PLAN.md once called them engine functions. The game also chains
its scenario files: a file's last command calls the next, so a chain holds a frame and a unit block per file, deeper
than the VM's call stack and the script arena (ADR-0085) hold.

## Options
Engine functions per library scene; ordinary units reached by `CALL`. For the chains: frames sized to the deepest
chain; a call that keeps no frame of a caller with nothing left to run (a tail call), the caller's remaining reads and
releases carried to the level's return; a terminal frame without a block, or a cleared stack, for a call whose caller
then ends the session.

## Decision
Units. `CALL` carries a mode the converter derives from the continuation (what the caller runs once the callee returns,
through jumps): **tail** when it holds only pin releases before a return, **terminal** when it holds only those before
the session's end, **push** otherwise. A tail call replaces the caller's frame and releases its block; the VM records
the continuation's seen reads and releases and runs them at the level's return, innermost caller first, so a session
runs the same ops at the same virtual times as with push calls (its jumps and return run as nothing). A terminal call
clears the call stack and runs the callee as the session's root, whose return ends the session after the recorded
reads and releases; the cleared levels' blocks stay where they are until the session ends. The arena's blocks lie at
its two ends, each end a stack, the blocks read ahead between them at the end the running unit's block is not at, so a tail
call's caller and callee never share an end and a chain leaves one free piece. The converter checks every mode against
the encoded code and fails a package whose deepest stack or deferrals, over every path the whole-game replay walks,
pass the VM's tables. A save keys the levels the stack holds; the deferrals are not saved.

## Reason
The runtime stays BGI-free; one mechanism for all calls. The chains need no frame or block per file, with nothing
the player can see or hear changed; clearing the stack where the session ends anyway keeps those saves free of dead
levels and needs no blockless frame in a save or a restore. Two ends instead of moving a block: no copy at a call.

## Revisit if
A library scene needs a capability no op provides (then the op, not a special function); a load inside a tail-called
unit must replay its callers' seen hand-offs exactly (then the save carries the deferrals).
