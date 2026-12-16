// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of ui's screens (C-TEST-1; ui.md section 2, system.md sections 1, 2 and 6; ADR-0053, ADR-0068,
// ADR-0082): the in-game, quick save and title menus (what each button does, what may be taken now: INV-SCR-5's
// runtime side, the selection passing over the others), the config (its rows and values, its section's round trip
// through the system record and its checks), the save and load requests over dlg's in-memory card (quick, manual,
// the last choice, the system record on leaving the config and at a safe point; their notices and outcomes), ICON0
// from the frame on screen, MENU's screen, the error, retry and recover screens with their texts and digits, and what
// covers the window. Synthetic data only (us_test_ui.h).

#include <string.h>

#include "audio/audio.h"
#include "us_test_dlg.h"
#include "us_test_ui.h"

// ---- the menus -----------------------------------------------------------------------------------------------------

// Cancel and START open the in-game menu over the dimmed scene (the session held, the window's text not drawn), its
// buttons a list from Save; Cancel closes it, START too; SELECT opens and closes the quick save menu; nothing reaches
// the session meanwhile. Outside a session neither opens.
static void test_menus(void) {
    start();
    us_ui_reading_t r = tap(US_PAD_CANCEL);
    US_TEST_CHECK(r.blocked && us_ui_screen() == US_UI_SCREEN_MENU && us_ui_pauses_session() && us_ui_window_hidden());
    const us_ui_prims_t *l = us_ui_frame_prims();
    US_TEST_CHECK(l->n >= 3u && l->p[0].kind == US_UI_PRIM_FILL && l->p[0].abgr == US_BUDGET_UI_MENU_DIM &&
                  l->p[0].r.x1 == (int32_t)US_VRAM_SCREEN_W && l->p[0].r.y1 == (int32_t)US_VRAM_SCREEN_H);
    US_TEST_CHECK(selected_label() == US_UI_TEXT_SAVE && text_level(US_UI_TEXT_TITLE) == UINT32_MAX); // 9 rows fit
    US_TEST_CHECK(select_label(US_UI_TEXT_TITLE) && text_level(US_UI_TEXT_SAVE) == UINT32_MAX);       // scrolled
    r = tap(US_PAD_R | US_PAD_L);
    US_TEST_CHECK(r.blocked && !r.skip && !r.auto_toggle);
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_NONE && !us_ui_pauses_session());
    start();
    (void)tap(US_PAD_START);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_MENU);
    (void)tap(US_PAD_START);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_NONE && !us_ui_window_hidden());
    (void)tap(US_PAD_SELECT);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_QUICK && selected_label() == US_UI_TEXT_QUICK_SAVE);
    US_TEST_CHECK(text_level(US_UI_TEXT_QUICK_LOAD) == US_UI_FULL && text_level(US_UI_TEXT_SAVE) == UINT32_MAX);
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_NONE);
    (void)tap(US_PAD_SELECT);
    (void)tap(US_PAD_SELECT);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_NONE);
    s_frame.session = false;
    facts();
    r = tap(US_PAD_CANCEL);
    US_TEST_CHECK(r.blocked && us_ui_screen() == US_UI_SCREEN_NONE);
}

// INV-SCR-5 (runtime side): the save buttons are offered only where a save may be taken (a resumable wait the script
// allows), the load buttons only where a load may replace the session, the backlog only with entries; the others keep
// their place with dimmed labels and the selection passes over them, so Confirm cannot take them.
static void test_menu_able(void) {
    start();
    s_frame.save_ok = false;
    facts();
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(selected_label() == US_UI_TEXT_LOAD);
    US_TEST_CHECK(text_level(US_UI_TEXT_SAVE) == US_BUDGET_UI_MENU_DISABLED_LEVEL &&
                  text_level(US_UI_TEXT_QUICK_SAVE) == US_BUDGET_UI_MENU_DISABLED_LEVEL &&
                  text_level(US_UI_TEXT_BACKLOG) == US_BUDGET_UI_MENU_DISABLED_LEVEL &&
                  text_level(US_UI_TEXT_LOAD) == US_UI_FULL);
    (void)tap(US_PAD_DOWN);
    US_TEST_CHECK(selected_label() == US_UI_TEXT_QUICK_LOAD); // past quick save
    (void)tap(US_PAD_UP);
    (void)tap(US_PAD_UP); // round: past save to exit (the last; ruling LR-261)
    US_TEST_CHECK(selected_label() == US_UI_TEXT_EXIT);
    (void)tap(US_PAD_CANCEL);
    s_frame.save_ok = true;
    s_frame.load_ok = false;
    facts();
    entry_add(s_adv, 0);
    (void)tap(US_PAD_SELECT);
    US_TEST_CHECK(selected_label() == US_UI_TEXT_QUICK_SAVE &&
                  text_level(US_UI_TEXT_QUICK_LOAD) == US_BUDGET_UI_MENU_DISABLED_LEVEL);
    (void)tap(US_PAD_DOWN);
    US_TEST_CHECK(selected_label() == US_UI_TEXT_QUICK_SAVE);
    (void)tap(US_PAD_SELECT);
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(text_level(US_UI_TEXT_BACKLOG) == US_UI_FULL &&
                  text_level(US_UI_TEXT_LAST_CHOICE) == US_BUDGET_UI_MENU_DISABLED_LEVEL);
}

