// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The message window's text (docs/design/subsystems/text.md sections 4-6; ADR-0034, ADR-0047, ADR-0048, ADR-0049):
// the font pack's glyph table and T4 atlas pages, resident in text's arena from boot; the page the window shows,
// copied from its unit block's pages, glyphs and runs when it is bound; the typing primitive that reveals a MSG's
// glyphs at a speed of the script directory's speed table (script.md section 6, analysis note A-15); the sprites that
// draw the shown page and its name plate, a shadow pass then a glyph pass, one GE sprite per glyph; and the backlog
// ring, whose entries keep the MSG's site key, the voices they replay (by key, INV-TXT-1) and a copy of their glyphs
// in the backlog page store. Nothing is laid out here: every glyph comes positioned by the converter (ADR-0034).
// `play` runs the ops and their waits and calls in here; `render` draws the window band (render.md section 3.3,
// pass 10) through text's draw, its hook. Pure but for that draw, which emits through gpu: the host tests run all of
// it, the draw over gpu's host recorder.

#ifndef US_TEXT_H
#define US_TEXT_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "base/us_serial.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "gpu/gpu.h"
#include "mem/mem.h"
#include "mem/us_dma.h"
#include "scene/scene.h"

// The coverage levels of a T4 atlas texel and the entries of a glyph palette (formats.toml
// text.glyph.atlas_alpha_levels).
#define US_TEXT_LEVELS US_FORMATS_TEXT_GLYPH_ATLAS_ALPHA_LEVELS
// The most atlas pages the atlas region holds: each page is a picture asset of one sector of header and one block of
// texels (formats.toml [asset.picture] format T4, meta.page_t4).
#define US_TEXT_ATLAS_PAGES ((uint32_t)(US_BUDGET_TEXT_ATLAS_BYTES / (US_FORMATS_META_SECTOR + US_FORMATS_META_BLOCK)))
// The glyph records of a page and its name plate the window holds (spec/modules.toml runtime.text.params).
#define US_TEXT_PAGE_GLYPHS US_BUDGET_TEXT_PAGE_GLYPHS_MAX
// The glyph records the backlog page store holds.
#define US_TEXT_STORE_GLYPHS ((uint32_t)(US_BUDGET_TEXT_BACKLOG_STORE_BYTES / sizeof(us_text_glyph_t)))
// The entries of the backlog ring.
#define US_TEXT_BACKLOG_ENTRIES US_BUDGET_TEXT_BACKLOG_ENTRIES
// The voices the backlog's entries keep, together.
#define US_TEXT_BACKLOG_VOICES US_BUDGET_TEXT_BACKLOG_VOICES
// A sprite's full opacity (us_text_sprite_t.level).
#define US_TEXT_OPAQUE 255u
// The palette of the shadow pass (us_text_clut); a glyph colour's is US_TEXT_CLUT_COLOUR + its colour index.
#define US_TEXT_CLUT_SHADOW 0u
// The palette of glyph colour 0 (the window styles' palette follows, spec/modules.toml runtime.text.params.colours).
#define US_TEXT_CLUT_COLOUR 1u

// A unit block's sections text reads (formats.toml [unit.block]): its pages, glyph records, name-plate runs and
// asset keys, each as its records' bytes and count. Valid while the block lies where us_text_block found it.
typedef struct us_text_block_t {
    const uint8_t *pages; // [text.page] records
    const uint8_t *glyphs;
    const uint8_t *runs;
    const uint8_t *keys; // [unit.asset_key] records, sorted by key
    uint32_t page_count;
    uint32_t glyph_count;
    uint32_t run_count;
    uint32_t key_count;
} us_text_block_t;

// The typing of the MSG in progress (script.md section 6): the glyph records it reveals on the shown page, the
// speed's glyph interval and fade in steps, the steps counted at its polls, and how many later pages it runs on.
typedef struct us_text_typing_t {
    uint32_t base_ms;  // the engine clock's whole ms at the call (the virtual time rounded up)
    uint32_t polls;    // polls so far
    uint32_t count;    // steps counted up to the last poll
    uint32_t first;    // the first record it types on the shown page
    uint32_t end;      // one past the last
    uint32_t nodes;    // typing nodes in [first, end): glyphs (ruby excepted) and the spaces typed before them
    uint32_t interval; // steps between two nodes' starts (0: instant)
    uint32_t fade;     // steps of a node's fade-in, at least 1
    uint32_t last;     // the step at which the last node is shown
    uint32_t reveal;   // the MSG's reveal_end on its last page
    uint32_t pages_on; // later pages it still runs on (the long-unit split)
    uint8_t state;     // text.c's typing states
    uint8_t instant;
    uint8_t pad[2];
} us_text_typing_t;

