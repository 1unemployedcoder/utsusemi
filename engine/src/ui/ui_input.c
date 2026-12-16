// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The buttons' edges and key repeat (ui.md section 1, ADR-0055): pad says what is held at a sample, the confirm
// button already the system's; ui keeps the last sample to find presses, folds the stick into the D-pad's directions
// (the stick only moves lists: it scrolls, never confirms), and repeats the directions and the shoulders while they
// are held, so a long list or the backlog moves at a steady pace under a held button.

#include "ui/ui_int.h"

// The buttons that repeat while held, in us_ui_keys_t.frames' order.
static const uint32_t k_repeat[US_UI_REPEATS] = {US_PAD_UP, US_PAD_DOWN, US_PAD_LEFT, US_PAD_RIGHT, US_PAD_L, US_PAD_R};

// The D-pad bits the stick's offsets hold: an axis at least stick_move_min past the dead zone, either way.
static uint32_t stick_dirs(const us_pad_t *pad) {
    const int32_t min = (int32_t)US_BUDGET_UI_STICK_MOVE_MIN;
    uint32_t held = 0;
    held |= pad->stick_y <= -min ? US_PAD_UP : 0u;
    held |= pad->stick_y >= min ? US_PAD_DOWN : 0u;
    held |= pad->stick_x <= -min ? US_PAD_LEFT : 0u;
    held |= pad->stick_x >= min ? US_PAD_RIGHT : 0u;
    return held;
}

// Whether a button held for `frames` frames since its press (0 at the press) fires in this frame.
static bool repeat_due(uint32_t frames) {
    if (frames == 0u) {
        return true;
    }
    if (frames < US_BUDGET_UI_REPEAT_DELAY_FRAMES) {
        return false;
    }
    return (frames - US_BUDGET_UI_REPEAT_DELAY_FRAMES) % US_BUDGET_UI_REPEAT_INTERVAL_FRAMES == 0u;
}

void us_ui_keys_update(us_ui_keys_t *k, const us_pad_t *pad) {
    const uint32_t held = pad->held | stick_dirs(pad);
    k->pressed = held & ~k->held;
    k->held = held;
    k->fired = k->pressed;
    for (uint32_t i = 0; i < US_UI_REPEATS; i++) {
        const uint32_t bit = k_repeat[i];
        if ((held & bit) == 0u) {
            k->frames[i] = 0;
            continue;
        }
        k->frames[i] = (k->pressed & bit) != 0u ? 0u : k->frames[i] + 1u;
        k->fired |= repeat_due(k->frames[i]) ? bit : 0u;
    }
}
