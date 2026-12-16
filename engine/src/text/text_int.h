// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The text module's internal interface between its files: the font, unit blocks and the shown page (text.c), the
// typing primitive (text_type.c), the sprites (text_draw.c) and the backlog (text_backlog.c). Not a public header:
// only text's own files include it.

#ifndef US_TEXT_INT_H
#define US_TEXT_INT_H

#include "text/text.h"

// The typing states (us_text_typing_t.state): no MSG types; a MSG types; its last node was shown at the last poll
// (the next poll ends it); its typing has ended.
enum { US_TEXT_TYPING_NONE = 0, US_TEXT_TYPING_ON = 1, US_TEXT_TYPING_SHOWN = 2, US_TEXT_TYPING_ENDED = 3 };

// The window styles of a [text.page] (formats.toml: 0 ADV, 1 NVL, 2 backlog-only, 3 choice option).
enum { US_TEXT_STYLE_ADV = 0, US_TEXT_STYLE_NVL = 1 };

// [text.page] speaker: no name plate.
#define US_TEXT_NO_SPEAKER 0xFFu
// [text.glyph] flags bit 0: a ruby glyph.
#define US_TEXT_GLYPH_RUBY 0x1u

// The spaces typed before record `g` (formats.toml [text.glyph] flags from bit spaces_shift).
static inline uint32_t us_text_spaces(const us_text_glyph_t *g) {
    return (uint32_t)g->flags >> US_FORMATS_TEXT_GLYPH_SPACES_SHIFT;
}

// Whether record `g` is a ruby glyph (it adds no typing node).
static inline bool us_text_ruby(const us_text_glyph_t *g) {
    return (g->flags & US_TEXT_GLYPH_RUBY) != 0u;
}

// The text area's height of window style `style` (ADV or NVL): how far the rows of a page a backlog line goes on to
// are moved below the rows of the page it left.
uint32_t us_text_area_h(uint32_t style);

// Makes page `page` of block `b` the shown page (us_text_page's checks and copy); the open line's glyphs on the page
// it replaces go to the store first (us_text_line_leave). Errors: as us_text_page.
US_MUST_CHECK us_err_t us_text_bind(us_text_t *t, const us_text_block_t *b, uint32_t page);

// Reads page record `page` of block `b` (below its page_count) into *p and checks that its records and its name
// plate's run lie in the block's glyph records. Errors: US_E_VM_BAD_HEADER.
US_MUST_CHECK us_err_t us_text_page_record(const us_text_block_t *b, uint32_t page, us_text_page_t *p,
                                           us_text_run_t *plate);

// Glyph record `k` of block `b` (below its glyph_count).
us_text_glyph_t us_text_block_glyph(const us_text_block_t *b, uint32_t k);

// Whether the `n` records from `first` of block `b` (within its records) name glyphs of the font and colours of the
// palette.
bool us_text_records_valid(const us_text_t *t, const us_text_block_t *b, uint32_t first, uint32_t n);

// The font's glyph `id` (below the glyph table's records, asserted).
us_font_glyph_t us_text_font_glyph(const us_text_t *t, uint32_t id);

// The open backlog line leaves the shown page (a new page is bound): the glyphs it revealed there go to the store.
void us_text_line_leave(us_text_t *t);

// The typing nodes of records [first, end) of `g`: every record's spaces and every record but a ruby glyph.
uint32_t us_text_nodes(const us_text_glyph_t *g, uint32_t first, uint32_t end);

#endif // US_TEXT_INT_H
