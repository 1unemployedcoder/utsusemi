// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of text's backlog (C-TEST-1; text.md section 6, ADR-0049): a line's glyphs gathered over its messages and
// the pages it runs over, its name plate, the voices its messages took (every one, in their order, by key and by id),
// the ring, the store and the voice ring dropping their oldest entries, BACKLOG_ADD's page, and the save section of
// keys a load re-adds entries from in a build of another layout, the layout before it migrated (INV-TXT-1,
// INV-DATA-3). Synthetic fonts and blocks only (us_test_text.h).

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

// Whether entry `e` keeps exactly the voices `ids` (their keys `keys`), in that order.
static bool voices_are(const us_text_entry_t *e, const uint32_t *ids, const uint64_t *keys, uint32_t n) {
    bool same = e->voices == n;
    for (uint32_t k = 0; same && k < n; k++) {
        const us_text_voice_t v = us_text_backlog_voice(&s_text, e, k);
        same = v.id == ids[k] && v.key == keys[k];
    }
    return same;
}

// NVL: a line of two messages, then a dropped line, then a line ending at once.
static void test_lines(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    pages(0);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    us_text_line_voice(&s_text, &s_b, 9);
    type_to(2); // joins the line
    type_to(4);
    const us_key_site_t a = site(0x40);
    us_text_line_end(&s_text, &a, true);
    US_TEST_CHECK(us_text_backlog_count(&s_text) == 1u);
    us_text_entry_t e = newest(0);
    const uint32_t nine[1] = {9};
    const uint64_t nine_key[1] = {0x2222};
    US_TEST_CHECK(e.site.src == 0x40u && voices_are(&e, nine, nine_key, 1) && e.style == 1u);
    US_TEST_CHECK(e.plate == 0u && e.glyphs == 4u);
    for (uint32_t k = 0; k < 4u; k++) {
        const us_text_glyph_t g = us_text_backlog_glyph(&s_text, &e, k);
        US_TEST_CHECK(g.glyph == 1u + k && g.x == s_src.glyph[k].x && g.y == s_src.glyph[k].y);
    }
    us_text_line_voice(&s_text, &s_b, 5);
    type_to(5); // the backlog is off: the line is dropped, the store keeps only the entry's records and voice
    us_text_line_end(&s_text, &a, false);
    US_TEST_CHECK(us_text_backlog_count(&s_text) == 1u && s_text.store_used == 4u && s_text.voice_used == 1u);
    us_text_line_voice(&s_text, &s_b, 0); // a message with no voice keeps none
    type_to(6);
    const us_key_site_t b = site(0x60);
    us_text_line_end(&s_text, &b, true); // no voice
    e = newest(0);
    US_TEST_CHECK(e.glyphs == 1u && e.voices == 0u);
    US_TEST_CHECK(us_text_backlog_glyph(&s_text, &e, 0).glyph == 6u);
    US_TEST_CHECK(newest(1).site.src == 0x40u && !us_text_backlog_entry(&s_text, 2, &e));
}

// INV-TXT-1: an entry keeps every voice its line's messages took, in their order (the original's backlog replays them
// in turn, census 3bff02683e192e35:100-116): a line of three messages, voiced, unvoiced and voiced, keeps both; a line
// whose last message has no voice keeps its earlier message's; the next line starts with none.
static void test_line_voices(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    pages(0);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    us_text_line_voice(&s_text, &s_b, 9);
    type_to(1);
    us_text_line_voice(&s_text, &s_b, 0);
    type_to(2);
    us_text_line_voice(&s_text, &s_b, 5);
    type_to(3);
    const us_key_site_t a = site(0x40);
    us_text_line_end(&s_text, &a, true);
    const uint32_t both[2] = {9, 5};
    const uint64_t both_keys[2] = {0x2222, 0x1111};
    us_text_entry_t e = newest(0);
    US_TEST_CHECK(e.glyphs == 3u && voices_are(&e, both, both_keys, 2) &&
                  "every voice of the line, in its messages' order");
    us_text_line_voice(&s_text, &s_b, 5);
    type_to(4);
    type_to(5); // the line's last message took no voice
    const us_key_site_t b = site(0x50);
    us_text_line_end(&s_text, &b, true);
    const uint32_t five[1] = {5};
    const uint64_t five_key[1] = {0x1111};
    e = newest(0);
    US_TEST_CHECK(voices_are(&e, five, five_key, 1) && "an earlier message's voice kept");
    type_to(6);
    const us_key_site_t c = site(0x60);
    us_text_line_end(&s_text, &c, true);
    US_TEST_CHECK(newest(0).voices == 0u && voices_are(&e, five, five_key, 1));
    US_TEST_CHECK(s_text.voice_used == 3u);
}

