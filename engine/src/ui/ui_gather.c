// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The glyph records a primitive's run draws (ui.md section 2), gathered for ui's draw (ui_draw.c us_ui_emit): an open
// choice's option, a backlog entry's name plate or line clipped to the view, an interface text, hex digits, and the
// save screen's dates in the copy's form (a34e400c5c19a32d:236-239), each from the interface text block ui keeps and
// the session's text. Main thread only.

#include "base/us_assert.h"
#include "ui/ui_int.h"

// Records `k` of entry `back`'s plate (plate) or line into `out`, those whose baseline leaves the clip of `p` out.
static uint32_t gather_entry(const us_ui_prim_t *p, bool plate, us_text_glyph_t *out, uint32_t room) {
    us_text_entry_t e;
    if (!us_text_backlog_entry(us_ui_session_text(), p->index, &e)) {
        return 0;
    }
    const uint32_t from = plate ? 0u : e.plate;
    const uint32_t to = plate ? e.plate : (uint32_t)e.plate + e.glyphs;
    const bool clip = p->r.y1 > p->r.y0;
    uint32_t n = 0;
    for (uint32_t k = from; k < to && n < room; k++) {
        const us_text_glyph_t g = us_text_backlog_glyph(us_ui_session_text(), &e, k);
        const int32_t base = p->y + (int32_t)g.y;
        if (!clip || (base >= p->r.y0 && base < p->r.y1)) {
            out[n++] = g;
        }
    }
    return n;
}

// Interface text `id`'s records into `out`, each moved right by `dx`; none when the block lacks it.
static uint32_t gather_text(uint32_t id, uint32_t dx, us_text_glyph_t *out, uint32_t room) {
    if (us_ui_texts() == NULL || id >= us_ui_texts()->page_count) {
        return 0;
    }
    us_text_page_t p;
    us_text_page_read(us_ui_texts()->pages + (size_t)id * sizeof(us_text_page_t), &p);
    const uint32_t n = p.glyphs < room ? p.glyphs : room;
    if (us_text_records(us_ui_session_text(), us_ui_texts(), p.first_glyph, n, out) != US_OK) {
        return 0; // checked at boot: cannot happen
    }
    for (uint32_t k = 0; k < n; k++) {
        out[k].x = (uint16_t)(out[k].x + dx);
    }
    return n;
}

// The save screen's date `value` (us_ui_date_pack's; 0: the empty slot's) into `out`, a character a digit's cell in the
// copy's form YYYY/MM/DD  hh:mm:ss (a34e400c5c19a32d:236), an empty slot's digits dashes (:239).
static uint32_t gather_date(uint64_t value, us_text_glyph_t *out, uint32_t room) {
    static const char FORM[] = "0000/00/00  00:00:00";
    // the fields' values in the form's order and their digits: year, month, day, hour, minute, second
    const uint32_t field[6] = {(uint32_t)(value >> 40u) & 0xFFFFu, (uint32_t)(value >> 32u) & 0xFFu,
                               (uint32_t)(value >> 24u) & 0xFFu,   (uint32_t)(value >> 16u) & 0xFFu,
                               (uint32_t)(value >> 8u) & 0xFFu,    (uint32_t)value & 0xFFu};
    static const uint32_t WIDTH[6] = {4, 2, 2, 2, 2, 2};
    uint32_t n = 0;
    uint32_t f = 0;
    uint32_t d = 0; // the digit of field f
    for (uint32_t c = 0; FORM[c] != '\0'; c++) {
        const uint32_t dx = c * US_BUDGET_UI_ERROR_DIGIT_PITCH;
        uint32_t id = UINT32_MAX;
        if (FORM[c] == '/') {
            id = US_UI_TEXT_SLASH;
        } else if (FORM[c] == ':') {
            id = US_UI_TEXT_COLON;
        } else if (FORM[c] == '0') {
            uint32_t div = 1;
            for (uint32_t i = d + 1u; i < WIDTH[f]; i++) {
                div *= 10u;
            }
            id = value == 0u ? (uint32_t)US_UI_TEXT_DASH : US_UI_TEXT_DIGITS + field[f] / div % 10u;
            if (++d == WIDTH[f]) {
                d = 0;
                f++;
            }
        }
        if (id != UINT32_MAX) {
            n += gather_text(id, dx, out + n, room - n);
        }
    }
    return n;
}

uint32_t us_ui_text_height(uint32_t id) {
    if (us_ui_texts() == NULL || id >= us_ui_texts()->page_count) {
        return 0;
    }
    us_text_page_t p;
    us_text_page_read(us_ui_texts()->pages + (size_t)id * sizeof(us_text_page_t), &p);
    us_text_glyph_t g[16]; // a few records at a time: the stack stays small (the PSP build's frame limit)
    uint32_t lo = UINT32_MAX;
    uint32_t hi = 0;
    for (uint32_t at = 0; at < p.glyphs;) {
        const uint32_t n = p.glyphs - at < 16u ? p.glyphs - at : 16u;
        if (us_text_records(us_ui_session_text(), us_ui_texts(), p.first_glyph + at, n, g) != US_OK) {
            return 0; // checked at boot: cannot happen
        }
        for (uint32_t k = 0; k < n; k++) {
            lo = g[k].y < lo ? g[k].y : lo;
            hi = g[k].y > hi ? g[k].y : hi;
        }
        at += n;
    }
    return lo == UINT32_MAX ? 0u : hi - lo;
}

uint32_t us_ui_gather(const us_ui_prim_t *p, us_text_glyph_t *out, uint32_t room) {
    switch (p->kind) {
    case US_UI_PRIM_OPTION: {
        const us_ui_choice_t *c = us_ui_choice_state();
        if (p->index >= c->count) {
            return 0;
        }
        const uint32_t n = c->glyphs[p->index] < room ? c->glyphs[p->index] : room;
        for (uint32_t k = 0; k < n; k++) {
            out[k] = c->rec[c->first[p->index] + k];
        }
        return n;
    }
    case US_UI_PRIM_PLATE:
    case US_UI_PRIM_LINE:
        return gather_entry(p, p->kind == US_UI_PRIM_PLATE, out, room);
    case US_UI_PRIM_TEXT:
        return gather_text(p->index, 0u, out, room);
    case US_UI_PRIM_HEX: {
        uint32_t n = 0;
        for (uint32_t d = 0; d < p->index; d++) {
            const uint32_t nibble = (uint32_t)(p->value >> (4u * (p->index - 1u - d))) & 0xFu;
            n += gather_text(US_UI_TEXT_DIGITS + nibble, d * US_BUDGET_UI_ERROR_DIGIT_PITCH, out + n, room - n);
        }
        return n;
    }
    case US_UI_PRIM_DATE:
        return gather_date(p->value, out, room);
    case US_UI_PRIM_FILL:
    case US_UI_PRIM_ART:
    case US_UI_PRIM_CHOICE:
    case US_UI_PRIM_THUMB:
    case US_UI_PRIM_GALLERY:
    default:
        return 0;
    }
}
