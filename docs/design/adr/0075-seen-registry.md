<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0075: Seen registry keyed by the original's commands and statements

Status: accepted (amended by the main loop's ruling on the seen state: the original's granularity) · Date: 2026-11-29 · Governs: `save`, `play`, `vm`, `[save.system]`, `ir.timeline` · Invariants: INV-DATA-3

## Context
Skip-read needs to know which messages were seen, across re-conversions. The original keeps a seen flag for every
token of a scenario file, keyed by the file and the token's offset: its scenario loop reads the flag before the token
runs, hands off to its icon panel's thread where the flag differs from the one it read before, and marks the token
after it runs; its skip-read reads the same flags.

## Options
Bits by bytecode position; bits by the rank of the message site in its source file plus the file's base index; bits
per original command and command-less statement, by file and source offset.

## Decision
The last: one bit per original command and per command-less statement of the base machine (a store, a jump, a branch
or a return), by its file and source offset; skip-read reads a message command's bit; the VM reads each one's bit
before it runs, holds the hand-off where it differs from the bit read before the previous one, and marks it after it
runs. Valid for one revision set, reset with a notice otherwise.

## Reason
A function of the source only, at the original's own granularity: skip-read and the scenario loop's hand-offs follow
the original (a jump into code already run, a session that ended inside a command's wait).

## Revisit if
The owner changes game revision.
