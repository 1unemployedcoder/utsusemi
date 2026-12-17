// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The backlog view (text.md section 6, ADR-0049, ui.md section 2): text's backlog ring shown newest at the bottom of
// the view's text area, older entries above, each its name plate's row over its line's rows as the converter laid
// them out for the window (their glyph records, copied into the backlog's page store when the line ended). As in the
// original's backlog (census 3bff02683e192e35, the owner's decision of 2026-12-13): only an entry with a voice can be
// chosen (:298-302, :453), and choosing it replays its voices, every one its line's messages took, in turn, the next
// replay_gap_frames after the one before has ended (:100-116; INV-TXT-1: exactly its own voices, by the keys text
// keeps); it does not go back to the line. The cursor moves over the entries with a voice the view shows, the view
// scrolling an entry at a time where none is left that way (the original's arrows, :156-161), so the entries without
// one are read on the way, or a page at a time (its page buttons, :177-191).
// An entry's rows are placed by their baselines: its first baseline runtime.ui.params.backlog.baseline below the
// entry's top, its height from its first baseline to its last plus a row, the row being the view's text height over
// its lines (runtime.text.params.window.backlog); an entry taller than the view shows its rows that fit, so what the
// view draws stays within its text area. Geometry and colours are provisional until the owner's look. After a load the
// entries hold only their keys until play has found them again (us_play_backlog_step, which `app` runs while the view
// is open): the view waits meanwhile, its backdrop shown, Cancel still closing it (ruling LR-35).

#include "audio/audio.h"
#include "diag/diag.h"
#include "ui/ui_int.h"

// A row of the view: its text height over its lines.
#define ROW    (US_BUDGET_TEXT_WINDOW_BACKLOG_TEXT_H / US_BUDGET_TEXT_WINDOW_BACKLOG_LINES)
#define TOP    ((int32_t)US_BUDGET_UI_BACKLOG_TEXT_Y)
#define BOTTOM ((int32_t)(US_BUDGET_UI_BACKLOG_TEXT_Y + US_BUDGET_TEXT_WINDOW_BACKLOG_TEXT_H))
_Static_assert(US_BUDGET_UI_BACKLOG_TEXT_X + US_BUDGET_TEXT_WINDOW_BACKLOG_TEXT_W <= US_VRAM_SCREEN_W,
               "the backlog's text area fits the screen's width");
_Static_assert(US_BUDGET_UI_BACKLOG_TEXT_Y + US_BUDGET_TEXT_WINDOW_BACKLOG_TEXT_H <= US_VRAM_SCREEN_H,
               "the backlog's text area fits the screen's height");
_Static_assert(US_BUDGET_UI_BACKLOG_BASELINE < ROW, "a row's baseline lies inside the row");

// The least and the greatest baseline of entry e's records [from, to) (to > from).
static void baselines(const us_text_t *t, const us_text_entry_t *e, uint32_t from, uint32_t to, uint32_t *lo,
                      uint32_t *hi) {
    *lo = UINT32_MAX;
    *hi = 0;
    for (uint32_t k = from; k < to; k++) {
        const uint32_t y = us_text_backlog_glyph(t, e, k).y;
        *lo = y < *lo ? y : *lo;
        *hi = y > *hi ? y : *hi;
    }
}

// The height of e's name plate's row (none without a plate) and of its line's rows (none without records).
static void heights(const us_text_t *t, const us_text_entry_t *e, uint32_t *plate_h, uint32_t *line_h) {
    *plate_h = e->plate > 0u ? ROW : 0u;
    *line_h = 0;
    if (e->glyphs > 0u) {
        uint32_t lo = 0;
        uint32_t hi = 0;
        baselines(t, e, e->plate, (uint32_t)e->plate + e->glyphs, &lo, &hi);
        *line_h = hi - lo + ROW;
    }
}

uint32_t us_ui_backlog_entry_h(const us_text_t *t, uint32_t back) {
    us_text_entry_t e;
    if (!us_text_backlog_entry(t, back, &e)) {
        return 0;
    }
    uint32_t plate_h = 0;
    uint32_t line_h = 0;
    heights(t, &e, &plate_h, &line_h);
    return plate_h + line_h > 0u ? plate_h + line_h : ROW;
}

// How many entries the view shows when entry `bottom` is the lowest: those that fit its text area upwards, at least
// that one.
static uint32_t shown(const us_text_t *t, uint32_t bottom) {
    const uint32_t count = us_text_backlog_count(t);
    int32_t y = BOTTOM;
    uint32_t n = 0;
    for (uint32_t back = bottom; back < count; back++) {
        y -= (int32_t)us_ui_backlog_entry_h(t, back);
        if (y < TOP && n > 0u) {
            break;
        }
        n++;
        y -= (int32_t)US_BUDGET_UI_BACKLOG_GAP;
    }
    return n;
}