// The value the in-game menu's auto button shows (US_UI_TEXT_ON, US_UI_TEXT_OFF; UINT32_MAX: none): the glyph run
// after its label, in the config's value column.
static uint32_t auto_value(void) {
    const uint32_t i = prim_find(US_UI_PRIM_TEXT, US_UI_TEXT_AUTO);
    const us_ui_prims_t *l = us_ui_frame_prims();
    if (i == UINT32_MAX || i + 1u >= l->n || l->p[i + 1u].kind != US_UI_PRIM_TEXT ||
        l->p[i + 1u].x != l->p[i].x - (int32_t)US_BUDGET_UI_CHOICE_FRAME_PAD_X + (int32_t)US_BUDGET_UI_CONFIG_VALUE_X) {
        return UINT32_MAX;
    }
    return l->p[i + 1u].index;
}

// The menu's auto shows auto mode's state (ON or OFF, the frame's facts) and sets the other in the next reading
// frame, once (no switch where the state is already the other by then); its skip runs skip mode until a press of
// Confirm (which reaches the session) or a choice stops it; its backlog and config return to the menu.
static void test_menu_modes(void) {
    start();
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(select_label(US_UI_TEXT_AUTO));
    US_TEST_CHECK(auto_value() == US_UI_TEXT_OFF && "the menu's auto shows no state");
    (void)frame(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_NONE);
    US_TEST_CHECK(frame(NONE_P).auto_toggle && !frame(NONE_P).auto_toggle);
    s_frame.auto_mode = true; // play switched it on
    facts();
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(select_label(US_UI_TEXT_AUTO) && auto_value() == US_UI_TEXT_ON);
    (void)frame(US_PAD_CONFIRM); // sets it off
    s_frame.auto_mode = false;   // ... where it is off already (L, say): nothing to switch
    facts();
    US_TEST_CHECK(!frame(NONE_P).auto_toggle && "the menu's auto switched blindly");
    s_frame.auto_mode = false;
    facts();
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(select_label(US_UI_TEXT_SKIP));
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(frame(NONE_P).skip && frame(NONE_P).skip);
    const us_ui_reading_t r = frame(US_PAD_CONFIRM);
    US_TEST_CHECK(r.confirm && !r.skip && !frame(NONE_P).skip);
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(select_label(US_UI_TEXT_SKIP));
    (void)tap(US_PAD_CONFIRM);
    choice_up(2);
    US_TEST_CHECK(!frame(NONE_P).skip);
    (void)us_ui_choice_take(NULL);
    start();
    entry_add(s_adv, 0);
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(select_label(US_UI_TEXT_BACKLOG));
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_BACKLOG);
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_MENU && selected_label() == US_UI_TEXT_BACKLOG);
}

