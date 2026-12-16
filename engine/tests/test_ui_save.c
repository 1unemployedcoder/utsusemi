// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the save screen (C-TEST-1; ui.md section 2; the owner's decision of 2026-12-12: the copy's own screen,
// census a34e400c5c19a32d, over save's slots with no dialog of the system's), on the provisional screen of a package
// without its art (synthetic data only, G-DATA-1): the slot index learnt once before the first screen (the scan, under
// Loading), a save into an empty slot written at once and the screen staying with the slot's date and time, a save over
// a slot that holds one asked first (No writes nothing, Yes writes), the pages and the switch to loading, a load with
// no question and an empty slot's Confirm doing nothing, the title's screen loading only, the snapshot read back while
// the cursor rests on a slot (a request the player makes meanwhile waiting for it), and quick saves and the system
// record's save at a safe point beside the slots.

#include "us_test_ui.h"

// The frame's first primitive of `kind` (any index): its index in the list, UINT32_MAX when none.
static uint32_t kind_find(us_ui_prim_kind_t kind) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    for (uint32_t i = 0; i < l->n; i++) {
        if (l->p[i].kind == kind) {
            return i;
        }
    }
    return UINT32_MAX;
}

// The value of the frame's date run of row `row` (its rows' dates in order).
static uint64_t row_date(uint32_t row) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    uint32_t seen = 0;
    for (uint32_t i = 0; i < l->n; i++) {
        if (l->p[i].kind == US_UI_PRIM_DATE && seen++ == row) {
            return l->p[i].value;
        }
    }
    return UINT64_MAX;
}

// The interface text a date shows for character `ch` of its form (UINT32_MAX: a space, none).
static uint32_t form_text(char ch) {
    switch (ch) {
    case '/':
        return US_UI_TEXT_SLASH;
    case ':':
        return US_UI_TEXT_COLON;
    case '-':
        return US_UI_TEXT_DASH;
    case ' ':
        return UINT32_MAX;
    default:
        return US_UI_TEXT_DIGITS + (uint32_t)(ch - '0');
    }
}

// The frame's date run of row `row` (its rows' dates in order); NULL when none.
static const us_ui_prim_t *date_prim(uint32_t row) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    uint32_t seen = 0;
    for (uint32_t i = 0; i < l->n; i++) {
        if (l->p[i].kind == US_UI_PRIM_DATE && seen++ == row) {
            return &l->p[i];
        }
    }
    return NULL;
}

// Whether row `row`'s date run gathers the interface texts of `form` (digits, '/', ':', '-'; a space none), one a
// digit's cell (the synthetic block's page `id` is one record of text_glyph(id) at x 2).
static bool date_is(uint32_t row, const char *form) {
    const us_ui_prim_t *p = date_prim(row);
    if (p == NULL) {
        return false;
    }
    us_text_glyph_t g[32];
    const uint32_t n = us_ui_gather(p, g, 32u);
    uint32_t k = 0;
    bool same = true;
    for (uint32_t c = 0; form[c] != '\0'; c++) {
        const uint32_t id = form_text(form[c]);
        if (id != UINT32_MAX) {
            same = same && k < n && g[k].glyph == text_glyph(id) && g[k].x == 2u + c * US_BUDGET_UI_ERROR_DIGIT_PITCH;
            k++;
        }
    }
    return same && k == n;
}

// Opens the in-game menu's button `label` (Save or Load) from the reading.
static void open_from_menu(uint32_t label) {
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(select_label(label));
    (void)tap(US_PAD_CONFIRM);
}

// The requests the screen started (a snapshot's read, the request that waited for it), run to their end as app's frames
// run them (save's still word, then us_ui_dialogs, once a frame: us_test_ui.h dialogs), and the frame after them.
static void settle(void) {
    for (uint32_t n = 0; us_ui_request_running() && n < FRAMES; n++) {
        dialogs(); // save's still word, then ui's update (us_test_ui.h)
    }
    US_TEST_CHECK(!us_ui_request_running());
    facts();
}