// The voice ring keeps the newest entries' voices: once it is full the oldest entries leave it (and the backlog) to
// make room, the newer ones' voices whole.
static void test_voice_ring(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    pages(0);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    const uint32_t lines = US_TEXT_BACKLOG_VOICES / 3u + 7u; // three voices a line: more than the ring holds
    for (uint32_t i = 0; i < lines; i++) {
        us_text_line_voice(&s_text, &s_b, 9);
        us_text_line_voice(&s_text, &s_b, 5);
        us_text_line_voice(&s_text, &s_b, (i % 2u) != 0u ? 9u : 5u);
        const us_key_site_t a = site(i);
        us_text_line_end(&s_text, &a, true);
    }
    const uint32_t kept = US_TEXT_BACKLOG_VOICES / 3u;
    US_TEST_CHECK(us_text_backlog_count(&s_text) == kept && s_text.voice_used == 3u * kept);
    for (uint32_t back = 0; back < kept; back++) {
        const uint32_t i = lines - 1u - back;
        const us_text_entry_t e = newest(back);
        const uint32_t ids[3] = {9, 5, (i % 2u) != 0u ? 9u : 5u};
        const uint64_t keys[3] = {0x2222, 0x1111, (i % 2u) != 0u ? 0x2222u : 0x1111u};
        US_TEST_CHECK(e.site.src == i && voices_are(&e, ids, keys, 3));
    }
    us_text_backlog_clear(&s_text);
    US_TEST_CHECK(s_text.voice_used == 0u && s_text.line_voices == 0u);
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
    us_text_line_voice(&s_text, &s_b, 5);
    us_text_line_end(&s_text, &a, true);
    const us_text_entry_t e = newest(0);
    US_TEST_CHECK(e.plate == 1u && e.glyphs == 5u && e.voices == 1u && e.style == 0u);
    US_TEST_CHECK(us_text_backlog_voice(&s_text, &e, 0).key == 0x1111u);
    US_TEST_CHECK(us_text_backlog_glyph(&s_text, &e, 0).glyph == 20u); // the plate first
    const uint32_t h = US_BUDGET_TEXT_WINDOW_ADV_TEXT_H;
    for (uint32_t k = 0; k < 5u; k++) {
        const us_text_glyph_t g = us_text_backlog_glyph(&s_text, &e, 1u + k);
        US_TEST_CHECK(g.glyph == 11u + k && g.y == (k < 3u ? 12u : 12u + h));
    }
    // a new page after the line's end opens the next line there, with no rows carried over
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    type_to(1);
    us_text_line_end(&s_text, &a, true);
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
        us_text_line_voice(&s_text, &s_b, 9);
        us_text_line_end(&s_text, &a, true);
    }
    US_TEST_CHECK(s_text.voice_used == US_TEXT_BACKLOG_ENTRIES); // the entries the ring dropped took their voices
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
        us_text_line_end(&s_text, &a, true);
    }
    US_TEST_CHECK(us_text_backlog_count(&s_text) == US_TEXT_STORE_GLYPHS / 400u);
    const us_text_entry_t e = newest(0);
    US_TEST_CHECK(e.site.src == 49u && e.glyphs == 400u);
    for (uint32_t k = 0; k < e.glyphs; k += 37u) {
        US_TEST_CHECK(us_text_backlog_glyph(&s_text, &e, k).x == k);
    }
}