// The title (ruling LR-261: the copy's buttons with ours): the backdrop over the screen, its buttons from New game,
// the extra chapter offered only once its flag is set (no button before); Cancel does not leave it; New game and the
// extra chapter ask for their sessions and forget the last choice; Exit asks for the game's end.
static void test_title(void) {
    start();
    s_frame.session = false;
    facts();
    US_TEST_CHECK(us_save_last_choice_take(0) == US_OK);
    us_ui_title();
    const us_ui_prims_t *l = us_ui_frame_prims();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_TITLE && l->p[0].abgr == US_BUDGET_UI_MENU_BACKDROP &&
                  selected_label() == US_UI_TEXT_NEW_GAME);
    US_TEST_CHECK(text_level(US_UI_TEXT_EXTRA) == UINT32_MAX && "no extra chapter button without its flag");
    US_TEST_CHECK(text_level(US_UI_TEXT_LOAD) == US_UI_FULL && text_level(US_UI_TEXT_EXIT) == US_UI_FULL);
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_TITLE);
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_requests() == US_UI_REQ_NEW_GAME && us_ui_screen() == US_UI_SCREEN_NONE);
    us_save_start(US_SAVE_CHOICE_LOAD, NULL); // the last choice forgotten
    us_save_outcome_t out = {.err = US_OK};
    while (us_save_update(&out)) {
    }
    US_TEST_CHECK(out.err == US_E_SAVE_NO_DATA);
    s_frame.extra = true;
    facts();
    us_ui_title();
    US_TEST_CHECK(select_label(US_UI_TEXT_EXTRA));
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_requests() == US_UI_REQ_EXTRA);
    us_ui_title();
    US_TEST_CHECK(select_label(US_UI_TEXT_EXIT) && "the title's exit");
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_requests() == 0u && us_ui_screen() == US_UI_SCREEN_CONFIRM && "Exit asks the player first");
    US_TEST_CHECK(select_label(US_UI_TEXT_YES));
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_requests() == US_UI_REQ_EXIT && "Exit asks for the game's end");
}

// The question before leaving (ruling LR-286 (a)): the original's in-game menu runs its title and exit without fading
// out and loops back to the menu when the call returns, so the engine asks and the player may decline
// (e3dd504bb9e48c4b:677-687); the config's, the save screen's and the backlog's quit buttons call the same function
// (0c1564e2cb5ec77f:478, a34e400c5c19a32d:389, 3bff02683e192e35:524). The in-game menu's Title and Exit and the
// title's Exit open the Yes/No question over the screen they were picked on, its question line over the dimmed screen,
// No selected; No and Cancel go back there with the same button selected and nothing asked of `app`; Yes does what the
// button does. The session stays held and the window's text undrawn meanwhile.
static void test_confirm(void) {
    start();
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(select_label(US_UI_TEXT_TITLE));
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_requests() == 0u && us_ui_screen() == US_UI_SCREEN_CONFIRM && "Title asks first");
    US_TEST_CHECK(selected_label() == US_UI_TEXT_NO && text_level(US_UI_TEXT_ASK_TITLE) == US_UI_FULL &&
                  text_level(US_UI_TEXT_YES) == US_UI_FULL && "the question, No selected");
    US_TEST_CHECK(us_ui_pauses_session() && us_ui_window_hidden());
    (void)tap(US_PAD_CONFIRM); // No
    US_TEST_CHECK(us_ui_requests() == 0u && us_ui_screen() == US_UI_SCREEN_MENU &&
                  selected_label() == US_UI_TEXT_TITLE);
    (void)tap(US_PAD_CONFIRM);
    const us_ui_reading_t r = tap(US_PAD_CANCEL); // Cancel: No
    US_TEST_CHECK(r.blocked && us_ui_requests() == 0u && us_ui_screen() == US_UI_SCREEN_MENU);
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(select_label(US_UI_TEXT_YES));
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_requests() == US_UI_REQ_TITLE && us_ui_screen() == US_UI_SCREEN_BUSY && "Yes: the title");
    (void)run_request();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_TITLE);
    start();
    (void)tap(US_PAD_START);
    US_TEST_CHECK(select_label(US_UI_TEXT_EXIT));
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_requests() == 0u && text_level(US_UI_TEXT_ASK_EXIT) == US_UI_FULL &&
                  text_level(US_UI_TEXT_ASK_TITLE) == UINT32_MAX && "the exit's question");
    US_TEST_CHECK(select_label(US_UI_TEXT_YES));
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_requests() == US_UI_REQ_EXIT && us_ui_screen() == US_UI_SCREEN_NONE);
}

// ---- requests ------------------------------------------------------------------------------------------------------

