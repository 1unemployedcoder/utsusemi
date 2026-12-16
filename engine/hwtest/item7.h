// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// What Check 3 item 7's two files share: item7.c (the item, its sound questions) and item7pic.c (its picture
// questions).

#ifndef ITEM7_H
#define ITEM7_H

#include <stdbool.h>
#include <stdint.h>

#include "hw.h"

// Asks `q` (hw_ask), counting a question left unanswered for the item's branch (item7.c).
uint32_t hw_item7_ask(const hw_question_t *q);
// Finds the picture questions' backgrounds, grey mask and diffused variant in the package, once, behind item 7's
// page of its own (item7pic.c; c3.item7.pictures, c3.item7.variant).
void hw_item7_find_pictures(void);
// (d) the soft edge; true when the owner answered "stripes or steps".
bool hw_item7_part_d(void);
// (e) the save icon; true when the owner answered "picture looks wrong".
bool hw_item7_part_e(void);
// (f) diffusion and the warp's cells (the owner's choices are recorded, no branch).
void hw_item7_part_f(void);

#endif // ITEM7_H
