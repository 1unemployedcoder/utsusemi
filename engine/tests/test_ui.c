// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module ui (C-TEST-1; ui.md sections 1-3, ADR-0055, ADR-0068, text.md section 6): the buttons'
// edges and key repeat with the stick folded into the D-pad, the reading layout (what reaches the session, the
// hidden window, the backlog's opening), the choice overlay (selection, wrap, scrolling, the answer taken once, a
// malformed option list), the backlog view (entries placed by their baselines; the cursor only on entries with a
// voice, the view scrolling an entry or a page at a time through the others; every voice of the entry a Confirm
// replays, in turn, each the replay gap after the one before; closing) and the draw over gpu's host recorder, fills and
// glyph runs through text's glyph draw. The expected geometry is computed here from the parameters. Synthetic fonts and
// blocks only (us_test_ui.h).

#include "us_test_ui.h"

// ---- the buttons ---------------------------------------------------------------------------------------------------

// A press fires once; a held direction fires again after the delay and then every interval; a release starts over;
// Confirm never repeats; the stick holds a direction only from stick_move_min past its dead zone.
static void test_keys(void) {
    us_ui_keys_t k = {0};
    const us_pad_t down = {.held = US_PAD_DOWN};
    us_ui_keys_update(&k, &down);
    US_TEST_CHECK(k.pressed == US_PAD_DOWN && k.fired == US_PAD_DOWN);
    uint32_t fired = 0;
    uint32_t first = 0;
    for (uint32_t f = 1; f <= DELAY + 3u * EVERY; f++) {
        us_ui_keys_update(&k, &down);
        US_TEST_CHECK(k.pressed == 0u);
        if ((k.fired & US_PAD_DOWN) != 0u) {
            first = first == 0u ? f : first;
            fired++;
        }
    }
    US_TEST_CHECK(first == DELAY && fired == 4u);
    const us_pad_t none = {.held = 0};
    us_ui_keys_update(&k, &none);
    US_TEST_CHECK(k.fired == 0u && k.held == 0u);
    us_ui_keys_update(&k, &down);
    US_TEST_CHECK(k.fired == US_PAD_DOWN);
    const us_pad_t ok = {.held = US_PAD_CONFIRM};
    uint32_t oks = 0;
    for (uint32_t f = 0; f < DELAY + 2u * EVERY; f++) {
        us_ui_keys_update(&k, &ok);
        oks += (k.fired & US_PAD_CONFIRM) != 0u ? 1u : 0u;
    }
    US_TEST_CHECK(oks == 1u);
    const int32_t min = (int32_t)US_BUDGET_UI_STICK_MOVE_MIN;
    const us_pad_t weak = {.stick_x = min - 1, .stick_y = -(min - 1)};
    us_ui_keys_update(&k, &weak);
    US_TEST_CHECK(k.held == 0u);
    const us_pad_t up_left = {.stick_x = -min, .stick_y = -min};
    us_ui_keys_update(&k, &up_left);
    US_TEST_CHECK(k.held == (US_PAD_UP | US_PAD_LEFT) && k.pressed == (US_PAD_UP | US_PAD_LEFT));
    const us_pad_t down_right = {.stick_x = min, .stick_y = min};
    us_ui_keys_update(&k, &down_right);
    US_TEST_CHECK(k.held == (US_PAD_DOWN | US_PAD_RIGHT));
}

// ---- the reading layout --------------------------------------------------------------------------------------------

// Confirm on its press only; R while held; L on its press; nothing blocked; the square opens nothing on an empty
// backlog.
static void test_reading(void) {
    start();
    us_ui_reading_t r = frame(US_PAD_CONFIRM);
    US_TEST_CHECK(r.confirm && !r.blocked && !r.skip && !r.auto_toggle);
    r = frame(US_PAD_CONFIRM);
    US_TEST_CHECK(!r.confirm);
    r = frame(US_PAD_R | US_PAD_L);
    US_TEST_CHECK(r.skip && r.auto_toggle && !r.confirm);
    r = frame(US_PAD_R | US_PAD_L);
    US_TEST_CHECK(r.skip && !r.auto_toggle);
    r = tap(US_PAD_SQUARE);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_NONE && !r.blocked && !us_ui_pauses_session());
    US_TEST_CHECK(us_ui_frame_prims()->n == 0u);
}

// Whether the frame's primitives hold the mode mark's panel.
static bool mark_shown(void) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    for (uint32_t i = 0; i < l->n; i++) {
        const us_ui_prim_t *p = &l->p[i];
        if (p->kind == US_UI_PRIM_FILL && p->r.x0 == (int16_t)US_BUDGET_UI_MODE_X &&
            p->r.y0 == (int16_t)US_BUDGET_UI_MODE_Y && p->abgr == US_BUDGET_UI_MODE_COLOUR) {
            return true;
        }
    }
    return false;
}