void us_ui_backlog_open(us_ui_backlog_t *v) {
    *v = (us_ui_backlog_t){.selected = US_UI_BACKLOG_NONE, .playing = US_UI_BACKLOG_NONE};
}

// Whether entry `back` has a voice to replay.
static bool voiced(const us_text_t *t, uint32_t back) {
    us_text_entry_t e;
    return us_text_backlog_entry(t, back, &e) && e.voices > 0u;
}

// The view's lowest entry at its oldest: the first from which it shows the oldest entry.
static uint32_t oldest_bottom(const us_text_t *t, uint32_t count) {
    uint32_t b = count - 1u;
    while (b > 0u && b - 1u + shown(t, b - 1u) >= count) {
        b--;
    }
    return b;
}

// The cursor after the view moved: on the entry it was on while the view shows that one, else on the entry with a
// voice the view shows nearest it (nearest the lowest entry when it was on none; a tie the newer), else on none.
static void settle(us_ui_backlog_t *v, const us_text_t *t) {
    const uint32_t n = shown(t, v->bottom);
    const uint32_t at = v->selected != US_UI_BACKLOG_NONE ? v->selected : v->bottom;
    if (v->selected != US_UI_BACKLOG_NONE && v->selected >= v->bottom && v->selected - v->bottom < n) {
        return;
    }
    uint32_t best = US_UI_BACKLOG_NONE;
    uint32_t far = UINT32_MAX;
    for (uint32_t b = v->bottom; b < v->bottom + n; b++) {
        const uint32_t d = b > at ? b - at : at - b;
        if (d < far && voiced(t, b)) {
            best = b;
            far = d;
        }
    }
    v->selected = best;
}

// The entry with a voice the view shows next to the cursor's, older (`step` 1) or newer (UINT32_MAX, -1); none past
// the view's ends.
static uint32_t next_voiced(const us_ui_backlog_t *v, const us_text_t *t, uint32_t step) {
    const uint32_t n = shown(t, v->bottom);
    for (uint32_t b = v->selected + step; b >= v->bottom && b < v->bottom + n; b += step) {
        if (voiced(t, b)) {
            return b;
        }
    }
    return US_UI_BACKLOG_NONE;
}

// An up (`step` 1) or a down (UINT32_MAX) that fired over `count` entries: the cursor to the next entry with a voice
// the view shows that way, else the view an entry that way (at its ends it stays).
static void move(us_ui_backlog_t *v, const us_text_t *t, uint32_t step, uint32_t count) {
    const uint32_t to = v->selected != US_UI_BACKLOG_NONE ? next_voiced(v, t, step) : US_UI_BACKLOG_NONE;
    if (to != US_UI_BACKLOG_NONE) {
        v->selected = to;
    } else if (step == 1u && v->bottom < oldest_bottom(t, count)) {
        v->bottom++;
    } else if (step != 1u && v->bottom > 0u) {
        v->bottom--;
    }
}

// Asks voice `voice` (an asset id) of audio's replay (us_audio_replay; audio.md section 7) and records it; a voice
// that is not a voice clip of the package is logged and has ended at once.
static void ask(us_ui_backlog_t *v, uint32_t voice) {
    v->replay = voice;
    v->asked++;
    const us_err_t err = us_audio_replay(voice);
    if (err != US_OK) {
        us_diag_log("ui: backlog voice replay", err, (int32_t)voice);
    }
    v->sounding = err == US_OK;
    v->wait = v->sounding ? 0u : US_BUDGET_UI_BACKLOG_REPLAY_GAP_FRAMES;
}

// The frame's step of the entry's voices replaying in turn (the original's, 3bff02683e192e35:100-116): once the voice
// asked last has ended, the next replay_gap_frames later (the original's 250 ms, :108), until the entry has none more.
static void replaying(us_ui_backlog_t *v, const us_text_t *t) {
    if (v->playing == US_UI_BACKLOG_NONE) {
        return;
    }
    if (v->sounding) {
        v->sounding = us_audio_replay_sounding();
        v->wait = v->sounding ? 0u : US_BUDGET_UI_BACKLOG_REPLAY_GAP_FRAMES;
        return;
    }
    if (v->wait > 0u) {
        v->wait--;
        if (v->wait > 0u) {
            return;
        }
    }
    us_text_entry_t e;
    if (!us_text_backlog_entry(t, v->playing, &e) || v->next >= e.voices) {
        v->playing = US_UI_BACKLOG_NONE;
        return;
    }
    ask(v, us_text_backlog_voice(t, &e, v->next++).id);
}