// BACKLOG_ADD: a page of its own as an entry with its one voice, the open line dropped with its voices; a bad page or
// range is a bad op.
static void test_backlog_page(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    pages(0);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    us_text_line_voice(&s_text, &s_b, 5);
    type_to(3);
    const us_key_site_t a = site(0x90);
    US_TEST_CHECK(us_text_backlog_page(&s_text, &s_b, 3, 0, 2, &a, 9) == US_OK);
    us_text_entry_t e = newest(0);
    const uint32_t nine[1] = {9};
    const uint64_t nine_key[1] = {0x2222};
    US_TEST_CHECK(e.style == 2u && e.glyphs == 2u && e.plate == 0u && voices_are(&e, nine, nine_key, 1));
    US_TEST_CHECK(us_text_backlog_glyph(&s_text, &e, 1).glyph == 17u && s_text.store_used == 2u);
    US_TEST_CHECK(s_text.voice_used == 1u && s_text.line_voices == 0u); // the open line's voice dropped with it
    US_TEST_CHECK(us_text_backlog_page(&s_text, &s_b, 1, 1, 3, &a, 0) == US_OK); // an ADV page: with its plate
    e = newest(0);
    US_TEST_CHECK(e.plate == 1u && e.glyphs == 2u && us_text_backlog_glyph(&s_text, &e, 1).glyph == 12u);
    US_TEST_CHECK(us_text_backlog_page(&s_text, &s_b, 4, 0, 0, &a, 0) == US_E_VM_BAD_OP);
    US_TEST_CHECK(us_text_backlog_page(&s_text, &s_b, 3, 1, 3, &a, 0) == US_E_VM_BAD_OP);
    US_TEST_CHECK(us_text_backlog_page(&s_text, &s_b, 3, 2, 1, &a, 0) == US_E_VM_BAD_OP);
    US_TEST_CHECK(us_text_backlog_count(&s_text) == 2u);
}

static uint8_t s_save[8192];

// INV-TXT-1, INV-DATA-3: the save keeps the MSG's site key and its voices' keys, never an id or a page; a build with
// another layout and other asset ids re-adds each entry from its key, and the entry replays the same voices by key.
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

#define ENTRY_BYTES 28u // a layout-2 entry without its voices: the site key (24) and the voice count (4)

// Writes a site key's 24 bytes as the section holds them.
static void put_site(us_serial_t *w, uint32_t src) {
    static const uint8_t PAD[3] = {0, 0, 0};
    const us_key_site_t k = site(src);
    us_serial_put_u64(w, k.file);
    us_serial_put_bytes(w, k.revision, (uint32_t)sizeof(k.revision));
    us_serial_put_u32(w, k.src);
    us_serial_put_u8(w, k.kind);
    us_serial_put_bytes(w, PAD, (uint32_t)sizeof(PAD));
}

