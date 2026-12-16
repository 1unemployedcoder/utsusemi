// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The window's text as GE sprites (text.md sections 4-5, render.md section 3.3 pass 10; ADR-0047): one sprite per
// glyph at whole pixels, the baked soft shadows first and the glyphs over them, each pass the name plate's records then
// the page's in record order; a sprite's level is the window's opacity times a running form feed's times the glyph's
// own fade-in, as the MSG's last poll left it (the typing primitive draws a fade's intermediate level once per poll).
// The draw (render's text hook) emits them in palette runs (ruling LR-24): the sprites of one palette in record order
// are one colour over the frame, and premultiplied "over" of one colour commutes (the result is the colour at
// 1 - prod(1 - a_i) over the frame times prod(1 - a_i), whatever the order), so a run's sprites go into one batch of
// gpu's grouped by atlas page, and the sprites of a page at the run's level are one draw call: a page's draw costs
// about its sprites' vertices in the display list whatever the atlas layout. The palettes are written once a list.
// Records outside the window's page (ui's choice options, backlog entries and texts; ruling LR-28) are a frame over
// the caller's records at an opacity, without typing, form feed or name plate, drawn by the same emission. Under the
// window's text lies its panel (ruling LR-126): the copy's own frame or backdrop relaid for the screen where ui set one
// (us_text_set_panel, ui.md section 2), else a fill, at the player's transparency setting's level, the original's
// option for its window's frame, and the window's opacity.

#include "base/us_assert.h"
#include "gen/us_vram.h"
#include "text/text_int.h"

// The two runs of a frame and the two passes.
enum { RUN_PLATE = 0, RUN_PAGE = 1, PASS_SHADOW = 0, PASS_GLYPH = 1, PASS_DONE = 2 };

#define FULL ((uint64_t)US_SCENE_LEVEL_FULL)

// The palettes a frame's sprites take (us_text_clut): the shadow's, then one per colour of the window styles' palette.
#define CLUTS (US_TEXT_CLUT_COLOUR + US_BUDGET_TEXT_COLOURS_COUNT)
// An atlas page's width and height as the GE's powers of two (formats.toml meta.page_t4).
#define PAGE_LOG2_W 9u
#define PAGE_LOG2_H 8u
_Static_assert((1u << PAGE_LOG2_W) == US_FORMATS_META_PAGE_T4_WIDTH_PX, "an atlas page's width");
_Static_assert((1u << PAGE_LOG2_H) == US_FORMATS_META_PAGE_T4_HEIGHT_PX, "an atlas page's height");
_Static_assert(US_TEXT_LEVELS == US_GPU_CLUT_ENTRIES_T4, "a glyph palette indexes the T4 texel's levels");
// The vertex colour of a level in all four channels (0xFFFFFFFF at US_TEXT_OPAQUE: gpu's base state).
#define GREY4 0x01010101u
// A palette or page no sprite has taken yet.
#define NONE UINT32_MAX

// Premultiplied colour over the frame: ONE as the fixed colour 0x00FFFFFF (the GE's product of a byte with it is the
// byte: gpu.h us_gpu_blend_t) and ONE_MINUS_SRC_ALPHA (ruling LR-21).
static const us_gpu_blend_t k_over = {
    .op = US_GPU_BLEND_ADD, .src = US_GPU_FACTOR_FIX, .dst = US_GPU_FACTOR_ONE_MINUS_SRC_ALPHA, .src_fix = 0x00FFFFFFu};

// The text area's top-left on the screen of the shown page's window style.
static void page_origin(uint32_t style, int32_t *x, int32_t *y) {
    const bool nvl = style == US_TEXT_STYLE_NVL;
    *x = (int32_t)(nvl ? US_BUDGET_TEXT_WINDOW_NVL_TEXT_X : US_BUDGET_TEXT_WINDOW_ADV_TEXT_X);
    *y = (int32_t)(nvl ? US_BUDGET_TEXT_WINDOW_NVL_TEXT_Y : US_BUDGET_TEXT_WINDOW_ADV_TEXT_Y);
}

