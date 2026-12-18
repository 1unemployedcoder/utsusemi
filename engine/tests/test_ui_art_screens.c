// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// INV-SCR-12
// Host tests of the menus drawn from the copy's art (C-TEST-1; ui.md section 2, formats.toml [ui.art], ruling LR-261)
// in the app's frames over a hand-made package (synthetic data only, G-DATA-1): the layout's art items after its
// pieces' kept by ui and refused when their bytes or roles are wrong; a screen of art drawn from its items only once
// its picture is resident in the cache (the provisional list until then): the title its background and its column (the
// selected button in its state under the cursor, the buttons at the first one's place and the step to the second, no
// extra chapter's button without its flag), the in-game menu the scene dimmed by the copy's half under its
// rows and the PSP buttons' hint, the config its background, each choice's chosen button and each slider's squares on
// up to the setting's value.

#include "ui/ui_int.h"
#include "us_test_app.h"

enum {
    PIC_TX = 2,
    PIC_TY = 1,
    ROW_W = 50,
    ROW_H = 10,
    COL_X = 100,
    COL_Y = 120,
    COL_STEP = 12,
    ASK_X = 180,
    ASK_Y = 140,
    SPK_X = 20,
    SPK_Y = 200,
    SPK_FLAG = 240
};

static uint8_t s_pic[64u * 1024u * 3u];
static uint8_t s_layout[sizeof(us_ui_layout_t) + (size_t)24u * 96u];

// An art item: role `role`, state `state`, the picture (the ui class's asset 1) rectangle (sx, sy) of ROW_W x ROW_H
// at (x, y), arguments a0, a1.
static uint32_t item(uint32_t at, uint32_t role, uint32_t state, int32_t x, int32_t y, uint32_t sx, uint32_t a0,
                     uint32_t a1) {
    uint8_t *p = s_layout + sizeof(us_ui_layout_t) + (size_t)24u * at;
    p[0] = (uint8_t)role;
    p[1] = (uint8_t)state;
    us_test_put16(p + 2, 1u);
    us_test_put16(p + 4, (uint32_t)x);
    us_test_put16(p + 6, (uint32_t)y);
    us_test_put16(p + 8, sx);
    us_test_put16(p + 10, 0u);
    us_test_put16(p + 12, ROW_W);
    us_test_put16(p + 14, ROW_H);
    us_test_put32(p + 16, a0);
    us_test_put32(p + 20, a1);
    return at + 1u;
}

#define R(r) US_FORMATS_UI_ART_ROLES_##r

// Whether the package's art leaves out the title's and the menu's Exit (the owner's choice, ruling LR-360).
static bool s_no_exit;

