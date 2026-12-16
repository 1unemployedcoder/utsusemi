// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The backlog (text.md section 6, ADR-0049, INV-TXT-1): a ring of entries, each the site key of the MSG that ended a
// line and the voice it replays, by key for saves and by this build's id for replay, with a copy of the line's glyphs
// in the backlog page store, so the backlog view never needs a unit block or the card. The store is a ring of glyph
// records: the open line's records follow every entry's, and the oldest entries leave it to make room. A line runs
// over the pages it is revealed on: the rows of each later page lie below those of the page before, by that page's
// text height, so an entry is one block of rows. A save keeps only the keys (INV-DATA-3); a load re-adds each entry
// from the page play finds by its MSG's key, whatever the layout of the build that loads it.

#include <stddef.h>

#include "base/us_assert.h"
#include "text/text_int.h"

// The store's index `i` (any count of records past the head) in the ring.
static uint32_t ring(uint32_t i) {
    return i % US_TEXT_STORE_GLYPHS;
}

// Drops the oldest entry and its records.
static void evict_oldest(us_text_t *t) {
    US_ASSERT(t->entry_count > 0u);
    const us_text_entry_t *e = &t->entry[t->entry_head];
    const uint32_t n = (uint32_t)e->plate + e->glyphs;
    t->store_head = ring(t->store_head + n);
    t->store_used -= n;
    t->entry_head = (t->entry_head + 1u) % US_TEXT_BACKLOG_ENTRIES;
    t->entry_count--;
}

// Makes room for `n` more records of the open line by dropping the oldest entries; how many of them fit (all but
// when the open line alone fills the store, which no line of the window's pages does).
static uint32_t make_room(us_text_t *t, uint32_t n) {
    while (US_TEXT_STORE_GLYPHS - t->store_used < n && t->entry_count > 0u) {
        evict_oldest(t);
    }
    const uint32_t free = US_TEXT_STORE_GLYPHS - t->store_used;
    return n < free ? n : free;
}

// Appends record `g`, moved down by `dy`, to the open line (room made, asserted).
static void put(us_text_t *t, us_text_glyph_t g, uint32_t dy) {
    US_ASSERT(t->store_used < US_TEXT_STORE_GLYPHS);
    g.y = (uint16_t)(g.y + dy);
    t->store[ring(t->store_head + t->store_used)] = g;
    t->store_used++;
    t->line_records++;
}

// Opens the line on the shown page: its window style and language, and its name plate's records first (ADV).
static void open_line(us_text_t *t) {
    t->line_style = t->shown_style;
    t->line_lang = t->shown_lang;
    if (t->shown_style == US_TEXT_STYLE_ADV) {
        const uint32_t n = make_room(t, t->shown_plate);
        for (uint32_t k = 0; k < n; k++) {
            put(t, t->shown[t->shown_glyphs + k], 0);
        }
        t->line_plate = n;
    }
}

// The glyphs the open line has revealed on the shown page since it last took them go to the store.
static void take_revealed(us_text_t *t) {
    if (t->has_page == 0u || t->revealed <= t->line_from) {
        return;
    }
    if (t->line_records == 0u) {
        open_line(t);
    }
    const uint32_t n = make_room(t, t->revealed - t->line_from);
    for (uint32_t k = 0; k < n; k++) {
        put(t, t->shown[t->line_from + k], t->line_dy);
    }
    t->line_from = t->revealed;
}

void us_text_line_leave(us_text_t *t) {
    take_revealed(t);
    if (t->line_records > 0u) {
        t->line_dy += us_text_area_h(t->shown_style);
    }
}

// Starts the next line where the shown page's revealed records end.
static void reset_line(us_text_t *t) {
    t->line_records = 0;
    t->line_plate = 0;
    t->line_dy = 0;
    t->line_from = t->revealed;
}

// Drops the open line's records from the store.
static void drop_line(us_text_t *t) {
    t->store_used -= t->line_records;
    reset_line(t);
}