// A quick save from the menu shows Saving and returns to the reading; a quick load then shows Loading and asks for the
// session's resume; a quick load on an empty card shows its error's message and returns to the menu; the menu's load
// opens the save screen, which Cancel leaves for the menu; a manual save written stays on the save screen.
static void test_requests(void) {
    start();
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(select_label(US_UI_TEXT_QUICK_LOAD));
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_BUSY && prim_find(US_UI_PRIM_TEXT, US_UI_TEXT_LOADING) != UINT32_MAX);
    (void)run_request();
    const uint32_t no_data = us_ui_error_text(US_E_SAVE_NO_DATA);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_MENU && prim_find(US_UI_PRIM_TEXT, no_data) != UINT32_MAX);
    US_TEST_CHECK(us_ui_requests() == 0u);
    (void)tap(US_PAD_CANCEL);
    (void)tap(US_PAD_SELECT);
    (void)tap(US_PAD_CONFIRM); // quick save
    US_TEST_CHECK(prim_find(US_UI_PRIM_TEXT, US_UI_TEXT_SAVING) != UINT32_MAX);
    (void)run_request();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_NONE && us_ui_requests() == 0u);
    (void)tap(US_PAD_SELECT);
    (void)tap(US_PAD_DOWN);
    (void)tap(US_PAD_CONFIRM); // quick load
    (void)run_request();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_NONE && us_ui_requests() == US_UI_REQ_LOADED);
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(select_label(US_UI_TEXT_LOAD));
    (void)tap(US_PAD_CONFIRM); // the save screen (test_ui_save.c): the slot index learnt first, under Loading
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_BUSY && prim_find(US_UI_PRIM_TEXT, US_UI_TEXT_LOADING) != UINT32_MAX);
    (void)run_request();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_SAVE && us_ui_requests() == 0u);
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_MENU && selected_label() == US_UI_TEXT_LOAD);
    US_TEST_CHECK(select_label(US_UI_TEXT_SAVE));
    (void)tap(US_PAD_CONFIRM);
    (void)tap(US_PAD_CONFIRM); // an empty slot: written at once
    (void)run_request();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_SAVE && us_save_system_due(false)); // after a manual save
}

// Back to the last choice: a load request like the others (save's US_SAVE_CHOICE_LOAD); none taken shows its message
// where it started; one taken loads and asks for the resume.
static void test_last_choice(void) {
    start();
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(select_label(US_UI_TEXT_LAST_CHOICE));
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_BUSY);
    (void)run_request();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_MENU &&
                  prim_find(US_UI_PRIM_TEXT, us_ui_error_text(US_E_SAVE_NO_DATA)) != UINT32_MAX);
    US_TEST_CHECK(us_save_last_choice_take(1000u) == US_OK);
    (void)tap(US_PAD_CONFIRM);
    (void)run_request();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_NONE && us_ui_requests() == US_UI_REQ_LOADED);
}

// Whether the utility's runs so far were the safe point's in the background, then the waiting quick save's three as a
// request the player waits for.
static bool background_then_quick(void) {
    const uint32_t starts = us_dlg_host_seen().starts;
    return starts > 3u && td_priorities_all(0, starts - 4u, true) && td_priorities_all(starts - 3u, starts - 1u, false);
}

// The menu's title saves the system record and asks for the title, which shows once the save has ended; a safe point
// saves a due system record (a low battery makes a dirty one due) while the reading goes on (system.md section 1): no
// screen, the session not paused, the window drawn, the Saving notice, the reading's input the session's; a request
// the player makes meanwhile waits for it (its screen busy, the session paused) and runs after it; the title shows at
// once when the session ends meanwhile. Each utility run of the safe point's save is a background one (its threads
// below every runtime thread: architecture.md section 5), the player's quick save's at the Stage 0 values.
static void test_title_saves(void) {
    start();
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(select_label(US_UI_TEXT_TITLE));
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(select_label(US_UI_TEXT_YES));
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_requests() == US_UI_REQ_TITLE && us_ui_screen() == US_UI_SCREEN_BUSY);
    us_ui_title();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_BUSY && us_ui_frame_prims()->p[0].abgr == US_BUDGET_UI_MENU_BACKDROP);
    (void)run_request();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_TITLE);
}