// A backlog entry: the site key of the MSG that ended its line (or of the op that added the page), the voices it
// replays in turn (us_text_backlog_voice: those its line's messages took, in their order; none, one or more), its
// glyph records in the store (the name plate's first, then the line's, rows of later pages below the earlier ones),
// and its window style and language.
typedef struct us_text_entry_t {
    us_key_site_t site;
    uint32_t first;       // the store index of its first record
    uint32_t voice_first; // the voice ring index of its first voice
    uint16_t plate;       // its name plate's records
    uint16_t glyphs;      // its line's records, after the plate's
    uint16_t voices;      // its voices
    uint8_t style;
    uint8_t lang;
    uint8_t unresolved; // a load's entry not found again yet (keys only, no records: us_text_backlog_load)
    uint8_t pad[3];
} us_text_entry_t;

// A voice of a backlog entry: its key (what a game save keeps) and this build's asset id (what replays; 0 while a
// load's entry is not found again).
typedef struct us_text_voice_t {
    uint64_t key;
    uint32_t id;
    uint32_t pad;
} us_text_voice_t;

// One page's part of a backlog line a load finds again (us_text_backlog_resolve): records [from, to) of page `page`.
typedef struct us_text_part_t {
    uint32_t page;
    uint32_t from;
    uint32_t to;
} us_text_part_t;

// The window styles a panel picture is set for (us_text_set_panel): the bytecode's window styles ADV (0) and NVL (1).
#define US_TEXT_PANELS 2u

// A picture the window's panel is drawn with instead of its fill (ui.md section 2: the copy's own frame and backdrop,
// relaid by the converter): an [asset.picture] of one 8888 frame at native scale, its stored rectangle drawn 1:1 with
// its top-left at (x, y) on the screen, tile by tile (formats.toml meta.tile_8888: the payload of each 128-texel block
// inside its 1-texel gutter), premultiplied over the frame at the panel's level; the window's page and name plate over
// it take the picture's text colours in place of runtime.text.params colours[0] and shadow_colour.
typedef struct us_text_panel_t {
    const us_dma_buf_t *buf; // the asset's bytes, resident while it is set
    uint32_t tile_offset;    // its first tile, bytes into *buf
    int16_t x;               // the stored rectangle's top-left on the screen
    int16_t y;
    uint16_t w; // the stored rectangle's size, px
    uint16_t h;
    uint8_t tiles_x; // its payload tiles across and down
    uint8_t tiles_y;
    uint8_t pad[2];
    uint32_t colour; // the window's text over it, straight 0xAABBGGRR (formats.toml [ui.layout] item colour)
    uint32_t shadow; // its baked shadow's
} us_text_panel_t;

// The module's state. The caller allocates it (play's session) and reads it through the functions below; its fields
// are this module's.
typedef struct us_text_t {
    // the font pack (us_text_font_dst, us_text_font_ready): asset 0 the glyph table, then the atlas pages
    us_dma_buf_t atlas; // the atlas region of text's arena
    uint32_t atlas_used;
    us_dma_buf_t asset[1u + US_TEXT_ATLAS_PAGES];
    uint32_t asset_bytes[1u + US_TEXT_ATLAS_PAGES];
    uint32_t tile_offset[US_TEXT_ATLAS_PAGES]; // each page's texels in its asset
    uint32_t assets;
    uint32_t glyphs; // glyph table records
    bool ready;
    // the shown page: its records, then its name plate's (us_text_page)
    us_text_glyph_t *shown;
    uint32_t shown_glyphs;
    uint32_t shown_plate;
    uint32_t shown_page; // its index in its unit
    uint32_t serial;     // pages bound since us_text_init: the shown page's id (app's frame recorder)
    uint32_t revealed;   // records revealed so far (those the MSG in progress types included)
    uint32_t hidden;     // records below it a clear or a form feed took off the page
    uint32_t feed_below; // a running form feed fades the records below this
    uint64_t feed_start_us;
    uint32_t feed_us;
    uint8_t shown_style;
    uint8_t shown_lang;
    uint8_t has_page;
    uint8_t plate_on; // a MSG has begun on the page since it was bound or cleared
    uint8_t feeding;
    uint8_t transparency; // the player's window transparency (us_text_window_transparency)
    uint8_t panels;       // bit s: a panel picture is set for window style s (us_text_set_panel)
    us_text_panel_t panel[US_TEXT_PANELS];
    us_text_typing_t typing;
    // the backlog: the page store (a ring of glyph records) and the ring of entries
    us_text_glyph_t *store;
    uint32_t store_head; // the oldest record
    uint32_t store_used;
    us_text_entry_t entry[US_TEXT_BACKLOG_ENTRIES];
    uint32_t entry_head; // the oldest entry
    uint32_t entry_count;
    // the voice ring: every entry's voices, the oldest entry's first, then the open line's
    us_text_voice_t voice[US_TEXT_BACKLOG_VOICES];
    uint32_t voice_head; // the oldest entry's first voice
    uint32_t voice_used;
    uint32_t line_voices; // the open line's, after every entry's
    // the open backlog line: its records already in the store (after every entry's), where it goes on on the shown
    // page, and how far later pages' rows are moved down
    uint32_t line_records;
    uint32_t line_plate;
    uint32_t line_from;
    uint32_t line_dy;
    uint8_t line_style;
    uint8_t line_lang;
    uint8_t pad1[2];
} us_text_t;

