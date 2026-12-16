// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The list of buttons every list of ui shares (ADR-0068's text buttons, ui.md sections 2 and 3): the choice overlay,
// MENU's screen, the in-game, quick save and title menus and the config's rows are each a centred list of button
// frames of one size, the choice window's text area (runtime.text.params.window.choice) with the frame's margins
// around it, `gap` apart, as many as fit the screen within the margins; the selection moves up and down over the items
// that may be taken, wrapping round, and the items shown follow it. The geometry and colours are
// runtime.ui.params.choice, provisional until the owner's look at the Stage 3 slice.

#include "ui/ui_int.h"

// A button: an item's text area with the frame's margins around it.
#define BUTTON_W (US_BUDGET_TEXT_WINDOW_CHOICE_TEXT_W + 2u * US_BUDGET_UI_CHOICE_FRAME_PAD_X)
#define BUTTON_H (US_BUDGET_TEXT_WINDOW_CHOICE_TEXT_H + 2u * US_BUDGET_UI_CHOICE_FRAME_PAD_Y)
// From one button's top to the next one's.
#define STEP (BUTTON_H + US_BUDGET_UI_CHOICE_GAP)
_Static_assert(BUTTON_W <= US_VRAM_SCREEN_W, "a button fits the screen's width");
_Static_assert(BUTTON_H + 2u * US_BUDGET_UI_CHOICE_MARGIN <= US_VRAM_SCREEN_H, "one button fits within the margins");

// Whether item `i` may be selected.
static bool able(const bool *enabled, uint32_t i) {
    return enabled == NULL || enabled[i];
}

// Scrolls the items shown so that the selected one is among them.
static void follow(us_ui_list_t *l) {
    const uint32_t rows = us_ui_list_rows();
    if (l->selected < l->first) {
        l->first = l->selected;
    } else if (l->selected >= l->first + rows) {
        l->first = l->selected - rows + 1u;
    }
}

void us_ui_list_start(us_ui_list_t *l, uint32_t count, const bool *enabled) {
    *l = (us_ui_list_t){.count = count};
    for (uint32_t i = 0; i < count; i++) {
        if (able(enabled, i)) {
            l->selected = i;
            break;
        }
    }
    follow(l);
}

// Moves the selection to the next item after it (`down`) or before it that may be taken, wrapping round; none: it
// stays.
static void move(us_ui_list_t *l, bool down, const bool *enabled) {
    const uint32_t n = l->count;
    for (uint32_t k = 1; k <= n; k++) {
        const uint32_t i = (l->selected + (down ? k : n - k)) % n;
        if (able(enabled, i)) {
            l->selected = i;
            break;
        }
    }
    follow(l);
}

void us_ui_list_input(us_ui_list_t *l, const us_ui_keys_t *k, const bool *enabled) {
    if (l->count == 0u) {
        return;
    }
    if ((k->fired & US_PAD_UP) != 0u) {
        move(l, false, enabled);
    }
    if ((k->fired & US_PAD_DOWN) != 0u) {
        move(l, true, enabled);
    }
}

uint32_t us_ui_list_rows(void) {
    return (US_VRAM_SCREEN_H - 2u * US_BUDGET_UI_CHOICE_MARGIN + US_BUDGET_UI_CHOICE_GAP) / STEP;
}

uint32_t us_ui_list_shown(const us_ui_list_t *l) {
    const uint32_t rows = us_ui_list_rows();
    const uint32_t left = l->count - l->first;
    return left < rows ? left : rows;
}

us_gpu_rect_t us_ui_list_button(const us_ui_list_t *l, uint32_t row) {
    const uint32_t shown = us_ui_list_shown(l);
    const int32_t left = (int32_t)(US_VRAM_SCREEN_W - BUTTON_W) / 2;
    const int32_t top = (int32_t)(US_VRAM_SCREEN_H - (shown * STEP - US_BUDGET_UI_CHOICE_GAP)) / 2;
    const int32_t y = top + (int32_t)(row * STEP);
    return (us_gpu_rect_t){(int16_t)left, (int16_t)y, (int16_t)(left + (int32_t)BUTTON_W),
                           (int16_t)(y + (int32_t)BUTTON_H)};
}

void us_ui_list_frame(const us_ui_list_t *list, uint32_t row, uint32_t opacity, us_ui_prims_t *l, int32_t *x,
                      int32_t *y) {
    const us_gpu_rect_t r = us_ui_list_button(list, row);
    const bool sel = list->first + row == list->selected;
    us_ui_prims_fill(l, r,
                     us_ui_scale(sel ? US_BUDGET_UI_CHOICE_COLOUR_SELECTED : US_BUDGET_UI_CHOICE_COLOUR, opacity));
    *x = r.x0 + (int32_t)US_BUDGET_UI_CHOICE_FRAME_PAD_X;
    *y = r.y0 + (int32_t)US_BUDGET_UI_CHOICE_FRAME_PAD_Y;
}
