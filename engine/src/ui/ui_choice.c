// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The choice overlay and MENU's screen (ADR-0068, ui.md sections 2 and 3, text.md section 2's choice window): CHOICE's
// options as text buttons in the body font over a shared button frame, a list of ui_list.c over the scene, the
// selection moved by the D-pad (wrapping round) and picked with Confirm. Each option's text is its page, laid out by
// the converter in the choice window's text area (runtime.text.params.window.choice); ui copies its records at the
// CHOICE's start (the block stays only while the CHOICE runs, and the overlay outlives it by its fade out) and places
// that area inside its button. The overlay is the original's options window: it fades in over play's options fade
// from play's time, its options take input from play's first poll (the procedure's end), and after the answer it
// fades out from the close's hold and lead, then closes (bytecode CHOICE's doc; a provisional look: the frames and
// texts fade together). MENU's buttons are a list of the same buttons, their labels the definition's interface texts,
// a button whose enabling flag is clear dimmed and passed over; Cancel answers back.

#include "base/us_assert.h"
#include "gen/us_vram.h"
#include "ui/ui_int.h"

// Whether page `page` of block `b` is a choice option; its record in *p.
static bool option_page(const us_text_block_t *b, uint32_t page, us_text_page_t *p) {
    if (page >= b->page_count) {
        return false;
    }
    us_text_page_read(b->pages + (size_t)page * sizeof(us_text_page_t), p);
    return p->style == US_UI_STYLE_CHOICE;
}

us_err_t us_ui_choice_start(us_ui_choice_t *c, const us_text_t *t, const us_text_block_t *b, const uint32_t *pages,
                            uint32_t count, uint64_t in_us, uint32_t fade_us, uint32_t out_us) {
    us_text_glyph_t *rec = c->rec;
    *c = (us_ui_choice_t){.rec = rec, .answer = US_UI_NO_ANSWER};
    if (count == 0u || count > US_UI_ITEMS) {
        return US_E_VM_BAD_OP;
    }
    uint32_t used = 0;
    for (uint32_t i = 0; i < count; i++) {
        us_text_page_t p;
        if (!option_page(b, pages[i], &p) || used + p.glyphs > US_UI_RECORDS) {
            return US_E_VM_BAD_OP;
        }
        const us_err_t err = us_text_records(t, b, p.first_glyph, p.glyphs, rec + used);
        if (err != US_OK) {
            return err;
        }
        c->first[i] = used;
        c->glyphs[i] = p.glyphs;
        used += p.glyphs;
    }
    us_ui_list_start(&c->list, count, NULL);
    c->count = count;
    c->in_us = in_us;
    c->fade_us = fade_us;
    c->out_us = out_us;
    return US_OK;
}

void us_ui_choice_input(us_ui_choice_t *c, const us_ui_keys_t *k) {
    US_ASSERT(c->count > 0u);
    if (!c->up || c->closing || c->answer != US_UI_NO_ANSWER || c->pending) {
        return; // a choice not shown yet (its pictures on their way) takes nothing
    }
    us_ui_list_input(&c->list, k, c->art ? c->shown : NULL); // the pictures: only those on the screen
    if ((k->pressed & US_PAD_CONFIRM) != 0u) {
        c->answer = (int32_t)c->list.selected;
    }
}

int32_t us_ui_choice_poll(us_ui_choice_t *c, uint64_t now_us) {
    if (c->count == 0u || c->closing) {
        return US_UI_NO_ANSWER;
    }
    c->up = true;
    const int32_t answer = c->answer;
    if (answer != US_UI_NO_ANSWER) {
        c->answer = US_UI_NO_ANSWER;
        c->closing = true;
        c->out_at = now_us + c->out_us;
    }
    return answer;
}

uint32_t us_ui_choice_level(us_ui_choice_t *c, uint64_t now_us) {
    if (c->count == 0u) {
        return 0;
    }
    const uint64_t fade = c->fade_us;
    if (c->closing) {
        if (now_us < c->out_at) {
            return US_UI_FULL;
        }
        const uint64_t el = now_us - c->out_at;
        if (el >= fade) {
            c->count = 0; // the fade out has run: the options window is deleted
            return 0;
        }
        return (uint32_t)(US_UI_FULL - el * US_UI_FULL / fade);
    }
    if (now_us < c->in_us) {
        return 0;
    }
    const uint64_t el = now_us - c->in_us;
    return el >= fade ? US_UI_FULL : (uint32_t)(el * US_UI_FULL / fade);
}

