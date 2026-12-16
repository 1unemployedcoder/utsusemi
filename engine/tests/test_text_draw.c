// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of text's glyph draw (C-TEST-1; text.md section 5, render.md section 3.3 pass 10) over gpu's host
// recorder: every sprite of the frame drawn once with its rectangles, palette, page and level, the palette runs in the
// walk's order and each run's sprites grouped by atlas page and level into one batch (ruling LR-24), the palettes
// once a list, the premultiplied blend, the base state after; and the display list's room for a page at the window's
// most records (runtime.text.params.page_glyphs_max) in the worst atlas layout, measured with the PSP's list bytes
// (gpu_port.h's sizes, which the PSP port asserts). Synthetic fonts and blocks only (us_test_text.h); the draw's pixels
// are the PPSSPP smoke's (tests/psp/text).

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "base/us_assert.h"
#include "gen/us_ops.h"
#include "gen/us_tests.h"
#include "gen/us_vram.h"
#include "gpu/gpu_port.h"
#include "gpu/host/gpu_host.h"
#include "sys/host/sys_host.h"
#include "us_test_text.h"

static const uint64_t MS = 1000; // a millisecond in the virtual clock's us

static block_src_t s_src;
static us_text_block_t s_b;
static uint8_t s_gpu_mem[US_BUDGET_GPU_BYTES] US_ALIGNED(64);

// The palettes the draw writes: the shadow's and colour 0's (the window styles' palette has one colour).
enum { CLUTS = US_TEXT_CLUT_COLOUR + US_BUDGET_TEXT_COLOURS_COUNT };
// The frame's sprites a walk holds (the small pages' frames).
enum { WANT_MAX = 64 };
// The window transparency setting that draws no panel (its last step).
enum { PANEL_NONE = US_BUDGET_TEXT_WINDOW_TRANSPARENCY_STEPS - 1u };

// Starts a list on the host GE, which starts once a process (gpu.c asserts it).
static void ge_start(void) {
    static bool started;
    if (!started) {
        us_sys_host_reset();
        us_gpu_host_reset();
        us_mem_arena_t a;
        us_mem_arena_init(&a, s_gpu_mem, (uint32_t)sizeof s_gpu_mem);
        US_TEST_CHECK(us_gpu_init(&a) == US_OK);
        started = true;
    }
    us_gpu_frame_begin();
}

// ---- the small page: every event against the frame's sprites -------------------------------------------------------

// The frame's sprites in the walk's order, each with its palette run (a new one where the palette changes) and whether
// an event drew it.
typedef struct want_t {
    us_text_sprite_t sp[WANT_MAX];
    uint32_t run[WANT_MAX];
    bool drawn[WANT_MAX];
    uint32_t count;
} want_t;

// What the recorder saw of one us_text_draw.
typedef struct ge_seen_t {
    uint32_t sprites; // sprite events
    uint32_t calls;   // draw calls (vertex arrays)
    uint32_t cluts;   // palette loads
    uint32_t binds;   // atlas pages bound
    uint32_t mods;    // modulation changes (the last one, back to the base state, included)
    uint32_t events;  // every event of the draw
    bool drawn;       // each sprite event a sprite of the frame not drawn before, with its palette, page and level
    bool ordered;     // no sprite drawn after a sprite of a later palette run
    bool blended;     // blending on at each sprite, with the premultiplied equation
    bool palettes;    // each load 16 entries of 8888 at shift 0
    bool restored;    // the base state after: no blend, no modulation
} ge_seen_t;

// The walk's state: the palette loaded, the page bound, the modulation, the blend on and its equation, the latest
// palette run drawn.
typedef struct ge_state_t {
    const void *clut;
    uint32_t page;
    uint32_t mod;
    bool blend;
    bool over;
    uint32_t run;
} ge_state_t;

// Whether the bound texture `e` is atlas page `page` as the GE must sample it.
static bool is_page(const us_gpu_host_event_t *e, uint32_t page) {
    uint32_t offset = 0;
    const us_dma_buf_t *buf = us_text_atlas(&s_text, page, &offset);
    const us_gpu_tex_t *x = &e->tex;
    return e->ptr == (const uint8_t *)buf->ptr + offset && x->ram == buf && x->offset == offset &&
           x->stride_px == US_FORMATS_META_PAGE_T4_WIDTH_PX && (1u << x->log2_w) == US_FORMATS_META_PAGE_T4_WIDTH_PX &&
           (1u << x->log2_h) == US_FORMATS_META_PAGE_T4_HEIGHT_PX && x->format == US_GPU_FORMAT_T4 && x->swizzled &&
           !x->linear;
}

// Whether the palette at `p` holds palette `clut`'s entries.
static bool is_clut(const void *p, uint32_t clut) {
    uint32_t want[US_TEXT_LEVELS];
    us_text_clut(clut, want);
    const uint32_t *got = p;
    bool same = true;
    for (uint32_t k = 0; k < US_TEXT_LEVELS; k++) {
        same = same && got[k] == want[k];
    }
    return same;
}