// The level of a running form feed at `now_us` (FULL without one, 0 once it has run its time).
static uint32_t feed_level(const us_text_t *t, uint64_t now_us) {
    if (t->feeding == 0u) {
        return (uint32_t)FULL;
    }
    const uint64_t el = now_us > t->feed_start_us ? now_us - t->feed_start_us : 0u;
    return el >= t->feed_us ? 0u : (uint32_t)(FULL - el * FULL / t->feed_us);
}

// The node and the base glyph's node at record `k` of the MSG being typed (the nodes of its records before `k`).
static void nodes_at(const us_text_t *t, uint32_t k, uint32_t *node, uint32_t *base) {
    *node = 0;
    *base = 0;
    const us_text_typing_t *ty = &t->typing;
    if (ty->state == US_TEXT_TYPING_NONE) {
        return;
    }
    for (uint32_t i = ty->first; i < k && i < ty->end; i++) {
        *node += us_text_spaces(&t->shown[i]);
        if (!us_text_ruby(&t->shown[i])) {
            *base = *node;
            *node += 1u;
        }
    }
}

void us_text_window_transparency(us_text_t *t, uint32_t v) {
    US_ASSERT(v < US_BUDGET_TEXT_WINDOW_TRANSPARENCY_STEPS);
    t->transparency = (uint8_t)v;
}

// A panel picture's tiles: the block of tile (tx, ty) holds the payload of the stored pixels from (tx, ty) payloads
// in, inside a gutter (formats.toml meta.tile_8888), one block of 8888 texels each.
#define TILE_PX      US_FORMATS_META_TILE_8888_BLOCK_PX
#define TILE_GUTTER  US_FORMATS_META_TILE_8888_GUTTER_PX
#define TILE_PAYLOAD US_FORMATS_META_TILE_8888_PAYLOAD_PX
#define TILE_LOG2    7u
#define TILE_BYTES   (TILE_PX * TILE_PX * 4u)
_Static_assert((1u << TILE_LOG2) == TILE_PX, "a tile's side as the GE's power of two");

void us_text_set_panel(us_text_t *t, uint32_t style, const us_text_panel_t *p) {
    US_ASSERT(style < US_TEXT_PANELS);
    if (p == NULL) {
        t->panels = (uint8_t)(t->panels & ~(1u << style));
        return;
    }
    US_ASSERT(p->buf != NULL && p->w != 0u && p->h != 0u);
    US_ASSERT((uint32_t)p->tiles_x * TILE_PAYLOAD >= p->w && (uint32_t)p->tiles_y * TILE_PAYLOAD >= p->h);
    US_ASSERT(p->tile_offset % 16u == 0u &&
              p->tile_offset + (uint64_t)p->tiles_x * p->tiles_y * (uint64_t)(TILE_BYTES) <= (uint64_t)p->buf->bytes);
    t->panel[style] = *p;
    t->panels = (uint8_t)(t->panels | (1u << style));
}

// Draws panel picture `p` with its top-left at the frame's panel, every channel at `level`: a sprite per tile, its
// payload 1:1.
static void draw_picture(const us_text_panel_t *p, const us_gpu_rect_t *at, uint32_t level) {
    us_gpu_modulate(level * GREY4);
    for (uint32_t ty = 0; ty < p->tiles_y; ty++) {
        for (uint32_t tx = 0; tx < p->tiles_x; tx++) {
            const uint32_t x0 = tx * TILE_PAYLOAD;
            const uint32_t y0 = ty * TILE_PAYLOAD;
            const uint32_t w = p->w - x0 < TILE_PAYLOAD ? p->w - x0 : TILE_PAYLOAD;
            const uint32_t h = p->h - y0 < TILE_PAYLOAD ? p->h - y0 : TILE_PAYLOAD;
            const us_gpu_tex_t tex = {.ram = p->buf,
                                      .offset = p->tile_offset + (ty * p->tiles_x + tx) * TILE_BYTES,
                                      .stride_px = TILE_PX,
                                      .log2_w = TILE_LOG2,
                                      .log2_h = TILE_LOG2,
                                      .format = US_GPU_FORMAT_8888,
                                      .swizzled = true,
                                      .linear = false};
            us_gpu_tex_bind(&tex, US_GPU_ORIGIN_RAM);
            const us_gpu_rect_t r = {(int16_t)(at->x0 + (int32_t)x0), (int16_t)(at->y0 + (int32_t)y0),
                                     (int16_t)(at->x0 + (int32_t)(x0 + w)), (int16_t)(at->y0 + (int32_t)(y0 + h))};
            const us_gpu_rect_t uv = {(int16_t)TILE_GUTTER, (int16_t)TILE_GUTTER, (int16_t)(TILE_GUTTER + w),
                                      (int16_t)(TILE_GUTTER + h)};
            us_gpu_sprite(&r, &uv);
        }
    }
}