// The package: the layout (no pieces; the title's, the menu's and the config's items) and one 8888 picture, a scenario
// that waits.
static uint32_t art_package(void) {
    static const uint32_t title[] = {R(TITLE_NEW_GAME), R(TITLE_CONTINUE), R(TITLE_LOAD),
                                     R(TITLE_EXTRA),    R(TITLE_CONFIG),   R(TITLE_EXIT)};
    static const uint32_t menu[] = {R(MENU_SAVE),        R(MENU_LOAD),    R(MENU_QUICK_SAVE), R(MENU_QUICK_LOAD),
                                    R(MENU_LAST_CHOICE), R(MENU_BACKLOG), R(MENU_AUTO),       R(MENU_SKIP),
                                    R(MENU_CONFIG),      R(MENU_HIDE),    R(MENU_TITLE),      R(MENU_EXIT)};
    uint32_t n = item(0, R(TITLE_BG), 0, 0, 0, 0, 0, 0);
    for (uint32_t i = 0; i < sizeof title / sizeof title[0] - (s_no_exit ? 1u : 0u); i++) {
        for (uint32_t st = 0; st < 2u; st++) {
            n = item(n, title[i], st, COL_X, COL_Y + COL_STEP * (int32_t)i, st * ROW_W, 0, 0);
        }
    }
    for (uint32_t i = 0; i < sizeof menu / sizeof menu[0] - (s_no_exit ? 1u : 0u); i++) {
        for (uint32_t st = 0; st < 2u; st++) {
            n = item(n, menu[i], st, 0, 10 + COL_STEP * (int32_t)i, st * ROW_W, 0, 0);
        }
    }
    n = item(n, R(CONFIG_BG), 0, 0, 0, 0, 0, 0);
    for (uint32_t v = 0; v < 2u; v++) { // effects: its two buttons, each as shown and chosen
        for (uint32_t st = 0; st < 2u; st++) {
            n = item(n, R(CONFIG_CHOICE), st, 200 + 60 * (int32_t)v, 80, st * ROW_W, US_FORMATS_UI_ART_SETTINGS_EFFECTS,
                     v);
        }
    }
    for (uint32_t st = 0; st < 2u; st++) { // the window's slider: 10 squares 5 px apart
        n = item(n, R(CONFIG_SLIDER), st, 200, 40, st * ROW_W, US_FORMATS_UI_ART_SETTINGS_WINDOW, 10u | 5u << 8u);
    }
    for (uint32_t k = 0; k < 2u; k++) { // two speakers' buttons, each off, on and greyed, its flag 240 + k
        for (uint32_t st = 0; st < 3u; st++) {
            n = item(n, R(CONFIG_VOICE), st, SPK_X + 60 * (int32_t)k, SPK_Y, st * ROW_W, k, SPK_FLAG + k);
        }
    }
    for (uint32_t st = 0; st < 2u; st++) { // the question's Yes and No, side by side
        n = item(n, R(CONFIRM_YES), st, ASK_X, ASK_Y, st * ROW_W, 0, 0);
        n = item(n, R(CONFIRM_NO), st, ASK_X + ROW_W + 10, ASK_Y, st * ROW_W, 0, 0);
    }
    for (uint32_t mode = 0; mode < 2u; mode++) { // the save screen: its backgrounds, saving and loading
        n = item(n, R(SAVE_BG), 0, 0, 0, 0, mode, 0);
    }
    for (uint32_t p = 0; p < 8u; p++) { // each page's tab as shown and as the page shown
        for (uint32_t st = 0; st < 2u; st++) {
            n = item(n, R(SAVE_TAB), st, 300 + 12 * (int32_t)p, 4, st * ROW_W, p, 0);
        }
    }
    for (uint32_t r = 0; r < 8u; r++) { // a page's rows
        n = item(n, R(SAVE_SLOT), 0, 10, 20 + 15 * (int32_t)r, 0, r, 0);
    }
    n = item(n, R(SAVE_PANEL), 0, 320, 30, 0, 0, 0);
    us_test_put16(s_layout, 0u);
    us_test_put16(s_layout + 2, n);
    return n;
}

static uint32_t s_art_items;

static void press(uint32_t buttons) {
    s_h.held = buttons;
    (void)frame();
    s_h.held = 0;
    (void)frame();
}

// The prims of kind `kind` in the frame.
static uint32_t prim_count(us_ui_prim_kind_t kind) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    uint32_t n = 0;
    for (uint32_t i = 0; i < l->n; i++) {
        n += l->p[i].kind == kind ? 1u : 0u;
    }
    return n;
}

static void with_art(void) {
    s_art_items = art_package();
    const uint32_t bytes = us_test_picture(s_pic, (uint32_t)sizeof s_pic, 0, PIC_TX, PIC_TY, 1, 7);
    static us_test_asset_t ui[2];
    ui[0] = (us_test_asset_t){s_layout, (uint32_t)sizeof(us_ui_layout_t) + 24u * s_art_items, 0};
    ui[1] = (us_test_asset_t){s_pic, bytes, us_test_picture_meta(s_pic, 0)};
    s_ui_assets = ui;
    s_ui_count = 2;
    s_words = 0;
    OP(US_OP_WAIT, 5000, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
}

// The prims of art items in the frame, in order: their item indices into out, their places into xs, ys; their count.
static uint32_t art_prims(uint32_t *out, int32_t *xs, int32_t *ys, uint32_t room) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    uint32_t n = 0;
    for (uint32_t i = 0; i < l->n && n < room; i++) {
        if (l->p[i].kind == US_UI_PRIM_ART) {
            out[n] = l->p[i].index;
            xs[n] = l->p[i].x;
            ys[n] = l->p[i].y;
            n++;
        }
    }
    return n;
}

// The opacity of the `k`th art prim of the frame.
static uint32_t art_level(uint32_t k) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    uint32_t n = 0;
    for (uint32_t i = 0; i < l->n; i++) {
        if (l->p[i].kind == US_UI_PRIM_ART && n++ == k) {
            return l->p[i].opacity;
        }
    }
    return UINT32_MAX;
}