// Whether sprite event `e` draws `sp` with the palette, page and modulation the walk has seen.
static bool is_sprite(const us_gpu_host_event_t *e, const us_text_sprite_t *sp, const ge_state_t *st) {
    const us_gpu_quad_t q = e->q;
    const int32_t s = US_GPU_SUB;
    return q.x0 == sp->r.x0 * s && q.y0 == sp->r.y0 * s && q.x1 == sp->r.x1 * s && q.y1 == sp->r.y1 * s &&
           q.u0 == sp->uv.x0 * s && q.v0 == sp->uv.y0 * s && q.u1 == sp->uv.x1 * s && q.v1 == sp->uv.y1 * s &&
           st->clut != NULL && is_clut(st->clut, sp->clut) && st->page == sp->page &&
           st->mod == sp->level * 0x01010101u;
}

// Whether `b` is premultiplied colour over the frame: ONE (the fixed colour 0x00FFFFFF), ONE_MINUS_SRC_ALPHA.
static bool is_over(const us_gpu_blend_t *b) {
    return b->op == US_GPU_BLEND_ADD && b->src == US_GPU_FACTOR_FIX && b->dst == US_GPU_FACTOR_ONE_MINUS_SRC_ALPHA &&
           b->src_fix == 0x00FFFFFFu;
}

// Takes sprite event `e` into the walk: the first sprite of the frame it draws that no event drew yet.
static void ge_sprite(const us_gpu_host_event_t *e, want_t *want, ge_state_t *st, ge_seen_t *seen) {
    uint32_t i = 0;
    while (i < want->count && (want->drawn[i] || !is_sprite(e, &want->sp[i], st))) {
        i++;
    }
    seen->drawn = seen->drawn && i < want->count;
    if (i < want->count) {
        want->drawn[i] = true;
        seen->ordered = seen->ordered && want->run[i] >= st->run;
        st->run = want->run[i];
    }
    seen->blended = seen->blended && st->blend && st->over;
    seen->sprites++;
    seen->calls += e->a == 0u ? 1u : 0u;
}

// Takes event `e` into the walk.
static void ge_event(const us_gpu_host_event_t *e, want_t *want, ge_state_t *st, ge_seen_t *seen) {
    if (e->kind == US_GPU_HOST_CLUT) {
        seen->cluts++;
        st->clut = e->ptr;
        seen->palettes = seen->palettes && e->a == US_GPU_CLUT_8888 && e->b == 0u && e->c == US_TEXT_LEVELS;
    } else if (e->kind == US_GPU_HOST_TEX) {
        seen->binds++;
        st->page = is_page(e, 0) ? 0u : (is_page(e, 1) ? 1u : UINT32_MAX);
    } else if (e->kind == US_GPU_HOST_MODULATE) {
        seen->mods++;
        st->mod = e->a;
    } else if (e->kind == US_GPU_HOST_BLEND) {
        st->over = is_over(&e->blend);
    } else if (e->kind == US_GPU_HOST_SET && e->a == (uint32_t)US_GPU_PORT_CAP_BLEND) {
        st->blend = e->b != 0u;
    } else if (e->kind == US_GPU_HOST_SPRITE) {
        ge_sprite(e, want, st, seen);
    }
}

// Draws the frame at `now_us` and walks the events the draw recorded against the frame's sprites.
static ge_seen_t ge_draw(uint64_t now_us) {
    us_text_frame_t f;
    us_text_frame(&s_text, &s_scene, now_us, &f);
    us_text_frame_t walk = f;
    want_t want = {.count = 0};
    us_text_sprite_t sp;
    uint32_t run = 0;
    while (us_text_sprite_next(&s_text, &walk, &sp) && want.count < WANT_MAX) {
        run += want.count > 0u && sp.clut != want.sp[want.count - 1u].clut ? 1u : 0u;
        want.sp[want.count] = sp;
        want.run[want.count++] = run;
    }
    uint32_t n0 = 0;
    (void)us_gpu_host_events(&n0);
    us_text_draw(&s_text, &f);
    uint32_t n = 0;
    const us_gpu_host_event_t *ev = us_gpu_host_events(&n);
    ge_seen_t seen = {.events = n - n0, .drawn = true, .ordered = true, .blended = true, .palettes = true};
    ge_state_t st = {.page = UINT32_MAX, .mod = 0xFFFFFFFFu};
    for (uint32_t i = n0; i < n; i++) {
        ge_event(&ev[i], &want, &st, &seen);
    }
    for (uint32_t i = 0; i < want.count; i++) {
        seen.drawn = seen.drawn && want.drawn[i];
    }
    seen.restored = !st.blend && st.mod == 0xFFFFFFFFu;
    return seen;
}