// The window's panel at window opacity `opacity` (0 ... FULL), moved by the shake (sx, sy), into `f`: its rectangle by
// the band's style (both panels span the screen's width, at its bottom) and its colour at the setting's level times
// the opacity (us_text_frame).
_Static_assert(US_BUDGET_TEXT_WINDOW_ADV_PANEL_W == US_VRAM_SCREEN_W &&
                   US_BUDGET_TEXT_WINDOW_NVL_PANEL_W == US_VRAM_SCREEN_W &&
                   US_BUDGET_TEXT_WINDOW_ADV_PANEL_H <= US_VRAM_SCREEN_H &&
                   US_BUDGET_TEXT_WINDOW_NVL_PANEL_H <= US_VRAM_SCREEN_H,
               "the window's panels span the screen's width at its bottom");
static void panel(const us_text_t *t, const us_scene_t *s, uint32_t opacity, int32_t sx, int32_t sy,
                  us_text_frame_t *f) {
    const uint64_t last = US_BUDGET_TEXT_WINDOW_TRANSPARENCY_STEPS - 1u;
    const uint64_t level = (last - t->transparency) * FULL / last; // the original's frame level of the setting
    const bool nvl = s->window.style == US_TEXT_STYLE_NVL;
    const uint32_t style = nvl ? (uint32_t)US_TEXT_STYLE_NVL : (uint32_t)US_TEXT_STYLE_ADV;
    if ((t->panels & (1u << style)) != 0u) { // the copy's own art: its picture at its place, at the level
        const us_text_panel_t *p = &t->panel[style];
        f->picture = p;
        f->picture_level = (uint32_t)(level * opacity * US_TEXT_OPAQUE / (FULL * FULL));
        f->panel = (us_gpu_rect_t){(int16_t)(p->x + sx), (int16_t)(p->y + sy), (int16_t)(p->x + sx + (int32_t)p->w),
                                   (int16_t)(p->y + sy + (int32_t)p->h)};
        return;
    }
    const int32_t h = (int32_t)(nvl ? US_BUDGET_TEXT_WINDOW_NVL_PANEL_H : US_BUDGET_TEXT_WINDOW_ADV_PANEL_H);
    const int32_t w = (int32_t)US_BUDGET_TEXT_WINDOW_ADV_PANEL_W;
    const int32_t y = (int32_t)US_VRAM_SCREEN_H - h + sy;
    f->panel = (us_gpu_rect_t){(int16_t)sx, (int16_t)y, (int16_t)(sx + w), (int16_t)(y + h)};
    uint32_t abgr = 0;
    for (uint32_t ch = 0; ch < 4u; ch++) {
        const uint64_t v = ((uint64_t)US_BUDGET_TEXT_WINDOW_PANEL_COLOUR >> (8u * ch)) & 0xFFu;
        abgr |= (uint32_t)(v * level * opacity / (FULL * FULL)) << (8u * ch);
    }
    f->panel_abgr = abgr;
}

bool us_text_still(const us_text_t *t, uint64_t now_us) {
    const us_text_typing_t *ty = &t->typing;
    const bool typed = ty->state == US_TEXT_TYPING_NONE || ty->count >= ty->last; // typed_level's FULL for every record
    const bool fed = t->feeding == 0u || now_us >= t->feed_start_us + t->feed_us; // feed_of's level no longer moves
    return typed && fed;
}

