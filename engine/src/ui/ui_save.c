// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The save screen (ui.md section 2; the owner's decision of 2026-12-12: the copy's own screen, census
// `a34e400c5c19a32d`, over save's slots written and read with no dialog of the system's): 8 pages of 8 slots, a page's
// tab and its rows drawn from the menus' art (roles save_bg, save_tab, save_slot, save_panel), each row's date and
// time as the copy writes them (YYYY/MM/DD  hh:mm:ss, an empty slot's dashes: :236-239) in its colours (:244-247), the
// slot under the cursor in the panel (only a slot that holds a save, :278-284): its snapshot (the slot's ICON0, read
// back by save while the cursor rests there) and two lines, the scene's and the comment's save strings as the
// converter laid them out. Up and down move between a page's rows, left, right, L and R between pages (the copy's mouse
// on its tabs), the triangle switches between saving and loading where a save may be taken (the copy's button at 449,
// 884), Cancel goes back. Confirm on a slot: saving, an empty one is written at once and one that holds a save asks
// first (the copy's question, :339-342); loading, one that holds a save is loaded with no question and an empty one
// does nothing (the copy's, :361-375). The page and row stay where the player left them while the program runs.

#include "base/us_assert.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "ui/ui_int.h"

#define NONE       UINT32_MAX
#define PAGES      8u // the copy's (a34e400c5c19a32d:220)
#define ROWS       8u // its slots a page (:288)
#define THUMB_LOG2 8u // the snapshot's texture: 256 x 128 texels, its 144 x 80 in the top-left
#define BLACK      0xFF000000u
#define EDGE       0xC0FFFFFFu // the panel lines' edge (the copy's 0xffffff at 192, :258)
#define NO_EDGE    0x00000000u
// A slot's info as ui hands it to save (US_SAVE_SLOT_INFO_BYTES): the scene's SAVE_INFO site (file u64, src u32), the
// comment's, then which of them are set (bit 0 the scene, bit 1 the comment), little-endian, the rest zero.
#define INFO_SET 24u
_Static_assert(PAGES *ROWS == US_SAVE_SLOTS, "the copy's 8 pages of 8 slots are save's");
_Static_assert(INFO_SET < US_SAVE_SLOT_INFO_BYTES, "a slot's info holds both sites");
_Static_assert(US_SAVE_ICON_W <= (1u << THUMB_LOG2) && US_SAVE_ICON_H <= (1u << (THUMB_LOG2 - 1u)),
               "the snapshot lies inside its texture");

typedef struct state_t {
    bool loading;  // loading, else saving
    bool can_save; // the switch to saving may be taken
    uint32_t page;
    uint32_t row;
    uint32_t first_line; // the interface text of the save strings' first panel line
    us_dma_buf_t thumb;  // the snapshot's buffer (US_BUDGET_UI_THUMB_BYTES)
    uint32_t thumb_slot; // the slot whose snapshot it holds, NONE
    uint32_t thumb_gen;
    uint32_t failed_slot; // the slot whose snapshot could not be read at that generation, NONE
    uint32_t failed_gen;
    bool reading; // save reads a slot's snapshot into the buffer
    uint32_t reading_slot;
} state_t;

static state_t s;

us_err_t us_ui_save_init(us_mem_arena_t *arena, uint32_t first_line) {
    s = (state_t){.thumb_slot = NONE, .failed_slot = NONE, .first_line = first_line};
    return us_mem_arena_take_dma(arena, US_BUDGET_UI_THUMB_BYTES, &s.thumb);
}

void us_ui_save_open(bool loading, bool can_save) {
    s.loading = loading || !can_save;
    s.can_save = can_save;
}

uint32_t us_ui_save_slot(void) {
    return s.page * ROWS + s.row;
}

bool us_ui_save_loading(void) {
    return s.loading;
}

// Whether slot `slot` holds a save (valid or not: a save the player would write over).
static bool held(uint32_t slot) {
    return us_save_slot(slot)->state != US_SAVE_SLOT_EMPTY;
}