// The mark of the mode that runs in the reading's corner (runtime.ui.params.mode): Auto while auto mode is on, Skip
// while skip mode runs (over Auto), none otherwise, under a hidden window or over a screen.
static void test_mode_mark(void) {
    start();
    US_TEST_CHECK(prim_find(US_UI_PRIM_TEXT, US_UI_TEXT_AUTO) == UINT32_MAX);
    s_frame.auto_mode = true;
    facts();
    const uint32_t i = prim_find(US_UI_PRIM_TEXT, US_UI_TEXT_AUTO);
    US_TEST_CHECK(i != UINT32_MAX && "auto mode shows nothing on screen");
    const us_ui_prims_t *l = us_ui_frame_prims();
    const us_ui_prim_t *run = i < l->n && i < US_UI_PRIMS ? &l->p[i] : NULL;
    US_TEST_CHECK(mark_shown() && run != NULL && run->x == (int32_t)(US_BUDGET_UI_MODE_X + US_BUDGET_UI_MODE_PAD_X) &&
                  run->opacity == US_BUDGET_UI_MODE_LEVEL);
    s_frame.skipping = true;
    facts();
    US_TEST_CHECK(prim_find(US_UI_PRIM_TEXT, US_UI_TEXT_SKIP) != UINT32_MAX &&
                  prim_find(US_UI_PRIM_TEXT, US_UI_TEXT_AUTO) == UINT32_MAX && "skip mode shows nothing on screen");
    (void)tap(US_PAD_TRIANGLE); // the window hidden: no mark
    US_TEST_CHECK(!mark_shown() && prim_find(US_UI_PRIM_TEXT, US_UI_TEXT_SKIP) == UINT32_MAX);
    (void)tap(US_PAD_TRIANGLE);
    US_TEST_CHECK(mark_shown());
    (void)tap(US_PAD_CANCEL); // the in-game menu over it: no mark in the corner
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_MENU && !mark_shown());
    (void)tap(US_PAD_CANCEL);
    s_frame = (us_ui_frame_t){.session = true, .save_ok = true, .load_ok = true};
    facts();
}

// The triangle hides the window; then the reading is held and a press of Confirm, Cancel or the triangle shows it
// again and does nothing else; the next Confirm reaches the session.
static void test_hidden(void) {
    start();
    us_ui_reading_t r = tap(US_PAD_TRIANGLE);
    US_TEST_CHECK(r.blocked && us_ui_window_hidden() && us_ui_pauses_session());
    r = frame(US_PAD_R);
    US_TEST_CHECK(r.blocked && !r.skip && us_ui_window_hidden());
    r = tap(US_PAD_CONFIRM);
    US_TEST_CHECK(r.blocked && !r.confirm && !us_ui_window_hidden() && !us_ui_pauses_session());
    r = tap(US_PAD_CONFIRM);
    US_TEST_CHECK(r.confirm && !r.blocked);
    (void)tap(US_PAD_TRIANGLE);
    r = tap(US_PAD_CANCEL);
    US_TEST_CHECK(r.blocked && !us_ui_window_hidden());
    (void)tap(US_PAD_TRIANGLE);
    r = tap(US_PAD_TRIANGLE);
    US_TEST_CHECK(r.blocked && !us_ui_window_hidden());
}

// ---- choices -------------------------------------------------------------------------------------------------------

// The choice's buttons: as many as fit the screen within the margins, a centred list from the first shown, the
// selected one in its colour, each option's text area inside its frame's margins.
static void check_buttons(uint32_t count) {
    const us_ui_choice_t *c = us_ui_choice_state();
    const us_ui_prims_t *l = us_ui_frame_prims();
    const uint32_t step = BTN_H + US_BUDGET_UI_CHOICE_GAP;
    const uint32_t rows = (US_VRAM_SCREEN_H - 2u * US_BUDGET_UI_CHOICE_MARGIN + US_BUDGET_UI_CHOICE_GAP) / step;
    const uint32_t shown = count < rows ? count : rows;
    US_TEST_CHECK(us_ui_list_rows() == rows && l->n == 2u * shown);
    const int32_t left = (int32_t)(US_VRAM_SCREEN_W - BTN_W) / 2;
    const int32_t top = (int32_t)(US_VRAM_SCREEN_H - shown * step + US_BUDGET_UI_CHOICE_GAP) / 2;
    for (uint32_t i = 0; i < shown && 2u * i + 1u < l->n; i++) {
        const us_ui_prim_t *f = &l->p[(size_t)2u * i]; // a button's frame, then its text
        const us_ui_prim_t *t = f + 1;
        const int32_t y = top + (int32_t)(i * step);
        const uint32_t want =
            c->list.first + i == c->list.selected ? US_BUDGET_UI_CHOICE_COLOUR_SELECTED : US_BUDGET_UI_CHOICE_COLOUR;
        US_TEST_CHECK(f->kind == US_UI_PRIM_FILL && f->r.x0 == left && f->r.y0 == y &&
                      f->r.x1 == left + (int32_t)BTN_W && f->r.y1 == y + (int32_t)BTN_H && f->abgr == want);
        US_TEST_CHECK(t->kind == US_UI_PRIM_OPTION && t->index == c->list.first + i &&
                      t->x == left + (int32_t)US_BUDGET_UI_CHOICE_FRAME_PAD_X &&
                      t->y == y + (int32_t)US_BUDGET_UI_CHOICE_FRAME_PAD_Y);
    }
}

// Three options: before play's first poll they take no input; then down moves the selection, Confirm picks it and
// does not reach the session, the answer is taken once and the overlay closes (no fade out); up from the first wraps
// to the last.
static void test_choice(void) {
    start();
    US_TEST_CHECK(us_ui_choice_take(NULL) == US_UI_NO_ANSWER);
    us_ui_choice_open(NULL, &s_b, s_opt, 3, 0, 0, 0);
    US_TEST_CHECK(us_ui_choice_state()->count == 3u && us_ui_choice_state()->list.selected == 0u);
    check_buttons(3);
    (void)tap(US_PAD_DOWN);
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(us_ui_choice_state()->list.selected == 0u && us_ui_choice_state()->answer == US_UI_NO_ANSWER);
    US_TEST_CHECK(us_ui_choice_take(NULL) == US_UI_NO_ANSWER && us_ui_choice_state()->up); // play's first poll
    (void)tap(US_PAD_DOWN);
    US_TEST_CHECK(us_ui_choice_state()->list.selected == 1u && us_ui_choice_take(NULL) == US_UI_NO_ANSWER);
    check_buttons(3);
    const us_ui_reading_t r = tap(US_PAD_CONFIRM);
    US_TEST_CHECK(!r.confirm && !r.blocked && !us_ui_pauses_session());
    (void)tap(US_PAD_DOWN); // after the pick the selection stays
    US_TEST_CHECK(us_ui_choice_take(NULL) == 1 && us_ui_choice_take(NULL) == US_UI_NO_ANSWER);
    US_TEST_CHECK(us_ui_frame_prims()->n == 0u && us_ui_choice_state()->count == 0u);
    US_TEST_CHECK(tap(US_PAD_CONFIRM).confirm); // with no choice open Confirm is the session's again
    choice_up(3);
    (void)tap(US_PAD_UP);
    US_TEST_CHECK(us_ui_choice_state()->list.selected == 2u);
    (void)tap(US_PAD_DOWN);
    US_TEST_CHECK(us_ui_choice_state()->list.selected == 0u);
    US_TEST_CHECK(us_ui_error() == US_OK);
}