static bool title_up(void) {
    return us_app_view().state == US_APP_TITLE && us_ui_screen() == US_UI_SCREEN_TITLE;
}

// Frames until the title is up and five more; whether a frame drew art while its picture was not resident (never),
// whether a title frame drew the provisional list while it was being read (never within the bound: the owner's pass of
// 2026-12-18 saw the bare list for a moment before the art), and whether such a frame held the last one on screen.
static bool s_drew_absent;
static bool s_provisional;
static bool s_held;

static uint32_t art_count(void) {
    uint32_t items[1];
    int32_t xs[1];
    int32_t ys[1];
    return art_prims(items, xs, ys, 1);
}

static void title_frames(void) {
    s_drew_absent = false;
    s_provisional = false;
    s_held = false;
    for (uint32_t n = 0, up = 0; n < 300u && up < 5u; n++) { // the title up, its art's picture read and resident
        const bool was_up = title_up(); // the frame draws the title (it opens at a frame's end: app's request_end)
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
        const us_cache_pic_t *pic = NULL; // the frame's: the cache installs what was read as the frame begins
        const bool resident = us_cache_held(US_PACK_ID(US_ASSET_CLASS_UI, 1u), &pic) == US_CACHE_RESIDENT;
        up += title_up() ? 1u : 0u;
        s_drew_absent = s_drew_absent || (!resident && art_count() != 0u);
        s_provisional =
            s_provisional || (was_up && title_up() && art_count() == 0u && prim_count(US_UI_PRIM_TEXT) > 0u);
        s_held = s_held || (was_up && !resident && us_gpu_facts().list == 0u && us_ui_holds_frame());
    }
}

// The title from its art: the background first, then the six buttons in order at the column's places, the first in
// its selected state; no hint.
static void check_title_art(void) {
    with_art();
    s_h.titled = true;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    us_app_self()->play.vm.gflag[0] = 0; // the extra chapter's flag (the package names none: no button) unset
    title_frames();
    US_TEST_CHECK(title_up() && !s_drew_absent && !s_provisional && s_held &&
                  "the last frame held, never the provisional list, until the art is resident");
    US_TEST_CHECK(us_ui_art_late() == 0u && "an art read within the bound is not counted");
    const us_cache_pic_t *pic = NULL;
    US_TEST_CHECK(us_cache_held(US_PACK_ID(US_ASSET_CLASS_UI, 1u), &pic) == US_CACHE_RESIDENT && "the art's picture");
    uint32_t items[16];
    int32_t xs[16];
    int32_t ys[16];
    const uint32_t n = art_prims(items, xs, ys, 16);
    US_TEST_CHECK(n == 6u && "the background and five buttons (no extra chapter without its flag)");
    US_TEST_CHECK(n > 0u && us_ui_menuart_item(items[0])->role == R(TITLE_BG) && "the background first");
    static const uint32_t order[] = {R(TITLE_NEW_GAME), R(TITLE_CONTINUE), R(TITLE_LOAD), R(TITLE_CONFIG),
                                     R(TITLE_EXIT)};
    for (uint32_t i = 1; i < n && i < 6u; i++) {
        const us_ui_art_t *it = us_ui_menuart_item(items[i]);
        US_TEST_CHECK(it->role == order[i - 1u] && it->state == (i == 1u ? 1u : 0u) &&
                      "the buttons, the first selected");
        US_TEST_CHECK(xs[i] == COL_X && ys[i] == COL_Y + COL_STEP * (int32_t)(i - 1u) && "at the column's places");
    }
    US_TEST_CHECK(prim_count(US_UI_PRIM_TEXT) == 0u && "the title has no hint");
}