us_ui_save_act_t us_ui_save_input(const us_ui_keys_t *k) {
    if ((k->pressed & US_PAD_CANCEL) != 0u) {
        return US_UI_SAVE_BACK;
    }
    if ((k->fired & US_PAD_UP) != 0u) {
        s.row = (s.row + ROWS - 1u) % ROWS;
    } else if ((k->fired & US_PAD_DOWN) != 0u) {
        s.row = (s.row + 1u) % ROWS;
    } else if ((k->fired & (US_PAD_LEFT | US_PAD_L)) != 0u) {
        s.page = (s.page + PAGES - 1u) % PAGES;
    } else if ((k->fired & (US_PAD_RIGHT | US_PAD_R)) != 0u) {
        s.page = (s.page + 1u) % PAGES;
    } else if ((k->pressed & US_PAD_TRIANGLE) != 0u && s.can_save) {
        s.loading = !s.loading;
    } else if ((k->pressed & US_PAD_CONFIRM) != 0u) {
        const bool used = held(us_ui_save_slot());
        if (s.loading) {
            return used ? US_UI_SAVE_LOAD : US_UI_SAVE_NONE;
        }
        return used ? US_UI_SAVE_ASK : US_UI_SAVE_WRITE;
    }
    return US_UI_SAVE_NONE;
}

void us_ui_save_info(const us_ui_frame_t *f, uint8_t out[US_SAVE_SLOT_INFO_BYTES]) {
    us_serial_t w;
    us_serial_writer(&w, out, US_SAVE_SLOT_INFO_BYTES);
    us_serial_put_u64(&w, f->scene.file);
    us_serial_put_u32(&w, f->scene.src);
    us_serial_put_u64(&w, f->comment.file);
    us_serial_put_u32(&w, f->comment.src);
    us_serial_put_u8(&w, (uint8_t)((f->scene.kind != 0u ? 1u : 0u) | (f->comment.kind != 0u ? 2u : 0u)));
    while (w.pos < US_SAVE_SLOT_INFO_BYTES) {
        us_serial_put_u8(&w, 0u);
    }
}

// ---- the snapshot --------------------------------------------------------------------------------------------------

void us_ui_save_frame(bool idle) {
    const uint32_t slot = us_ui_save_slot();
    const us_save_slot_t *e = us_save_slot(slot);
    if (!idle || s.reading || e->state != US_SAVE_SLOT_VALID) {
        return;
    }
    if ((s.thumb_slot == slot && s.thumb_gen == e->gen) || (s.failed_slot == slot && s.failed_gen == e->gen)) {
        return;
    }
    s.thumb_slot = NONE; // the buffer is being written
    s.reading = true;
    s.reading_slot = slot;
    us_save_start_icon(slot, &s.thumb);
}

bool us_ui_save_reading(void) {
    return s.reading;
}

bool us_ui_save_read_update(void) {
    US_ASSERT(s.reading);
    us_save_outcome_t out;
    if (us_save_update(&out)) {
        return true;
    }
    s.reading = false;
    const us_save_slot_t *e = us_save_slot(s.reading_slot);
    if (out.err == US_OK) {
        s.thumb_slot = s.reading_slot;
        s.thumb_gen = e->gen;
    } else {
        s.failed_slot = s.reading_slot;
        s.failed_gen = e->gen;
    }
    return false;
}

void us_ui_save_thumb_draw(const us_gpu_rect_t *r, uint32_t level) {
    if (s.thumb_slot == NONE || level == 0u) {
        return;
    }
    const us_gpu_tex_t tex = {.ram = &s.thumb,
                              .offset = 0,
                              .stride_px = US_SAVE_ICON_W,
                              .log2_w = THUMB_LOG2,
                              .log2_h = THUMB_LOG2 - 1u,
                              .format = US_GPU_FORMAT_8888,
                              .swizzled = false,
                              .linear = true};
    us_gpu_modulate(level * 0x01010101u);
    us_gpu_tex_bind(&tex, US_GPU_ORIGIN_RAM);
    // the last column and row left out: the filter's neighbours past them lie outside the snapshot
    const us_gpu_rect_t uv = {0, 0, (int16_t)(US_SAVE_ICON_W - 1u), (int16_t)(US_SAVE_ICON_H - 1u)};
    us_gpu_sprite(r, &uv);
}

// ---- the draw ------------------------------------------------------------------------------------------------------

// The art item of role `role`, state `state` and first argument `arg0`; -1 when the package has none.
static int32_t item_of(uint32_t role, uint32_t state, uint32_t arg0) {
    const uint32_t n = us_ui_menuart_count();
    for (uint32_t k = 0; k < n; k++) {
        const us_ui_art_t *it = us_ui_menuart_item(k);
        if (it->role == role && it->state == state && it->arg0 == arg0) {
            return (int32_t)k;
        }
    }
    return -1;
}

