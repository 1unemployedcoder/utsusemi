// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// ui's draw in the window band (render.md section 3.3 pass 10, section 10's premultiplied colour): the frame's
// primitives in order, a fill as premultiplied colour over the frame with the blend every draw of the band uses
// (ONE as the fixed colour 0x00FFFFFF, ONE_MINUS_SRC_ALPHA; ruling LR-21), so a translucent panel darkens the scene
// under it by its alpha and adds its own colour; a glyph run (a choice's option, a backlog entry's rows, an interface
// text, digits) gathered into ui's run buffer and drawn by text's glyph draw (us_text_draw_glyphs: its palette runs
// in gpu's batch, ruling LR-24), which leaves gpu's base state, so the next fill sets the blend again.

#include "base/us_assert.h"
#include "ui/ui_int.h"

// Premultiplied colour over the frame: the source term is the fill's colour as it is, the destination's scaled by
// one less the fill's alpha (the GE's product of a byte with the fixed colour 0xFF is the byte: gpu.h).
static const us_gpu_blend_t k_over = {
    .op = US_GPU_BLEND_ADD, .src = US_GPU_FACTOR_FIX, .dst = US_GPU_FACTOR_ONE_MINUS_SRC_ALPHA, .src_fix = 0x00FFFFFFu};

uint32_t us_ui_scale(uint32_t abgr, uint32_t opacity) {
    if (opacity >= US_UI_FULL) {
        return abgr;
    }
    uint32_t out = 0;
    for (uint32_t ch = 0; ch < 4u; ch++) {
        const uint32_t v = (abgr >> (8u * ch)) & 0xFFu;
        out |= (v * opacity / US_UI_FULL) << (8u * ch);
    }
    return out;
}

void us_ui_prims_fill(us_ui_prims_t *l, us_gpu_rect_t r, uint32_t abgr) {
    if (r.x1 <= r.x0 || r.y1 <= r.y0 || abgr == 0u) {
        return;
    }
    US_ASSERT(l->n < US_UI_PRIMS);
    l->p[l->n++] = (us_ui_prim_t){.kind = US_UI_PRIM_FILL, .r = r, .abgr = abgr};
}

us_ui_prim_t *us_ui_prims_run(us_ui_prims_t *l, us_ui_prim_kind_t kind, uint32_t index, int32_t x, int32_t y,
                              uint32_t opacity) {
    US_ASSERT(kind != US_UI_PRIM_FILL && kind != US_UI_PRIM_HEX && kind != US_UI_PRIM_ART && l->n < US_UI_PRIMS);
    us_ui_prim_t *p = &l->p[l->n++];
    *p = (us_ui_prim_t){.kind = kind, .x = x, .y = y, .index = index, .opacity = opacity};
    return p;
}

void us_ui_prims_run_in(us_ui_prims_t *l, us_ui_prim_kind_t kind, uint32_t index, uint64_t value, int32_t x, int32_t y,
                        uint32_t colour, uint32_t shadow) {
    US_ASSERT(kind == US_UI_PRIM_TEXT || kind == US_UI_PRIM_DATE);
    us_ui_prim_t *p = us_ui_prims_run(l, kind, index, x, y, US_UI_FULL);
    p->value = value;
    p->coloured = true;
    p->colour = colour;
    p->shadow = shadow;
}

void us_ui_prims_thumb(us_ui_prims_t *l, us_gpu_rect_t r) {
    US_ASSERT(l->n < US_UI_PRIMS);
    l->p[l->n++] = (us_ui_prim_t){.kind = US_UI_PRIM_THUMB, .r = r, .opacity = US_UI_FULL};
}

uint64_t us_ui_date_pack(uint32_t year, uint32_t month, uint32_t day, uint32_t hour, uint32_t minute, uint32_t second) {
    return (uint64_t)year << 40u | (uint64_t)month << 32u | (uint64_t)day << 24u | (uint64_t)hour << 16u |
           (uint64_t)minute << 8u | (uint64_t)second;
}

void us_ui_prims_art(us_ui_prims_t *l, uint32_t item, int32_t x, int32_t y, uint32_t opacity) {
    US_ASSERT(item < us_ui_menuart_count() && l->n < US_UI_PRIMS);
    l->p[l->n++] = (us_ui_prim_t){.kind = US_UI_PRIM_ART, .x = x, .y = y, .index = item, .opacity = opacity};
}