// The key of asset `id` in block `b`'s key table (0 for no voice, or an id the table does not hold).
static uint64_t key_of(const us_text_block_t *b, uint32_t id) {
    for (uint32_t i = 0; id != 0u && i < b->key_count; i++) {
        us_unit_asset_key_t k;
        us_unit_asset_key_read(b->keys + (size_t)i * sizeof(us_unit_asset_key_t), &k);
        if (k.asset == id) {
            return k.key;
        }
    }
    return 0;
}

// Makes the open line the newest entry.
static void commit_line(us_text_t *t, const us_text_block_t *b, const us_key_site_t *site, uint32_t voice) {
    if (t->entry_count == US_TEXT_BACKLOG_ENTRIES) {
        evict_oldest(t);
    }
    us_text_entry_t *e = &t->entry[(t->entry_head + t->entry_count) % US_TEXT_BACKLOG_ENTRIES];
    *e = (us_text_entry_t){.site = *site,
                           .voice_key = key_of(b, voice),
                           .voice = voice,
                           .first = ring(t->store_head + t->store_used - t->line_records),
                           .plate = (uint16_t)t->line_plate,
                           .glyphs = (uint16_t)(t->line_records - t->line_plate),
                           .style = t->line_style,
                           .lang = t->line_lang};
    t->entry_count++;
    reset_line(t);
}

void us_text_line_end(us_text_t *t, const us_text_block_t *b, const us_key_site_t *site, uint32_t voice, bool record) {
    if (!record) {
        drop_line(t);
        return;
    }
    take_revealed(t);
    if (t->line_records == 0u) { // a line with no glyph keeps the shown page's style
        t->line_style = t->shown_style;
        t->line_lang = t->shown_lang;
    }
    commit_line(t, b, site, voice);
}

us_err_t us_text_backlog_page(us_text_t *t, const us_text_block_t *b, uint32_t page, uint32_t first, uint32_t end,
                              const us_key_site_t *site, uint32_t voice) {
    if (page >= b->page_count) {
        return US_E_VM_BAD_OP;
    }
    us_text_page_t p;
    us_text_run_t plate;
    const us_err_t err = us_text_page_record(b, page, &p, &plate);
    if (err != US_OK) {
        return err;
    }
    if (first > end || end > p.glyphs) {
        return US_E_VM_BAD_OP;
    }
    if (!us_text_records_valid(t, b, p.first_glyph + first, end - first) ||
        !us_text_records_valid(t, b, plate.first_glyph, plate.glyphs)) {
        return US_E_VM_BAD_HEADER;
    }
    drop_line(t);
    t->line_style = p.style;
    t->line_lang = p.lang;
    const uint32_t plated = p.style == US_TEXT_STYLE_ADV ? make_room(t, plate.glyphs) : 0u;
    for (uint32_t k = 0; k < plated; k++) {
        put(t, us_text_block_glyph(b, plate.first_glyph + k), 0);
    }
    t->line_plate = plated;
    const uint32_t n = make_room(t, end - first);
    for (uint32_t k = 0; k < n; k++) {
        put(t, us_text_block_glyph(b, p.first_glyph + first + k), 0);
    }
    commit_line(t, b, site, voice);
    return US_OK;
}

uint32_t us_text_backlog_count(const us_text_t *t) {
    return t->entry_count;
}

bool us_text_backlog_entry(const us_text_t *t, uint32_t back, us_text_entry_t *out) {
    if (back >= t->entry_count) {
        return false;
    }
    *out = t->entry[(t->entry_head + t->entry_count - 1u - back) % US_TEXT_BACKLOG_ENTRIES];
    return true;
}

us_text_glyph_t us_text_backlog_glyph(const us_text_t *t, const us_text_entry_t *e, uint32_t k) {
    US_ASSERT(k < (uint32_t)e->plate + e->glyphs);
    return t->store[ring(e->first + k)];
}