void us_text_frame(const us_text_t *t, const us_scene_t *s, uint64_t now_us, us_text_frame_t *f) {
    *f = (us_text_frame_t){.pass = PASS_DONE};
    int32_t sx = 0;
    int32_t sy = 0;
    const uint32_t opacity = us_scene_window_view(s, &sx, &sy);
    if (opacity != 0u) {
        panel(t, s, opacity, sx, sy, f);
    }
    if (t->has_page == 0u || opacity == 0u) {
        return;
    }
    f->opacity = opacity;
    f->feed = feed_level(t, now_us);
    const bool gone = t->feeding != 0u && f->feed == 0u; // a form feed that has run its time
    uint32_t lower = t->hidden;
    if (gone && t->feed_below > lower) {
        lower = t->feed_below;
    }
    page_origin(t->shown_style, &f->x[RUN_PAGE], &f->y[RUN_PAGE]);
    f->x[RUN_PLATE] = (int32_t)US_BUDGET_TEXT_WINDOW_NAMEPLATE_TEXT_X;
    f->y[RUN_PLATE] = (int32_t)US_BUDGET_TEXT_WINDOW_NAMEPLATE_TEXT_Y;
    for (uint32_t r = 0; r < 2u; r++) {
        f->x[r] += sx;
        f->y[r] += sy;
    }
    f->from[RUN_PAGE] = lower;
    f->to[RUN_PAGE] = t->revealed;
    const bool plate = t->plate_on != 0u && t->shown_style == US_TEXT_STYLE_ADV && !gone;
    f->from[RUN_PLATE] = t->shown_glyphs;
    f->to[RUN_PLATE] = t->shown_glyphs + (plate ? t->shown_plate : 0u);
    nodes_at(t, lower, &f->start_node, &f->start_base);
    f->rec = t->shown;
    f->typed = 1;
    f->pass = PASS_SHADOW;
    f->run = RUN_PLATE;
    f->index = f->from[RUN_PLATE];
}

void us_text_glyphs_frame(const us_text_t *t, const us_text_glyph_t *g, uint32_t count, int32_t x, int32_t y,
                          uint32_t opacity, us_text_frame_t *f) {
    (void)t;
    *f = (us_text_frame_t){.pass = PASS_DONE};
    if (count == 0u || opacity == 0u) {
        return;
    }
    f->rec = g;
    f->opacity = opacity < FULL ? opacity : (uint32_t)FULL;
    f->feed = (uint32_t)FULL; // no form feed: feed_of gives every record the full level
    f->x[RUN_PAGE] = x;
    f->y[RUN_PAGE] = y;
    f->to[RUN_PAGE] = count; // the plate's run stays empty
    f->pass = PASS_SHADOW;
    f->run = RUN_PLATE;
}

// The fade-in level (0 ... FULL) of page record `k` of the MSG being typed, whose node the frame counts (a frame of
// records outside the window's page types nothing).
static uint64_t typed_level(const us_text_t *t, us_text_frame_t *f, uint32_t k) {
    const us_text_typing_t *ty = &t->typing;
    if (f->typed == 0u || ty->state == US_TEXT_TYPING_NONE || k < ty->first || k >= ty->end) {
        return FULL;
    }
    const us_text_glyph_t *g = &f->rec[k];
    f->node += us_text_spaces(g);
    uint32_t node = f->base_node;
    if (!us_text_ruby(g)) {
        node = f->node;
        f->base_node = node;
        f->node += 1u;
    }
    if (ty->count >= ty->last) {
        return FULL;
    }
    const uint64_t delay = (uint64_t)node * ty->interval;
    const uint64_t steps = ty->count > delay ? ty->count - delay : 0u;
    return steps >= ty->fade ? FULL : steps * FULL / ty->fade;
}

// The form feed's level (0 ... FULL) on record `k` of run `run`: a running feed fades the plate and the records below
// feed_below.
static uint64_t feed_of(const us_text_t *t, const us_text_frame_t *f, uint32_t run, uint32_t k) {
    return t->feeding != 0u && (run == RUN_PLATE || k < t->feed_below) ? f->feed : FULL;
}

// The level (0 ... US_TEXT_OPAQUE) of a sprite under `feed` faded in to `typed` (both 0 ... FULL).
static uint32_t level_at(const us_text_frame_t *f, uint64_t feed, uint64_t typed) {
    return (uint32_t)((uint64_t)US_TEXT_OPAQUE * f->opacity * feed * typed / (FULL * FULL * FULL));
}

// The level (0 ... US_TEXT_OPAQUE) of record `k` of the frame's current run.
static uint32_t level_of(const us_text_t *t, us_text_frame_t *f, uint32_t k) {
    const uint64_t typed = f->run == RUN_PAGE ? typed_level(t, f, k) : FULL;
    return level_at(f, feed_of(t, f, f->run, k), typed);
}