// The in-game menu from its art: the scene dimmed by half, its twelve rows (a row it cannot take dimmed, the first it
// can selected), the hint.
static void check_menu_art(void) {
    with_art();
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    (void)frames_until(in_play, 200);
    press(US_PAD_START);
    for (uint32_t n = 0; n < 5u; n++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_MENU);
    const us_ui_prims_t *l = us_ui_frame_prims();
    US_TEST_CHECK(l->n > 0u && l->p[0].kind == US_UI_PRIM_FILL && l->p[0].abgr == US_BUDGET_UI_ART_MENU_DIM &&
                  "the scene dimmed by the copy's half");
    uint32_t items[16];
    int32_t xs[16];
    int32_t ys[16];
    const uint32_t n = art_prims(items, xs, ys, 16);
    // no save yet in this scene: its row drawn dimmed and passed, the cursor on the first row it takes (load)
    US_TEST_CHECK(n == 12u && us_ui_menuart_item(items[0])->state == 0u && us_ui_menuart_item(items[1])->state == 1u &&
                  "twelve rows, the first able one selected");
    US_TEST_CHECK(n == 12u && art_level(0) == US_BUDGET_UI_MENU_DISABLED_LEVEL && art_level(1) == US_UI_FULL &&
                  "a row it cannot take dimmed");
    US_TEST_CHECK(n == 12u && us_ui_menuart_item(items[11])->role == R(MENU_EXIT) && ys[11] == 10 + 11 * COL_STEP);
    US_TEST_CHECK(prim_count(US_UI_PRIM_TEXT) == 1u && "the PSP buttons' hint");
}

// The config from its art: the background, the effects' chosen button (on at first boot: value 1) in its chosen
// state and the other as shown, the window's slider's squares on up to the setting's (the default) and off after.
// The title's config button pressed and the config's art drawn.
static void open_config(void) {
    with_art();
    s_h.titled = true;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    title_frames();
    press(US_PAD_UP); // round to exit, then config before it
    press(US_PAD_UP);
    press(US_PAD_CONFIRM);
    for (uint32_t n = 0; n < 5u; n++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_CONFIG);
}

// The config's widgets in the frame: whether the effects' button on is chosen and every choice button in the state its
// value says, the window's slider's squares drawn on and off at its row.
typedef struct widgets_t {
    uint32_t on;
    uint32_t off;
    bool chosen;
    bool states;
    bool places;
} widgets_t;

static widgets_t config_widgets(void) {
    uint32_t items[32];
    int32_t xs[32];
    int32_t ys[32];
    const uint32_t n = art_prims(items, xs, ys, 32);
    widgets_t w = {.states = true, .places = n > 0u && us_ui_menuart_item(items[0])->role == R(CONFIG_BG)};
    for (uint32_t i = 0; i < n; i++) {
        const us_ui_art_t *it = us_ui_menuart_item(items[i]);
        const bool choice = it->role == R(CONFIG_CHOICE);
        const bool slider = it->role == R(CONFIG_SLIDER);
        w.chosen = w.chosen || (choice && it->arg1 == 1u && it->state == 1u);
        w.states = w.states && (!choice || it->state == (it->arg1 == 1u ? 1u : 0u));
        w.on += slider && it->state == 1u ? 1u : 0u;
        w.off += slider && it->state == 0u ? 1u : 0u;
        w.places = w.places && (!slider || ((xs[i] - 200) % 5 == 0 && ys[i] == 40));
    }
    return w;
}

static void check_config_art(void) {
    open_config();
    const widgets_t w = config_widgets();
    const uint32_t v = US_BUDGET_TEXT_WINDOW_TRANSPARENCY_DEFAULT;
    US_TEST_CHECK(w.places && "the background first, the squares on their row at their step");
    US_TEST_CHECK(w.chosen && w.states && "the effects' chosen button: on");
    US_TEST_CHECK(w.on == v + 1u && w.on + w.off == 10u && "the window's squares on up to its setting");
}