// The first screen learns the slot index (an older build's system record, or none: the scan, under Loading) and shows
// every slot empty; a save into an empty slot is written at once with no question and the screen stays (the copy's),
// the row showing the slot's local time; the system record then due.
static void test_scan_then_save(void) {
    start();
    US_TEST_CHECK(!us_save_slots_known());
    us_dlg_host_pick(US_DLG_HOST_CANCEL); // a dialog of the system's would be cancelled: none runs
    const us_sys_date_t when = {.year = 2026, .month = 12, .day = 14, .hour = 21, .minute = 5, .second = 9};
    us_sys_host_set_date(&when);
    open_from_menu(US_UI_TEXT_SAVE);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_BUSY && prim_find(US_UI_PRIM_TEXT, US_UI_TEXT_LOADING) != UINT32_MAX);
    settle();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_SAVE && us_save_slots_known());
    US_TEST_CHECK(row_date(0) == 0u && row_date(7) == 0u && !us_ui_save_loading());
    US_TEST_CHECK(prim_find(US_UI_PRIM_TEXT, US_UI_TEXT_HINT_SAVE) != UINT32_MAX &&
                  prim_find(US_UI_PRIM_TEXT, US_UI_TEXT_HINT_TO_LOAD) != UINT32_MAX);
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_BUSY && prim_find(US_UI_PRIM_TEXT, US_UI_TEXT_SAVING) != UINT32_MAX);
    settle();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_SAVE && us_save_slot(0)->state == US_SAVE_SLOT_VALID);
    US_TEST_CHECK(row_date(0) == us_ui_date_pack(2026, 12, 14, 21, 5, 9) && row_date(1) == 0u);
    US_TEST_CHECK(date_is(0, "2026/12/14  21:05:09") && date_is(1, "----/--/--  --:--:--")); // the copy's form
    US_TEST_CHECK(us_save_system_due(false));
    us_dlg_host_pick(US_DLG_HOST_FOCUS);
}

// A save over a slot that holds one asks first, No selected: No (or Cancel) writes nothing and the screen comes back,
// Yes writes it.
static void test_overwrite_asks(void) {
    const uint32_t gen = us_save_slot(0)->gen;
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_CONFIRM &&
                  prim_find(US_UI_PRIM_TEXT, US_UI_TEXT_ASK_OVERWRITE) != UINT32_MAX);
    (void)tap(US_PAD_CONFIRM); // No
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_SAVE && !us_ui_sys_running() && us_save_slot(0)->gen == gen);
    (void)tap(US_PAD_CONFIRM);
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_SAVE && !us_ui_sys_running());
    (void)tap(US_PAD_CONFIRM);
    (void)tap(US_PAD_LEFT); // Yes
    (void)tap(US_PAD_CONFIRM);
    settle();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_SAVE && us_save_slot(0)->gen > gen);
}

// R and L move between the pages (the slot under the cursor a page's eight further), up and down between its rows; the
// triangle switches to loading, where a slot holding a save loads with no question (the copy's) and an empty one does
// nothing.
static void test_pages_switch_and_load(void) {
    (void)tap(US_PAD_R);
    (void)tap(US_PAD_DOWN);
    US_TEST_CHECK(us_ui_save_slot() == 9u);
    (void)tap(US_PAD_CONFIRM);
    settle();
    US_TEST_CHECK(us_save_slot(9)->state == US_SAVE_SLOT_VALID && row_date(1) != 0u && row_date(0) == 0u);
    (void)tap(US_PAD_TRIANGLE);
    facts();
    US_TEST_CHECK(us_ui_save_loading() && prim_find(US_UI_PRIM_TEXT, US_UI_TEXT_HINT_TO_SAVE) != UINT32_MAX &&
                  prim_find(US_UI_PRIM_TEXT, US_UI_TEXT_HINT_LOAD) != UINT32_MAX);
    (void)tap(US_PAD_UP);
    (void)tap(US_PAD_CONFIRM); // slot 8: empty
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_SAVE && !us_ui_sys_running() && us_ui_requests() == 0u);
    (void)tap(US_PAD_DOWN);
    (void)tap(US_PAD_L);
    (void)tap(US_PAD_R);
    US_TEST_CHECK(us_ui_save_slot() == 9u);
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_BUSY);
    settle();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_NONE && us_ui_requests() == US_UI_REQ_LOADED);
}

// The title's Load opens the screen loading only: the triangle does nothing and no hint offers it; Cancel goes back to
// the title.
static void test_title_loads_only(void) {
    us_ui_title();
    facts();
    US_TEST_CHECK(select_label(US_UI_TEXT_LOAD));
    (void)tap(US_PAD_CONFIRM);
    facts();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_SAVE && us_ui_save_loading());
    (void)tap(US_PAD_TRIANGLE);
    US_TEST_CHECK(us_ui_save_loading() && prim_find(US_UI_PRIM_TEXT, US_UI_TEXT_HINT_TO_SAVE) == UINT32_MAX);
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_TITLE);
}

