// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of text's backlog (C-TEST-1; text.md section 6, ADR-0049): a line's glyphs gathered over its messages and
// the pages it runs over, its name plate, the voice it replays by key and by id, the ring and the store dropping their
// oldest entries, BACKLOG_ADD's page, and the save section of keys a load re-adds entries from in a build of another
// layout (INV-TXT-1, INV-DATA-3). Synthetic fonts and blocks only (us_test_text.h).

#include <stddef.h>
#include <stdint.h>

#include "us_test_text.h"

static const uint64_t MS = 1000;

static block_src_t s_src;
static us_text_block_t s_b;
static const us_script_speed_t INSTANT = {0, 1000, 0};

// A site key with source offset `src`.
static us_key_site_t site(uint32_t src) {
    return (us_key_site_t){.file = 0xABCDEF0123456789u, .revision = {1, 2, 3, 4, 5, 6, 7, 8}, .src = src, .kind = 1};
}

// Types the shown page to `reveal` at once (a MSG's typing, ended).
static void type_to(uint32_t reveal) {
    US_TEST_CHECK(us_text_msg_begin(&s_text, reveal, 0, &INSTANT, true, 0) == US_OK);
    (void)us_text_msg_poll(&s_text, MS);
    US_TEST_CHECK(us_text_msg_poll(&s_text, 2 * MS).ended);
}

// A block: page 0 NVL of 6 records; page 1 ADV of 3 with a name plate (run 0) a MSG continues from; page 2 ADV of 2,
// its continuation; page 3 a backlog-only page of 2. Voice keys: id 9 is key 0x2222, id 5 is 0x1111.
static void pages(uint32_t x0) {
    s_src = (block_src_t){0};
    for (uint32_t i = 0; i < 6u; i++) {
        add_glyph(&s_src, 1u + i, x0 + 10u * i, 30u + 18u * (i / 3u), 0);
    }
    add_page(&s_src, 0, 1, 0xFF);
    const uint32_t adv = add_glyph(&s_src, 11, x0, 12, 0);
    add_glyph(&s_src, 12, x0 + 10u, 12, 0);
    add_glyph(&s_src, 13, x0 + 20u, 12, 0);
    add_page(&s_src, adv, 0, 0);
    const uint32_t cont = add_glyph(&s_src, 14, x0, 12, 0);
    add_glyph(&s_src, 15, x0 + 10u, 12, 0);
    add_page(&s_src, cont, 0, 0);
    const uint32_t backlog = add_glyph(&s_src, 16, x0, 12, 0);
    add_glyph(&s_src, 17, x0 + 10u, 12, 0);
    add_page(&s_src, backlog, 2, 0xFF);
    const uint32_t plate = add_glyph(&s_src, 20, 0, 14, 0);
    s_src.run[s_src.runs++] = (us_text_run_t){.first_glyph = plate, .glyphs = 1};
    s_src.key[s_src.keys++] = (us_unit_asset_key_t){.key = 0x1111, .asset = 5};
    s_src.key[s_src.keys++] = (us_unit_asset_key_t){.key = 0x2222, .asset = 9};
    build_block(&s_src, &s_b);
}

static us_text_entry_t newest(uint32_t back) {
    us_text_entry_t e = {.plate = 0};
    US_TEST_CHECK(us_text_backlog_entry(&s_text, back, &e));
    return e;
}