// What the typing primitive did at a poll (script.md section 6).
typedef struct us_text_poll_t {
    bool drew;  // a node faded or was shown in the poll's steps: the poll draws, so its pass presents
    bool ended; // the typing ended at this poll (the poll after the one that showed the last node)
} us_text_poll_t;

// One glyph sprite: the screen pixels `r` take the texels `uv` of atlas page `page` through palette `clut`
// (us_text_clut, premultiplied), every channel modulated by `level` (0 ... US_TEXT_OPAQUE), blended over the frame
// as premultiplied colour (ONE, ONE_MINUS_SRC_ALPHA).
typedef struct us_text_sprite_t {
    us_gpu_rect_t r;
    us_gpu_rect_t uv;
    uint32_t page;
    uint32_t clut;
    uint32_t level;
} us_text_sprite_t;

// A frame of the window's text (us_text_frame) or of glyph records outside it (us_text_glyphs_frame), and the next
// sprite us_text_sprite_next gives of it.
typedef struct us_text_frame_t {
    const us_text_glyph_t *rec; // the records both runs index: the shown page's copy, or the caller's
    int32_t x[2]; // the runs' origins on the screen: the name plate's, the page's (the window's shake included)
    int32_t y[2];
    uint32_t from[2];    // each run's first record drawn
    uint32_t to[2];      // one past its last
    uint32_t opacity;    // the window's (0 ... US_SCENE_LEVEL_FULL)
    uint32_t feed;       // the form feed's level of the records below feed_below (0 ... US_SCENE_LEVEL_FULL)
    uint32_t pass;       // 0 the shadows, 1 the glyphs, 2 done
    uint32_t run;        // 0 the name plate, 1 the page
    uint32_t index;      // the next record of the run
    uint32_t node;       // the MSG's typing nodes before `index`
    uint32_t base_node;  // the node of its last glyph before `index` that is not ruby (a ruby glyph types with it)
    uint32_t start_node; // node and base_node at the page run's first record drawn
    uint32_t start_base;
    uint32_t typed;                 // 1: the page run's records reveal with the MSG being typed (the window's page)
    us_gpu_rect_t panel;            // the window's panel under its text, on the screen
    uint32_t panel_abgr;            // its colour, premultiplied 0xAABBGGRR (0: no panel)
    const us_text_panel_t *picture; // the panel's picture (NULL: the fill), drawn at panel's top-left
    uint32_t picture_level;         // its level, every channel modulated (0 ... US_TEXT_OPAQUE; 0: not drawn)
    uint32_t coloured;              // 1: every glyph in `colour` over its shadow in `shadow`, not the palette's
    uint32_t colour;                // straight 0xAABBGGRR (us_text_draw_glyphs_in)
    uint32_t shadow;
} us_text_frame_t;

// ---- boot: the font pack ------------------------------------------------------------------------------------------

// Sets up `t` with nothing shown and an empty backlog, and takes text's arena from `arena` (its spec/modules.toml
// ram_bytes): the atlas region (params.atlas_bytes) as one device buffer the loader reads the font pack into, the
// backlog page store and the shown page's copy. Errors: those of us_mem_arena_take(_dma) (US_E_MEM_BUDGET,
// US_E_MEM_SEALED); `t` is unusable then.
US_THREADS(main)
US_MUST_CHECK us_err_t us_text_init(us_text_t *t, us_mem_arena_t *arena);