// A safe point saves a due system record (see test_title_saves's text).
static void test_safe_point(void) {
    start();
    us_ui_safe_point(true);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_NONE); // clean: not due
    us_save_system_dirty();
    us_ui_safe_point(false);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_NONE); // dirty, the interval not passed
    us_ui_safe_point(true);
    US_TEST_CHECK(us_ui_sys_running() && us_ui_screen() == US_UI_SCREEN_NONE && !us_ui_pauses_session());
    US_TEST_CHECK(!us_ui_window_hidden() && prim_find(US_UI_PRIM_TEXT, US_UI_TEXT_SAVING) != UINT32_MAX);
    const us_ui_reading_t r = tap(US_PAD_CONFIRM);
    US_TEST_CHECK(!r.blocked && r.confirm);
    dialogs();
    (void)tap(US_PAD_SELECT);
    (void)tap(US_PAD_CONFIRM); // quick save, while the system record writes
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_BUSY && us_ui_pauses_session() &&
                  selected_label() == US_UI_TEXT_QUICK_SAVE);
    (void)run_request();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_NONE && us_save_system_due(false)); // the quick save ran: it is newer
    US_TEST_CHECK(background_then_quick());
    us_ui_safe_point(false);
    (void)tap(US_PAD_SELECT);
    (void)tap(US_PAD_CONFIRM);
    us_ui_drop_waiting(); // HOME's exit: the quick save that waits never starts
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_QUICK && us_ui_request_running());
    us_ui_title(); // END meanwhile
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_TITLE && us_ui_sys_running());
    (void)run_request();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_TITLE && !us_save_system_due(true));
}

// ICON0 when the menu opens: each pixel the rounded mean of its box of the frame on screen.
static void test_icon(void) {
    start();
    uint8_t *fb = us_gpu_host_vram() + us_gpu_display_offset();
    for (uint32_t y = 0; y < US_VRAM_SCREEN_H; y++) {
        for (uint32_t x = 0; x < US_VRAM_SCREEN_W; x++) {
            uint8_t *px = fb + 4u * ((size_t)y * US_VRAM_STRIDE_PX + x); // R, G, B, A in memory
            px[0] = (uint8_t)x;
            px[1] = (uint8_t)y;
            px[2] = 0x40u;
            px[3] = 0xFFu;
        }
    }
    (void)tap(US_PAD_CANCEL);
    for (uint32_t iy = 0; iy < US_SAVE_ICON_H; iy += 17u) {
        const uint8_t *row = us_save_icon_row(iy);
        for (uint32_t ix = 0; ix < US_SAVE_ICON_W; ix += 13u) {
            const uint32_t x0 = ix * US_VRAM_SCREEN_W / US_SAVE_ICON_W;
            const uint32_t x1 = (ix + 1u) * US_VRAM_SCREEN_W / US_SAVE_ICON_W;
            const uint32_t y0 = iy * US_VRAM_SCREEN_H / US_SAVE_ICON_H;
            const uint32_t y1 = (iy + 1u) * US_VRAM_SCREEN_H / US_SAVE_ICON_H;
            uint32_t sx = 0;
            uint32_t sy = 0;
            for (uint32_t y = y0; y < y1; y++) {
                for (uint32_t x = x0; x < x1; x++) {
                    sx += x & 0xFFu;
                    sy += y & 0xFFu;
                }
            }
            const uint32_t n = (x1 - x0) * (y1 - y0);
            US_TEST_CHECK(row[(size_t)3u * ix] == (sx + n / 2u) / n && row[(size_t)3u * ix + 1u] == (sy + n / 2u) / n &&
                          row[(size_t)3u * ix + 2u] == 0x40u);
        }
    }
}

// ---- MENU's screen -------------------------------------------------------------------------------------------------

// Writes a MENU definition of `buttons` buttons, label 100 + i, into `out`; its bytes.
static uint32_t menu_asset(uint8_t *out, uint32_t buttons) {
    us_test_fill(out, 0, 16u + 16u * buttons);
    put_le(out, buttons, 2);
    for (uint32_t i = 0; i < buttons; i++) {
        put_le(out + 16u + (size_t)16u * i, 100u + i, 4);
        put_le(out + 16u + (size_t)16u * i + 4u, 230u + i, 2);
    }
    return 16u + 16u * buttons;
}

