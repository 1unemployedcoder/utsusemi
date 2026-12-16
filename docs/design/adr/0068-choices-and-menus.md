<!-- SPDX-License-Identifier: MIT -->
<!-- Copyright (c) 2026 The Utsusemi Authors -->

# ADR-0068: Choices as text buttons; menus as data

Status: accepted; look reviewed by the owner (Q4) · Date: 2026-11-29 · Governs: `ui`, ops `CHOICE`, `MENU`

## Context
Original choices are picture buttons with text; some EN pictures are missing; the chapter menu is one special handler.

## Options
EN pictures where they exist or text buttons; a special menu op or a data-defined menu.

## Decision
Text buttons; `MENU` with a definition asset; "back to the last choice" from an in-RAM save at every choice. A
choice handles the message window as the original's choice procedure does, in its order: while a mode the script
sets is on it fades the window out first, and the window stays faded until the next show of the message procedure
brings it back; the mode is runtime state, saved, and the faded window runtime state that every session start
clears, a load's too, as the original's script driver does, so every path gets the original's behaviour without the
converter settling it per site.

## Reason
Uniform and readable, independent of which EN pictures exist; no game-specific code.

## Revisit if
The owner prefers the pictures.