// Moves the frame to the next run, or to the next pass after the page run.
static void next_run(us_text_frame_t *f) {
    if (f->run == RUN_PLATE) {
        f->run = RUN_PAGE;
        f->node = f->start_node;
        f->base_node = f->start_base;
    } else {
        f->run = RUN_PLATE;
        f->pass++;
    }
    f->index = f->from[f->run];
}

bool us_text_sprite_next(const us_text_t *t, us_text_frame_t *f, us_text_sprite_t *out) {
    while (f->pass < PASS_DONE) {
        if (f->index >= f->to[f->run]) {
            next_run(f);
            continue;
        }
        const uint32_t k = f->index++;
        const us_text_glyph_t *g = &f->rec[k];
        const uint32_t level = level_of(t, f, k);
        const us_font_glyph_t fg = us_text_font_glyph(t, g->glyph);
        const bool shadow = f->pass == PASS_SHADOW;
        const uint32_t w = shadow ? fg.shadow_w : fg.w;
        const uint32_t h = shadow ? fg.shadow_h : fg.h;
        if (level == 0u || w == 0u || h == 0u) {
            continue;
        }
        const int32_t x = f->x[f->run] + (int32_t)g->x + (shadow ? fg.shadow_dx : fg.dx);
        const int32_t y = f->y[f->run] + (int32_t)g->y + (shadow ? fg.shadow_dy : fg.dy);
        const int32_t u = shadow ? fg.shadow_x : fg.x;
        const int32_t v = shadow ? fg.shadow_y : fg.y;
        out->r = (us_gpu_rect_t){(int16_t)x, (int16_t)y, (int16_t)(x + (int32_t)w), (int16_t)(y + (int32_t)h)};
        out->uv = (us_gpu_rect_t){(int16_t)u, (int16_t)v, (int16_t)(u + (int32_t)w), (int16_t)(v + (int32_t)h)};
        out->page = shadow ? fg.shadow_page : fg.page;
        out->clut = shadow ? US_TEXT_CLUT_SHADOW : US_TEXT_CLUT_COLOUR + g->color;
        out->level = level;
        return true;
    }
    return false;
}

// Binds atlas page `page` for the sprites that follow: its swizzled T4 texels in the atlas region (RAM the card's
// reads left coherent), sampled nearest, as every glyph is drawn 1:1 at whole pixels.
static void bind_page(const us_text_t *t, uint32_t page) {
    uint32_t offset = 0;
    const us_dma_buf_t *buf = us_text_atlas(t, page, &offset);
    const us_gpu_tex_t tex = {.ram = buf,
                              .offset = offset,
                              .stride_px = US_FORMATS_META_PAGE_T4_WIDTH_PX,
                              .log2_w = PAGE_LOG2_W,
                              .log2_h = PAGE_LOG2_H,
                              .format = US_GPU_FORMAT_T4,
                              .swizzled = true,
                              .linear = false};
    us_gpu_tex_bind(&tex, US_GPU_ORIGIN_RAM);
}

// The GE state the draw has set: the palette loaded, the page bound, the modulation (NONE before the first).
typedef struct ge_t {
    uint32_t (*pal)[US_TEXT_LEVELS]; // the palettes in the list's memory
    uint32_t clut;
    uint32_t page;
    uint32_t level;
} ge_t;

// A place in the frame's walk: pass, run, record.
typedef struct place_t {
    uint32_t pass;
    uint32_t run;
    uint32_t index;
} place_t;

// One palette run being drawn: the sprites of one palette that follow each other in the walk, their slots in one
// batch grouped by atlas page. A page's sprites at the run's level fill its slots from the front and are drawn as one
// call at the run's end; a sprite at another level (a glyph mid-fade) takes a slot from the back and is drawn on its
// own at once.
typedef struct run_t {
    place_t end;                         // the walk's first record past the run
    uint32_t level;                      // the run's level: its first record's, faded in fully
    uint32_t first[US_TEXT_ATLAS_PAGES]; // a page's first slot
    uint32_t room[US_TEXT_ATLAS_PAGES];  // its slots: the run's records with a bitmap on that page
    uint32_t front[US_TEXT_ATLAS_PAGES]; // its slots written from the front
    uint32_t back[US_TEXT_ATLAS_PAGES];  // its slots written from the back
} run_t;