void us_ui_choice_set_pictures(us_ui_choice_t *c, const uint32_t *pictures, const uint32_t *places, uint32_t count) {
    US_ASSERT(count <= US_UI_ITEMS);
    c->texts = false;
    for (uint32_t k = 0; k < count; k++) {
        c->picture[k] = pictures[k];
        c->place[k] = places[k];
        c->pic[k] = NULL;
        // an option with no picture, or one the cache refuses: all the options are their texts
        c->texts = c->texts || pictures[k] == 0u || us_cache_preload(pictures[k], 0u, true) != US_OK;
    }
    c->art = false;
    c->pending = !c->texts; // shown from ui's frame once all are resident (us_ui_choice_art)
}

// A place's halves (CHOICE_PICTURE place: x low, y high, each signed).
static int32_t place_x(uint32_t place) {
    return (int32_t)(int16_t)(uint16_t)(place & 0xFFFFu);
}

static int32_t place_y(uint32_t place) {
    return (int32_t)(int16_t)(uint16_t)(place >> 16u);
}

// Whether option k's resident picture (one of its three states) lies wholly on the screen at its place.
static bool on_screen(const us_ui_choice_t *c, uint32_t k) {
    const us_asset_picture_t *h = &c->pic[k]->head;
    const int32_t x = place_x(c->place[k]);
    const int32_t y = place_y(c->place[k]);
    return x >= 0 && y >= 0 && x + (int32_t)(h->full_w / 3u) <= (int32_t)US_VRAM_SCREEN_W &&
           y + (int32_t)h->full_h <= (int32_t)US_VRAM_SCREEN_H;
}

void us_ui_choice_art(us_ui_choice_t *c) {
    bool all = c->count > 0u && c->picture[0] != 0u; // the options have pictures (set_pictures) unless texts
    for (uint32_t k = 0; k < c->count && all && !c->texts; k++) {
        const us_cache_pic_t *pic = NULL;
        c->pic[k] = NULL;
        if (us_cache_held(c->picture[k], &pic) != US_CACHE_RESIDENT) {
            c->texts = us_cache_preload(c->picture[k], 0u, true) != US_OK;
            c->pending = true;
            continue;
        }
        if (us_cache_need(c->picture[k], &pic) != US_OK || pic == NULL || pic->head.format != 0u ||
            pic->head.frames != 1u || pic->head.full_w < 3u || pic->head.stored_scale != (1u << 16u)) {
            c->texts = true; // a picture the cache refuses or not the copy's three states at the canvas's scale
            continue;
        }
        c->pic[k] = pic;
    }
    bool resident = all && !c->texts;
    for (uint32_t k = 0; k < c->count && resident; k++) {
        resident = c->pic[k] != NULL;
    }
    c->art = resident;
    c->pending = all && !c->texts && !resident;
    if (resident) { // the options the screen shows whole; the cursor moves off one it does not
        for (uint32_t k = 0; k < c->count; k++) {
            c->shown[k] = on_screen(c, k);
        }
        if (!c->shown[c->list.selected]) {
            us_ui_list_start(&c->list, c->count, c->shown);
        }
    }
}

void us_ui_choice_draw_picture(const us_ui_choice_t *c, uint32_t option, int32_t x, int32_t y, uint32_t level) {
    US_ASSERT(option < c->count);
    const us_cache_pic_t *pic = c->pic[option];
    if (pic == NULL || level == 0u) {
        return;
    }
    const int32_t w = (int32_t)(pic->head.full_w / 3u); // the states side by side: as shown, under the cursor, pressed
    const int32_t state = option == c->list.selected ? 1 : 0;
    us_ui_picture_rect(pic, state * w, 0, w, (int32_t)pic->head.full_h, x, y, level);
}