void us_ui_prims_art_part(us_ui_prims_t *l, uint32_t item, us_gpu_rect_t part, int32_t x, int32_t y, uint32_t opacity) {
    US_ASSERT(item < us_ui_menuart_count() && l->n < US_UI_PRIMS && part.x1 > part.x0 && part.y1 > part.y0);
    l->p[l->n++] = (us_ui_prim_t){.kind = US_UI_PRIM_ART, .r = part, .x = x, .y = y, .index = item, .opacity = opacity};
}

void us_ui_prims_hex(us_ui_prims_t *l, uint64_t value, uint32_t digits, int32_t x, int32_t y) {
    US_ASSERT(digits >= 1u && digits <= 16u && l->n < US_UI_PRIMS);
    l->p[l->n++] =
        (us_ui_prim_t){.kind = US_UI_PRIM_HEX, .x = x, .y = y, .index = digits, .opacity = US_UI_FULL, .value = value};
}

// The mark of the mode that runs in the reading's corner (runtime.ui.params.mode): Skip while skip mode runs, else
// Auto while auto mode is on, else none.
void us_ui_mode_prims(const us_ui_frame_t *f, us_ui_prims_t *l) {
    if (!f->session || (!f->skipping && !f->auto_mode)) {
        return;
    }
    const int32_t x = (int32_t)US_BUDGET_UI_MODE_X;
    const int32_t y = (int32_t)US_BUDGET_UI_MODE_Y;
    us_ui_prims_fill(l,
                     (us_gpu_rect_t){(int16_t)x, (int16_t)y, (int16_t)(x + (int32_t)US_BUDGET_UI_MODE_W),
                                     (int16_t)(y + (int32_t)US_BUDGET_UI_MODE_H)},
                     US_BUDGET_UI_MODE_COLOUR);
    (void)us_ui_prims_run(l, US_UI_PRIM_TEXT, f->skipping ? US_UI_TEXT_SKIP : US_UI_TEXT_AUTO,
                          x + (int32_t)US_BUDGET_UI_MODE_PAD_X, y + (int32_t)US_BUDGET_UI_MODE_PAD_Y,
                          US_BUDGET_UI_MODE_LEVEL);
}

// Draws picture prim `p` (art, a choice's option, the save screen's snapshot, the gallery's) at its opacity.
static void draw_picture(const us_ui_prim_t *p) {
    const uint32_t level = p->opacity * US_TEXT_OPAQUE / US_UI_FULL;
    if (p->kind == US_UI_PRIM_ART && p->r.x1 > p->r.x0) { // a part of its rectangle
        us_ui_menuart_draw_part(p->index, &p->r, p->x, p->y, level);
    } else if (p->kind == US_UI_PRIM_ART) {
        us_ui_menuart_draw(p->index, p->x, p->y, level);
    } else if (p->kind == US_UI_PRIM_THUMB) {
        us_ui_save_thumb_draw(&p->r, level);
    } else if (p->kind == US_UI_PRIM_GALLERY) {
        us_ui_gallery_draw(p, level);
    } else {
        us_ui_choice_draw_picture(us_ui_choice_state(), p->index, p->x, p->y, level);
    }
    us_gpu_modulate(0xFFFFFFFFu); // gpu's base modulation for the fills after it
}

void us_ui_emit(const us_ui_prims_t *l, const us_text_t *t, us_text_glyph_t *buf) {
    bool blending = false;
    for (uint32_t i = 0; i < l->n; i++) {
        const us_ui_prim_t *p = &l->p[i];
        if (p->kind == US_UI_PRIM_ART || p->kind == US_UI_PRIM_CHOICE || p->kind == US_UI_PRIM_THUMB ||
            p->kind == US_UI_PRIM_GALLERY) { // pictures
            if (!blending) {
                us_gpu_blend(&k_over);
                blending = true;
            }
            draw_picture(p);
            continue;
        }
        if (p->kind != US_UI_PRIM_FILL) {
            if (blending) { // text's draw sets its own state and leaves the base state
                us_gpu_blend(NULL);
                blending = false;
            }
            const uint32_t n = us_ui_gather(p, buf, US_UI_RECORDS);
            if (p->coloured) {
                us_text_draw_glyphs_in(t, buf, n, p->x, p->y, p->opacity, p->colour, p->shadow);
            } else {
                us_text_draw_glyphs(t, buf, n, p->x, p->y, p->opacity);
            }
            continue;
        }
        if (!blending) {
            us_gpu_blend(&k_over);
            blending = true;
        }
        us_gpu_fill(&p->r, p->abgr);
    }
    if (blending) {
        us_gpu_blend(NULL);
    }
}
