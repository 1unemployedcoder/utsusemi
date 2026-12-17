// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The in-game menu, the quick save menu and the title (ui.md section 2): each a list of buttons. Drawn from the copy's
// art where the package holds it and its pictures are resident (ui_menuart.c; ruling LR-261): the title its background
// and its column of buttons (the selected one as the copy draws a button under its cursor), the in-game menu the scene
// dimmed by half under its column, a button that cannot be taken at the dimmed level; else (a package without art,
// its pictures still loading) as ui_list.c's provisional text buttons over the dimmed scene or the title's backdrop.
// The in-game menu: save, load, quick save, quick load, back to the last choice, backlog, auto, skip, config, hide the
// window, title, exit; the quick save menu (SELECT): quick save, quick load; the title: new game, continue (the newest
// quick save), load, the extra chapter (once its flag is set), Extra (the gallery's, once its flag is set), config,
// exit, and the second column Extra opens in its place: CG, scene replay, music room (once its flag is set), back
// (ui.md section 2 Gallery). The in-game menu's auto shows auto mode's state (ON or OFF) in the provisional list and
// sets the other. A save is offered only at a resumable wait the script allows (INV-SCR-5's runtime side), a load only
// where the script allows one, the backlog only with entries; a button that cannot be taken keeps its place dimmed and
// the selection passes over it. Exit, the title's and the menu's, is there unless the package's art leaves it out
// (ruling LR-360: the PSP's HOME menu leaves the game). The provisional backdrop, the dim and the dimmed level are
// runtime.ui.params.menu.

#include "base/us_assert.h"
#include "ui/ui_int.h"

// A button: its label, what it does, and its role in the menus' art (formats.toml ui.art.roles).
typedef struct item_t {
    uint32_t text;
    us_ui_act_t act;
    uint32_t role;
} item_t;

#define ROLE(r) US_FORMATS_UI_ART_ROLES_##r

// The in-game menu: the copy's column (save, load, backlog, auto, skip, config, hide the window, title, exit) with ours
// after load (quick save, quick load, the last choice; ruling LR-261).
static const item_t k_menu[] = {
    {US_UI_TEXT_SAVE, US_UI_ACT_SAVE, ROLE(MENU_SAVE)},
    {US_UI_TEXT_LOAD, US_UI_ACT_LOAD, ROLE(MENU_LOAD)},
    {US_UI_TEXT_QUICK_SAVE, US_UI_ACT_QUICK_SAVE, ROLE(MENU_QUICK_SAVE)},
    {US_UI_TEXT_QUICK_LOAD, US_UI_ACT_QUICK_LOAD, ROLE(MENU_QUICK_LOAD)},
    {US_UI_TEXT_LAST_CHOICE, US_UI_ACT_LAST_CHOICE, ROLE(MENU_LAST_CHOICE)},
    {US_UI_TEXT_BACKLOG, US_UI_ACT_BACKLOG, ROLE(MENU_BACKLOG)},
    {US_UI_TEXT_AUTO, US_UI_ACT_AUTO, ROLE(MENU_AUTO)},
    {US_UI_TEXT_SKIP, US_UI_ACT_SKIP, ROLE(MENU_SKIP)},
    {US_UI_TEXT_CONFIG, US_UI_ACT_CONFIG, ROLE(MENU_CONFIG)},
    {US_UI_TEXT_HIDE_WINDOW, US_UI_ACT_HIDE, ROLE(MENU_HIDE)},
    {US_UI_TEXT_TITLE, US_UI_ACT_TITLE, ROLE(MENU_TITLE)},
    {US_UI_TEXT_EXIT, US_UI_ACT_EXIT, ROLE(MENU_EXIT)},
};

static const item_t k_quick[] = {
    {US_UI_TEXT_QUICK_SAVE, US_UI_ACT_QUICK_SAVE, ROLE(MENU_QUICK_SAVE)},
    {US_UI_TEXT_QUICK_LOAD, US_UI_ACT_QUICK_LOAD, ROLE(MENU_QUICK_LOAD)},
};