// NVL: a line of two messages, then a dropped line, then a line ending at once.
static void test_lines(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    pages(0);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    type_to(2); // joins the line
    type_to(4);
    const us_key_site_t a = site(0x40);
    us_text_line_end(&s_text, &s_b, &a, 9, true);
    US_TEST_CHECK(us_text_backlog_count(&s_text) == 1u);
    us_text_entry_t e = newest(0);
    US_TEST_CHECK(e.site.src == 0x40u && e.voice == 9u && e.voice_key == 0x2222u && e.style == 1u);
    US_TEST_CHECK(e.plate == 0u && e.glyphs == 4u);
    for (uint32_t k = 0; k < 4u; k++) {
        const us_text_glyph_t g = us_text_backlog_glyph(&s_text, &e, k);
        US_TEST_CHECK(g.glyph == 1u + k && g.x == s_src.glyph[k].x && g.y == s_src.glyph[k].y);
    }
    type_to(5); // the backlog is off: the line is dropped, the store keeps only the entry's records
    us_text_line_end(&s_text, &s_b, &a, 0, false);
    US_TEST_CHECK(us_text_backlog_count(&s_text) == 1u && s_text.store_used == 4u);
    type_to(6);
    const us_key_site_t b = site(0x60);
    us_text_line_end(&s_text, &s_b, &b, 0, true); // no voice
    e = newest(0);
    US_TEST_CHECK(e.glyphs == 1u && e.voice == 0u && e.voice_key == 0u);
    US_TEST_CHECK(us_text_backlog_glyph(&s_text, &e, 0).glyph == 6u);
    US_TEST_CHECK(newest(1).site.src == 0x40u && !us_text_backlog_entry(&s_text, 2, &e));
}

// ADV: the plate opens the line; a MSG over two pages makes one entry whose second page's rows lie below the first's.
static void test_line_over_pages(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    pages(0);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 1) == US_OK);
    US_TEST_CHECK(us_text_msg_begin(&s_text, 2, 1, &INSTANT, true, 0) == US_OK);
    (void)us_text_msg_poll(&s_text, MS);
    US_TEST_CHECK(us_text_msg_poll(&s_text, 2 * MS).ended && us_text_msg_runs_on(&s_text));
    US_TEST_CHECK(us_text_msg_continue(&s_text, &s_b, 10 * MS) == US_OK);
    (void)us_text_msg_poll(&s_text, 11 * MS);
    const us_key_site_t a = site(0x80);
    us_text_line_end(&s_text, &s_b, &a, 5, true);
    const us_text_entry_t e = newest(0);
    US_TEST_CHECK(e.plate == 1u && e.glyphs == 5u && e.voice_key == 0x1111u && e.style == 0u);
    US_TEST_CHECK(us_text_backlog_glyph(&s_text, &e, 0).glyph == 20u); // the plate first
    const uint32_t h = US_BUDGET_TEXT_WINDOW_ADV_TEXT_H;
    for (uint32_t k = 0; k < 5u; k++) {
        const us_text_glyph_t g = us_text_backlog_glyph(&s_text, &e, 1u + k);
        US_TEST_CHECK(g.glyph == 11u + k && g.y == (k < 3u ? 12u : 12u + h));
    }
    // a new page after the line's end opens the next line there, with no rows carried over
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    type_to(1);
    us_text_line_end(&s_text, &s_b, &a, 0, true);
    const us_text_entry_t next = newest(0);
    US_TEST_CHECK(next.glyphs == 1u && us_text_backlog_glyph(&s_text, &next, 0).y == 30u);
}

// The ring keeps the newest US_TEXT_BACKLOG_ENTRIES entries; the store drops the oldest entries to make room.
static void test_ring_and_store(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    pages(0);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    for (uint32_t i = 0; i < US_TEXT_BACKLOG_ENTRIES + 2u; i++) {
        const us_key_site_t a = site(i);
        us_text_line_end(&s_text, &s_b, &a, 0, true);
    }
    US_TEST_CHECK(us_text_backlog_count(&s_text) == US_TEXT_BACKLOG_ENTRIES);
    US_TEST_CHECK(newest(0).site.src == US_TEXT_BACKLOG_ENTRIES + 1u &&
                  newest(US_TEXT_BACKLOG_ENTRIES - 1u).site.src == 2u);
    us_text_backlog_clear(&s_text);
    US_TEST_CHECK(us_text_backlog_count(&s_text) == 0u && s_text.store_used == 0u);
    // lines of 400 records: the store's 16 384 hold 40 of them
    s_src = (block_src_t){0};
    for (uint32_t i = 0; i < 400u; i++) {
        add_glyph(&s_src, 1u + i % 30u, i % 400u, 12, 0);
    }
    add_page(&s_src, 0, 1, 0xFF);
    build_block(&s_src, &s_b);
    for (uint32_t i = 0; i < 50u; i++) {
        US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
        type_to(400);
        const us_key_site_t a = site(i);
        us_text_line_end(&s_text, &s_b, &a, 0, true);
    }
    US_TEST_CHECK(us_text_backlog_count(&s_text) == US_TEXT_STORE_GLYPHS / 400u);
    const us_text_entry_t e = newest(0);
    US_TEST_CHECK(e.site.src == 49u && e.glyphs == 400u);
    for (uint32_t k = 0; k < e.glyphs; k += 37u) {
        US_TEST_CHECK(us_text_backlog_glyph(&s_text, &e, k).x == k);
    }
}