// The draw of a page typed whole: every palette written once; each palette run (the shadows', the glyphs') one
// batch, its sprites by page, one draw call a page, the page bound last first; the levels as the vertex colour in all
// four channels, premultiplied over; the base state after.
static void test_draw_typed(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    fixture_two_pages(&s_src, &s_b);
    window_on();
    us_text_window_transparency(&s_text, PANEL_NONE); // the glyphs alone (the panel: test_draw_panel)
    ge_start();
    // no page shown: nothing is drawn, no list memory taken
    US_TEST_CHECK(ge_draw(0).events == 0u);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    const us_script_speed_t speed = speed_ms(10, 20);
    US_TEST_CHECK(us_text_msg_begin(&s_text, 5, 0, &speed, true, 0) == US_OK);
    (void)us_text_msg_poll(&s_text, MS);
    ge_seen_t g = ge_draw(MS);
    uint32_t n = 0;
    const us_gpu_host_event_t *all = us_gpu_host_events(&n);
    const us_gpu_host_event_t *ev = &all[n - g.events];
    US_TEST_CHECK(ev[0].kind == US_GPU_HOST_LIST_MEMORY && ev[0].a == CLUTS * US_TEXT_LEVELS * 4u);
    US_TEST_CHECK(is_clut(ev[0].ptr, US_TEXT_CLUT_SHADOW) &&
                  is_clut((const uint32_t *)ev[0].ptr + US_TEXT_LEVELS, US_TEXT_CLUT_COLOUR));
    US_TEST_CHECK(g.drawn && g.ordered && g.sprites == 10u);
    US_TEST_CHECK(g.blended && g.palettes);
    US_TEST_CHECK(g.restored);
    // the shadows on pages 0, 0, 1, 0, 1 and the glyphs on 1, 1, 0, 1, 0: page 0's shadows, page 1's, then (page 1
    // still bound) page 1's glyphs and page 0's: three binds and four draw calls; two palette loads; full levels need
    // one modulation and the base state's
    US_TEST_CHECK(g.cluts == 2u && g.binds == 3u && g.calls == 4u);
    US_TEST_CHECK(g.mods == 2u);
    us_gpu_frame_end();
}

// The draw mid-typing: glyph 1 full, glyph 2 and its ruby half, the rest not yet (shadows on pages 0, 0, 1, 0; glyphs
// on 1, 1, 0, 1); a sprite mid-fade is drawn on its own at its level, the full ones by page; a window's opacity scales
// every level, alpha included.
static void test_draw_typing(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    fixture_two_pages(&s_src, &s_b);
    window_on();
    us_text_window_transparency(&s_text, PANEL_NONE);
    ge_start();
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    const us_script_speed_t speed = speed_ms(10, 20);
    US_TEST_CHECK(us_text_msg_begin(&s_text, 5, 0, &speed, false, 0) == US_OK);
    (void)us_text_msg_poll(&s_text, 29 * MS);
    ge_seen_t g = ge_draw(29 * MS);
    US_TEST_CHECK(g.drawn && g.ordered && g.sprites == 8u);
    US_TEST_CHECK(g.blended && g.palettes);
    US_TEST_CHECK(g.restored);
    // shadows: the two halves on their own (pages 1, 0 at the half level), then page 0's two full ones; glyphs: the
    // halves (pages 0, 1), then page 1's two full ones: three binds, six calls, four level changes and the base's
    US_TEST_CHECK(g.cluts == 2u && g.binds == 3u && g.calls == 6u && g.mods == 5u);
    // a window at half its opacity: every level halves
    us_scene_window_fade(&s_scene, US_SCENE_LEVEL_FULL / 2u, 0, 0);
    g = ge_draw(29 * MS);
    US_TEST_CHECK(g.drawn && g.ordered && g.sprites == 8u);
    US_TEST_CHECK(g.restored);
    US_TEST_CHECK(g.mods == 5u);
    us_gpu_frame_end();
}

// ---- the display list's room (ruling LR-24) ------------------------------------------------------------------------

// The list bytes the frame's other passes keep (render.md section 3.3 passes 1-9, the window panel and the UI): what a
// page's glyphs may not take; render's room test bounds its passes' bytes by it (spec/tests.toml check.T-RENDER-REC).
#define OTHER_PASSES_BYTES US_TESTS_T_RENDER_REC_OTHER_PASSES_BYTES

// The glyphs a large page's records take in turn: every glyph with a bitmap and a shadow, so consecutive records lie
// on different atlas pages of a font of every page the atlas region holds (the worst layout for a draw in record
// order).
static uint32_t flood_glyph(uint32_t k) {
    const uint32_t g = k % (FONT_GLYPHS - 1u);
    return g < BLANK ? g : g + 1u;
}

// A block whose page 0 is ADV with a name plate of `plate` records and holds `records` records with it, the most the
// window holds: rows of 64 records at a 7-pixel advance.
static void flood_page(uint32_t records, uint32_t plate) {
    s_src = (block_src_t){.code_words = 1};
    for (uint32_t k = 0; k < records - plate; k++) {
        add_glyph(&s_src, flood_glyph(k), 7u * (k % 64u), 4u * (k / 64u), 0);
    }
    add_page(&s_src, 0, 0, 0);
    const uint32_t first = s_src.glyphs;
    for (uint32_t k = 0; k < plate; k++) {
        add_glyph(&s_src, flood_glyph(k + 1u), 7u * k, 14, 0);
    }
    s_src.run[s_src.runs++] = (us_text_run_t){.first_glyph = first, .glyphs = (uint16_t)plate};
    build_block(&s_src, &s_b);
}