// The title's column: the copy's (new game, load, Extra, config, exit) with ours (continue after new game, ruling
// LR-261; the extra chapter after load, as the JP copy's title has it, ruling LR-210), each there while the title
// offers it: the extra chapter once its flag is set, Extra (the gallery's) once its flag is set
// (01b1723b5f91e89c:355-366).
static const item_t k_title[] = {
    {US_UI_TEXT_NEW_GAME, US_UI_ACT_NEW_GAME, ROLE(TITLE_NEW_GAME)},
    {US_UI_TEXT_CONTINUE, US_UI_ACT_CONTINUE, ROLE(TITLE_CONTINUE)},
    {US_UI_TEXT_LOAD, US_UI_ACT_LOAD, ROLE(TITLE_LOAD)},
    {US_UI_TEXT_EXTRA, US_UI_ACT_EXTRA, ROLE(TITLE_EXTRA)},
    {US_UI_TEXT_GALLERY, US_UI_ACT_GALLERY, ROLE(TITLE_GALLERY)},
    {US_UI_TEXT_CONFIG, US_UI_ACT_CONFIG, ROLE(TITLE_CONFIG)},
    {US_UI_TEXT_EXIT, US_UI_ACT_EXIT, ROLE(TITLE_EXIT)},
};

// The title's second column, which Extra opens (01b1723b5f91e89c:389-446): the CG pages, the scene replay, the music
// room (once either of its flags is set: :412-424) and Back.
static const item_t k_extra[] = {
    {US_UI_TEXT_CG, US_UI_ACT_CG, ROLE(TITLE_CG)},
    {US_UI_TEXT_REPLAY, US_UI_ACT_REPLAY, ROLE(TITLE_REPLAY)},
    {US_UI_TEXT_MUSIC_ROOM, US_UI_ACT_MUSIC, ROLE(TITLE_MUSIC)},
    {US_UI_TEXT_BACK, US_UI_ACT_BACK, ROLE(TITLE_BACK)},
};

// Whether button `it` of a panel whose first button's role is `first` is there at all under `a`. Exit (the title's,
// the in-game menu's) only where the package's art holds it or holds no button of its panel: the owner may leave it
// out of the art (the PSP's HOME menu leaves the game; ruling LR-360), and the provisional list keeps it.
static bool there(const item_t *it, uint32_t first, const us_ui_able_t *a) {
    if (it->act == US_UI_ACT_EXIT) {
        return us_ui_menuart_find(it->role, 0u) >= 0 || us_ui_menuart_find(first, 0u) < 0;
    }
    if (it->act == US_UI_ACT_EXTRA) {
        return a->extra;
    }
    if (it->act == US_UI_ACT_GALLERY) {
        return a->gallery;
    }
    if (it->act == US_UI_ACT_CG || it->act == US_UI_ACT_REPLAY) {
        return a->pictures;
    }
    return it->act != US_UI_ACT_MUSIC || a->music;
}

// The buttons of the title's columns and the in-game menu there now (main thread: items' callers use them at once).
static item_t s_shown[US_UI_ITEMS];

// Panel `p`'s buttons under `a` and their number in *n.
static const item_t *items(us_ui_panel_t p, const us_ui_able_t *a, uint32_t *n) {
    if (p == US_UI_PANEL_QUICK) {
        *n = (uint32_t)(sizeof k_quick / sizeof k_quick[0]);
        return k_quick;
    }
    const item_t *all = p == US_UI_PANEL_MENU ? k_menu : p == US_UI_PANEL_TITLE ? k_title : k_extra;
    const uint32_t count = p == US_UI_PANEL_MENU    ? (uint32_t)(sizeof k_menu / sizeof k_menu[0])
                           : p == US_UI_PANEL_TITLE ? (uint32_t)(sizeof k_title / sizeof k_title[0])
                                                    : (uint32_t)(sizeof k_extra / sizeof k_extra[0]);
    *n = 0;
    for (uint32_t i = 0; i < count; i++) {
        if (there(&all[i], all[0].role, a)) {
            s_shown[(*n)++] = all[i];
        }
    }
    return s_shown;
}

uint32_t us_ui_panel_items(us_ui_panel_t p, const us_ui_able_t *a) {
    uint32_t n = 0;
    (void)items(p, a, &n);
    return n;
}

us_ui_act_t us_ui_panel_act(us_ui_panel_t p, const us_ui_able_t *a, uint32_t item) {
    uint32_t n = 0;
    const item_t *it = items(p, a, &n);
    US_ASSERT(item < n);
    return it[item].act;
}

// Whether a button that does `act` may be taken under `a`.
static bool able(us_ui_act_t act, const us_ui_able_t *a) {
    if (act == US_UI_ACT_SAVE || act == US_UI_ACT_QUICK_SAVE) {
        return a->save;
    }
    if (act == US_UI_ACT_LOAD || act == US_UI_ACT_QUICK_LOAD || act == US_UI_ACT_LAST_CHOICE) {
        return a->load;
    }
    if (act == US_UI_ACT_BACKLOG) {
        return a->backlog;
    }
    return true;
}