// BACKLOG_ADD: a page of its own as an entry, the open line dropped; a bad page or range is a bad op.
static void test_backlog_page(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    pages(0);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    type_to(3);
    const us_key_site_t a = site(0x90);
    US_TEST_CHECK(us_text_backlog_page(&s_text, &s_b, 3, 0, 2, &a, 9) == US_OK);
    us_text_entry_t e = newest(0);
    US_TEST_CHECK(e.style == 2u && e.glyphs == 2u && e.plate == 0u && e.voice_key == 0x2222u);
    US_TEST_CHECK(us_text_backlog_glyph(&s_text, &e, 1).glyph == 17u && s_text.store_used == 2u);
    US_TEST_CHECK(us_text_backlog_page(&s_text, &s_b, 1, 1, 3, &a, 0) == US_OK); // an ADV page: with its plate
    e = newest(0);
    US_TEST_CHECK(e.plate == 1u && e.glyphs == 2u && us_text_backlog_glyph(&s_text, &e, 1).glyph == 12u);
    US_TEST_CHECK(us_text_backlog_page(&s_text, &s_b, 4, 0, 0, &a, 0) == US_E_VM_BAD_OP);
    US_TEST_CHECK(us_text_backlog_page(&s_text, &s_b, 3, 1, 3, &a, 0) == US_E_VM_BAD_OP);
    US_TEST_CHECK(us_text_backlog_page(&s_text, &s_b, 3, 2, 1, &a, 0) == US_E_VM_BAD_OP);
    US_TEST_CHECK(us_text_backlog_count(&s_text) == 2u);
}

static uint8_t s_save[8192];

// INV-TXT-1, INV-DATA-3: the save keeps the MSG's site key and the voice's key, never an id or a page; a build with
// another layout and other asset ids re-adds each entry from its key, and the entry replays the same voice by key.
// The save's site keys a fake package knows: every one, or none.
static bool known(void *ctx, const us_key_site_t *site) {
    (void)ctx;
    (void)site;
    return true;
}

static bool unknown(void *ctx, const us_key_site_t *site) {
    (void)ctx;
    (void)site;
    return false;
}

// A key of a file this package lacks is another revision; a section that claims more entries than the ring, or ends
// early, is corrupt.
static void load_refused(uint32_t bytes) {
    us_serial_t r;
    us_serial_reader(&r, s_save, bytes);
    US_TEST_CHECK(us_text_backlog_load(&s_text, &r, false, unknown, NULL) == US_E_SAVE_REVISION);
    us_serial_t bad;
    us_serial_writer(&bad, s_save, (uint32_t)sizeof(s_save));
    us_serial_put_u32(&bad, US_TEXT_BACKLOG_ENTRIES + 1u);
    us_serial_reader(&r, s_save, 4);
    US_TEST_CHECK(us_text_backlog_load(&s_text, &r, false, known, NULL) == US_E_SAVE_CORRUPT);
    us_serial_writer(&bad, s_save, (uint32_t)sizeof(s_save));
    us_serial_put_u32(&bad, 2);
    us_serial_reader(&r, s_save, 4u + 32u);
    US_TEST_CHECK(us_text_backlog_load(&s_text, &r, false, known, NULL) == US_E_SAVE_CORRUPT);
}