// The question before leaving from the art (ruling LR-286 (a)): over the in-game menu's art (its dim, its rows, its
// hint) the copy's dim again, the question's line centred above the buttons, Yes and No at their places, No selected
// (in its state under the cursor); its pictures were loaded with the menu's.
static void check_confirm_art(void) {
    with_art();
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    (void)frames_until(in_play, 200);
    press(US_PAD_START);
    press(US_PAD_UP); // round to exit
    press(US_PAD_CONFIRM);
    for (uint32_t n = 0; n < 3u; n++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_CONFIRM && "exit asks");
    uint32_t items[32];
    int32_t xs[32];
    int32_t ys[32];
    const uint32_t n = art_prims(items, xs, ys, 32);
    US_TEST_CHECK(n == 14u && "the menu's twelve rows, then Yes and No");
    US_TEST_CHECK(n == 14u && us_ui_menuart_item(items[12])->role == R(CONFIRM_YES) &&
                  us_ui_menuart_item(items[12])->state == 0u && us_ui_menuart_item(items[13])->role == R(CONFIRM_NO) &&
                  us_ui_menuart_item(items[13])->state == 1u && xs[12] == ASK_X && ys[13] == ASK_Y && "No selected");
    const us_ui_prims_t *l = us_ui_frame_prims();
    uint32_t dims = 0;
    uint32_t q = UINT32_MAX;
    for (uint32_t i = 0; i < l->n; i++) {
        dims += l->p[i].kind == US_UI_PRIM_FILL && l->p[i].abgr == US_BUDGET_UI_ART_MENU_DIM ? 1u : 0u;
        q = l->p[i].kind == US_UI_PRIM_TEXT && l->p[i].index == US_UI_TEXT_ASK_EXIT ? i : q;
    }
    US_TEST_CHECK(dims == 2u && q != UINT32_MAX && l->p[q].x == (int32_t)US_BUDGET_UI_ART_ASK_X &&
                  l->p[q].y == ASK_Y - (int32_t)(US_BUDGET_UI_ART_ASK_GAP + US_BUDGET_TEXT_WINDOW_CHOICE_TEXT_H) &&
                  "the copy's dim over the menu, the question above the buttons");
    press(US_PAD_LEFT);
    US_TEST_CHECK(art_prims(items, xs, ys, 32) == 14u && us_ui_menuart_item(items[12])->state == 1u && "Yes selected");
}

// The state the frame draws speaker `k`'s button in (UINT32_MAX: none drawn).
static uint32_t speaker_state(uint32_t k) {
    uint32_t items[48];
    int32_t xs[48];
    int32_t ys[48];
    const uint32_t n = art_prims(items, xs, ys, 48);
    uint32_t st = UINT32_MAX;
    for (uint32_t i = 0; i < n; i++) {
        const us_ui_art_t *it = us_ui_menuart_item(items[i]);
        st = it->role == R(CONFIG_VOICE) && it->arg0 == k ? it->state : st;
    }
    return st;
}

// The config's speakers from the art (ruling LR-286 (c); 0c1564e2cb5ec77f:133-136, 415-419): a speaker's button greyed
// until its global flag is set, then on; down past the settings' rows the speakers' row, right moves along it to the
// next one that may be switched, Confirm mutes its voices (its button off) and switches them back.
static void check_config_speakers(void) {
    s_speakers = 2;
    open_config();
    US_TEST_CHECK(speaker_state(0) == 2u && speaker_state(1) == 2u && "greyed until its flag is set");
    us_play_t *p = &us_app_self()->play;
    p->vm.gflag[(SPK_FLAG + 1u) / 32u] |= 1u << ((SPK_FLAG + 1u) % 32u); // speaker 1's flag
    (void)frame();
    US_TEST_CHECK(speaker_state(0) == 2u && speaker_state(1) == 1u && "on once its flag is set");
    for (uint32_t k = 0; k < 13u; k++) { // the twelve settings' rows, then the speakers'
        press(US_PAD_DOWN);
    }
    press(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_voice_muted(1) && !us_ui_voice_muted(0) && speaker_state(1) == 0u && "speaker 1 muted");
    press(US_PAD_RIGHT); // speaker 0 may not be switched: the selection stays on 1
    press(US_PAD_CONFIRM);
    US_TEST_CHECK(!us_ui_voice_muted(1) && speaker_state(1) == 1u && "switched back");
}

// The layout's art items kept, or refused: a count past the bytes, an unknown role.
static void check_menuart_set(void) {
    const uint32_t n = art_package();
    US_TEST_CHECK(us_ui_menuart_set(s_layout, (uint32_t)sizeof(us_ui_layout_t) + 24u * n) == US_OK &&
                  us_ui_menuart_count() == n);
    US_TEST_CHECK(us_ui_menuart_find(R(TITLE_EXIT), 1u) >= 0 && us_ui_menuart_find(R(BACKLOG_FRAME), 0u) < 0);
    US_TEST_CHECK(us_ui_menuart_set(s_layout, (uint32_t)sizeof(us_ui_layout_t) + 24u * n - 1u) == US_E_VM_BAD_HEADER &&
                  us_ui_menuart_count() == 0u);
    s_layout[sizeof(us_ui_layout_t)] = 0xEEu;
    US_TEST_CHECK(us_ui_menuart_set(s_layout, (uint32_t)sizeof(us_ui_layout_t) + 24u * n) == US_E_VM_BAD_HEADER &&
                  "an unknown role");
    US_TEST_CHECK(us_ui_menuart_set(NULL, 0) == US_OK && us_ui_menuart_count() == 0u && "no layout: no art");
}