// Resting on a slot that holds a save reads its snapshot (its ICON0, written by the save) into the panel, once per
// generation; a load asked for meanwhile waits for the read and then runs.
static void test_snapshot(void) {
    ge_start(); // the frame the menu takes as ICON0 is the GE's display buffer
    start();
    open_from_menu(US_UI_TEXT_SAVE); // the menu's frame taken as the saves' ICON0
    settle();
    (void)tap(US_PAD_CONFIRM);
    settle();
    US_TEST_CHECK(us_ui_save_reading()); // the slot just written, under the cursor
    for (uint32_t n = 0; us_ui_save_reading() && n < FRAMES; n++) {
        dialogs(); // save's still word, then ui's update (us_test_ui.h)
    }
    facts();
    US_TEST_CHECK(!us_ui_save_reading() && kind_find(US_UI_PRIM_THUMB) != UINT32_MAX);
    (void)tap(US_PAD_DOWN);
    US_TEST_CHECK(kind_find(US_UI_PRIM_THUMB) == UINT32_MAX); // an empty slot: no panel
    (void)tap(US_PAD_CONFIRM);
    settle(); // slot 1 written
    US_TEST_CHECK(us_ui_save_reading());
    (void)tap(US_PAD_TRIANGLE);
    (void)tap(US_PAD_CONFIRM); // a load while the snapshot is read: it waits
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_BUSY && !us_ui_sys_running() && us_ui_request_running());
    for (uint32_t n = 0; us_ui_save_reading() && n < FRAMES; n++) {
        dialogs(); // save's still word, then ui's update (us_test_ui.h)
    }
    US_TEST_CHECK(us_ui_sys_running());
    settle();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_NONE && us_ui_requests() == US_UI_REQ_LOADED);
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(select_label(US_UI_TEXT_LOAD));
    (void)tap(US_PAD_CONFIRM);
    facts();
    US_TEST_CHECK(!us_ui_save_reading()); // slot 1's snapshot is held already
}

// Quick saves and the system record's save at a safe point go on beside the slots: the slot index kept by both, a
// quick load still the newer quick save.
static void test_quick_and_safe_point(void) {
    start();
    open_from_menu(US_UI_TEXT_SAVE);
    settle();
    (void)tap(US_PAD_CONFIRM);
    settle();
    while (us_ui_save_reading()) {
        dialogs(); // save's still word, then ui's update (us_test_ui.h)
    }
    (void)tap(US_PAD_CANCEL);
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_NONE);
    (void)tap(US_PAD_SELECT);
    (void)tap(US_PAD_CONFIRM); // quick save
    settle();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_NONE && us_save_slot(0)->state == US_SAVE_SLOT_VALID);
    US_TEST_CHECK(us_ui_safe_point(false)); // the system record: due since the slot's save
    settle();
    US_TEST_CHECK(!us_save_system_due(false) && us_save_slots_known());
    (void)tap(US_PAD_SELECT);
    (void)tap(US_PAD_DOWN);
    (void)tap(US_PAD_CONFIRM); // quick load
    settle();
    US_TEST_CHECK(us_ui_requests() == US_UI_REQ_LOADED && us_save_slot(0)->state == US_SAVE_SLOT_VALID);
}

// The save list's strings of two SAVE_INFO sites (file 0x5A, src 10 and 20; their text is never drawn: the panel
// draws the converter's pages of them, us_test_ui.h SAVE_LINES).
static uint8_t s_two_strings[8u + 2u * 24u + 2u] US_ALIGNED(8);

static void two_strings(void) {
    put_le(s_two_strings, 2u, 4);
    for (uint32_t i = 0; i < 2u; i++) {
        uint8_t *e = s_two_strings + 8u + (size_t)24u * i;
        put_le(e, 0x5Au, 8);
        put_le(e + 8, (uint64_t)10u * (i + 1u), 4);
        put_le(e + 12, 8u + 2u * 24u + i, 4);
        put_le(e + 16, 1u, 4);
        s_two_strings[8u + 2u * 24u + i] = (uint8_t)('a' + i);
    }
    s_strings = s_two_strings;
    s_strings_bytes = (uint32_t)sizeof s_two_strings;
}

// The panel's two lines (the copy's, a34e400c5c19a32d:252-267): the scene's and the comment's save strings as the
// converter laid them out, after the characters' names; the comment's under every row the scene's takes.
static void test_panel_lines(void) {
    two_strings();
    start();
    s_frame.scene = (us_key_site_t){.file = 0x5Au, .src = 10u, .kind = 1u};
    s_frame.comment = (us_key_site_t){.file = 0x5Au, .src = 20u, .kind = 1u};
    facts();
    open_from_menu(US_UI_TEXT_SAVE);
    settle();
    (void)tap(US_PAD_CONFIRM);
    settle();
    const us_ui_prims_t *l = us_ui_frame_prims();
    const uint32_t scene = prim_find(US_UI_PRIM_TEXT, TEXTS);
    const uint32_t comment = prim_find(US_UI_PRIM_TEXT, TEXTS + 1u);
    US_TEST_CHECK(scene != UINT32_MAX && comment != UINT32_MAX && l->p[scene].coloured);
    US_TEST_CHECK(scene != UINT32_MAX && comment != UINT32_MAX &&
                  l->p[comment].y ==
                      l->p[scene].y + (int32_t)(2u * US_BUDGET_UI_SAVE_LINE_PITCH + US_BUDGET_UI_SAVE_LINE_GAP) &&
                  "the comment under the scene's two rows");
    s_strings = NULL;
    s_strings_bytes = 0;
}

int main(void) {
    test_scan_then_save();
    test_overwrite_asks();
    test_pages_switch_and_load();
    test_title_loads_only();
    test_snapshot();
    test_quick_and_safe_point();
    test_panel_lines();
    return us_test_result("test_ui_save");
}