void us_ui_panel_able(us_ui_panel_t p, const us_ui_able_t *a, bool *out) {
    uint32_t n = 0;
    const item_t *it = items(p, a, &n);
    for (uint32_t i = 0; i < n; i++) {
        out[i] = able(it[i].act, a);
    }
}

// The panel from the copy's art: the title's background or the scene dimmed by half (the copy's menu window fill),
// then each button at its column's place (the first button's place and the step between the first two: a button not
// shown leaves no gap), the selected one in its state under the cursor; false where an item lacks its art.
static bool art_prims(us_ui_panel_t p, const us_ui_list_t *list, const bool *ok, const item_t *it, uint32_t n,
                      us_ui_prims_t *l) {
    const int32_t first = us_ui_menuart_find(it[0].role, 0u);
    const int32_t second = n > 1u ? us_ui_menuart_find(it[1].role, 0u) : first;
    if (first < 0 || second < 0) {
        return false;
    }
    const us_ui_art_t *a0 = us_ui_menuart_item((uint32_t)first);
    const int32_t step = us_ui_menuart_item((uint32_t)second)->y - a0->y;
    if (p == US_UI_PANEL_TITLE || p == US_UI_PANEL_EXTRA) {
        const int32_t bg = us_ui_menuart_find(US_FORMATS_UI_ART_ROLES_TITLE_BG, 0u);
        if (bg < 0) {
            return false;
        }
        const us_ui_art_t *b = us_ui_menuart_item((uint32_t)bg);
        us_ui_prims_art(l, (uint32_t)bg, b->x, b->y, US_UI_FULL);
    } else {
        const us_gpu_rect_t screen = {0, 0, (int16_t)US_VRAM_SCREEN_W, (int16_t)US_VRAM_SCREEN_H};
        us_ui_prims_fill(l, screen, US_BUDGET_UI_ART_MENU_DIM);
    }
    for (uint32_t i = 0; i < n; i++) {
        const int32_t k = us_ui_menuart_find(it[i].role, i == list->selected ? 1u : 0u);
        if (k < 0) {
            return false;
        }
        const us_ui_art_t *b = us_ui_menuart_item((uint32_t)k);
        us_ui_prims_art(l, (uint32_t)k, b->x, a0->y + step * (int32_t)i,
                        ok[i] ? US_UI_FULL : US_BUDGET_UI_MENU_DISABLED_LEVEL);
    }
    if (p != US_UI_PANEL_TITLE && p != US_UI_PANEL_EXTRA) { // the PSP's buttons at the bottom right (ruling LR-261)
        (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, US_UI_TEXT_HINT_MENU + (us_ui_cross() ? 1u : 0u),
                              US_BUDGET_UI_ART_HINT_X, US_BUDGET_UI_ART_HINT_Y, US_UI_FULL);
    }
    return true;
}

void us_ui_panel_prims(us_ui_panel_t p, const us_ui_list_t *list, const bool *ok, const us_ui_able_t *a,
                       us_ui_prims_t *l) {
    uint32_t n = 0;
    const item_t *it = items(p, a, &n);
    const uint32_t mark = l->n;
    if (a->art && art_prims(p, list, ok, it, n, l)) {
        return;
    }
    l->n = mark; // an item without its art: the provisional list
    const us_gpu_rect_t screen = {0, 0, (int16_t)US_VRAM_SCREEN_W, (int16_t)US_VRAM_SCREEN_H};
    const bool title = p == US_UI_PANEL_TITLE || p == US_UI_PANEL_EXTRA;
    us_ui_prims_fill(l, screen, title ? US_BUDGET_UI_MENU_BACKDROP : US_BUDGET_UI_MENU_DIM);
    const uint32_t shown = us_ui_list_shown(list);
    for (uint32_t i = 0; i < shown; i++) {
        const uint32_t item = list->first + i;
        int32_t x = 0;
        int32_t y = 0;
        us_ui_list_frame(list, i, US_UI_FULL, l, &x, &y);
        const uint32_t level = ok[item] ? US_UI_FULL : US_BUDGET_UI_MENU_DISABLED_LEVEL;
        (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, it[item].text, x, y, level);
        if (it[item].act == US_UI_ACT_AUTO) { // auto mode's state: the button sets the other
            const int32_t vx = us_ui_list_button(list, i).x0 + (int32_t)US_BUDGET_UI_CONFIG_VALUE_X;
            (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, a->auto_on ? US_UI_TEXT_ON : US_UI_TEXT_OFF, vx, y, level);
        }
    }
}