// The list bytes and draw calls of the frame at `now_us`, and every sprite it drew.
typedef struct room_t {
    uint32_t bytes;
    uint32_t sprites;
    uint32_t calls;
    uint32_t ink; // the sprites of the frame (us_text_sprite_next)
} room_t;

static room_t room_draw(uint64_t now_us) {
    us_text_frame_t f;
    us_text_frame(&s_text, &s_scene, now_us, &f);
    room_t r = {.bytes = 0};
    us_text_frame_t walk = f;
    us_text_sprite_t sp;
    while (us_text_sprite_next(&s_text, &walk, &sp)) {
        r.ink++;
    }
    ge_start();
    uint32_t n0 = 0;
    (void)us_gpu_host_events(&n0);
    const uint32_t b0 = us_gpu_host_list_bytes();
    us_text_draw(&s_text, &f);
    r.bytes = us_gpu_host_list_bytes() - b0;
    uint32_t n = 0;
    const us_gpu_host_event_t *ev = us_gpu_host_events(&n);
    for (uint32_t i = n0; i < n; i++) {
        r.sprites += ev[i].kind == US_GPU_HOST_SPRITE ? 1u : 0u;
        r.calls += ev[i].kind == US_GPU_HOST_SPRITE && ev[i].a == 0u ? 1u : 0u;
    }
    us_gpu_frame_end();
    return r;
}

// A page at the window's most records, each record on another atlas page than its neighbours over every page the
// atlas region holds, typed whole and fading in a form feed: every sprite is drawn, one draw call a page of each pass,
// and the page's draw takes its sprites' vertices (20 bytes each) and little more, inside the list with the other
// passes' room. Mid-typing at the finest glyph interval (one step) and A-15's fade (150 steps: 150 glyphs fading at
// once), every record's slot reserved and the glyphs mid-fade drawn on their own, it still fits.
static void test_room(void) {
    const uint32_t pages = US_TEXT_ATLAS_PAGES;
    const uint32_t records = US_TEXT_PAGE_GLYPHS;
    const uint32_t plate = 8;
    US_TEST_CHECK(load_font_on(0, pages) == US_OK && us_text_atlas_pages(&s_text) == pages);
    flood_page(records, plate);
    window_on();
    us_text_window_transparency(&s_text, 0u); // the window's panel at its full level under the page
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    const us_script_speed_t instant = speed_ms(0, 1);
    US_TEST_CHECK(us_text_msg_begin(&s_text, records - plate, 0, &instant, true, 0) == US_OK);
    (void)us_text_msg_poll(&s_text, MS);
    us_text_msg_finish(&s_text);
    us_text_feed(&s_text, 10 * MS, 100 * MS);
    const room_t fed = room_draw(50 * MS);
    const uint32_t sprites = 2u * records;
    const uint32_t list = US_BUDGET_GPU_DISPLAY_LIST_BYTES;
    // the palettes' list memory, the blend on and off, texturing on, the base modulation after, the window's panel
    // (its fill, texturing off); a palette load and a batch's jump each pass; a bind, a modulation and a draw call for
    // each page of a pass
    const uint32_t fixed = US_GPU_PORT_BYTES_LIST_MEMORY(CLUTS * US_TEXT_LEVELS * 4u) + US_BUDGET_GPU_PORT_BYTES_BLEND +
                           3u * US_BUDGET_GPU_PORT_BYTES_SET + US_BUDGET_GPU_PORT_BYTES_MODULATE +
                           US_BUDGET_GPU_PORT_BYTES_FILL + US_BUDGET_GPU_PORT_BYTES_SET;
    const uint32_t page = US_BUDGET_GPU_PORT_BYTES_TEX + US_BUDGET_GPU_PORT_BYTES_TEX_FLUSH +
                          US_BUDGET_GPU_PORT_BYTES_MODULATE + US_BUDGET_GPU_PORT_BYTES_DRAW;
    const uint32_t bound = sprites * US_BUDGET_GPU_PORT_BYTES_SPRITE + fixed +
                           2u * (US_BUDGET_GPU_PORT_BYTES_CLUT + US_BUDGET_GPU_PORT_BYTES_JUMP + pages * page);
    (void)printf("test_text_draw: a page of %u records over %u atlas pages: %u sprites, %u draw calls, %u bytes of the "
                 "%u-byte list (bound %u)\n",
                 (unsigned)records, (unsigned)pages, (unsigned)fed.sprites, (unsigned)fed.calls, (unsigned)fed.bytes,
                 (unsigned)list, (unsigned)bound);
    US_TEST_CHECK(fed.ink == sprites && fed.sprites == sprites && fed.calls == 2u * pages);
    US_TEST_CHECK(fed.bytes <= bound && bound + OTHER_PASSES_BYTES <= list);
    // typing at the finest interval with A-15's fade
    us_text_clear(&s_text);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    const us_script_speed_t fast = speed_ms(1, 150);
    US_TEST_CHECK(us_text_msg_begin(&s_text, records - plate, 0, &fast, false, 0) == US_OK);
    (void)us_text_msg_poll(&s_text, 2000 * MS);
    const room_t typing = room_draw(2000 * MS);
    (void)printf("test_text_draw: mid-typing: %u sprites, %u draw calls, %u bytes\n", (unsigned)typing.sprites,
                 (unsigned)typing.calls, (unsigned)typing.bytes);
    US_TEST_CHECK(typing.sprites == typing.ink && typing.ink < sprites && typing.calls > 2u * pages);
    US_TEST_CHECK(typing.bytes + OTHER_PASSES_BYTES <= list);
}