// Whether the overlay at scene time `at` shows at opacity `want` (none at all at zero): its two buttons' frames in
// colours scaled to it and its options' runs at it.
static bool overlay_at(uint64_t at, uint32_t want) {
    s_frame.scene_us = at;
    facts();
    const us_ui_prims_t *l = us_ui_frame_prims();
    if (want == 0u) {
        return l->n == 0u;
    }
    return l->n == 4u && l->p[1].opacity == want && l->p[3].opacity == want &&
           l->p[2].abgr == us_ui_scale(US_BUDGET_UI_CHOICE_COLOUR, want);
}

// The options window's times: transparent before in_us, fading in over the fade, full; after the answer is taken at
// the frame's scene time, full until the close's delay has passed, fading out, then closed. The frames and texts take
// the level: a button's colour scaled, the option's run at it.
static void test_choice_fade(void) {
    start();
    const uint64_t in = 100000u;
    const uint32_t fade = 200000u;
    const uint32_t out = 50000u;
    us_ui_choice_open(NULL, &s_b, s_opt, 2, in, fade, out);
    US_TEST_CHECK(overlay_at(0, 0) && overlay_at(in, 0) && overlay_at(in + fade / 4u, US_UI_FULL / 4u));
    US_TEST_CHECK(overlay_at(in + fade, US_UI_FULL) && overlay_at(in + fade + 1000000u, US_UI_FULL));
    US_TEST_CHECK(us_ui_choice_take(NULL) == US_UI_NO_ANSWER);
    (void)tap(US_PAD_CONFIRM);
    const uint64_t t = s_frame.scene_us;
    US_TEST_CHECK(us_ui_choice_take(NULL) == 0 && us_ui_choice_state()->closing);
    (void)tap(US_PAD_DOWN); // a closing overlay takes no input
    US_TEST_CHECK(us_ui_choice_state()->list.selected == 0u && tap(US_PAD_CONFIRM).confirm);
    US_TEST_CHECK(overlay_at(t + out, US_UI_FULL) && overlay_at(t + out + fade / 2u, US_UI_FULL / 2u));
    US_TEST_CHECK(overlay_at(t + out + fade, 0) && us_ui_choice_state()->count == 0u);
}

// More options than fit: the list shows the rows that fit and scrolls with the selection, both ways and round.
static void test_choice_scroll(void) {
    start();
    const uint32_t rows = us_ui_list_rows();
    US_TEST_CHECK(rows < OPTS);
    choice_up(OPTS);
    check_buttons(OPTS);
    for (uint32_t i = 0; i < rows; i++) {
        (void)tap(US_PAD_DOWN);
    }
    US_TEST_CHECK(us_ui_choice_state()->list.selected == rows && us_ui_choice_state()->list.first == 1u);
    check_buttons(OPTS);
    choice_up(OPTS);
    (void)tap(US_PAD_UP);
    US_TEST_CHECK(us_ui_choice_state()->list.selected == OPTS - 1u && us_ui_choice_state()->list.first == OPTS - rows);
    check_buttons(OPTS);
    (void)tap(US_PAD_DOWN);
    US_TEST_CHECK(us_ui_choice_state()->list.selected == 0u && us_ui_choice_state()->list.first == 0u);
    // a held direction walks the list at the repeat's pace
    choice_up(OPTS);
    for (uint32_t f = 0; f <= DELAY + EVERY; f++) {
        (void)frame(US_PAD_DOWN);
    }
    US_TEST_CHECK(us_ui_choice_state()->list.selected == 3u);
}