void us_text_backlog_clear(us_text_t *t) {
    t->entry_head = 0;
    t->entry_count = 0;
    t->store_head = 0;
    t->store_used = 0;
    reset_line(t);
}

us_err_t us_text_backlog_save(const us_text_t *t, us_serial_t *w) {
    static const uint8_t PAD[3] = {0, 0, 0};
    us_serial_put_u32(w, t->entry_count);
    for (uint32_t i = 0; i < t->entry_count; i++) {
        const us_text_entry_t *e = &t->entry[(t->entry_head + i) % US_TEXT_BACKLOG_ENTRIES];
        us_serial_put_u64(w, e->site.file);
        us_serial_put_bytes(w, e->site.revision, (uint32_t)sizeof(e->site.revision));
        us_serial_put_u32(w, e->site.src);
        us_serial_put_u8(w, e->site.kind);
        us_serial_put_bytes(w, PAD, (uint32_t)sizeof(PAD));
        us_serial_put_u64(w, e->voice_key);
    }
    return us_serial_status(w);
}

// A site key's or a voice key's bytes in the section (us_text_backlog_save's layout).
static bool get_entry(us_serial_t *r, us_text_entry_t *e) {
    uint8_t pad[3];
    *e = (us_text_entry_t){.unresolved = 1};
    e->site.file = us_serial_get_u64(r);
    us_serial_get_bytes(r, e->site.revision, (uint32_t)sizeof(e->site.revision));
    e->site.src = us_serial_get_u32(r);
    e->site.kind = us_serial_get_u8(r);
    us_serial_get_bytes(r, pad, (uint32_t)sizeof(pad));
    e->voice_key = us_serial_get_u64(r);
    return pad[0] == 0u && pad[1] == 0u && pad[2] == 0u;
}

us_err_t us_text_backlog_load(us_text_t *t, us_serial_t *r, bool apply, us_text_known_t known, void *ctx) {
    const uint32_t n = us_serial_get_u32(r);
    if (n > US_TEXT_BACKLOG_ENTRIES) {
        return US_E_SAVE_CORRUPT;
    }
    us_err_t err = US_OK;
    if (apply) {
        us_text_backlog_clear(t);
    }
    for (uint32_t i = 0; i < n && err == US_OK; i++) {
        us_text_entry_t e;
        if (!get_entry(r, &e) || us_serial_status(r) != US_OK) {
            err = US_E_SAVE_CORRUPT;
        } else if ((e.site.file != 0u || e.site.src != 0u) && !known(ctx, &e.site)) {
            err = US_E_SAVE_REVISION; // a file this package lacks, or of another revision (ADR-0017)
        } else if (apply) {
            e.first = t->store_head;
            t->entry[i] = e;
        }
    }
    US_ASSERT(!apply || err == US_OK); // the check pass read the same bytes
    t->entry_count = apply ? n : t->entry_count;
    return err;
}

// How many of the oldest entries are unresolved.
static uint32_t unresolved(const us_text_t *t) {
    uint32_t k = 0;
    while (k < t->entry_count && t->entry[(t->entry_head + k) % US_TEXT_BACKLOG_ENTRIES].unresolved != 0u) {
        k++;
    }
    return k;
}

bool us_text_backlog_unresolved(const us_text_t *t, us_text_entry_t *out) {
    const uint32_t k = unresolved(t);
    if (k == 0u) {
        return false;
    }
    *out = t->entry[(t->entry_head + k - 1u) % US_TEXT_BACKLOG_ENTRIES];
    return true;
}

void us_text_backlog_drop_unresolved(us_text_t *t) {
    const uint32_t k = unresolved(t);
    US_ASSERT(k > 0u);
    for (uint32_t i = k - 1u; i > 0u; i--) { // the older unresolved ones move up by one (they hold no records)
        t->entry[(t->entry_head + i) % US_TEXT_BACKLOG_ENTRIES] =
            t->entry[(t->entry_head + i - 1u) % US_TEXT_BACKLOG_ENTRIES];
    }
    t->entry_head = (t->entry_head + 1u) % US_TEXT_BACKLOG_ENTRIES;
    t->entry_count--;
}