// The window's panel under its text (ruling LR-126): with the window shown, a fill of the ADV panel at the screen's
// bottom (the NVL panel over the screen) in runtime.text.params.window_panel_colour at the transparency setting's level
// ((steps - 1 - v) x 256 / (steps - 1), the original's) times the window's opacity, premultiplied over, before any
// glyph and with no page too; none at the last step or with the window hidden.
static uint32_t panel_colour(uint32_t v, uint32_t opacity) {
    const uint32_t last = US_BUDGET_TEXT_WINDOW_TRANSPARENCY_STEPS - 1u;
    const uint64_t level = (uint64_t)(last - v) * US_SCENE_LEVEL_FULL / last;
    uint32_t out = 0;
    for (uint32_t ch = 0; ch < 4u; ch++) {
        const uint64_t c = ((uint64_t)US_BUDGET_TEXT_WINDOW_PANEL_COLOUR >> (8u * ch)) & 0xFFu;
        out |= (uint32_t)(c * level * opacity / ((uint64_t)US_SCENE_LEVEL_FULL * US_SCENE_LEVEL_FULL)) << (8u * ch);
    }
    return out;
}

// The fills the frame at `now_us` draws, the first into *fill; whether the blend was premultiplied over at it and a
// glyph sprite came after it.
static uint32_t panel_draw(uint64_t now_us, us_gpu_host_event_t *fill, bool *over, bool *glyphs_after) {
    us_text_frame_t f;
    us_text_frame(&s_text, &s_scene, now_us, &f);
    uint32_t n0 = 0;
    (void)us_gpu_host_events(&n0);
    us_text_draw(&s_text, &f);
    uint32_t n = 0;
    const us_gpu_host_event_t *ev = us_gpu_host_events(&n);
    uint32_t fills = 0;
    bool blend = false;
    *over = false;
    *glyphs_after = false;
    for (uint32_t i = n0; i < n; i++) {
        blend = ev[i].kind == US_GPU_HOST_BLEND ? is_over(&ev[i].blend) : blend;
        if (ev[i].kind == US_GPU_HOST_FILL && fills++ == 0u) {
            *fill = ev[i];
            *over = blend;
        }
        *glyphs_after = *glyphs_after || (fills > 0u && ev[i].kind == US_GPU_HOST_SPRITE);
    }
    return fills;
}

static void test_draw_panel(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    fixture_two_pages(&s_src, &s_b);
    window_on();
    ge_start();
    const uint32_t v = US_BUDGET_TEXT_WINDOW_TRANSPARENCY_DEFAULT;
    us_text_window_transparency(&s_text, v);
    us_gpu_host_event_t fill = {0};
    bool over = false;
    bool after = false;
    const int16_t h = (int16_t)US_BUDGET_TEXT_WINDOW_ADV_PANEL_H;
    const us_gpu_rect_t adv = {0, (int16_t)(US_VRAM_SCREEN_H - h), (int16_t)US_BUDGET_TEXT_WINDOW_ADV_PANEL_W,
                               (int16_t)US_VRAM_SCREEN_H};
    US_TEST_CHECK(panel_draw(0, &fill, &over, &after) == 1u && over && "no page shown: the panel alone");
    US_TEST_CHECK(fill.a == panel_colour(v, US_SCENE_LEVEL_FULL) && fill.a != 0u);
    US_TEST_CHECK(fill.r.x0 == adv.x0 && fill.r.y0 == adv.y0 && fill.r.x1 == adv.x1 && fill.r.y1 == adv.y1);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    const us_script_speed_t speed = speed_ms(10, 20);
    US_TEST_CHECK(us_text_msg_begin(&s_text, 5, 0, &speed, true, 0) == US_OK);
    (void)us_text_msg_poll(&s_text, MS);
    US_TEST_CHECK(panel_draw(MS, &fill, &over, &after) == 1u && after && "the panel under the glyphs");
    us_text_window_transparency(&s_text, 0u); // opaque, at half the window's opacity
    us_scene_window_fade(&s_scene, US_SCENE_LEVEL_FULL / 2u, 0, 0);
    US_TEST_CHECK(panel_draw(MS, &fill, &over, &after) == 1u);
    US_TEST_CHECK(fill.a == panel_colour(0u, US_SCENE_LEVEL_FULL / 2u) && fill.a != panel_colour(v, 128u));
    us_text_window_transparency(&s_text, PANEL_NONE);
    US_TEST_CHECK(panel_draw(MS, &fill, &over, &after) == 0u && "the last step: no panel");
    us_text_window_transparency(&s_text, 0u);
    us_scene_window_set(&s_scene, true, US_WINDOW_NVL);
    US_TEST_CHECK(panel_draw(MS, &fill, &over, &after) == 1u && fill.r.y0 == 0 &&
                  fill.r.y1 == (int16_t)US_VRAM_SCREEN_H);
    us_scene_window_set(&s_scene, false, 0);
    US_TEST_CHECK(panel_draw(MS, &fill, &over, &after) == 0u && "a hidden window: no panel");
    us_gpu_frame_end();
}