// A malformed option list is a package error and opens nothing: none, too many, a page beyond the block's, a page
// that is not a choice option (US_E_VM_BAD_OP); an option whose records leave the block's or name a glyph beyond the
// font (US_E_VM_BAD_HEADER).
static void test_choice_bad(void) {
    uint32_t pages[US_LIMIT_CHOICE_OPTIONS + 1u] = {0};
    for (uint32_t i = 0; i <= US_LIMIT_CHOICE_OPTIONS; i++) {
        pages[i] = s_opt[i % OPTS];
    }
    const uint32_t beyond[1] = {s_b.page_count};
    const uint32_t adv[2] = {s_opt[0], s_adv};
    for (uint32_t c = 0; c < 4u; c++) {
        start();
        if (c == 0u) {
            us_ui_choice_open(NULL, &s_b, pages, 0, 0, 0, 0);
        } else if (c == 1u) {
            us_ui_choice_open(NULL, &s_b, pages, US_LIMIT_CHOICE_OPTIONS + 1u, 0, 0, 0);
        } else if (c == 2u) {
            us_ui_choice_open(NULL, &s_b, beyond, 1, 0, 0, 0);
        } else {
            us_ui_choice_open(NULL, &s_b, adv, 2, 0, 0, 0);
        }
        US_TEST_CHECK(us_ui_error() == US_E_VM_BAD_OP && us_ui_choice_state()->count == 0u);
        US_TEST_CHECK(us_ui_choice_take(NULL) == US_UI_NO_ANSWER && us_ui_frame_prims()->n == 0u);
    }
    start();
    us_ui_choice_open(NULL, &s_b, pages, US_LIMIT_CHOICE_OPTIONS, 0, 0, 0);
    US_TEST_CHECK(us_ui_error() == US_OK && us_ui_choice_state()->count == US_LIMIT_CHOICE_OPTIONS);
    for (uint32_t c = 0; c < 2u; c++) {
        block();
        if (c == 0u) {
            s_src.page[s_opt[1]].glyphs = (uint16_t)(s_src.glyphs - s_src.page[s_opt[1]].first_glyph + 1u);
        } else {
            s_src.glyph[s_src.page[s_opt[1]].first_glyph].glyph = FONT_GLYPHS; // beyond the font's
        }
        build_block(&s_src, &s_b);
        ui_restart();
        us_ui_choice_open(NULL, &s_b, s_opt, 2, 0, 0, 0);
        US_TEST_CHECK(us_ui_error() == US_E_VM_BAD_HEADER && us_ui_choice_state()->count == 0u);
    }
}

// ---- the backlog ---------------------------------------------------------------------------------------------------

// The view's layout: the screen dimmed, the newest entry lowest over its highlight (selected), its name plate's run
// with its first baseline `baseline` below the entry's top and its line's below the plate's row; the older entry
// above it, a gap between, its three rows tall from its first baseline to its last plus a row.
static void test_backlog_layout(void) {
    start();
    entry_add(s_tall, 0);
    entry_add(s_adv, 9);
    const us_ui_reading_t r = tap(US_PAD_SQUARE);
    US_TEST_CHECK(r.blocked && us_ui_screen() == US_UI_SCREEN_BACKLOG && us_ui_pauses_session());
    US_TEST_CHECK(us_ui_backlog_entry_h(&s_text, 0) == 2u * ROW && us_ui_backlog_entry_h(&s_text, 1) == 36u + ROW);
    US_TEST_CHECK(us_ui_backlog_entry_h(&s_text, 2) == 0u);
    const us_ui_prims_t *l = us_ui_frame_prims();
    US_TEST_CHECK(l->n == 5u);
    if (l->n != 5u) {
        return;
    }
    const int32_t x = (int32_t)US_BUDGET_UI_BACKLOG_TEXT_X;
    const int32_t base = (int32_t)US_BUDGET_UI_BACKLOG_BASELINE;
    const int32_t top0 = (int32_t)(US_BUDGET_UI_BACKLOG_TEXT_Y + US_BUDGET_TEXT_WINDOW_BACKLOG_TEXT_H - 2u * ROW);
    const int32_t top1 = top0 - (int32_t)US_BUDGET_UI_BACKLOG_GAP - (int32_t)(36u + ROW);
    const us_ui_prim_t *p = l->p;
    US_TEST_CHECK(p[0].kind == US_UI_PRIM_FILL && p[0].r.x0 == 0 && p[0].r.y0 == 0 &&
                  p[0].r.x1 == (int32_t)US_VRAM_SCREEN_W && p[0].r.y1 == (int32_t)US_VRAM_SCREEN_H &&
                  p[0].abgr == US_BUDGET_UI_BACKLOG_DIM);
    US_TEST_CHECK(p[1].kind == US_UI_PRIM_FILL && p[1].r.x0 == x && p[1].r.y0 == top0 &&
                  p[1].r.x1 == x + (int32_t)US_BUDGET_TEXT_WINDOW_BACKLOG_TEXT_W &&
                  p[1].r.y1 == top0 + (int32_t)(2u * ROW) && p[1].abgr == US_BUDGET_UI_BACKLOG_COLOUR_SELECTED);
    US_TEST_CHECK(p[2].kind == US_UI_PRIM_PLATE && p[2].index == 0u && p[2].x == x && p[2].y == top0 + base - 14);
    US_TEST_CHECK(p[3].kind == US_UI_PRIM_LINE && p[3].index == 0u && p[3].x == x &&
                  p[3].y == top0 + (int32_t)ROW + base - 12);
    US_TEST_CHECK(p[4].kind == US_UI_PRIM_LINE && p[4].index == 1u && p[4].x == x && p[4].y == top1 + base - 12);
}

// A load's entries hold only their keys until play finds them again: the view waits meanwhile (its backdrop alone,
// the selection still), Cancel closing it; found again, they show (ruling LR-35).
static bool known_all(void *ctx, const us_key_site_t *site) {
    (void)ctx;
    (void)site;
    return true;
}

// The frame's entry rows (name plates and lines) drawn.
static uint32_t rows_drawn(void) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    uint32_t n = 0;
    for (uint32_t i = 0; i < l->n; i++) {
        n += l->p[i].kind == US_UI_PRIM_PLATE || l->p[i].kind == US_UI_PRIM_LINE ? 1u : 0u;
    }
    return n;
}