// A key of a file this package lacks is another revision; a section that claims more entries than the ring or more
// voices than the voice ring, ends early, or comes in a layout text does not read, is corrupt.
static void load_refused(uint32_t bytes) {
    us_serial_t r;
    us_serial_reader(&r, s_save, bytes);
    US_TEST_CHECK(us_text_backlog_load(&s_text, &r, US_TEXT_BACKLOG_LAYOUT, false, unknown, NULL) ==
                  US_E_SAVE_REVISION);
    us_serial_reader(&r, s_save, bytes);
    US_TEST_CHECK(us_text_backlog_load(&s_text, &r, US_TEXT_BACKLOG_LAYOUT + 1u, false, known, NULL) ==
                  US_E_SAVE_CORRUPT);
    us_serial_t bad;
    us_serial_writer(&bad, s_save, (uint32_t)sizeof(s_save));
    us_serial_put_u32(&bad, US_TEXT_BACKLOG_ENTRIES + 1u);
    us_serial_reader(&r, s_save, 4);
    US_TEST_CHECK(us_text_backlog_load(&s_text, &r, US_TEXT_BACKLOG_LAYOUT, false, known, NULL) == US_E_SAVE_CORRUPT);
    us_serial_writer(&bad, s_save, (uint32_t)sizeof(s_save));
    us_serial_put_u32(&bad, 2);
    put_site(&bad, 0x40);
    us_serial_put_u32(&bad, 0);
    us_serial_reader(&r, s_save, bad.pos);
    US_TEST_CHECK(us_text_backlog_load(&s_text, &r, US_TEXT_BACKLOG_LAYOUT, false, known, NULL) == US_E_SAVE_CORRUPT);
    // two entries whose voices together are more than the voice ring holds
    us_serial_writer(&bad, s_save, (uint32_t)sizeof(s_save));
    us_serial_put_u32(&bad, 2);
    for (uint32_t i = 0; i < 2u; i++) {
        put_site(&bad, 0x40u + i);
        const uint32_t n = US_TEXT_BACKLOG_VOICES / 2u + 1u;
        us_serial_put_u32(&bad, n);
        for (uint32_t k = 0; k < n; k++) {
            us_serial_put_u64(&bad, 0x1111);
        }
    }
    us_serial_reader(&r, s_save, bad.pos);
    US_TEST_CHECK(us_text_backlog_load(&s_text, &r, US_TEXT_BACKLOG_LAYOUT, false, known, NULL) == US_E_SAVE_CORRUPT);
}

// A load's entries come back unresolved, their voices' keys kept, and are found again newest first in the build that
// loads them (B's layout, the voices renumbered: every voice of an entry by its key); one that cannot be is dropped,
// the older ones keeping their voices; refused keys and corrupt sections change nothing.
static void load_and_resolve(uint32_t bytes, const us_key_site_t *site_a) {
    const us_key_site_t a = *site_a;
    us_serial_t r;
    us_serial_reader(&r, s_save, bytes);
    US_TEST_CHECK(us_text_backlog_load(&s_text, &r, US_TEXT_BACKLOG_LAYOUT, false, known, NULL) == US_OK &&
                  newest(0).site.src == 0x60u);
    us_serial_reader(&r, s_save, bytes);
    US_TEST_CHECK(us_text_backlog_load(&s_text, &r, US_TEXT_BACKLOG_LAYOUT, true, known, NULL) == US_OK &&
                  us_text_backlog_count(&s_text) == 2u);
    us_text_entry_t u;
    US_TEST_CHECK(us_text_backlog_unresolved(&s_text, &u) && u.site.src == 0x60u && u.voices == 0u && u.glyphs == 0u);
    uint32_t dropped = 7;
    const us_text_part_t second = {0, 3, 6}; // where play finds each MSG's line again, the newest first
    US_TEST_CHECK(us_text_backlog_resolve(&s_text, &s_b, &second, 1, &dropped) == US_OK && dropped == 0u);
    const uint32_t unresolved_ids[2] = {0, 0};
    const uint64_t keys[2] = {0x2222, 0x1111};
    US_TEST_CHECK(us_text_backlog_unresolved(&s_text, &u) && u.site.src == 0x40u &&
                  voices_are(&u, unresolved_ids, keys, 2) && "the voices' keys kept, no ids yet");
    US_TEST_CHECK(u.site.file == a.file && u.site.revision[7] == 8u && u.site.kind == 1u);
    const us_text_part_t first = {0, 0, 3};
    US_TEST_CHECK(us_text_backlog_resolve(&s_text, &s_b, &first, 1, &dropped) == US_OK && dropped == 0u);
    US_TEST_CHECK(!us_text_backlog_unresolved(&s_text, &u));
    const us_text_entry_t e = newest(1);
    const uint32_t ids[2] = {41, 5};
    US_TEST_CHECK(e.site.src == 0x40u && e.glyphs == 3u && voices_are(&e, ids, keys, 2) &&
                  "every voice found again by its key in B");
    US_TEST_CHECK(us_text_backlog_glyph(&s_text, &e, 0).x == 3u); // B's layout
    US_TEST_CHECK(newest(0).glyphs == 3u && us_text_backlog_glyph(&s_text, &e, e.plate).y < 200u);
    // an entry that cannot be found again is dropped, the older one keeping its voices' keys
    us_serial_reader(&r, s_save, bytes);
    US_TEST_CHECK(us_text_backlog_load(&s_text, &r, US_TEXT_BACKLOG_LAYOUT, true, known, NULL) == US_OK);
    us_text_backlog_drop_unresolved(&s_text);
    US_TEST_CHECK(us_text_backlog_count(&s_text) == 1u && us_text_backlog_unresolved(&s_text, &u) &&
                  u.site.src == 0x40u && voices_are(&u, unresolved_ids, keys, 2));
    US_TEST_CHECK(s_text.voice_used == 2u);
    load_refused(bytes);
}