// Whether the sprite us_text_sprite_next gave last (its record is the one before the frame's index) lies before
// `end` in the walk's order (the passes, each the plate's run then the page's).
static bool before(const us_text_frame_t *f, const place_t *end) {
    if (f->pass != end->pass) {
        return f->pass < end->pass;
    }
    if (f->run != end->run) {
        return f->run < end->run;
    }
    return f->index - 1u < end->index;
}

// Counts the slots of the palette run that the sprite us_text_sprite_next gave last starts, of palette `clut`: from
// its record on in the walk's order, every record of the pass with a bitmap in that pass, by atlas page, up to the
// first record of another palette or the pass's end. A record that will draw nothing (not yet typed, or a level of
// zero) is counted too: its slot stays unwritten.
static void census(const us_text_t *t, const us_text_frame_t *f, uint32_t clut, run_t *r) {
    const bool shadow = f->pass == PASS_SHADOW;
    uint32_t run = f->run;
    uint32_t k = f->index - 1u;
    for (;;) {
        if (k >= f->to[run]) {
            if (run == RUN_PAGE) {
                r->end = (place_t){.pass = f->pass + 1u, .run = RUN_PLATE, .index = 0};
                return;
            }
            run = RUN_PAGE;
            k = f->from[RUN_PAGE];
            continue;
        }
        const us_text_glyph_t *g = &f->rec[k];
        if ((shadow ? US_TEXT_CLUT_SHADOW : US_TEXT_CLUT_COLOUR + g->color) != clut) {
            r->end = (place_t){.pass = f->pass, .run = run, .index = k};
            return;
        }
        const us_font_glyph_t fg = us_text_font_glyph(t, g->glyph);
        const bool ink = shadow ? fg.shadow_w != 0u && fg.shadow_h != 0u : fg.w != 0u && fg.h != 0u;
        if (ink) {
            r->room[shadow ? fg.shadow_page : fg.page]++;
        }
        k++;
    }
}

// Binds atlas page `page` and sets the modulation of `level` where the GE has others.
static void state(const us_text_t *t, ge_t *ge, uint32_t page, uint32_t level) {
    if (page != ge->page) {
        ge->page = page;
        bind_page(t, page);
    }
    if (level != ge->level) {
        ge->level = level;
        us_gpu_modulate(level * GREY4);
    }
}

// Draws the palette run that `sp` (the sprite us_text_sprite_next gave last) starts: its palette loaded, its sprites
// written into one batch by page, those at the run's level drawn as one call a page, the others on their own (the
// run's sprites commute). Leaves in *sp the first sprite of the next run; false when none is left.
static bool draw_run(const us_text_t *t, us_text_frame_t *f, us_text_sprite_t *sp, ge_t *ge) {
    const uint32_t clut = sp->clut;
    run_t r = {.level = level_at(f, feed_of(t, f, f->run, f->index - 1u), FULL)};
    census(t, f, clut, &r);
    const uint32_t pages = us_text_atlas_pages(t);
    uint32_t slots = 0;
    for (uint32_t p = 0; p < pages; p++) {
        r.first[p] = slots;
        slots += r.room[p];
    }
    const us_gpu_batch_t b = us_gpu_batch(slots);
    if (clut != ge->clut) {
        ge->clut = clut;
        us_gpu_clut(ge->pal[clut], US_GPU_CLUT_8888, US_GPU_CLUT_ENTRIES_T4, 0u);
    }
    bool more = true;
    while (more && before(f, &r.end)) {
        const uint32_t p = sp->page;
        US_ASSERT(r.front[p] + r.back[p] < r.room[p]);
        if (sp->level == r.level) {
            us_gpu_batch_set(&b, r.first[p] + r.front[p]++, &sp->r, &sp->uv);
        } else {
            const uint32_t slot = r.first[p] + r.room[p] - ++r.back[p];
            us_gpu_batch_set(&b, slot, &sp->r, &sp->uv);
            state(t, ge, p, sp->level);
            us_gpu_batch_draw(&b, slot, 1u);
        }
        more = us_text_sprite_next(t, f, sp);
    }
    // the page bound last first: one bind fewer
    const uint32_t start = ge->page < pages ? ge->page : 0u;
    for (uint32_t i = 0; i < pages; i++) {
        const uint32_t p = (start + i) % pages;
        if (r.front[p] != 0u) {
            state(t, ge, p, r.level);
            us_gpu_batch_draw(&b, r.first[p], r.front[p]);
        }
    }
    return more;
}