// The date of `e` as a date prim's value: 0 (the dashes) for an empty slot or one whose time is unknown.
static uint64_t date_of(const us_save_slot_t *e) {
    const us_save_date_t *d = &e->written;
    if (e->state == US_SAVE_SLOT_EMPTY || d->month == 0u) {
        return 0;
    }
    return us_ui_date_pack(d->year, d->month, d->day, d->hour, d->minute, d->second);
}

// The rows a panel line's page takes: its first row's and its last row's records a whole number of pitches apart (the
// converter's rows at whole pixels, so rounded), 1 for one row or none.
static uint32_t rows_of(uint32_t text) {
    const uint32_t pitch = US_BUDGET_UI_SAVE_LINE_PITCH;
    return 1u + (us_ui_text_height(text) + pitch / 2u) / pitch;
}

// The interface text of the save string at site (file, src), NONE when there is none.
static uint32_t line_of(const uint8_t *info, uint32_t at, uint32_t bit) {
    us_serial_t r;
    us_serial_reader(&r, info, US_SAVE_SLOT_INFO_BYTES);
    r.pos = at;
    const uint64_t file = us_serial_get_u64(&r);
    const uint32_t src = us_serial_get_u32(&r);
    uint32_t index = 0;
    if ((info[INFO_SET] & bit) == 0u || !us_ui_sys_string_index(file, src, &index)) {
        return NONE;
    }
    return s.first_line + index;
}

// The panel of the slot under the cursor at (x, y): its snapshot and its two lines.
static void panel(us_ui_prims_t *l, int32_t x, int32_t y, const us_save_slot_t *e) {
    if (s.thumb_slot == us_ui_save_slot()) {
        const int32_t tx = x + (int32_t)US_BUDGET_UI_SAVE_THUMB_X;
        const int32_t ty = y + (int32_t)US_BUDGET_UI_SAVE_THUMB_Y;
        us_ui_prims_thumb(l,
                          (us_gpu_rect_t){(int16_t)tx, (int16_t)ty, (int16_t)(tx + (int32_t)US_BUDGET_UI_SAVE_THUMB_W),
                                          (int16_t)(ty + (int32_t)US_BUDGET_UI_SAVE_THUMB_H)});
    }
    int32_t ly = y + (int32_t)US_BUDGET_UI_SAVE_LINE_Y;
    const uint32_t lines[2] = {line_of(e->info, 0u, 1u), line_of(e->info, 12u, 2u)};
    for (uint32_t i = 0; i < 2u; i++) {
        if (lines[i] == NONE) {
            continue;
        }
        us_ui_prims_run_in(l, US_UI_PRIM_TEXT, lines[i], 0, x + (int32_t)US_BUDGET_UI_SAVE_LINE_X, ly, BLACK, EDGE);
        ly += (int32_t)(rows_of(lines[i]) * US_BUDGET_UI_SAVE_LINE_PITCH + US_BUDGET_UI_SAVE_LINE_GAP);
    }
}

// The PSP buttons' hints, one a row from (x, y) on.
static void hints(us_ui_prims_t *l, int32_t x, int32_t y) {
    uint32_t ids[4];
    uint32_t n = 0;
    ids[n++] = us_ui_text_button(s.loading ? US_UI_TEXT_HINT_LOAD : US_UI_TEXT_HINT_SAVE);
    if (s.can_save) {
        ids[n++] = s.loading ? US_UI_TEXT_HINT_TO_SAVE : US_UI_TEXT_HINT_TO_LOAD;
    }
    ids[n++] = us_ui_text_button(US_UI_TEXT_HINT_BACK);
    ids[n++] = US_UI_TEXT_HINT_PAGE;
    for (uint32_t i = 0; i < n; i++) {
        (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, ids[i], x, y + (int32_t)(i * US_BUDGET_UI_SAVE_HINT_STEP),
                              US_UI_FULL);
    }
}