void us_ui_choice_prims(const us_ui_choice_t *c, uint32_t opacity, us_ui_prims_t *l) {
    if (c->count == 0u || opacity == 0u) {
        return;
    }
    if (c->art) { // the copy's pictures at their places (ruling LR-261), the PSP's buttons below
        // each at the place it is given: the converter moved the choice's options together into the screen (ui.md
        // section 3, cli.placement.choice_places), and a choice whose options do not fit it fails the conversion
        for (uint32_t k = 0; k < c->count; k++) {
            US_ASSERT(l->n < US_UI_PRIMS);
            l->p[l->n++] = (us_ui_prim_t){.kind = US_UI_PRIM_CHOICE,
                                          .x = place_x(c->place[k]),
                                          .y = place_y(c->place[k]),
                                          .index = k,
                                          .opacity = opacity};
        }
        (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, US_UI_TEXT_HINT_CHOICE + (us_ui_cross() ? 1u : 0u),
                              US_BUDGET_UI_ART_HINT_X, US_BUDGET_UI_ART_HINT_Y, opacity);
        return;
    }
    if (c->pending) {
        return; // pictures on their way: nothing until they are resident
    }
    const uint32_t shown = us_ui_list_shown(&c->list);
    for (uint32_t i = 0; i < shown; i++) {
        int32_t x = 0;
        int32_t y = 0;
        us_ui_list_frame(&c->list, i, opacity, l, &x, &y);
        (void)us_ui_prims_run(l, US_UI_PRIM_OPTION, c->list.first + i, x, y, opacity);
    }
}

// ---- MENU's screen -------------------------------------------------------------------------------------------------

us_err_t us_ui_script_start(us_ui_script_t *m, const uint8_t *menu, uint32_t bytes, const bool *offered) {
    *m = (us_ui_script_t){.answer = US_UI_NO_ANSWER};
    if (bytes < sizeof(us_asset_menu_t)) {
        return US_E_PACK_ASSET;
    }
    us_asset_menu_t h;
    us_asset_menu_read(menu, &h);
    const uint64_t end = sizeof(us_asset_menu_t) + (uint64_t)h.buttons * sizeof(us_asset_menu_item_t);
    if (h.buttons == 0u || h.buttons > US_UI_ITEMS || end > bytes) {
        return US_E_PACK_ASSET;
    }
    for (uint32_t i = 0; i < h.buttons; i++) {
        us_asset_menu_item_t it;
        us_asset_menu_item_read(menu + sizeof(us_asset_menu_t) + (size_t)i * sizeof(us_asset_menu_item_t), &it);
        m->label[i] = it.label;
        m->enabled[i] = offered[i];
    }
    m->count = h.buttons;
    us_ui_list_start(&m->list, m->count, m->enabled);
    return US_OK;
}

void us_ui_script_input(us_ui_script_t *m, const us_ui_keys_t *k) {
    US_ASSERT(m->count > 0u);
    if (!m->up || m->answer != US_UI_NO_ANSWER) {
        return;
    }
    us_ui_list_input(&m->list, k, m->enabled);
    if ((k->pressed & US_PAD_CANCEL) != 0u) {
        m->answer = -1;
    } else if ((k->pressed & US_PAD_CONFIRM) != 0u && m->enabled[m->list.selected]) {
        m->answer = (int32_t)m->list.selected;
    }
}

int32_t us_ui_script_poll(us_ui_script_t *m) {
    if (m->count == 0u) {
        return US_UI_NO_ANSWER;
    }
    m->up = true;
    const int32_t answer = m->answer;
    if (answer != US_UI_NO_ANSWER) {
        m->count = 0;
    }
    return answer;
}

void us_ui_script_prims(const us_ui_script_t *m, us_ui_prims_t *l) {
    if (m->count == 0u) {
        return;
    }
    const uint32_t shown = us_ui_list_shown(&m->list);
    for (uint32_t i = 0; i < shown; i++) {
        const uint32_t item = m->list.first + i;
        int32_t x = 0;
        int32_t y = 0;
        us_ui_list_frame(&m->list, i, US_UI_FULL, l, &x, &y);
        const uint32_t level = m->enabled[item] ? US_UI_FULL : US_BUDGET_UI_MENU_DISABLED_LEVEL;
        (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, m->label[item], x, y, level);
    }
}