// The panel's picture (ui.md section 2, us_text_set_panel): with one set for the band's style, no fill but the
// picture's tiles, each bound as a 128-texel 8888 swizzled block of its buffer and drawn 1:1 from inside its gutter at
// the picture's place moved by the shake, every channel at the panel's level (the fill's level, as a modulation), under
// the glyphs; the other style keeps its fill, and NULL gives the fill back.
enum { PIC_W = 200, PIC_H = 80, PIC_X = 10, PIC_Y = 150, PIC_TILE = 128 * 128 * 4, PIC_OFFSET = 2048 };
static uint8_t s_pic[PIC_OFFSET + 2u * PIC_TILE] US_ALIGNED(64);

typedef struct picture_events_t {
    uint32_t fills;
    uint32_t sprites;
    uint32_t texes;
    us_gpu_quad_t q[2];
    us_gpu_tex_t tex[2];
    const void *ptr[2];
    uint32_t level;          // the modulation the first sprite drew at
    bool glyph_after;        // a sprite of another texture came after the picture's
    const uint32_t *clut[2]; // the first two palettes loaded: the shadows', the glyphs'
} picture_events_t;

// One recorded event into *out: the modulation in force, the 8888 binds (the picture's tiles), their sprites, the
// palettes, and whether a glyph's sprite came after the picture's.
static void picture_event(const us_gpu_host_event_t *ev, picture_events_t *out, uint32_t *mod, bool *picture_tex) {
    if (ev->kind == US_GPU_HOST_MODULATE) {
        *mod = ev->a;
    } else if (ev->kind == US_GPU_HOST_CLUT) {
        out->clut[out->clut[0] == NULL ? 0 : 1] = out->clut[1] == NULL ? ev->ptr : out->clut[1];
    } else if (ev->kind == US_GPU_HOST_FILL) {
        out->fills++;
    } else if (ev->kind == US_GPU_HOST_TEX) {
        *picture_tex = ev->tex.format == US_GPU_FORMAT_8888;
        if (*picture_tex && out->texes < 2u) {
            out->tex[out->texes] = ev->tex;
            out->ptr[out->texes] = ev->ptr;
        }
        out->texes += *picture_tex ? 1u : 0u;
    } else if (ev->kind == US_GPU_HOST_SPRITE && *picture_tex) {
        out->level = out->sprites == 0u ? *mod : out->level;
        if (out->sprites < 2u) {
            out->q[out->sprites] = ev->q;
        }
        out->sprites++;
    } else if (ev->kind == US_GPU_HOST_SPRITE) {
        out->glyph_after = out->glyph_after || out->sprites > 0u;
    }
}

static picture_events_t picture_draw(uint64_t now_us) {
    us_text_frame_t f;
    us_text_frame(&s_text, &s_scene, now_us, &f);
    uint32_t n0 = 0;
    (void)us_gpu_host_events(&n0);
    us_text_draw(&s_text, &f);
    uint32_t n = 0;
    const us_gpu_host_event_t *ev = us_gpu_host_events(&n);
    picture_events_t out = {0};
    uint32_t mod = 0;
    bool picture_tex = false;
    for (uint32_t i = n0; i < n; i++) {
        picture_event(&ev[i], &out, &mod, &picture_tex);
    }
    return out;
}

static bool quad_is(const us_gpu_quad_t *q, int32_t x0, int32_t y0, int32_t x1, int32_t y1, int32_t u1, int32_t v1) {
    return q->x0 == x0 * 16 && q->y0 == y0 * 16 && q->x1 == x1 * 16 && q->y1 == y1 * 16 && q->u0 == 16 && q->v0 == 16 &&
           q->u1 == u1 * 16 && q->v1 == v1 * 16;
}