// Three buttons, the first not offered: the second selected, the first passed over and dimmed; no input before play's
// first poll; Confirm answers the selected button once; Cancel answers back; a definition without buttons or past its
// bytes is a package error.
static void test_script_menu(void) {
    start();
    uint8_t m[16u + 16u * 4u];
    const bool offered[3] = {false, true, true};
    const uint32_t bytes = menu_asset(m, 3);
    us_ui_menu_open(NULL, m, bytes, offered);
    const us_ui_script_t *sm = us_ui_script_state();
    US_TEST_CHECK(sm->count == 3u && sm->list.selected == 1u && us_ui_screen() == US_UI_SCREEN_NONE);
    US_TEST_CHECK(text_level(100) == US_BUDGET_UI_MENU_DISABLED_LEVEL && text_level(101) == US_UI_FULL);
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_choice_take(NULL) == US_UI_NO_ANSWER);
    (void)tap(US_PAD_DOWN);
    (void)tap(US_PAD_DOWN); // round, past the first
    US_TEST_CHECK(sm->list.selected == 1u && !tap(US_PAD_CONFIRM).confirm);
    US_TEST_CHECK(us_ui_choice_take(NULL) == 1 && us_ui_choice_take(NULL) == US_UI_NO_ANSWER && sm->count == 0u);
    us_ui_menu_open(NULL, m, bytes, offered);
    (void)us_ui_choice_take(NULL);
    const us_ui_reading_t r = tap(US_PAD_CANCEL);
    US_TEST_CHECK(!r.blocked && us_ui_screen() == US_UI_SCREEN_NONE && us_ui_choice_take(NULL) == -1);
    US_TEST_CHECK(us_ui_error() == US_OK);
    us_ui_menu_open(NULL, m, menu_asset(m, 0), offered);
    US_TEST_CHECK(us_ui_error() == US_E_PACK_ASSET && us_ui_script_state()->count == 0u);
    start();
    us_ui_menu_open(NULL, m, bytes - 1u, offered);
    US_TEST_CHECK(us_ui_error() == US_E_PACK_ASSET);
}

// ---- errors --------------------------------------------------------------------------------------------------------

// The digits a hex run gathers: one record each, the digit's text's glyph, `pitch` apart.
static bool digits_are(const us_ui_prim_t *p, const char *hex) {
    us_text_glyph_t g[16];
    const uint32_t n = us_ui_gather(p, g, 16);
    bool ok = n == p->index;
    for (uint32_t d = 0; ok && d < n; d++) {
        const uint32_t v = (uint32_t)(hex[d] <= '9' ? hex[d] - '0' : hex[d] - 'a' + 10);
        ok = g[d].glyph == text_glyph(US_UI_TEXT_DIGITS + v) && g[d].x == 2u + d * US_BUDGET_UI_ERROR_DIGIT_PITCH;
    }
    return ok;
}

// The fatal error screen of US_E_PACK_ASSET with the site key below, in the cross layout: the backdrop, the message,
// the code's label and its four digits, the site's label, the file's and the offset's digits, the quit line.
static bool fatal_screen(void) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    if (l->n != 8u) {
        return false;
    }
    const int32_t x = (int32_t)US_BUDGET_UI_ERROR_TEXT_X;
    const int32_t dx = x + (int32_t)US_BUDGET_UI_ERROR_LABEL_W;
    const bool message = l->p[0].abgr == US_BUDGET_UI_ERROR_BACKDROP &&
                         l->p[1].index == US_UI_TEXT_ERRORS + 2u * (16u * 2u + 3u) + 1u && l->p[1].x == x &&
                         l->p[1].y == (int32_t)US_BUDGET_UI_ERROR_TEXT_Y;
    const bool code = l->p[2].index == US_UI_TEXT_CODE && l->p[3].kind == US_UI_PRIM_HEX && l->p[3].x == dx &&
                      l->p[3].y == (int32_t)US_BUDGET_UI_ERROR_CODE_Y && digits_are(&l->p[3], "0203");
    const bool site = l->p[4].index == US_UI_TEXT_SITE && digits_are(&l->p[5], "0123456789abcdef") &&
                      digits_are(&l->p[6], "0000beef") &&
                      l->p[6].x == dx + (int32_t)(17u * US_BUDGET_UI_ERROR_DIGIT_PITCH);
    return message && code && site && l->p[7].index == US_UI_TEXT_QUIT + 1u &&
           l->p[7].y == (int32_t)US_BUDGET_UI_ERROR_PROMPT_Y;
}