bool us_ui_backlog_input(us_ui_backlog_t *v, const us_text_t *t, const us_ui_keys_t *k) {
    if ((k->pressed & (US_PAD_CANCEL | US_PAD_SQUARE)) != 0u) {
        v->playing = US_UI_BACKLOG_NONE;
        us_audio_replay_stop(); // the original stops its voices as its view closes (3bff02683e192e35:217)
        return true;
    }
    const uint32_t count = us_text_backlog_count(t);
    us_text_entry_t pending;
    if (count == 0u || us_text_backlog_unresolved(t, &pending)) {
        return false; // nothing to move over yet
    }
    settle(v, t);
    if ((k->fired & US_PAD_UP) != 0u) {
        move(v, t, 1u, count);
    }
    if ((k->fired & US_PAD_DOWN) != 0u) {
        move(v, t, UINT32_MAX, count);
    }
    const uint32_t page = shown(t, v->bottom);
    if ((k->fired & US_PAD_L) != 0u) {
        const uint32_t top = oldest_bottom(t, count);
        v->bottom = v->bottom + page < top ? v->bottom + page : top;
    }
    if ((k->fired & US_PAD_R) != 0u) {
        v->bottom = v->bottom > page ? v->bottom - page : 0u;
    }
    settle(v, t);
    if ((k->pressed & US_PAD_CONFIRM) != 0u && v->selected != US_UI_BACKLOG_NONE) {
        v->playing = v->selected; // from its first voice, at once: a replay under way replaced (:173-175)
        v->next = 0;
        v->wait = 0;
        v->sounding = false;
    }
    replaying(v, t);
    return false;
}

// Lays entry `back` out with its top at `top`: its highlight when selected, its name plate's run, its line's run,
// each run's first baseline at the view's baseline below its row's top.
static void entry(const us_ui_backlog_t *v, const us_text_t *t, uint32_t back, int32_t top, us_ui_prims_t *l) {
    us_text_entry_t e;
    if (!us_text_backlog_entry(t, back, &e)) {
        return;
    }
    uint32_t plate_h = 0;
    uint32_t line_h = 0;
    heights(t, &e, &plate_h, &line_h);
    const int32_t x = (int32_t)US_BUDGET_UI_BACKLOG_TEXT_X;
    const int32_t base = (int32_t)US_BUDGET_UI_BACKLOG_BASELINE;
    if (back == v->selected) {
        const uint32_t h = plate_h + line_h > 0u ? plate_h + line_h : ROW;
        const us_gpu_rect_t r = {(int16_t)x, (int16_t)top, (int16_t)(x + (int32_t)US_BUDGET_TEXT_WINDOW_BACKLOG_TEXT_W),
                                 (int16_t)(top + (int32_t)h)};
        us_ui_prims_fill(l, r, US_BUDGET_UI_BACKLOG_COLOUR_SELECTED);
    }
    // a row is drawn when it lies inside the view's text area: its baseline at least a baseline below its top and at
    // most a row less the baseline above its bottom
    const us_gpu_rect_t clip = {0, (int16_t)(TOP + base), 1, (int16_t)(BOTTOM - (int32_t)ROW + base + 1)};
    uint32_t lo = 0;
    uint32_t hi = 0;
    if (e.plate > 0u) {
        baselines(t, &e, 0u, e.plate, &lo, &hi);
        us_ui_prims_run(l, US_UI_PRIM_PLATE, back, x, top + base - (int32_t)lo, US_UI_FULL)->r = clip;
    }
    if (e.glyphs > 0u) {
        baselines(t, &e, e.plate, (uint32_t)e.plate + e.glyphs, &lo, &hi);
        us_ui_prims_run(l, US_UI_PRIM_LINE, back, x, top + (int32_t)plate_h + base - (int32_t)lo, US_UI_FULL)->r = clip;
    }
}

void us_ui_backlog_prims(const us_ui_backlog_t *v, const us_text_t *t, us_ui_prims_t *l) {
    const us_gpu_rect_t screen = {0, 0, (int16_t)US_VRAM_SCREEN_W, (int16_t)US_VRAM_SCREEN_H};
    us_ui_prims_fill(l, screen, US_BUDGET_UI_BACKLOG_DIM);
    us_text_entry_t pending;
    if (us_text_backlog_unresolved(t, &pending)) {
        return; // a load's entries are being found again (play): the view waits, dimmed (ruling LR-35)
    }
    const uint32_t n = shown(t, v->bottom);
    int32_t y = BOTTOM;
    for (uint32_t i = 0; i < n; i++) {
        const uint32_t back = v->bottom + i;
        const int32_t h = (int32_t)us_ui_backlog_entry_h(t, back);
        const int32_t top = y - h < TOP ? TOP : y - h; // an entry taller than the view starts at its top
        entry(v, t, back, top, l);
        y -= h + (int32_t)US_BUDGET_UI_BACKLOG_GAP;
    }
}
