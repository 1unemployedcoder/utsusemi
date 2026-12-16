// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The system record's schedule (system.md section 1): when its save at a safe point is due (a game save completed or a
// newer one found, or a change of its owners' and the reading time since), what a running system save took from it
// (its record holds what was due as it started) and what that save gives back if it fails. Main thread only.

#include "gen/us_budget.h"
#include "save/save_int.h"

static struct {
    bool dirty;
    bool after_game; // a game save completed, or a newer one was found, since the system record was last saved
    uint32_t reading_ms;
    // the schedule as a running system save found it when its record was written: the session plays on while it
    // writes (system.md section 1), so what it has not saved stays due if it fails
    bool was_dirty;
    bool was_after_game;
    uint32_t was_reading_ms;
} s;

// `a` + `b`, at most UINT32_MAX.
static uint32_t add_ms(uint32_t a, uint32_t b) {
    return a + b < a ? UINT32_MAX : a + b;
}

void us_save_due_reset(void) {
    s.dirty = false;
    s.after_game = false;
    s.reading_ms = 0;
    s.was_dirty = false;
    s.was_after_game = false;
    s.was_reading_ms = 0;
}

void us_save_due_game(void) {
    s.after_game = true;
}

void us_save_due_take(void) {
    s.was_dirty = s.dirty;
    s.was_after_game = s.after_game;
    s.was_reading_ms = s.reading_ms;
    s.dirty = false;
    s.after_game = false;
    s.reading_ms = 0;
}

void us_save_due_give_back(bool wrote) {
    s.dirty = s.dirty || s.was_dirty || wrote;
    s.after_game = s.after_game || s.was_after_game;
    s.reading_ms = add_ms(s.reading_ms, s.was_reading_ms);
}

void us_save_system_dirty(void) {
    s.dirty = true;
}

void us_save_note_reading(uint32_t ms) {
    if (s.dirty) {
        s.reading_ms = add_ms(s.reading_ms, ms);
    }
}

bool us_save_system_due(bool battery_low) {
    const uint32_t interval_ms = US_BUDGET_SAVE_AUTOSAVE_INTERVAL_MIN * 60000u;
    return s.after_game || (s.dirty && (battery_low || s.reading_ms >= interval_ms));
}