// A fatal error (a system whose cross confirms): its screen covers the window; only Confirm acts, asking to quit.
static void test_error_fatal(void) {
    start();
    s_setup.cross_confirms = true;
    us_mem_arena_t sa;
    us_mem_arena_init(&sa, s_save_mem, (uint32_t)sizeof s_save_mem);
    US_TEST_CHECK(us_save_init(&sa) == US_OK);
    us_dlg_init();
    us_mem_arena_t ua;
    us_mem_arena_init(&ua, s_ui_mem, (uint32_t)sizeof s_ui_mem);
    US_TEST_CHECK(us_ui_init(&s_setup, &ua) == US_OK);
    facts();
    const us_key_site_t site = {.file = 0x0123456789ABCDEFull, .src = 0xBEEFu};
    us_ui_error_show(US_E_PACK_ASSET, &site);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_ERROR && us_ui_window_hidden() && fatal_screen());
    US_TEST_CHECK(tap(US_PAD_CANCEL).blocked && us_ui_requests() == 0u);
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_requests() == US_UI_REQ_QUIT && us_ui_screen() == US_UI_SCREEN_ERROR);
}

// A retry error: no site line, the retry line; Confirm asks for the retry and returns to the screen it covered. One
// shown while a quick save runs stays when the save ends, its retry then returning to the reading the save went back
// to.
static void test_error_retry(void) {
    start();
    (void)tap(US_PAD_CANCEL);
    us_ui_error_show(US_E_IO_READ, NULL);
    US_TEST_CHECK(us_ui_frame_prims()->n == 5u && text_level(US_UI_TEXT_RETRY) == US_UI_FULL &&
                  text_level(US_UI_TEXT_SITE) == UINT32_MAX);
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_requests() == US_UI_REQ_RETRY && us_ui_screen() == US_UI_SCREEN_MENU);
    (void)tap(US_PAD_CANCEL);
    (void)tap(US_PAD_SELECT);
    (void)tap(US_PAD_CONFIRM); // a quick save
    us_ui_error_show(US_E_IO_READ, NULL);
    (void)run_request();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_ERROR);
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_requests() == US_UI_REQ_RETRY && us_ui_screen() == US_UI_SCREEN_NONE);
}

// A recover error: its message as the notice while play goes on, gone after its frames.
static void test_error_recover(void) {
    start();
    us_ui_error_show(US_E_SAVE_FAILED, NULL);
    const uint32_t msg = us_ui_error_text(US_E_SAVE_FAILED);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_NONE && text_level(msg) == US_UI_FULL);
    for (uint32_t f = 1; f < US_BUDGET_UI_NOTICE_FRAMES; f++) {
        us_ui_dialogs();
    }
    US_TEST_CHECK(text_level(msg) == US_UI_FULL);
    us_ui_dialogs();
    US_TEST_CHECK(text_level(msg) == UINT32_MAX && us_ui_frame_prims()->n == 0u);
}

// An interface text naming a glyph beyond the font fails ui's start.
static void test_texts_bad(void) {
    start();
    put_le(s_texts_bytes + align64(64u + 16u * TEXT_PAGES) + (size_t)8u * 5u, FONT_GLYPHS, 2); // text 5's record
    us_mem_arena_t sa;
    us_mem_arena_init(&sa, s_save_mem, (uint32_t)sizeof s_save_mem);
    US_TEST_CHECK(us_save_init(&sa) == US_OK);
    us_dlg_init();
    us_mem_arena_t ua;
    us_mem_arena_init(&ua, s_ui_mem, (uint32_t)sizeof s_ui_mem);
    US_TEST_CHECK(us_ui_init(&s_setup, &ua) == US_E_PACK_ASSET);
}

// ---- a save's subtitle and detail -----------------------------------------------------------------------------------

// The save list's strings (formats.toml [text.strings]) of `n` strings at the sites (file, src[i]), `text[i]` each
// (`bytes[i]` long), the entries in the order given; its bytes.
static uint32_t strings_build(uint8_t *out, uint64_t file, const uint32_t *src, const char *const *text,
                              const uint32_t *bytes, uint32_t n) {
    put_le(out, n, 4);
    put_le(out + 4, 0, 4);
    uint32_t at = 8u + 24u * n;
    for (uint32_t i = 0; i < n; i++) {
        uint8_t *e = out + 8u + (size_t)24u * i;
        put_le(e, file, 8);
        put_le(e + 8, src[i], 4);
        put_le(e + 12, at, 4);
        put_le(e + 16, bytes[i], 4);
        put_le(e + 20, 0, 4);
        for (uint32_t k = 0; k < bytes[i]; k++) {
            out[at + k] = (uint8_t)text[i][k];
        }
        at += bytes[i];
    }
    return at;
}