static void test_save_across_builds(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    pages(0);
    US_TEST_CHECK(us_text_page(&s_text, &s_b, 0) == US_OK);
    us_text_line_voice(&s_text, &s_b, 9);
    type_to(1);
    us_text_line_voice(&s_text, &s_b, 5);
    type_to(3);
    const us_key_site_t a = site(0x40);
    us_text_line_end(&s_text, &a, true);
    type_to(6);
    const us_key_site_t b = site(0x60);
    us_text_line_end(&s_text, &b, true);
    us_serial_t w;
    us_serial_writer(&w, s_save, (uint32_t)sizeof(s_save));
    US_TEST_CHECK(us_text_backlog_save(&s_text, &w) == US_OK && w.pos == 4u + 2u * ENTRY_BYTES + 2u * 8u);
    // build B: every glyph 3 px to the right and voice 9 renumbered 41; the keys stay
    pages(3);
    s_src.key[1].asset = 41;
    build_block(&s_src, &s_b);
    load_and_resolve(w.pos, &a);
    // a writer without room fails
    us_serial_writer(&w, s_save, 20); // one entry: 28 bytes
    US_TEST_CHECK(us_text_backlog_save(&s_text, &w) == US_E_SAVE_FAILED);
}

// A voice whose key the loading build's unit lacks leaves its entry, counted; the entry's other voices stay.
static void test_voice_not_found(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    pages(0);
    us_serial_t w;
    us_serial_writer(&w, s_save, (uint32_t)sizeof(s_save));
    us_serial_put_u32(&w, 1);
    put_site(&w, 0x40);
    us_serial_put_u32(&w, 3);
    us_serial_put_u64(&w, 0x1111);
    us_serial_put_u64(&w, 0x9999); // no voice of the unit
    us_serial_put_u64(&w, 0x2222);
    us_serial_t r;
    us_serial_reader(&r, s_save, w.pos);
    US_TEST_CHECK(us_text_backlog_load(&s_text, &r, US_TEXT_BACKLOG_LAYOUT, true, known, NULL) == US_OK);
    uint32_t dropped = 0;
    const us_text_part_t line = {0, 0, 3};
    US_TEST_CHECK(us_text_backlog_resolve(&s_text, &s_b, &line, 1, &dropped) == US_OK && dropped == 1u);
    const us_text_entry_t e = newest(0);
    const uint32_t ids[2] = {5, 9};
    const uint64_t keys[2] = {0x1111, 0x2222};
    US_TEST_CHECK(voices_are(&e, ids, keys, 2) && s_text.voice_used == 2u);
}