// The dates' colour of the save screen's rows as it shows them now: saving or loading (the selected row's black).
static uint32_t date_colour(void) {
    return us_ui_save_loading() ? US_BUDGET_UI_SAVE_DATE_COLOUR_LOAD : US_BUDGET_UI_SAVE_DATE_COLOUR;
}

// Whether the frame's save screen is drawn from its art: the background of its mode, the tabs (the page shown in its
// second state), the page's rows, each row's date in the copy's colours (the selected one's black), and no panel over
// the empty slot under the cursor.
static bool save_drawn(void) {
    uint32_t items[32];
    int32_t xs[32];
    int32_t ys[32];
    const uint32_t n = art_prims(items, xs, ys, 32);
    bool ok = n == 1u + 8u + 8u;
    for (uint32_t i = 0; ok && i < n; i++) {
        const us_ui_art_t *it = us_ui_menuart_item(items[i]);
        if (i == 0u) {
            ok = it->role == R(SAVE_BG) && it->arg0 == (us_ui_save_loading() ? 1u : 0u);
        } else if (i < 9u) {
            ok = it->role == R(SAVE_TAB) && it->state == (it->arg0 == 0u ? 1u : 0u);
        } else {
            ok = it->role == R(SAVE_SLOT) && it->arg0 == i - 9u;
        }
    }
    const us_ui_prims_t *l = us_ui_frame_prims();
    uint32_t dates = 0;
    uint32_t selected = 0;
    for (uint32_t i = 0; i < l->n; i++) {
        if (l->p[i].kind == US_UI_PRIM_DATE) {
            dates++;
            selected += l->p[i].colour == US_BUDGET_UI_SAVE_DATE_COLOUR_SELECTED ? 1u : 0u;
            ok = ok && l->p[i].coloured &&
                 (l->p[i].colour == date_colour() || l->p[i].colour == US_BUDGET_UI_SAVE_DATE_COLOUR_SELECTED);
        }
    }
    return ok && dates == 8u && selected == 1u;
}

// The save screen from its art (the owner's decision of 2026-12-12: the copy's), once the slot index is learnt (the
// in-game menu's Save, or Load where no save may be taken at the scenario's wait); the next page shows its own tab.
static void check_save_art(void) {
    with_art();
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    (void)frames_until(in_play, 200);
    press(US_PAD_START);
    press(US_PAD_CONFIRM); // the menu's first button that may be taken: Save, or Load
    for (uint32_t n = 0; n < 1000u && us_ui_screen() != US_UI_SCREEN_SAVE; n++) { // the slot scan's frames
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
        us_gpu_host_forget(); // the host GE's record of the frames drawn: only the screen's primitives are checked
    }
    (void)frame();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_SAVE && save_drawn());
    press(US_PAD_R);
    (void)frame();
    uint32_t items[32];
    int32_t xs[32];
    int32_t ys[32];
    const uint32_t n = art_prims(items, xs, ys, 32);
    US_TEST_CHECK(n > 2u && us_ui_menuart_item(items[2])->arg0 == 1u && us_ui_menuart_item(items[2])->state == 1u &&
                  "page 2 shown");
}