static void test_backlog_loaded(void) {
    start();
    entry_add(s_adv, 9);
    entry_add(s_tall, 0);
    static uint8_t rec[4u + 2u * 32u];
    us_serial_t w;
    us_serial_writer(&w, rec, sizeof rec);
    US_TEST_CHECK(us_text_backlog_save(&s_text, &w) == US_OK);
    us_serial_t r;
    us_serial_reader(&r, rec, w.pos);
    US_TEST_CHECK(us_text_backlog_load(&s_text, &r, US_TEXT_BACKLOG_LAYOUT, true, known_all, NULL) == US_OK);
    (void)tap(US_PAD_SQUARE);
    const us_ui_backlog_t *v = us_ui_backlog_state();
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_BACKLOG && rows_drawn() == 0u);
    (void)tap(US_PAD_UP);
    US_TEST_CHECK(v->selected == US_UI_BACKLOG_NONE && rows_drawn() == 0u);
    us_text_page_t pt;
    us_text_page_read(s_b.pages + (size_t)s_tall * sizeof pt, &pt);
    const us_text_part_t tall = {s_tall, 0, pt.glyphs};
    us_text_page_read(s_b.pages + (size_t)s_adv * sizeof pt, &pt);
    const us_text_part_t adv = {s_adv, 0, pt.glyphs};
    uint32_t dropped = 0;
    US_TEST_CHECK(us_text_backlog_resolve(&s_text, &s_b, &tall, 1, &dropped) == US_OK);
    US_TEST_CHECK(rows_drawn() == 0u); // one entry still to find: the view still waits
    US_TEST_CHECK(us_text_backlog_resolve(&s_text, &s_b, &adv, 1, &dropped) == US_OK && dropped == 0u);
    US_TEST_CHECK(rows_drawn() > 0u);
    (void)tap(US_PAD_UP); // the cursor on the one with a voice, found again by its key
    US_TEST_CHECK(v->selected == 1u);
    (void)tap(US_PAD_CANCEL);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_NONE);
}

// Whether the frame shows entry `back` over the highlight.
static bool shows_selected(uint32_t back) {
    const us_ui_prims_t *l = us_ui_frame_prims();
    bool text = false;
    bool lit = false;
    for (uint32_t i = 0; i < l->n; i++) {
        const us_ui_prim_t *p = &l->p[i];
        text = text || (p->kind == US_UI_PRIM_LINE && p->index == back);
        lit = lit || (p->kind == US_UI_PRIM_FILL && p->abgr == US_BUDGET_UI_BACKLOG_COLOUR_SELECTED);
    }
    return text && lit;
}

// How many entries fit the view from entry `bottom` up, computed from the entries' heights.
static uint32_t fits(uint32_t bottom) {
    int32_t room = (int32_t)US_BUDGET_TEXT_WINDOW_BACKLOG_TEXT_H;
    uint32_t n = 0;
    for (uint32_t b = bottom; b < us_text_backlog_count(&s_text); b++) {
        room -= (int32_t)us_ui_backlog_entry_h(&s_text, b);
        if (room < 0 && n > 0u) {
            break;
        }
        n++;
        room -= (int32_t)US_BUDGET_UI_BACKLOG_GAP;
    }
    return n;
}

#define MANY 20u // the entries of the long backlog
#define GAP  US_BUDGET_UI_BACKLOG_REPLAY_GAP_FRAMES

// MANY entries, alternately the tall page and the plated one, a voice (id 5) on every third added; the view opened on
// the newest.
static const us_ui_backlog_t *open_many(void) {
    start();
    for (uint32_t i = 0; i < MANY; i++) {
        entry_add((i % 2u) != 0u ? s_adv : s_tall, (i % 3u) == 0u ? 5u : 0u);
    }
    (void)tap(US_PAD_SQUARE);
    return us_ui_backlog_state();
}

// Whether entry `back` of open_many's has a voice.
static bool voiced(uint32_t back) {
    return (MANY - 1u - back) % 3u == 0u;
}

// The view's lowest entry at its oldest: the first from which the view shows the oldest entry.
static uint32_t oldest_bottom(void) {
    uint32_t b = MANY - 1u;
    while (b > 0u && b - 1u + fits(b - 1u) >= MANY) {
        b--;
    }
    return b;
}

// The cursor is on an entry with a voice the view shows, or on none when it shows none.
static bool cursor_ok(const us_ui_backlog_t *v) {
    bool any = false;
    for (uint32_t b = v->bottom; b < v->bottom + fits(v->bottom); b++) {
        any = any || voiced(b);
    }
    if (v->selected == US_UI_BACKLOG_NONE) {
        return !any;
    }
    return voiced(v->selected) && v->selected >= v->bottom && v->selected < v->bottom + fits(v->bottom) &&
           shows_selected(v->selected);
}

// The cursor only ever on an entry with a voice (the original lets only those be clicked, census
// 3bff02683e192e35:298-302, :453): opened on the newest one shown; up moves it to the next older one the view shows, or
// with none scrolls the view one entry (the original's arrow, :156-161), so every entry, with a voice or without, is
// shown on the way and can be read; at the oldest it stays; down walks back.
// Presses `pad` (up or down) more times than there are entries, each press checked: the cursor on an entry with a
// voice the view shows (or none), the view moving an entry at most and, held still, the cursor moving that way; the
// entries shown on the way marked in seen[].
static void walk(const us_ui_backlog_t *v, uint32_t pad, bool *seen) {
    for (uint32_t k = 0; k < 3u * MANY; k++) {
        const uint32_t was = v->selected;
        const uint32_t from = v->bottom;
        (void)tap(pad);
        const uint32_t to = pad == US_PAD_UP ? from + 1u : from - 1u;
        US_TEST_CHECK(cursor_ok(v) && "the cursor never on an entry without a voice");
        US_TEST_CHECK((v->bottom == from || v->bottom == to) && "the view scrolls an entry at a time");
        US_TEST_CHECK(v->bottom != from || v->selected == was || (pad == US_PAD_UP) == (v->selected > was));
        for (uint32_t b = v->bottom; b < v->bottom + fits(v->bottom); b++) {
            seen[b] = true;
        }
    }
}