// The question from the menus' art: false where an item lacks its art.
static bool ask_art(uint32_t question, const us_ui_list_t *list, us_ui_prims_t *l) {
    static const uint32_t k_roles[US_UI_ASK_BUTTONS] = {ROLE(CONFIRM_YES), ROLE(CONFIRM_NO)};
    int32_t k[US_UI_ASK_BUTTONS];
    for (uint32_t i = 0; i < US_UI_ASK_BUTTONS; i++) {
        k[i] = us_ui_menuart_find(k_roles[i], i == list->selected ? 1u : 0u);
        if (k[i] < 0) {
            return false;
        }
    }
    const us_gpu_rect_t screen = {0, 0, (int16_t)US_VRAM_SCREEN_W, (int16_t)US_VRAM_SCREEN_H};
    us_ui_prims_fill(l, screen, US_BUDGET_UI_ART_MENU_DIM);
    const us_ui_art_t *yes = us_ui_menuart_item((uint32_t)k[US_UI_ASK_YES]);
    const int32_t y = yes->y - (int32_t)US_BUDGET_UI_ART_ASK_GAP - (int32_t)US_BUDGET_TEXT_WINDOW_CHOICE_TEXT_H;
    (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, question, (int32_t)US_BUDGET_UI_ART_ASK_X, y, US_UI_FULL);
    for (uint32_t i = 0; i < US_UI_ASK_BUTTONS; i++) {
        const us_ui_art_t *b = us_ui_menuart_item((uint32_t)k[i]);
        us_ui_prims_art(l, (uint32_t)k[i], b->x, b->y, US_UI_FULL);
    }
    return true;
}

// The question before leaving: the button that asked it, the screen it lies over, Yes and No.
static struct {
    us_ui_act_t act;
    us_ui_screen_t from;
    us_ui_list_t list;
} s_ask;

void us_ui_ask_open(us_ui_act_t act, us_ui_screen_t from) {
    s_ask.act = act;
    s_ask.from = from;
    us_ui_list_start(&s_ask.list, US_UI_ASK_BUTTONS, NULL);
    s_ask.list.selected = US_UI_ASK_NO;
}

us_ui_act_t us_ui_ask_act(void) {
    return s_ask.act;
}

us_ui_screen_t us_ui_ask_from(void) {
    return s_ask.from;
}

int32_t us_ui_ask_input(const us_ui_keys_t *k) {
    if ((k->pressed & US_PAD_CANCEL) != 0u) {
        return (int32_t)US_UI_ASK_NO;
    }
    us_ui_list_input(&s_ask.list, k, NULL);
    if ((k->fired & (US_PAD_LEFT | US_PAD_RIGHT)) != 0u) {
        s_ask.list.selected = US_UI_ASK_BUTTONS - 1u - s_ask.list.selected;
    }
    return (k->pressed & US_PAD_CONFIRM) != 0u ? (int32_t)s_ask.list.selected : -1;
}

void us_ui_ask_prims(bool art, us_ui_prims_t *l) {
    const uint32_t question = s_ask.act == US_UI_ACT_TITLE  ? US_UI_TEXT_ASK_TITLE
                              : s_ask.act == US_UI_ACT_EXIT ? US_UI_TEXT_ASK_EXIT
                                                            : US_UI_TEXT_ASK_OVERWRITE;
    const us_ui_list_t *list = &s_ask.list;
    static const uint32_t k_labels[US_UI_ASK_BUTTONS] = {US_UI_TEXT_YES, US_UI_TEXT_NO};
    const uint32_t mark = l->n;
    if (art && ask_art(question, list, l)) {
        return;
    }
    l->n = mark;
    const us_gpu_rect_t screen = {0, 0, (int16_t)US_VRAM_SCREEN_W, (int16_t)US_VRAM_SCREEN_H};
    us_ui_prims_fill(l, screen, US_BUDGET_UI_MENU_DIM);
    int32_t qx = 0;
    int32_t qy = 0;
    for (uint32_t i = 0; i < us_ui_list_shown(list); i++) {
        int32_t x = 0;
        int32_t y = 0;
        us_ui_list_frame(list, i, US_UI_FULL, l, &x, &y);
        (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, k_labels[list->first + i], x, y, US_UI_FULL);
        if (i == 0u) {
            const us_ui_list_t one = {.count = US_UI_ASK_BUTTONS};
            qx = x;
            qy = y - (us_ui_list_button(&one, 1).y0 - us_ui_list_button(&one, 0).y0);
        }
    }
    (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, question, qx, qy, US_UI_FULL);
}