// Where the loader reads font asset `asset` of `bytes` bytes (the pack index's size; 0 is the glyph table, 1 ... the
// atlas pages in order), into *dst: the next whole DMA granules of the atlas region. Assets are placed in order, each
// once, before us_text_font_ready (asserted). Errors: US_E_PACK_ASSET for an empty asset or more pages than
// US_TEXT_ATLAS_PAGES; US_E_MEM_BUDGET when the asset does not fit the atlas region (params.atlas_bytes). Boot, main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_text_font_dst(us_text_t *t, uint32_t asset, uint32_t bytes, us_dma_buf_t *dst);

// Every font asset placed has been read (the loader's card reads leave the CPU's view coherent): checks the glyph
// table (whole [font.glyph] records, every bitmap with pixels inside an atlas page that exists) and each page's
// picture header (format T4, meta.page_t4's size, one tile whose texels fit its asset). Errors: US_E_PACK_ASSET for a
// table or page that breaks them; the font is unusable then. Boot, main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_text_font_ready(us_text_t *t);

// The atlas pages of the font (0 before us_text_font_ready).
US_THREADS(main)
uint32_t us_text_atlas_pages(const us_text_t *t);

// The device buffer that holds atlas page `page` (below us_text_atlas_pages, asserted) and, in *offset, where its
// swizzled T4 texels start in it (US_FORMATS_META_PAGE_T4_WIDTH_PX x US_FORMATS_META_PAGE_T4_HEIGHT_PX, the left
// texel of a byte in its low nibble): what the GE binds as a RAM texture.
US_THREADS(main)
const us_dma_buf_t *us_text_atlas(const us_text_t *t, uint32_t page, uint32_t *offset);

// The US_TEXT_LEVELS entries of palette `clut` (US_TEXT_CLUT_SHADOW, or US_TEXT_CLUT_COLOUR plus a colour index of
// the window styles' palette, asserted) into `out`: premultiplied 0xAABBGGRR, entry k the colour at k / 15 of its
// alpha, rounded to the nearest. The shadow and the colours are spec/modules.toml runtime.text.params (provisional
// until the owner's look at the Stage 3 slice).
US_THREADS(main)
void us_text_clut(uint32_t clut, uint32_t out[US_TEXT_LEVELS]);

// The US_TEXT_LEVELS entries of the palette of straight 0xAABBGGRR colour `abgr` into `out`, as us_text_clut makes
// its palettes (the window's page and name plate over a panel picture take the picture's text colours). Pure.
US_THREADS(main)
void us_text_clut_colour(uint32_t abgr, uint32_t out[US_TEXT_LEVELS]);

// ---- unit blocks ---------------------------------------------------------------------------------------------------

// Fills *out with the text sections and asset keys of the unit block of `bytes` bytes at `block` (formats.toml
// [unit.block]: each section after the ones before it, aligned). Errors: US_E_VM_BAD_HEADER when its sections do not
// fit its bytes.
US_THREADS(main)
US_MUST_CHECK us_err_t us_text_block(const uint8_t *block, uint32_t bytes, us_text_block_t *out);

// The asset id the block's key table gives `key`, in *id; false (and *id 0) when the table has no such key.
US_THREADS(main)
bool us_text_asset_id(const us_text_block_t *b, uint64_t key, uint32_t *id);

// Copies the `count` glyph records from record `first` of block `b` into `out` (records a screen draws outside the
// window's page: a choice's options, ui's texts), checking that they lie in the block's records and name glyphs of
// the font and colours of the window styles' palette. Errors: US_E_VM_BAD_HEADER; `out` is then not written.
US_THREADS(main)
US_MUST_CHECK us_err_t us_text_records(const us_text_t *t, const us_text_block_t *b, uint32_t first, uint32_t count,
                                       us_text_glyph_t *out);

// ---- the shown page and the typing ---------------------------------------------------------------------------------

// PAGE (bytecode PAGE; text.md section 5): makes page `page` of block `b` the window's page, copied with its name
// plate's run, cleared and with nothing revealed; a MSG in progress ends; the open backlog line keeps the glyphs it
// has revealed on the page it leaves (us_text_line_end). Errors: US_E_VM_BAD_OP for a page beyond the block's or one
// that is not an ADV or NVL page; US_E_VM_BAD_HEADER for a page whose records leave the block's, name a glyph beyond
// the font's or a colour beyond the palette, or which with its plate holds more than US_TEXT_PAGE_GLYPHS records.
// The shown page stays as it was on an error.
US_THREADS(main)
US_MUST_CHECK us_err_t us_text_page(us_text_t *t, const us_text_block_t *b, uint32_t page);