static void test_backlog_walk(void) {
    const us_ui_backlog_t *v = open_many();
    US_TEST_CHECK(v->selected == 1u && v->bottom == 0u && cursor_ok(v) && "opened on the newest entry with a voice");
    (void)tap(US_PAD_DOWN);
    US_TEST_CHECK(v->selected == 1u && v->bottom == 0u);
    bool seen[MANY] = {false};
    walk(v, US_PAD_UP, seen);
    bool all = true;
    for (uint32_t b = 0; b < MANY; b++) {
        all = all && seen[b];
    }
    US_TEST_CHECK(all && "every entry shown on the way");
    US_TEST_CHECK(v->bottom == oldest_bottom() && v->selected == MANY - 1u);
    walk(v, US_PAD_DOWN, seen);
    US_TEST_CHECK(v->bottom == 0u && v->selected == 1u);
}

// Up passes over an entry without a voice between two with one; with none at all the cursor is on none, nothing is
// lit, up and down scroll the view and Confirm replays nothing.
static void test_backlog_skips(void) {
    start();
    entry_add(s_adv, 5);
    entry_add(s_tall, 0);
    entry_add(s_adv, 9);
    (void)tap(US_PAD_SQUARE);
    const us_ui_backlog_t *v = us_ui_backlog_state();
    US_TEST_CHECK(v->selected == 0u);
    (void)tap(US_PAD_UP);
    US_TEST_CHECK(v->selected == 2u && v->bottom == 0u && "the entry without a voice passed over");
    (void)tap(US_PAD_UP);
    US_TEST_CHECK(v->selected == 2u);
    (void)tap(US_PAD_DOWN);
    US_TEST_CHECK(v->selected == 0u);
    start();
    for (uint32_t i = 0; i < MANY; i++) {
        entry_add((i % 2u) != 0u ? s_adv : s_tall, 0);
    }
    (void)tap(US_PAD_SQUARE);
    US_TEST_CHECK(v->selected == US_UI_BACKLOG_NONE && !shows_selected(0) && "no voice: no cursor, nothing lit");
    (void)tap(US_PAD_UP);
    US_TEST_CHECK(v->bottom == 1u && v->selected == US_UI_BACKLOG_NONE);
    (void)tap(US_PAD_DOWN);
    US_TEST_CHECK(v->bottom == 0u);
    (void)tap(US_PAD_CONFIRM);
    US_TEST_CHECK(v->asked == 0u && v->replay == 0u);
}

// L scrolls the view a page older (the entries it shows), R a page newer, up to the oldest view and back to the
// newest; the cursor stays on an entry with a voice the view shows.
static void test_backlog_pages(void) {
    const us_ui_backlog_t *v = open_many();
    const uint32_t top = oldest_bottom();
    for (uint32_t k = 0; k < MANY; k++) {
        const uint32_t from = v->bottom;
        const uint32_t page = fits(from);
        (void)tap(US_PAD_L);
        US_TEST_CHECK(v->bottom == (from + page < top ? from + page : top) && cursor_ok(v));
    }
    US_TEST_CHECK(v->bottom == top);
    for (uint32_t k = 0; k < MANY; k++) {
        const uint32_t from = v->bottom;
        const uint32_t page = fits(from);
        (void)tap(US_PAD_R);
        US_TEST_CHECK(v->bottom == (from > page ? from - page : 0u) && cursor_ok(v));
    }
    US_TEST_CHECK(v->bottom == 0u);
}

// Confirm replays the cursor's entry's voice; Cancel and the square close the view, and the press reaches nothing.
static void test_backlog_close(void) {
    const us_ui_backlog_t *v = open_many();
    (void)tap(US_PAD_CONFIRM); // entry 1: voice id 5
    US_TEST_CHECK(v->replay == 5u && v->asked == 1u && us_ui_screen() == US_UI_SCREEN_BACKLOG);
    us_ui_reading_t r = tap(US_PAD_CANCEL);
    US_TEST_CHECK(r.blocked && !r.confirm && us_ui_screen() == US_UI_SCREEN_NONE && !us_ui_pauses_session());
    US_TEST_CHECK(v->playing == US_UI_BACKLOG_NONE && "closing ends the replay");
    US_TEST_CHECK(tap(US_PAD_CONFIRM).confirm);
    (void)tap(US_PAD_SQUARE);
    US_TEST_CHECK(us_ui_screen() == US_UI_SCREEN_BACKLOG && v->selected == 1u && v->bottom == 0u);
    r = tap(US_PAD_SQUARE);
    US_TEST_CHECK(r.blocked && us_ui_screen() == US_UI_SCREEN_NONE);
}

// Adds page `page` of the block whole as the newest entry, a line whose messages took the voices voices[0 .. n): the
// page shown, its glyphs typed at once, the line ended.
static void line_add(uint32_t page, const uint32_t *voices, uint32_t n) {
    static const us_script_speed_t instant = {0, 1000, 0};
    US_TEST_CHECK(us_text_page(&s_text, &s_b, page) == US_OK);
    us_text_page_t p;
    us_text_page_read(s_b.pages + (size_t)page * sizeof p, &p);
    for (uint32_t k = 0; k < n; k++) {
        us_text_line_voice(&s_text, &s_b, voices[k]);
    }
    US_TEST_CHECK(us_text_msg_begin(&s_text, p.glyphs, 0, &instant, true, 0) == US_OK);
    (void)us_text_msg_poll(&s_text, 1000);
    (void)us_text_msg_poll(&s_text, 2000);
    const us_key_site_t site = {.file = 0x1234u, .src = 0x40u + us_text_backlog_count(&s_text), .kind = 1};
    us_text_line_end(&s_text, &site, true);
}