// Writes record `g`, moved down by `dy`, at store index `at`.
static void put_at(us_text_t *t, uint32_t at, us_text_glyph_t g, uint32_t dy) {
    g.y = (uint16_t)(g.y + dy);
    t->store[ring(at)] = g;
}

// Checks the parts of a line found again in block `b` (us_text_backlog_resolve's errors): the first part's page and
// name plate into *first and *plate, the parts' records in *total.
static us_err_t parts_check(const us_text_t *t, const us_text_block_t *b, const us_text_part_t *parts, uint32_t n,
                            us_text_page_t *first, us_text_run_t *plate, uint32_t *total) {
    *total = 0;
    for (uint32_t i = 0; i < n; i++) {
        us_text_page_t p;
        us_text_run_t run;
        if (parts[i].page >= b->page_count) {
            return US_E_VM_BAD_OP;
        }
        const us_err_t err = us_text_page_record(b, parts[i].page, &p, &run);
        if (err != US_OK) {
            return err;
        }
        if (parts[i].from > parts[i].to || parts[i].to > p.glyphs) {
            return US_E_VM_BAD_OP;
        }
        if (!us_text_records_valid(t, b, p.first_glyph + parts[i].from, parts[i].to - parts[i].from)) {
            return US_E_VM_BAD_HEADER;
        }
        if (i == 0u) {
            *first = p;
            *plate = run;
        }
        *total += parts[i].to - parts[i].from;
    }
    return US_OK;
}

us_err_t us_text_backlog_resolve(us_text_t *t, const us_text_block_t *b, const us_text_part_t *parts, uint32_t n,
                                 uint32_t voice) {
    US_ASSERT(n > 0u && unresolved(t) > 0u);
    us_text_page_t first = {.glyphs = 0};
    us_text_run_t plate = {.glyphs = 0};
    uint32_t total = 0;
    const us_err_t checked = parts_check(t, b, parts, n, &first, &plate, &total);
    if (checked != US_OK) {
        return checked;
    }
    const uint32_t plated = first.style == US_TEXT_STYLE_ADV && total > 0u ? plate.glyphs : 0u; // as open_line
    if (plated > 0u && !us_text_records_valid(t, b, plate.first_glyph, plated)) {
        return US_E_VM_BAD_HEADER;
    }
    const uint32_t k = unresolved(t);
    us_text_entry_t *e = &t->entry[(t->entry_head + k - 1u) % US_TEXT_BACKLOG_ENTRIES];
    if (US_TEXT_STORE_GLYPHS - t->store_used < plated + total) { // the oldest leave to make room: it and the older
        for (uint32_t i = 0; i < k; i++) {
            us_text_backlog_drop_unresolved(t);
        }
        return US_OK;
    }
    const uint32_t at = ring(t->store_head + US_TEXT_STORE_GLYPHS - plated - total);
    uint32_t w = at;
    for (uint32_t g = 0; g < plated; g++) {
        put_at(t, w++, us_text_block_glyph(b, plate.first_glyph + g), 0);
    }
    uint32_t dy = 0;
    for (uint32_t i = 0; i < n; i++) {
        us_text_page_t p;
        us_text_run_t run;
        const us_err_t err = us_text_page_record(b, parts[i].page, &p, &run);
        US_ASSERT(err == US_OK); // checked above
        for (uint32_t g = parts[i].from; g < parts[i].to; g++) {
            put_at(t, w++, us_text_block_glyph(b, p.first_glyph + g), dy);
        }
        dy += us_text_area_h(p.style); // a later page's rows lie below this page's (us_text_line_leave)
    }
    t->store_head = at;
    t->store_used += plated + total;
    e->first = at;
    e->plate = (uint16_t)plated;
    e->glyphs = (uint16_t)total;
    e->style = first.style;
    e->lang = first.lang;
    e->voice = voice;
    e->unresolved = 0;
    return US_OK;
}