void us_text_draw(const us_text_t *t, us_text_frame_t *f) {
    us_text_sprite_t sp;
    const bool sprites = us_text_sprite_next(t, f, &sp);
    const bool picture = f->picture != NULL && f->picture_level != 0u;
    if (!sprites && f->panel_abgr == 0u && !picture) {
        return;
    }
    ge_t ge = {.pal = NULL, .clut = NONE, .page = NONE, .level = NONE};
    if (sprites) { // every palette once a list: a run's palette is then a load from memory the list already holds
        ge.pal = us_gpu_list_memory((uint32_t)(CLUTS * sizeof *ge.pal));
        for (uint32_t c = 0; c < CLUTS; c++) {
            us_text_clut(c, ge.pal[c]);
        }
        if (f->coloured != 0u) { // the caller's colours for every glyph (us_text_draw_glyphs_in)
            us_text_clut_colour(f->shadow, ge.pal[US_TEXT_CLUT_SHADOW]);
            for (uint32_t c = US_TEXT_CLUT_COLOUR; c < CLUTS; c++) {
                us_text_clut_colour(f->colour, ge.pal[c]);
            }
        } else if (f->typed != 0u && f->picture != NULL) { // the window's text over the copy's art: its colours
            us_text_clut_colour(f->picture->shadow, ge.pal[US_TEXT_CLUT_SHADOW]);
            us_text_clut_colour(f->picture->colour, ge.pal[US_TEXT_CLUT_COLOUR]);
        }
    }
    us_gpu_blend(&k_over);
    if (picture) { // the window's panel under its text: the copy's art, or the fill
        draw_picture(f->picture, &f->panel, f->picture_level);
    } else if (f->panel_abgr != 0u) {
        us_gpu_fill(&f->panel, f->panel_abgr);
    }
    while (sprites && draw_run(t, f, &sp, &ge)) {
    }
    us_gpu_blend(NULL);
    if (sprites || picture) {
        us_gpu_modulate(US_TEXT_OPAQUE * GREY4);
    }
}

void us_text_draw_glyphs(const us_text_t *t, const us_text_glyph_t *g, uint32_t count, int32_t x, int32_t y,
                         uint32_t opacity) {
    us_text_frame_t f;
    us_text_glyphs_frame(t, g, count, x, y, opacity, &f);
    us_text_draw(t, &f);
}

void us_text_draw_glyphs_in(const us_text_t *t, const us_text_glyph_t *g, uint32_t count, int32_t x, int32_t y,
                            uint32_t opacity, uint32_t colour, uint32_t shadow) {
    us_text_frame_t f;
    us_text_glyphs_frame(t, g, count, x, y, opacity, &f);
    f.coloured = 1u;
    f.colour = colour;
    f.shadow = shadow;
    us_text_draw(t, &f);
}

void us_text_draw_picture(const us_text_panel_t *p, int32_t x, int32_t y, uint32_t level) {
    US_ASSERT(p != NULL && p->buf != NULL && p->w != 0u && p->h != 0u && level <= US_TEXT_OPAQUE);
    US_ASSERT((uint32_t)p->tiles_x * TILE_PAYLOAD >= p->w && (uint32_t)p->tiles_y * TILE_PAYLOAD >= p->h);
    US_ASSERT(p->tile_offset % 16u == 0u &&
              p->tile_offset + (uint64_t)p->tiles_x * p->tiles_y * (uint64_t)(TILE_BYTES) <= (uint64_t)p->buf->bytes);
    if (level == 0u) {
        return;
    }
    const us_gpu_rect_t at = {(int16_t)x, (int16_t)y, (int16_t)(x + (int32_t)p->w), (int16_t)(y + (int32_t)p->h)};
    us_gpu_blend(&k_over);
    draw_picture(p, &at, level);
    us_gpu_blend(NULL);
    us_gpu_modulate(US_TEXT_OPAQUE * GREY4);
}
