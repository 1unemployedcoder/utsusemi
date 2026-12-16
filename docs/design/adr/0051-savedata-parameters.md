<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0051: Savedata utility with secure version zero and a game key

Status: accepted (Stage 0 Check 2) · Date: 2026-11-29 · Governs: `dlg`, `save`

## Context
Without a key every save failed; with the key, automatic and dialog round trips were byte-identical (system.md §1).

## Options
Own file IO for saves; the system utility with the proven parameters.

## Decision
The utility (list dialogs for manual slots, autosave for quick saves and system data).
Amended by the owner's decision on the menus («Сохранение: Экран как в стиме»): the manual slots too go
through the automatic modes, the save screen being the copy's and ours (ui.md section 2, system.md section 1); the list
dialogs stay only for Check 3's hardware items that open them.

## Reason
The system dialog is what players expect and handles card errors itself. The amendment: the owner chose the copy's own
save screen, as every other menu is the copy's (PLAN Stage 4); the automatic modes are the ones the PSP has proven for
the quick saves and the system data.

## Revisit if
—