// INV-TXT-1: Confirm replays every voice of the entry, in their order, each the replay gap (the original's 250 ms,
// census 3bff02683e192e35:108) after the one before has ended (the host's replay asks fail: a voice ended at once);
// Confirm on another entry while one replays starts that one's first voice at once (:173-175).
static void test_backlog_voices(void) {
    start();
    const uint32_t two[2] = {9, 5};
    const uint32_t one[1] = {5};
    line_add(s_adv, two, 2);
    line_add(s_tall, one, 1);
    (void)tap(US_PAD_SQUARE);
    const us_ui_backlog_t *v = us_ui_backlog_state();
    (void)tap(US_PAD_UP);
    US_TEST_CHECK(v->selected == 1u);
    (void)frame(US_PAD_CONFIRM);
    US_TEST_CHECK(v->asked == 1u && v->replay == 9u && "the entry's first voice at once");
    for (uint32_t f = 1; f < GAP; f++) {
        (void)frame(NONE_P);
        US_TEST_CHECK(v->asked == 1u);
    }
    (void)frame(NONE_P);
    US_TEST_CHECK(v->asked == 2u && v->replay == 5u && "its next voice the gap after");
    for (uint32_t f = 0; f < 2u * GAP; f++) {
        (void)frame(NONE_P);
    }
    US_TEST_CHECK(v->asked == 2u && v->playing == US_UI_BACKLOG_NONE && "no voice more");
    (void)frame(US_PAD_CONFIRM); // again: from its first voice
    US_TEST_CHECK(v->asked == 3u && v->replay == 9u);
    (void)frame(NONE_P);
    (void)tap(US_PAD_DOWN);
    US_TEST_CHECK(v->selected == 0u && v->asked == 3u);
    (void)frame(US_PAD_CONFIRM);
    US_TEST_CHECK(v->asked == 4u && v->replay == 5u && v->playing == 0u && "another entry's at once");
    for (uint32_t f = 0; f < 2u * GAP; f++) {
        (void)frame(NONE_P);
    }
    US_TEST_CHECK(v->asked == 4u && "the replaced entry's voices are not asked");
}

// An entry taller than the view starts at the view's top and draws only its rows that lie inside the view's text
// area (the run keeps the records whose baseline is inside it).
static void test_backlog_clip(void) {
    start();
    entry_add(s_long, 0);
    (void)tap(US_PAD_SQUARE);
    const uint32_t i = prim_find(US_UI_PRIM_LINE, 0);
    US_TEST_CHECK(i != UINT32_MAX);
    if (i == UINT32_MAX) {
        return;
    }
    const us_ui_prim_t *p = &us_ui_frame_prims()->p[i];
    const int32_t base = (int32_t)US_BUDGET_UI_BACKLOG_BASELINE;
    US_TEST_CHECK(p->y == (int32_t)US_BUDGET_UI_BACKLOG_TEXT_Y + base - 12);
    us_text_glyph_t g[LONG_ROWS];
    const uint32_t n = us_ui_gather(p, g, LONG_ROWS);
    US_TEST_CHECK(n == US_BUDGET_TEXT_WINDOW_BACKLOG_TEXT_H / ROW && n < LONG_ROWS);
    for (uint32_t k = 0; k < n; k++) {
        const int32_t row_top = p->y + (int32_t)g[k].y - base;
        US_TEST_CHECK(row_top >= (int32_t)US_BUDGET_UI_BACKLOG_TEXT_Y &&
                      row_top + (int32_t)ROW <=
                          (int32_t)(US_BUDGET_UI_BACKLOG_TEXT_Y + US_BUDGET_TEXT_WINDOW_BACKLOG_TEXT_H));
    }
}

// ---- text's glyph draw for records outside the window's page --------------------------------------------------------

// A frame of records outside the window's page: every record's shadow, then its glyph, at the frame's origin plus the
// record's place plus the bitmap's offset, at the given opacity of the window's, untouched by a MSG typing on the
// shown page; none at an opacity of zero. A backlog page naming a glyph beyond the font is refused at its push.
static void test_glyphs_frame(void) {
    start();
    window_on();
    US_TEST_CHECK(us_text_page(&s_text, &s_b, s_tall) == US_OK);
    const us_script_speed_t sp = speed_ms(30, 150);
    US_TEST_CHECK(us_text_msg_begin(&s_text, 3, 0, &sp, false, 0) == US_OK); // typing: the shown page's levels low
    const us_text_glyph_t g[2] = {{.glyph = 3, .x = 5, .y = 14}, {.glyph = BLANK, .x = 9, .y = 14}};
    us_text_frame_t f;
    us_text_glyphs_frame(&s_text, g, 2, 40, 100, US_SCENE_LEVEL_FULL / 2u, &f);
    const us_font_glyph_t fg = font_glyph(3);
    us_text_sprite_t out[4];
    uint32_t n = 0;
    while (n < 4u && us_text_sprite_next(&s_text, &f, &out[n])) {
        n++;
    }
    US_TEST_CHECK(n == 2u); // the blank record draws nothing
    const uint32_t half = US_TEXT_OPAQUE * (US_SCENE_LEVEL_FULL / 2u) / US_SCENE_LEVEL_FULL;
    US_TEST_CHECK(out[0].clut == US_TEXT_CLUT_SHADOW && out[0].level == half && out[0].r.x0 == 40 + 5 + fg.shadow_dx &&
                  out[0].r.y0 == 100 + 14 + fg.shadow_dy && out[0].r.x1 == out[0].r.x0 + fg.shadow_w &&
                  out[0].uv.x0 == fg.shadow_x);
    US_TEST_CHECK(out[1].clut == US_TEXT_CLUT_COLOUR && out[1].level == half && out[1].r.x0 == 40 + 5 + fg.dx &&
                  out[1].r.y0 == 100 + 14 + fg.dy && out[1].r.y1 == out[1].r.y0 + fg.h && out[1].uv.x0 == fg.x);
    us_text_glyphs_frame(&s_text, g, 2, 40, 100, 0, &f);
    US_TEST_CHECK(!us_text_sprite_next(&s_text, &f, &out[0]));
    block();
    s_src.glyph[s_src.page[s_adv].first_glyph].glyph = FONT_GLYPHS;
    build_block(&s_src, &s_b);
    const us_key_site_t site = {.file = 1, .kind = 1};
    US_TEST_CHECK(us_text_backlog_page(&s_text, &s_b, s_adv, 0, 2, &site, 0) == US_E_VM_BAD_HEADER);
    US_TEST_CHECK(us_text_backlog_count(&s_text) == 0u);
}