// The provisional screen (a package without the save screen's art): the page's rows as the choice overlay's buttons,
// each with its date, the panel a button's frame with its lines, the hints beside it.
static void provisional(us_ui_prims_t *l) {
    const int32_t x = (int32_t)US_BUDGET_UI_CHOICE_MARGIN;
    const int32_t h = (int32_t)(US_BUDGET_TEXT_WINDOW_CHOICE_TEXT_H + 2u * US_BUDGET_UI_CHOICE_FRAME_PAD_Y);
    const int32_t w = (int32_t)(US_BUDGET_TEXT_WINDOW_CHOICE_TEXT_W / 2u);
    us_ui_prims_fill(l, (us_gpu_rect_t){0, 0, US_VRAM_SCREEN_W, US_VRAM_SCREEN_H}, US_BUDGET_UI_MENU_BACKDROP);
    us_ui_prims_hex(l, s.page + 1u, 1u, x, 0);
    for (uint32_t r = 0; r < ROWS; r++) {
        const int32_t y = (int32_t)US_BUDGET_UI_CHOICE_MARGIN + (int32_t)r * (h + (int32_t)US_BUDGET_UI_CHOICE_GAP);
        const bool sel = r == s.row;
        us_ui_prims_fill(l, (us_gpu_rect_t){(int16_t)x, (int16_t)y, (int16_t)(x + w), (int16_t)(y + h)},
                         sel ? US_BUDGET_UI_CHOICE_COLOUR_SELECTED : US_BUDGET_UI_CHOICE_COLOUR);
        us_ui_prim_t *date = us_ui_prims_run(l, US_UI_PRIM_DATE, 0, x + (int32_t)US_BUDGET_UI_CHOICE_FRAME_PAD_X,
                                             y + (int32_t)US_BUDGET_UI_CHOICE_FRAME_PAD_Y, US_UI_FULL);
        date->value = date_of(us_save_slot(s.page * ROWS + r));
    }
    const int32_t px = x + w + (int32_t)US_BUDGET_UI_CHOICE_GAP;
    const us_save_slot_t *e = us_save_slot(us_ui_save_slot());
    if (e->state != US_SAVE_SLOT_EMPTY) {
        panel(l, px, x, e);
    }
    hints(l, px, x + (int32_t)US_BUDGET_UI_SAVE_HINT_DY);
}

void us_ui_save_prims(us_ui_prims_t *l, bool art) {
    const int32_t bg = item_of(US_FORMATS_UI_ART_ROLES_SAVE_BG, 0u, s.loading ? 1u : 0u);
    const int32_t pn = item_of(US_FORMATS_UI_ART_ROLES_SAVE_PANEL, 0u, 0u);
    if (!art || bg < 0 || pn < 0) {
        provisional(l);
        return;
    }
    const us_ui_art_t *b = us_ui_menuart_item((uint32_t)bg);
    us_ui_prims_art(l, (uint32_t)bg, b->x, b->y, US_UI_FULL);
    for (uint32_t p = 0; p < PAGES; p++) {
        const int32_t t = item_of(US_FORMATS_UI_ART_ROLES_SAVE_TAB, p == s.page ? 1u : 0u, p);
        if (t >= 0) {
            us_ui_prims_art(l, (uint32_t)t, us_ui_menuart_item((uint32_t)t)->x, us_ui_menuart_item((uint32_t)t)->y,
                            US_UI_FULL);
        }
    }
    const uint32_t shown = s.loading ? US_BUDGET_UI_SAVE_DATE_COLOUR_LOAD : US_BUDGET_UI_SAVE_DATE_COLOUR;
    for (uint32_t r = 0; r < ROWS; r++) {
        const int32_t k = item_of(US_FORMATS_UI_ART_ROLES_SAVE_SLOT, 0u, r);
        if (k < 0) {
            continue;
        }
        const us_ui_art_t *it = us_ui_menuart_item((uint32_t)k);
        us_ui_prims_art(l, (uint32_t)k, it->x, it->y, US_UI_FULL);
        if (r == s.row) { // the cursor: the config's band (the copy's mouse screen has none)
            us_ui_prims_fill(
                l, (us_gpu_rect_t){it->x, it->y, (int16_t)(it->x + (int32_t)it->w), (int16_t)(it->y + (int32_t)it->h)},
                US_BUDGET_UI_ART_CURSOR);
        }
        us_ui_prims_run_in(l, US_UI_PRIM_DATE, 0, date_of(us_save_slot(s.page * ROWS + r)),
                           it->x + (int32_t)US_BUDGET_UI_SAVE_DATE_X, it->y + (int32_t)US_BUDGET_UI_SAVE_DATE_Y,
                           r == s.row ? US_BUDGET_UI_SAVE_DATE_COLOUR_SELECTED : shown, NO_EDGE);
    }
    const us_ui_art_t *p = us_ui_menuart_item((uint32_t)pn);
    const us_save_slot_t *e = us_save_slot(us_ui_save_slot());
    if (e->state != US_SAVE_SLOT_EMPTY) {
        us_ui_prims_art(l, (uint32_t)pn, p->x, p->y, US_UI_FULL);
        panel(l, p->x, p->y, e);
    }
    hints(l, p->x + (int32_t)US_BUDGET_UI_SAVE_HINT_DX, p->y + (int32_t)US_BUDGET_UI_SAVE_HINT_DY);
}