// An unresolved entry dropped between two others takes its voices with it: the older entry's voices and the newer
// resolved one's are untouched.
static void test_drop_keeps_voices(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    pages(0);
    us_serial_t w;
    us_serial_writer(&w, s_save, (uint32_t)sizeof(s_save));
    us_serial_put_u32(&w, 3);
    put_site(&w, 0x40); // oldest: voice 0x1111
    us_serial_put_u32(&w, 1);
    us_serial_put_u64(&w, 0x1111);
    put_site(&w, 0x50); // middle: 0x2222, 0x3333 (dropped)
    us_serial_put_u32(&w, 2);
    us_serial_put_u64(&w, 0x2222);
    us_serial_put_u64(&w, 0x3333);
    put_site(&w, 0x60); // newest: 0x2222
    us_serial_put_u32(&w, 1);
    us_serial_put_u64(&w, 0x2222);
    us_serial_t r;
    us_serial_reader(&r, s_save, w.pos);
    US_TEST_CHECK(us_text_backlog_load(&s_text, &r, US_TEXT_BACKLOG_LAYOUT, true, known, NULL) == US_OK);
    uint32_t dropped = 0;
    const us_text_part_t line = {0, 0, 3};
    US_TEST_CHECK(us_text_backlog_resolve(&s_text, &s_b, &line, 1, &dropped) == US_OK);
    us_text_backlog_drop_unresolved(&s_text); // the middle one
    US_TEST_CHECK(us_text_backlog_resolve(&s_text, &s_b, &line, 1, &dropped) == US_OK && dropped == 0u);
    US_TEST_CHECK(us_text_backlog_count(&s_text) == 2u && s_text.voice_used == 2u);
    const uint32_t five[1] = {5};
    const uint64_t five_key[1] = {0x1111};
    const uint32_t nine[1] = {9};
    const uint64_t nine_key[1] = {0x2222};
    const us_text_entry_t old = newest(1);
    const us_text_entry_t young = newest(0);
    US_TEST_CHECK(old.site.src == 0x40u && voices_are(&old, five, five_key, 1) && "the older entry's voice kept");
    US_TEST_CHECK(young.site.src == 0x60u && voices_are(&young, nine, nine_key, 1));
}

// The layout before (one voice key per entry, zero for none) is read and migrated: an entry of that one voice or of
// none, found again as any other.
static void test_old_layout(void) {
    US_TEST_CHECK(load_font(0) == US_OK);
    pages(0);
    us_serial_t w;
    us_serial_writer(&w, s_save, (uint32_t)sizeof(s_save));
    us_serial_put_u32(&w, 2);
    put_site(&w, 0x40);
    us_serial_put_u64(&w, 0x2222);
    put_site(&w, 0x60);
    us_serial_put_u64(&w, 0);
    US_TEST_CHECK(w.pos == 4u + 2u * 32u);
    us_serial_t r;
    us_serial_reader(&r, s_save, w.pos);
    US_TEST_CHECK(us_text_backlog_load(&s_text, &r, US_TEXT_BACKLOG_LAYOUT_OLD, true, known, NULL) == US_OK);
    US_TEST_CHECK(us_text_backlog_count(&s_text) == 2u && s_text.voice_used == 1u);
    uint32_t dropped = 0;
    const us_text_part_t second = {0, 3, 6};
    const us_text_part_t first = {0, 0, 3};
    US_TEST_CHECK(us_text_backlog_resolve(&s_text, &s_b, &second, 1, &dropped) == US_OK);
    US_TEST_CHECK(us_text_backlog_resolve(&s_text, &s_b, &first, 1, &dropped) == US_OK && dropped == 0u);
    const uint32_t nine[1] = {9};
    const uint64_t nine_key[1] = {0x2222};
    US_TEST_CHECK(newest(0).voices == 0u);
    const us_text_entry_t e = newest(1);
    US_TEST_CHECK(e.site.src == 0x40u && voices_are(&e, nine, nine_key, 1));
    // and written again in this layout
    us_serial_writer(&w, s_save, (uint32_t)sizeof(s_save));
    US_TEST_CHECK(us_text_backlog_save(&s_text, &w) == US_OK && w.pos == 4u + 2u * ENTRY_BYTES + 8u);
    us_serial_reader(&r, s_save, 4u + 32u); // the old layout cut short
    US_TEST_CHECK(us_text_backlog_load(&s_text, &r, US_TEXT_BACKLOG_LAYOUT_OLD, false, known, NULL) ==
                  US_E_SAVE_CORRUPT);
}

int main(void) {
    test_lines();
    test_line_voices();
    test_voice_ring();
    test_line_over_pages();
    test_ring_and_store();
    test_backlog_page();
    test_save_across_builds();
    test_voice_not_found();
    test_drop_keeps_voices();
    test_old_layout();
    return us_test_result("test_text_backlog");
}