// Ruling LR-360: a package whose art leaves out the title's and the menu's Exit (the PSP's HOME menu leaves the game):
// the title drawn from its art (not the provisional list) with its other buttons only, the menu with its eleven rows
// other than Exit, each at its column's places; the selection never reaches an Exit.
static void check_no_exit_art(void) {
    s_no_exit = true;
    with_art();
    s_h.titled = true;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    us_app_self()->play.vm.gflag[0] = 0;
    title_frames();
    uint32_t items[16];
    int32_t xs[16];
    int32_t ys[16];
    uint32_t n = art_prims(items, xs, ys, 16);
    US_TEST_CHECK(title_up() && n == 5u && "the background and four buttons, drawn from the art without Exit");
    static const uint32_t order[] = {R(TITLE_NEW_GAME), R(TITLE_CONTINUE), R(TITLE_LOAD), R(TITLE_CONFIG)};
    for (uint32_t i = 1; i < n && i < 5u; i++) {
        US_TEST_CHECK(us_ui_menuart_item(items[i])->role == order[i - 1u] && "the title's buttons but Exit");
        US_TEST_CHECK(ys[i] == COL_Y + COL_STEP * (int32_t)(i - 1u) && "at the column's places");
    }
    press(US_PAD_UP); // from the first button up: the last one there, config (not Exit)
    n = art_prims(items, xs, ys, 16);
    US_TEST_CHECK(n == 5u && us_ui_menuart_item(items[4])->role == R(TITLE_CONFIG) &&
                  us_ui_menuart_item(items[4])->state == 1u && "the selection wraps to config");
    s_no_exit = false;
}

static void check_no_exit_menu(void) {
    s_no_exit = true;
    with_art();
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    (void)frames_until(in_play, 200);
    press(US_PAD_START);
    for (uint32_t n = 0; n < 5u; n++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_MENU);
    uint32_t items[16];
    int32_t xs[16];
    int32_t ys[16];
    const uint32_t n = art_prims(items, xs, ys, 16);
    US_TEST_CHECK(n == 11u && "eleven rows drawn from the art, no Exit");
    US_TEST_CHECK(n == 11u && us_ui_menuart_item(items[10])->role == R(MENU_TITLE) && ys[10] == 10 + 10 * COL_STEP);
    s_no_exit = false;
}

// A screen whose picture the cache refuses (an item naming a ui asset the package lacks): its provisional list, frame
// after frame, and no art.
static void check_refused(void) {
    with_art();
    for (uint32_t k = 0; k < s_art_items; k++) {
        us_test_put16(s_layout + sizeof(us_ui_layout_t) + (size_t)24u * k + 2u, 7u); // asset 7 of the ui class: none
    }
    US_TEST_CHECK(package());
    s_h.titled = true;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    title_frames();
    US_TEST_CHECK(title_up() && art_count() == 0u && prim_count(US_UI_PRIM_TEXT) > 0u && "the provisional list");
}

// A screen whose pictures are never read (the loader not pumped): the last frame held for
// runtime.ui.params.art.wait_frames frames in a row, then the provisional list, the opening counted once.
static void check_art_late(void) {
    with_art();
    s_h.titled = true;
    US_TEST_CHECK(boot_as(true, false) == US_OK);
    s_h.pump_every = UINT32_MAX; // nothing the cache asks for lands from here on
    uint32_t held = 0;
    uint32_t provisional = 0;
    for (uint32_t n = 0; n < 3u * US_BUDGET_UI_ART_WAIT_FRAMES + 60u; n++) {
        const bool was_up = title_up(); // the frame draws the title (it opens at a frame's end: app's request_end)
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
        if (!was_up) {
            continue;
        }
        const bool hold = us_ui_holds_frame();
        US_TEST_CHECK(hold == (us_gpu_facts().list == 0u) && "a held frame draws nothing (the last one stays)");
        US_TEST_CHECK((!hold || provisional == 0u) && "never held again once the bound has passed");
        held += hold ? 1u : 0u;
        provisional += !hold && art_count() == 0u && prim_count(US_UI_PRIM_TEXT) > 0u ? 1u : 0u;
    }
    US_TEST_CHECK(held == US_BUDGET_UI_ART_WAIT_FRAMES && "held for the bound, no longer");
    US_TEST_CHECK(provisional > 0u && "then the provisional list");
    US_TEST_CHECK(us_ui_art_late() == 1u && "the opening counted once");
}

int main(void) {
    child(check_menuart_set, "the layout's art items");
    child(check_art_late, "a screen whose art is not read within the bound");
    child(check_title_art, "the title from its art");
    child(check_menu_art, "the in-game menu from its art");
    child(check_config_art, "the config from its art");
    child(check_confirm_art, "the question from its art");
    child(check_config_speakers, "the config's speakers from the art");
    child(check_save_art, "the save screen from its art");
    child(check_refused, "a screen whose picture the cache refuses");
    child(check_no_exit_art, "the title from art without its Exit");
    child(check_no_exit_menu, "the in-game menu from art without its Exit");
    return us_test_result("test_ui_art_screens");
}