// ---- the draw ------------------------------------------------------------------------------------------------------

// What a frame's draw emitted: its fills, and its sprites against those text's glyph frames of the frame's runs give.
typedef struct drawn_t {
    uint32_t fills;
    uint32_t sprites;
    uint32_t want_sprites;
    bool any;
} drawn_t;

// The sprites us_text_glyphs_frame gives for every run of the frame's primitives, gathered as the draw gathers them.
static uint32_t sprites_wanted(const us_ui_prims_t *l) {
    static us_text_glyph_t buf[US_UI_RECORDS];
    uint32_t n = 0;
    for (uint32_t i = 0; i < l->n; i++) {
        if (l->p[i].kind == US_UI_PRIM_FILL) {
            continue;
        }
        us_text_frame_t f;
        us_text_glyphs_frame(&s_text, buf, us_ui_gather(&l->p[i], buf, US_UI_RECORDS), l->p[i].x, l->p[i].y,
                             l->p[i].opacity, &f);
        us_text_sprite_t sp;
        while (us_text_sprite_next(&s_text, &f, &sp)) {
            n++;
        }
    }
    return n;
}

// The draw's events: every fill of the frame's primitives in order under premultiplied colour over the frame (ONE as
// the fixed colour 0x00FFFFFF, ONE_MINUS_SRC_ALPHA), blending off after; the runs' sprites through text's draw.
static drawn_t ge_check_draw(void) {
    uint32_t n0 = 0;
    (void)us_gpu_host_events(&n0);
    us_ui_draw();
    uint32_t n = 0;
    const us_gpu_host_event_t *ev = us_gpu_host_events(&n);
    const us_ui_prims_t *l = us_ui_frame_prims();
    const us_ui_prim_t *fill[US_UI_PRIMS]; // the list's fills in order
    uint32_t fills = 0;
    for (uint32_t k = 0; k < l->n; k++) {
        if (l->p[k].kind == US_UI_PRIM_FILL) {
            fill[fills++] = &l->p[k];
        }
    }
    drawn_t d = {.want_sprites = sprites_wanted(l), .any = n0 != n};
    bool blend = false;
    bool over = false;
    for (uint32_t i = n0; i < n; i++) {
        const us_gpu_host_event_t *e = &ev[i];
        if (e->kind == US_GPU_HOST_BLEND) {
            over = e->blend.op == US_GPU_BLEND_ADD && e->blend.src == US_GPU_FACTOR_FIX &&
                   e->blend.dst == US_GPU_FACTOR_ONE_MINUS_SRC_ALPHA && e->blend.src_fix == 0x00FFFFFFu;
        } else if (e->kind == US_GPU_HOST_SET && e->a == (uint32_t)US_GPU_PORT_CAP_BLEND) {
            blend = e->b != 0u;
        } else if (e->kind == US_GPU_HOST_FILL) {
            const us_ui_prim_t *p = d.fills < fills ? fill[d.fills] : NULL;
            US_TEST_CHECK(blend && over && p != NULL && e->a == p->abgr && e->r.x0 == p->r.x0 && e->r.y0 == p->r.y0 &&
                          e->r.x1 == p->r.x1 && e->r.y1 == p->r.y1);
            d.fills++;
        } else if (e->kind == US_GPU_HOST_SPRITE) {
            US_TEST_CHECK(blend && over);
            d.sprites++;
        }
    }
    US_TEST_CHECK(!blend && d.fills == fills && d.sprites == d.want_sprites);
    return d;
}

// Nothing shown draws nothing; a choice's buttons and their options' glyphs (a shadow and a glyph per record), the
// backlog's dim, highlight and the entry's plate and line are drawn in order; the hidden window draws nothing.
static void test_draw(void) {
    start();
    ge_start();
    US_TEST_CHECK(!ge_check_draw().any);
    us_ui_choice_open(NULL, &s_b, s_opt, 3, 0, 0, 0);
    drawn_t d = ge_check_draw();
    US_TEST_CHECK(d.fills == 3u && d.sprites == 6u);
    (void)tap(US_PAD_TRIANGLE);
    US_TEST_CHECK(!ge_check_draw().any);
    (void)tap(US_PAD_TRIANGLE);
    entry_add(s_adv, 9);
    (void)tap(US_PAD_SQUARE);
    d = ge_check_draw();
    US_TEST_CHECK(d.fills == 2u && d.sprites == 6u);
    us_gpu_frame_end();
}

int main(void) {
    test_keys();
    test_reading();
    test_mode_mark();
    test_hidden();
    test_choice();
    test_choice_fade();
    test_choice_scroll();
    test_choice_bad();
    test_backlog_layout();
    test_backlog_walk();
    test_backlog_skips();
    test_backlog_pages();
    test_backlog_close();
    test_backlog_loaded();
    test_backlog_voices();
    test_backlog_clip();
    test_glyphs_frame();
    test_draw();
    return us_test_result("test_ui");
}