static void test_draw_panel_picture(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    fixture_two_pages(&s_src, &s_b);
    window_on();
    ge_start();
    const us_dma_buf_t buf = {s_pic, (uint32_t)sizeof s_pic};
    const us_text_panel_t p = {.buf = &buf,
                               .tile_offset = PIC_OFFSET,
                               .x = PIC_X,
                               .y = PIC_Y,
                               .w = PIC_W,
                               .h = PIC_H,
                               .tiles_x = 2,
                               .tiles_y = 1,
                               .colour = 0xFF102030u,
                               .shadow = 0xC0F0E0D0u};
    us_text_set_panel(&s_text, US_WINDOW_ADV, &p);
    const uint32_t v = US_BUDGET_TEXT_WINDOW_TRANSPARENCY_DEFAULT;
    us_text_window_transparency(&s_text, v);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    const us_script_speed_t speed = speed_ms(10, 20);
    US_TEST_CHECK(us_text_msg_begin(&s_text, 5, 0, &speed, true, 0) == US_OK);
    (void)us_text_msg_poll(&s_text, MS);
    picture_events_t e = picture_draw(MS);
    const uint32_t last = US_BUDGET_TEXT_WINDOW_TRANSPARENCY_STEPS - 1u;
    const uint32_t level = (uint32_t)((uint64_t)(last - v) * US_SCENE_LEVEL_FULL / last * US_SCENE_LEVEL_FULL *
                                      US_TEXT_OPAQUE / ((uint64_t)US_SCENE_LEVEL_FULL * US_SCENE_LEVEL_FULL));
    US_TEST_CHECK(e.fills == 0u && e.texes == 2u && e.sprites == 2u && "a tile each, no fill");
    US_TEST_CHECK(e.ptr[0] == s_pic + PIC_OFFSET && e.ptr[1] == s_pic + PIC_OFFSET + PIC_TILE);
    US_TEST_CHECK(e.tex[0].swizzled && e.tex[0].stride_px == 128u && e.tex[0].log2_w == 7u && !e.tex[0].linear);
    US_TEST_CHECK(quad_is(&e.q[0], PIC_X, PIC_Y, PIC_X + 126, PIC_Y + PIC_H, 127, PIC_H + 1));
    US_TEST_CHECK(quad_is(&e.q[1], PIC_X + 126, PIC_Y, PIC_X + PIC_W, PIC_Y + PIC_H, PIC_W - 126 + 1, PIC_H + 1));
    US_TEST_CHECK(e.level == level * 0x01010101u && level != 0u && "at the panel's level");
    US_TEST_CHECK(e.glyph_after && "under the glyphs");
    uint32_t want_shadow[US_TEXT_LEVELS];
    uint32_t want_glyph[US_TEXT_LEVELS];
    us_text_clut_colour(p.shadow, want_shadow);
    us_text_clut_colour(p.colour, want_glyph);
    US_TEST_CHECK(e.clut[0] != NULL && e.clut[1] != NULL && "the shadows' and the glyphs' palettes");
    US_TEST_CHECK(e.clut[0] != NULL && memcmp(e.clut[0], want_shadow, sizeof want_shadow) == 0 &&
                  "the shadows in the picture's colour");
    US_TEST_CHECK(e.clut[1] != NULL && memcmp(e.clut[1], want_glyph, sizeof want_glyph) == 0 &&
                  "the glyphs in the picture's colour");
    us_scene_window_set(&s_scene, true, US_WINDOW_NVL);
    e = picture_draw(MS);
    US_TEST_CHECK(e.fills == 1u && e.sprites == 0u && "the other style keeps its fill");
    us_scene_window_set(&s_scene, true, US_WINDOW_ADV);
    us_text_set_panel(&s_text, US_WINDOW_ADV, NULL);
    e = picture_draw(MS);
    US_TEST_CHECK(e.fills == 1u && e.sprites == 0u && "NULL gives the fill back");
    us_gpu_frame_end();
}

// Events of drawing `count` records of the shown page outside the window with us_text_draw_glyphs_in (`in`, in the
// colours given) or us_text_draw_glyphs.
static picture_events_t glyphs_draw(bool in, uint32_t colour, uint32_t shadow) {
    static us_text_glyph_t rec[8];
    US_TEST_CHECK(us_text_records(&s_text, &s_b, 0, 3, rec) == US_OK);
    uint32_t n0 = 0;
    (void)us_gpu_host_events(&n0);
    if (in) {
        us_text_draw_glyphs_in(&s_text, rec, 3, 40, 60, US_SCENE_LEVEL_FULL, colour, shadow);
    } else {
        us_text_draw_glyphs(&s_text, rec, 3, 40, 60, US_SCENE_LEVEL_FULL);
    }
    uint32_t n = 0;
    const us_gpu_host_event_t *ev = us_gpu_host_events(&n);
    picture_events_t out = {0};
    uint32_t mod = 0;
    bool picture_tex = false;
    for (uint32_t i = n0; i < n; i++) {
        picture_event(&ev[i], &out, &mod, &picture_tex);
    }
    return out;
}