// Takes everything revealed off the page and the name plate at once (a choice's close, the hide of an ADV window,
// skip mode's form feed): later MSGs reveal on the same page.
US_THREADS(main)
void us_text_clear(us_text_t *t);

// A form feed (an ADV line end's, a page break's; script.md section 5): fades everything revealed and the name plate
// out over `dur_us` from `start_us`, after which they are off the page as us_text_clear takes them (0: at once).
US_THREADS(main)
void us_text_feed(us_text_t *t, uint64_t start_us, uint32_t dur_us);

// A form feed that has run its time by `now_us` takes what it faded off the page: the page's records it covered and
// the name plate, as the draw already leaves them out, so the shown page is the one a load's page rebuild gives (its
// clear) wherever a resumable op starts after a feed (T-SAVE-RT). One still running, or none: nothing changes.
US_THREADS(main)
void us_text_settle(us_text_t *t, uint64_t now_us);

// MSG's typing (script.md section 6, analysis note A-15): starts revealing the shown page's records from those
// revealed up to `reveal_end` at virtual time `t0_us`, at the speed record `speed` of the script directory's speed
// table (its glyph interval and fade in whole ms, each a step; the fade at least one), at once with `instant` (or
// with no interval). Glyph node i waits i intervals and fades in over the fade; a ruby glyph (formats.toml
// [text.glyph] flags bit 0) adds no node and types with the glyph before it; the spaces a record counts are nodes
// that draw nothing. `pages_on` is the number of later pages of the unit the MSG runs on (the long-unit split: MSG's
// `pages` operand less one, ruling LR-17): it types to this page's end, its typing ends there for the internal wait
// (us_text_msg_continue, which fails past the unit's last page), and `reveal_end` counts in its last page. In the ADV
// style the page's name plate shows from here. Errors: US_E_VM_BAD_OP with no page shown, or for a `reveal_end` beyond
// the page.
US_THREADS(main)
US_MUST_CHECK us_err_t us_text_msg_begin(us_text_t *t, uint32_t reveal_end, uint32_t pages_on,
                                         const us_script_speed_t *speed, bool instant, uint64_t t0_us);

// One poll of the typing at virtual time `now_us` (not before the call, asserted): it counts the engine clock's ms
// since the previous poll (the call's for the first) plus one steps, draws the nodes fading or shown in them, and
// ends the typing at the poll after the one that shows the last node. With no MSG typing: ended.
US_THREADS(main)
us_text_poll_t us_text_msg_poll(us_text_t *t, uint64_t now_us);

// Shows every record the MSG types on the shown page at once (a click, skip mode, a load's re-reveal): the next poll
// ends the typing.
US_THREADS(main)
void us_text_msg_finish(us_text_t *t);

// Whether the typing has ended on a page the MSG runs on from: the internal wait, after which
// us_text_msg_continue shows the next page.
US_THREADS(main)
bool us_text_msg_runs_on(const us_text_t *t);

// The typing nodes of the MSG begun (us_text_msg_begin) over every page it runs on in block `b` (its unit): the shown
// page's from the first record it types, each later page's, the last one's up to its reveal_end (ruby records none,
// each space one); 0 when a page it runs on lies past the block's. The auto delay's shares count them (ruling LR-87).
US_THREADS(main)
uint32_t us_text_msg_nodes(const us_text_t *t, const us_text_block_t *b);

// The typing nodes of block `b`'s page `page`'s records from `first` to `end` (UINT32_MAX: the page's end; ruby
// records none, each space one): a page a MSG ahead will type (the reading unit's look-ahead, ruling LR-94); 0 for a
// page the block lacks.
US_THREADS(main)
uint32_t us_text_block_nodes(const us_text_block_t *b, uint32_t page, uint32_t first, uint32_t end);

// The typing nodes of the MSG on the shown page (those its typing there reveals).
US_THREADS(main)
uint32_t us_text_msg_page_nodes(const us_text_t *t);

// One cadence over `nodes` typing nodes from virtual time `t0_us` at the speed of the MSG typing now: a copy of the
// primitive's state that the caller polls on its own clock (us_text_typing_poll): play's model of the one cadence a
// message over several pages keeps (ruling LR-87; the converter's `ir.textpoll.cadence`).
US_THREADS(main)
us_text_typing_t us_text_msg_cadence(const us_text_t *t, uint32_t nodes, uint64_t t0_us);

// One poll of typing `ty` at `now_us` by us_text_msg_poll's rule (on the MSG's typing, or on a copy from
// us_text_msg_cadence); its steps counted up to it in ty->count.
US_THREADS(main)
us_text_poll_t us_text_typing_poll(us_text_typing_t *ty, uint64_t now_us);