// A load's entries come back unresolved and are found again newest first in the build that loads them (B's layout,
// the voice renumbered); one that cannot be is dropped; refused keys and corrupt sections change nothing.
static void load_and_resolve(uint32_t bytes, const us_key_site_t *site_a) {
    const us_key_site_t a = *site_a;
    us_serial_t r;
    us_serial_reader(&r, s_save, bytes);
    US_TEST_CHECK(us_text_backlog_load(&s_text, &r, false, known, NULL) == US_OK && newest(0).site.src == 0x60u);
    us_serial_reader(&r, s_save, bytes);
    US_TEST_CHECK(us_text_backlog_load(&s_text, &r, true, known, NULL) == US_OK &&
                  us_text_backlog_count(&s_text) == 2u);
    us_text_entry_t u;
    US_TEST_CHECK(us_text_backlog_unresolved(&s_text, &u) && u.site.src == 0x60u && u.voice_key == 0u &&
                  u.glyphs == 0u);
    const us_text_part_t second = {0, 3, 6}; // where play finds each MSG's line again, the newest first
    US_TEST_CHECK(us_text_backlog_resolve(&s_text, &s_b, &second, 1, 0) == US_OK);
    US_TEST_CHECK(us_text_backlog_unresolved(&s_text, &u) && u.site.src == 0x40u && u.voice_key == 0x2222u);
    US_TEST_CHECK(u.site.file == a.file && u.site.revision[7] == 8u && u.site.kind == 1u);
    uint32_t voice = 0;
    US_TEST_CHECK(us_text_asset_id(&s_b, u.voice_key, &voice));
    const us_text_part_t first = {0, 0, 3};
    US_TEST_CHECK(us_text_backlog_resolve(&s_text, &s_b, &first, 1, voice) == US_OK);
    US_TEST_CHECK(!us_text_backlog_unresolved(&s_text, &u));
    const us_text_entry_t e = newest(1);
    US_TEST_CHECK(e.site.src == 0x40u && e.voice == 41u && e.voice_key == 0x2222u && e.glyphs == 3u);
    US_TEST_CHECK(us_text_backlog_glyph(&s_text, &e, 0).x == 3u); // B's layout
    US_TEST_CHECK(newest(0).glyphs == 3u && us_text_backlog_glyph(&s_text, &e, e.plate).y < 200u);
    // an entry that cannot be found again is dropped, the newer ones kept
    us_serial_reader(&r, s_save, bytes);
    US_TEST_CHECK(us_text_backlog_load(&s_text, &r, true, known, NULL) == US_OK);
    US_TEST_CHECK(us_text_backlog_resolve(&s_text, &s_b, &second, 1, 0) == US_OK);
    us_text_backlog_drop_unresolved(&s_text);
    US_TEST_CHECK(us_text_backlog_count(&s_text) == 1u && !us_text_backlog_unresolved(&s_text, &u));
    load_refused(bytes);
}

static void test_save_across_builds(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    pages(0);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    type_to(3);
    const us_key_site_t a = site(0x40);
    us_text_line_end(&s_text, &s_b, &a, 9, true);
    type_to(6);
    const us_key_site_t b = site(0x60);
    us_text_line_end(&s_text, &s_b, &b, 0, true);
    us_serial_t w;
    us_serial_writer(&w, s_save, (uint32_t)sizeof(s_save));
    US_TEST_CHECK(us_text_backlog_save(&s_text, &w) == US_OK && w.pos == 4u + 2u * 32u);
    // build B: every glyph 3 px to the right and the voice's id renumbered; the keys stay
    pages(3);
    s_src.key[1].asset = 41;
    build_block(&s_src, &s_b);
    load_and_resolve(w.pos, &a);
    // a writer without room fails
    us_serial_writer(&w, s_save, 20); // one entry: 36 bytes
    US_TEST_CHECK(us_text_backlog_save(&s_text, &w) == US_E_SAVE_FAILED);
}

int main(void) {
    test_lines();
    test_line_over_pages();
    test_ring_and_store();
    test_backlog_page();
    test_save_across_builds();
    return us_test_result("test_text_backlog");
}