// ui's texts over the copy's interface art in the art's colours (ui.md section 2): us_text_draw_glyphs_in loads the
// shadows' palette in the shadow colour and the glyphs' in the colour, whatever colour index a record holds; the
// plain draw keeps the window styles' palette.
static void test_draw_glyphs_in_colours(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    fixture_two_pages(&s_src, &s_b);
    ge_start();
    uint32_t want_shadow[US_TEXT_LEVELS];
    uint32_t want_glyph[US_TEXT_LEVELS];
    us_text_clut_colour(0xC0FFFFFFu, want_shadow);
    us_text_clut_colour(0xFF000000u, want_glyph);
    picture_events_t e = glyphs_draw(true, 0xFF000000u, 0xC0FFFFFFu);
    US_TEST_CHECK(e.clut[0] != NULL && memcmp(e.clut[0], want_shadow, sizeof want_shadow) == 0 &&
                  "the shadows in the given shadow colour");
    US_TEST_CHECK(e.clut[1] != NULL && memcmp(e.clut[1], want_glyph, sizeof want_glyph) == 0 &&
                  "the glyphs in the given colour");
    e = glyphs_draw(false, 0, 0);
    US_TEST_CHECK(e.clut[1] != NULL && is_clut(e.clut[1], US_TEXT_CLUT_COLOUR) &&
                  "the plain draw keeps the palette's colour");
    us_gpu_frame_end();
}

// A piece of the copy's interface art drawn 1:1 where ui places it (us_text_draw_picture): a sprite per tile, its
// payload at the place given, every channel at the level; level 0 draws nothing; the base state after.
static void test_draw_picture(void) {
    ge_start();
    const us_dma_buf_t buf = {s_pic, (uint32_t)sizeof s_pic};
    const us_text_panel_t p = {
        .buf = &buf, .tile_offset = PIC_OFFSET, .w = PIC_W, .h = PIC_H, .tiles_x = 2, .tiles_y = 1};
    uint32_t n0 = 0;
    (void)us_gpu_host_events(&n0);
    us_text_draw_picture(&p, 30, 7, US_TEXT_OPAQUE / 2u);
    uint32_t n = 0;
    const us_gpu_host_event_t *ev = us_gpu_host_events(&n);
    picture_events_t e = {0};
    uint32_t mod = 0;
    bool picture_tex = false;
    for (uint32_t i = n0; i < n; i++) {
        picture_event(&ev[i], &e, &mod, &picture_tex);
    }
    US_TEST_CHECK(e.texes == 2u && e.sprites == 2u && e.fills == 0u && "a tile each");
    US_TEST_CHECK(e.ptr[0] == s_pic + PIC_OFFSET && e.ptr[1] == s_pic + PIC_OFFSET + PIC_TILE);
    US_TEST_CHECK(quad_is(&e.q[0], 30, 7, 30 + 126, 7 + PIC_H, 127, PIC_H + 1) && "the first tile at the place given");
    US_TEST_CHECK(quad_is(&e.q[1], 30 + 126, 7, 30 + PIC_W, 7 + PIC_H, PIC_W - 126 + 1, PIC_H + 1));
    US_TEST_CHECK(e.level == (US_TEXT_OPAQUE / 2u) * 0x01010101u && "at the level given");
    US_TEST_CHECK(mod == US_TEXT_OPAQUE * 0x01010101u && "the base modulation after");
    (void)us_gpu_host_events(&n0);
    us_text_draw_picture(&p, 30, 7, 0);
    (void)us_gpu_host_events(&n);
    US_TEST_CHECK(n == n0 && "level 0 draws nothing");
    us_gpu_frame_end();
}

// The window's shake moves the copy's art with its text (seed E8 of record 454: the picture's x left unshaken).
static void test_draw_panel_picture_shaken(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    fixture_two_pages(&s_src, &s_b);
    window_on();
    ge_start();
    const us_dma_buf_t buf = {s_pic, (uint32_t)sizeof s_pic};
    const us_text_panel_t p = {.buf = &buf,
                               .tile_offset = PIC_OFFSET,
                               .x = PIC_X,
                               .y = PIC_Y,
                               .w = PIC_W,
                               .h = PIC_H,
                               .tiles_x = 2,
                               .tiles_y = 1};
    us_text_set_panel(&s_text, US_WINDOW_ADV, &p);
    us_text_window_transparency(&s_text, US_BUDGET_TEXT_WINDOW_TRANSPARENCY_DEFAULT);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    s_scene.window.shake = (us_scene_shake_t){.on = 1, .unit = 1, .off = {5, -3, 0}};
    const picture_events_t e = picture_draw(MS);
    US_TEST_CHECK(quad_is(&e.q[0], PIC_X + 5, PIC_Y - 3, PIC_X + 5 + 126, PIC_Y - 3 + PIC_H, 127, PIC_H + 1) &&
                  "the window's art moved by its shake");
    s_scene.window.shake = (us_scene_shake_t){0};
    us_text_set_panel(&s_text, US_WINDOW_ADV, NULL);
    us_gpu_frame_end();
}

// A US_ASSERT that fails in this process names its place before the program stops.
static void report_panic(const us_panic_t *p) {
    (void)printf("test_text_draw: panic %s:%u (error %d)\n", p->file, (unsigned)p->line, (int)p->err);
    (void)fflush(stdout); // the trap that follows ends the process without flushing it
}

int main(void) {
    us_panic_set_hook(report_panic);
    test_draw_typed();
    test_draw_typing();
    test_draw_panel();
    test_draw_panel_picture();
    test_draw_panel_picture_shaken();
    test_draw_glyphs_in_colours();
    test_draw_picture();
    test_room();
    return us_test_result("test_text_draw");
}