// The step at which node `node` of typing `ty` starts its fade: its delay, `node` glyph intervals (0 for typing shown
// at once).
US_THREADS(main)
uint32_t us_text_typing_delay(const us_text_typing_t *ty, uint32_t node);

// Shows every page the MSG begun runs on at once in block `b` (skip mode, a load's re-reveal): each page in turn with
// all it types, the last up to its reveal_end, shown (the next poll ends its typing). Errors: as us_text_msg_continue.
US_THREADS(main)
US_MUST_CHECK us_err_t us_text_msg_show_all(us_text_t *t, const us_text_block_t *b, uint64_t now_us);

// After the internal wait: shows the page after the shown one in block `b` (the MSG's unit) as us_text_page does and
// types on at `t0_us` at the same speed, to that page's end when the MSG runs on further, else to its reveal_end.
// Errors: as us_text_page; US_E_VM_BAD_OP when the MSG does not run on (us_text_msg_runs_on), for a block without
// that page, for a reveal_end beyond it, or when the MSG runs on from a page that does not continue.
US_THREADS(main)
US_MUST_CHECK us_err_t us_text_msg_continue(us_text_t *t, const us_text_block_t *b, uint64_t t0_us);

// ---- drawing (render.md section 3.3 pass 10) -----------------------------------------------------------------------

// Starts a frame of the window's text at the scene time `now_us`: the window's opacity and shake from `s`, the form
// feed's level, the shown page's and its plate's origins (spec/modules.toml runtime.text.params.window); the sprites
// follow from us_text_sprite_next. While the window band shows (its opacity above zero, a page or none) the frame
// has the window's panel under the text (ruling LR-126): the band's style's panel picture where one is set
// (us_text_set_panel), else the ADV window's panel_w x panel_h at the screen's bottom or the NVL window's over the
// screen, moved by its shake, its colour runtime.text.params window_panel_colour; either at the transparency
// setting's level ((steps - 1 - v) x 256 / (steps - 1), the original's) times the window's opacity; none at the last
// step.
US_THREADS(main)
void us_text_frame(const us_text_t *t, const us_scene_t *s, uint64_t now_us, us_text_frame_t *f);

// Whether the window's text is drawn the same at `now_us` and later until the next typing poll or op changes it
// (system.md section 1: the still frame of ruling LR-296; the window's opacity and shake are the scene's,
// us_scene_still): every record the typing reveals has faded in (or none is typed) and no form feed fades the page.
US_THREADS(main)
bool us_text_still(const us_text_t *t, uint64_t now_us);

// Sets the player's message window transparency `v` (the config's, below runtime.text.params
// window_transparency_steps, asserted): the panel's level of the frames from now on. Main.
US_THREADS(main)
void us_text_window_transparency(us_text_t *t, uint32_t v);

// Draws window style `style`'s panel (below US_TEXT_PANELS, asserted) with picture `p` from the next frame on, in place
// of the fill (copied; its buffer must stay resident), or with the fill again for NULL: the same level (the setting's
// times the window's opacity), the picture at its own place moved by the window's shake. A picture whose tiles leave
// its buffer or do not cover its rectangle is asserted (ui checks the package's: us_ui_art). Main.
US_THREADS(main)
void us_text_set_panel(us_text_t *t, uint32_t style, const us_text_panel_t *p);

// The frame's next sprite into *out, false when none is left: every shadow first (palette US_TEXT_CLUT_SHADOW), then
// every glyph (its colour's palette), each pass the name plate's records then the page's in record order; a record
// whose bitmap is empty or whose level is zero (hidden, not yet typed, faded out, a transparent window) gives none.
US_THREADS(main)
bool us_text_sprite_next(const us_text_t *t, us_text_frame_t *f, us_text_sprite_t *out);

// Starts a frame of `count` glyph records `g` outside the window's page (a choice's options, the backlog's entries,
// ui's texts: records us_text_records or the backlog store gave, which name glyphs of the font and colours of the
// palette), their text area's top-left at (x, y) on the screen, every sprite at the window opacity `opacity`
// (0 ... US_SCENE_LEVEL_FULL): the shadows then the glyphs in record order, as a page without typing, form feed or
// name plate. `g` stays as it is while the frame is drawn. None, or an opacity of zero, gives no sprite.
US_THREADS(main)
void us_text_glyphs_frame(const us_text_t *t, const us_text_glyph_t *g, uint32_t count, int32_t x, int32_t y,
                          uint32_t opacity, us_text_frame_t *f);