// System.md section 1 (ruling LR-74): a quick save's subtitle is the save list's string of the SAVE_INFO that set the
// scene's name and its detail the comment's, the in-game date and the play time, a line each, found by play's site
// keys; a name longer than the utility's field is cut before the first character that does not fit whole; a key with
// no string and no comment give none; strings out of key order are refused when ui starts.
static void test_save_strings(void) {
    static uint8_t table[512];
    static char name[129];
    for (uint32_t i = 0; i < 64u; i++) { // 64 two-byte characters: one byte past the field's 127
        name[(size_t)2u * i] = (char)0xC3;
        name[(size_t)2u * i + 1u] = (char)0xA9;
    }
    const uint32_t src[2] = {0x10u, 0x20u};
    const char *const text[2] = {name, "A comment"};
    const uint32_t bytes[2] = {128u, 9u};
    s_strings = table;
    s_strings_bytes = strings_build(table, 0x51u, src, text, bytes, 2u);
    start();
    s_frame.scene = (us_key_site_t){.file = 0x51u, .src = 0x10u, .kind = 6u};
    s_frame.comment = (us_key_site_t){.file = 0x51u, .src = 0x20u, .kind = 6u};
    s_frame.date = 7u << 8u | 20u;
    s_frame.play_ms = 3723000u; // 1 h 2 min 3 s
    facts();
    (void)tap(US_PAD_SELECT);
    (void)tap(US_PAD_CONFIRM); // quick save
    (void)run_request();
    us_dlg_host_seen_t seen = us_dlg_host_seen();
    US_TEST_CHECK(strlen(seen.subtitle) == 126u && memcmp(seen.subtitle, name, 126u) == 0); // 63 characters whole
    if (strcmp(seen.detail, "A comment\nJuly 20\nPlay time 1:02") != 0) {
        (void)printf("save strings: the detail is \"%s\"\n", seen.detail);
    }
    US_TEST_CHECK(strcmp(seen.detail, "A comment\nJuly 20\nPlay time 1:02") == 0);
    s_frame.scene.src = 0x30u; // no string there
    s_frame.comment.kind = 0;  // none set
    s_frame.date = 0;
    s_frame.play_ms = 0;
    facts();
    (void)tap(US_PAD_SELECT);
    (void)tap(US_PAD_CONFIRM);
    (void)run_request();
    seen = us_dlg_host_seen();
    US_TEST_CHECK(seen.subtitle[0] == '\0' && strcmp(seen.detail, "Play time 0:00") == 0);
    const uint32_t back[2] = {0x20u, 0x10u};
    s_strings_bytes = strings_build(table, 0x51u, back, text, bytes, 2u); // out of key order
    us_mem_arena_t sa; // save started again first, as ui_restart does: it forgets registrations
    us_mem_arena_init(&sa, s_save_mem, (uint32_t)sizeof s_save_mem);
    US_TEST_CHECK(us_save_init(&sa) == US_OK);
    us_dlg_init();
    us_mem_arena_t ua;
    us_mem_arena_init(&ua, s_ui_mem, (uint32_t)sizeof s_ui_mem);
    us_ui_setup_t setup = s_setup;
    setup.strings_bytes = s_strings_bytes;
    US_TEST_CHECK(us_ui_init(&setup, &ua) == US_E_PACK_ASSET);
    s_strings = NULL;
    s_strings_bytes = 0;
    start();
}

// The tests, called through this table: one by one (each its own frame, not inlined into one).
static void (*const k_tests[])(void) = {
    test_menus,        test_menu_able,   test_menu_modes,    test_title,      test_confirm, test_requests,
    test_save_strings, test_last_choice, test_title_saves,   test_safe_point, test_icon,    test_script_menu,
    test_error_fatal,  test_error_retry, test_error_recover, test_texts_bad,
};

int main(void) {
    ge_start();
    us_gpu_frame_end();
    for (size_t i = 0; i < sizeof k_tests / sizeof k_tests[0]; i++) {
        k_tests[i]();
    }
    return us_test_result("test_ui_screens");
}