// The window band's glyph draw (render's `text_draw` hook, registered by `app`: spec/modules.toml [meta.callbacks]):
// draws every sprite us_text_sprite_next gives of `f` into the display list being built, over the target, in palette
// runs (the sprites of one palette that follow each other: one colour, whose premultiplied "over" commutes): each run
// is one gpu batch (us_gpu_batch) whose sprites at the run's level are drawn as one call per atlas page, a glyph
// mid-fade on its own at its level (ruling LR-24). The shadow's and every colour's palette are written into the
// list's memory once (us_gpu_list_memory) and loaded per run (16 entries, us_gpu_clut); a page is bound when it
// changes (us_text_atlas: swizzled T4 from RAM, sampled nearest), the texels are modulated by the level in all four
// channels, and blended as premultiplied colour over the frame (ONE as the fixed colour 0x00FFFFFF,
// ONE_MINUS_SRC_ALPHA); the window's panel first, a fill of its colour blended the same way. A frame without sprites
// or panel draws nothing. gpu.h's base draw state before and after (no blend, no modulation). Only while a list is
// being built (gpu's asserts). Main.
US_THREADS(main)
void us_text_draw(const us_text_t *t, us_text_frame_t *f);

// Draws `count` glyph records `g` outside the window's page at (x, y) and `opacity` (us_text_glyphs_frame) through
// us_text_draw's emission (the palette runs, gpu's batch): ui's choice options, backlog entries and screens. Only
// while a list is being built (gpu's asserts). Main.
US_THREADS(main)
void us_text_draw_glyphs(const us_text_t *t, const us_text_glyph_t *g, uint32_t count, int32_t x, int32_t y,
                         uint32_t opacity);

// us_text_draw_glyphs in colours of the caller's: every glyph in `colour` over its baked shadow in `shadow` (straight
// 0xAABBGGRR, as a [ui.layout] item's: the text over a piece of the copy's interface art, ui.md section 2), whatever
// colour index its record holds. Only while a list is being built (gpu's asserts). Main.
US_THREADS(main)
void us_text_draw_glyphs_in(const us_text_t *t, const us_text_glyph_t *g, uint32_t count, int32_t x, int32_t y,
                            uint32_t opacity, uint32_t colour, uint32_t shadow);

// Draws picture `p` (a panel picture: an 8888 frame of tiles at native scale, us_text_set_panel's checks asserted)
// 1:1 with its stored rectangle's top-left at (x, y) on the screen, every channel at `level` (0 ... US_TEXT_OPAQUE;
// 0 draws nothing), blended as premultiplied colour over the frame: a piece of the copy's interface art that ui
// places (ui.md section 2). gpu.h's base draw state after. Only while a list is being built (gpu's asserts). Main.
US_THREADS(main)
void us_text_draw_picture(const us_text_panel_t *p, int32_t x, int32_t y, uint32_t level);

// ---- the backlog (text.md section 6, ADR-0049) ---------------------------------------------------------------------

// A message of the open backlog line took voice `voice` (an asset id of block `b`, the MSG's unit; 0: none, nothing
// is kept): the line keeps it after the voices its earlier messages took, with the key the block's key table gives
// (the original's backlog keeps every message's voice and replays them in turn, census `3bff02683e192e35:100-116`).
// The oldest entries make room in the voice ring; a voice the open line's own fill out of the ring is not kept.
US_THREADS(main)
void us_text_line_voice(us_text_t *t, const us_text_block_t *b, uint32_t voice);

// Ends the open backlog line (a MSG with line_end; script.md section 6): with `record` (the backlog records: not
// MODE backlog_off) its glyphs since the line opened, on the shown page and the pages it left, the name plate it
// opened with and the voices its messages took (us_text_line_voice) become the newest entry, with `site`; without
// `record` they are dropped. The oldest entries make room in the ring and the store. The next line opens at the shown
// page's revealed end.
US_THREADS(main)
void us_text_line_end(us_text_t *t, const us_key_site_t *site, bool record);

// Adds the records [first, end) of page `page` of block `b` with its name plate as the newest entry (BACKLOG_ADD's
// page, a choice's log) with `site` and the one voice `voice` (an asset id of `b`, 0 none); the open line, its voices
// too, is dropped first. Errors: US_E_VM_BAD_OP for a page beyond the block's or a range beyond the page;
// US_E_VM_BAD_HEADER for records that leave the block's or name a glyph beyond the font or a colour beyond the palette
// (the backlog view draws them).
US_THREADS(main)
US_MUST_CHECK us_err_t us_text_backlog_page(us_text_t *t, const us_text_block_t *b, uint32_t page, uint32_t first,
                                            uint32_t end, const us_key_site_t *site, uint32_t voice);

// The entries in the backlog ring.
US_THREADS(main)
uint32_t us_text_backlog_count(const us_text_t *t);

// Fills *out with the entry `back` places before the newest (0 the newest); false when there are not that many.
US_THREADS(main)
bool us_text_backlog_entry(const us_text_t *t, uint32_t back, us_text_entry_t *out);

// Record `k` of entry `e` (below its plate plus glyphs, asserted): the plate's first, then the line's.
US_THREADS(main)
us_text_glyph_t us_text_backlog_glyph(const us_text_t *t, const us_text_entry_t *e, uint32_t k);

// Voice `k` of entry `e` (below its voices, asserted), in the order its line's messages took them.
US_THREADS(main)
us_text_voice_t us_text_backlog_voice(const us_text_t *t, const us_text_entry_t *e, uint32_t k);

// Empties the backlog ring and the store, and drops the open line (a session's start, before a load's entries).
US_THREADS(main)
void us_text_backlog_clear(us_text_t *t);

// The backlog section's layout (formats.toml [save.game] backlog) us_text_backlog_save writes: each entry's voices.
#define US_TEXT_BACKLOG_LAYOUT 2u
// The layout before it, which us_text_backlog_load also reads: one voice key per entry.
#define US_TEXT_BACKLOG_LAYOUT_OLD 1u

// Writes the backlog section of a game save (formats.toml [save.game] backlog, layout US_TEXT_BACKLOG_LAYOUT) through
// `w`: the entry count (u32), then oldest first each entry's site key, its voices' count (u32) and their keys.
// Errors: the writer's (US_E_SAVE_FAILED).
US_THREADS(main)
US_MUST_CHECK us_err_t us_text_backlog_save(const us_text_t *t, us_serial_t *w);

// Whether a site key the backlog section holds names a file of this package at its revision (the reader's check).
typedef bool (*us_text_known_t)(void *ctx, const us_key_site_t *site);

// Reads a backlog section of layout `layout` through `r`: US_TEXT_BACKLOG_LAYOUT as us_text_backlog_save writes it,
// or US_TEXT_BACKLOG_LAYOUT_OLD, one voice key per entry (zero: none), migrated to an entry of that one voice or none.
// Each entry's keys, every site key with a file checked by `known` (a key of no site, file and offset zero, is kept:
// its entry is dropped when found again). With `apply` the backlog becomes those entries (the open line dropped), each
// unresolved: its keys, no records, until play finds its line again (us_text_backlog_resolve, text.md section 6;
// ruling LR-35: lazily, when the backlog view opens). Errors: US_E_SAVE_CORRUPT for a count beyond the ring, voices
// beyond the voice ring, a key's padding, a short section or a layout it does not read; US_E_SAVE_REVISION for a key
// `known` refuses. Nothing changes unless it returns US_OK with `apply`.
US_THREADS(main)
US_MUST_CHECK us_err_t us_text_backlog_load(us_text_t *t, us_serial_t *r, uint32_t layout, bool apply,
                                            us_text_known_t known, void *ctx);

// The newest unresolved entry (all of them are older than every resolved one) into *out; false when none is left.
US_THREADS(main)
bool us_text_backlog_unresolved(const us_text_t *t, us_text_entry_t *out);

// Finds the newest unresolved entry's line again: the parts `parts[0 .. n)` of block `b`'s pages (n at least one; a
// later page's rows below the earlier's by the earlier page's text height, as the line ran) and, in the ADV style, the
// first part's page's name plate (a line of no glyph has none): its records go into the store before every resolved
// entry's, and each of its voices takes the asset id `b`'s key table gives its key; a voice whose key the table lacks
// leaves the entry, counted in *dropped. When the records do not fit, it and every older entry leave the backlog (the
// oldest make room). Errors: US_E_VM_BAD_OP for a page beyond the block's or a range beyond its page,
// US_E_VM_BAD_HEADER for records that name a glyph beyond the font; nothing changes then (the caller drops the entry).
US_THREADS(main)
US_MUST_CHECK us_err_t us_text_backlog_resolve(us_text_t *t, const us_text_block_t *b, const us_text_part_t *parts,
                                               uint32_t n, uint32_t *dropped);

// Drops the newest unresolved entry (its line cannot be found again: no site, or another build's unit).
US_THREADS(main)
void us_text_backlog_drop_unresolved(us_text_t *t);

#endif // US_TEXT_H
