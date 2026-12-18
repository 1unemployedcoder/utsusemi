// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of save's manual slots (system.md section 1; the owner's decision of 2026-12-12, the copy's save screen):
// the 64 slots written and read with no dialog of the system's (the utility's automatic modes), the slot index of the
// system record (each slot's state, generation, local time and its writer's info) kept across a reboot, a system record
// of a build before the index read all the same and the index then learnt by the scan of every slot, a failed write
// leaving its slot unreadable, an optional section a record lacks, and a slot's ICON0 read back for the save screen's
// snapshot. Synthetic data only.

#include "us_test_save.h"

static owner_t s_pos;
static owner_t s_flags;

// FNV-1a 32 of `name`: a section's id (spec/formats.toml [save] section_frame).
static uint32_t section_id(const char *name) {
    uint32_t h = 2166136261u;
    for (const char *p = name; *p != '\0'; p++) {
        h = (h ^ (uint8_t)*p) * 16777619u;
    }
    return h;
}

// A boot keeping the card, the game record's position and the system record's flags registered.
static void boot(bool fresh_card) {
    ts_boot(fresh_card);
    s_pos = ts_owner("position", 12, 3);
    s_flags = ts_owner("flags", 6, 5);
    ts_register(US_SAVE_GAME, &s_pos);
    ts_register(US_SAVE_SYSTEM, &s_flags);
}

static bool info_is(const us_save_slot_t *slot, uint8_t seed) {
    for (uint32_t i = 0; i < US_SAVE_SLOT_INFO_BYTES; i++) {
        if (slot->info[i] != (uint8_t)(seed + i)) {
            return false;
        }
    }
    return true;
}

static bool date_is(const us_save_date_t *d, uint16_t year, uint8_t month, uint8_t day, uint8_t hour, uint8_t minute,
                    uint8_t second) {
    return d->year == year && d->month == month && d->day == day && d->hour == hour && d->minute == minute &&
           d->second == second;
}

// The slots are written and read by the utility's automatic modes: a list dialog cancelled by the player would end
// them (us_dlg_host_pick), and every manual slot is S01 .. S64; the slot index then names the slot written.
static void test_slots_without_a_dialog(void) {
    boot(true);
    uint8_t info[US_SAVE_SLOT_INFO_BYTES];
    for (uint32_t i = 0; i < US_SAVE_SLOT_INFO_BYTES; i++) {
        info[i] = (uint8_t)(40u + i);
    }
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_LOAD, 0).err == US_E_SAVE_NO_DATA && !us_save_slots_known());
    us_dlg_host_pick(US_DLG_HOST_CANCEL); // a list dialog would be cancelled: none runs
    US_TEST_CHECK(ts_run(US_SAVE_SLOT_SCAN, 0).err == US_OK && us_save_slots_known());
    const us_sys_date_t when = {.year = 2026, .month = 12, .day = 13, .hour = 22, .minute = 41, .second = 7};
    us_sys_host_set_date(&when);
    us_save_outcome_t o = ts_run_slot(US_SAVE_MANUAL_SAVE, US_SAVE_SLOTS - 1u, 70u, info);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "S64") == 0 && ts_card_get("S64"));
    const us_save_slot_t *e = us_save_slot(US_SAVE_SLOTS - 1u);
    US_TEST_CHECK(e->state == US_SAVE_SLOT_VALID && e->gen == o.generation && info_is(e, 40u));
    US_TEST_CHECK(date_is(&e->written, 2026, 12, 13, 22, 41, 7));
    const owner_t saved = s_pos;
    s_pos.value[2] ^= 0x55u;
    o = ts_run_slot(US_SAVE_MANUAL_LOAD, US_SAVE_SLOTS - 1u, 0, NULL);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "S64") == 0 && o.play_ms == 70u && s_pos.value[2] == saved.value[2]);
    US_TEST_CHECK(ts_run_slot(US_SAVE_MANUAL_LOAD, 0, 0, NULL).err == US_E_SAVE_NO_DATA); // S01: none
    us_dlg_host_pick(US_DLG_HOST_FOCUS);
}

// The slot index is the system record's: a reboot reads it back, each slot as it was.
static void test_index_kept(void) {
    boot(true);
    uint8_t info[US_SAVE_SLOT_INFO_BYTES];
    for (uint32_t i = 0; i < US_SAVE_SLOT_INFO_BYTES; i++) {
        info[i] = (uint8_t)(9u + i);
    }
    US_TEST_CHECK(ts_run(US_SAVE_SLOT_SCAN, 0).err == US_OK && us_save_slots_known());
    const uint32_t gen = ts_run_slot(US_SAVE_MANUAL_SAVE, 20, 5u, info).generation;
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_SAVE, 0).err == US_OK);
    boot(false);
    US_TEST_CHECK(!us_save_slots_known() && us_save_slot(20)->state == US_SAVE_SLOT_EMPTY);
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_LOAD, 0).err == US_OK && us_save_slots_known());
    const us_save_slot_t *e = us_save_slot(20);
    US_TEST_CHECK(e->state == US_SAVE_SLOT_VALID && e->gen == gen && info_is(e, 9u));
    US_TEST_CHECK(date_is(&e->written, 2026, 1, 2, 3, 4, 5)); // the host's clock (us_sys_host_reset)
    for (uint32_t k = 0; k < US_SAVE_SLOTS; k++) {
        US_TEST_CHECK(k == 20u || us_save_slot(k)->state == US_SAVE_SLOT_EMPTY);
    }
}

// Removes the section `name` from the record in s_ts.card (`*bytes` long, its header `head` bytes: the system record's
// 20, the game record's 28), as a build without it wrote it.
static void drop_record_section(const char *name, uint32_t head, uint32_t *bytes) {
    const uint32_t id = section_id(name);
    uint32_t at = head; // the header: magic, version, flags, CRC, size, generation (and the game record's play time)
    while (at + 12u <= *bytes) {
        const uint32_t len = ts_le32(s_ts.card + at + 8u);
        if (ts_le32(s_ts.card + at) == id) {
            for (uint32_t i = at; i + 12u + len < *bytes; i++) { // the sections after it move down
                s_ts.card[i] = s_ts.card[i + 12u + len];
            }
            *bytes -= 12u + len;
            ts_put_le32(s_ts.card + 12u, *bytes);
            ts_card_reseal(*bytes);
            return;
        }
        at += 12u + len;
    }
    US_TEST_CHECK(false); // no such section
}

// Removes the section `name` from the system record in s_ts.card (drop_record_section).
static void drop_section(const char *name, uint32_t *bytes) {
    drop_record_section(name, 20u, bytes);
}

// A system record of a build before the slot index (no `slots` section), or one that never followed a slot's save (the
// owner's pass of 2026-12-18: a slot listed with no date), is read all the same, the index unknown; the scan reads
// every slot: a valid one is known with its generation and the time and the info its own record carries (its `slot`
// section), a record of a build before that section with its generation alone (its time and info unknown), a broken one
// unreadable, the others empty.
static void test_old_record_and_scan(void) {
    boot(true);
    uint8_t info[US_SAVE_SLOT_INFO_BYTES];
    for (uint32_t i = 0; i < US_SAVE_SLOT_INFO_BYTES; i++) {
        info[i] = (uint8_t)(30u + i);
    }
    const uint32_t gen = ts_run_slot(US_SAVE_MANUAL_SAVE, 4, 1u, info).generation; // S05
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_SAVE, 0).err == US_OK && ts_card_get("SYSA"));
    uint32_t bytes = s_ts.card_bytes;
    drop_section("slots", &bytes);
    US_TEST_CHECK(ts_card_put("SYSA", bytes));
    US_TEST_CHECK(ts_card_get("S05"));
    uint32_t game = s_ts.card_bytes;
    drop_record_section("slot", 28u, &game); // S10: S05 as a build before the slot's own section wrote it
    US_TEST_CHECK(ts_card_put("S10", game));
    US_TEST_CHECK(ts_card_get("S05"));
    s_ts.card[40] ^= 0xFFu; // S09: a broken copy of S05
    US_TEST_CHECK(ts_card_put("S09", s_ts.card_bytes));
    boot(false);
    s_flags.value[0] = 0;
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_LOAD, 0).err == US_OK && s_flags.value[0] == ts_owner("flags", 6, 5).value[0]);
    US_TEST_CHECK(!us_save_slots_known());
    const uint32_t starts = us_dlg_host_seen().starts;
    US_TEST_CHECK(ts_run(US_SAVE_SLOT_SCAN, 0).err == US_OK && us_save_slots_known());
    US_TEST_CHECK(us_dlg_host_seen().starts == starts + US_SAVE_SLOTS); // one automatic read a slot
    const us_save_slot_t *e = us_save_slot(4);
    US_TEST_CHECK(e->state == US_SAVE_SLOT_VALID && e->gen == gen && info_is(e, 30u) &&
                  date_is(&e->written, 2026, 1, 2, 3, 4, 5) && "the time and info the slot's own record carries");
    e = us_save_slot(9);
    US_TEST_CHECK(e->state == US_SAVE_SLOT_VALID && e->gen == gen && date_is(&e->written, 0, 0, 0, 0, 0, 0) &&
                  e->info[0] == 0u && "an older build's record: its generation alone");
    US_TEST_CHECK(us_save_slot(8)->state == US_SAVE_SLOT_UNREADABLE && us_save_slot(8)->gen == 0u);
    US_TEST_CHECK(us_save_slot(0)->state == US_SAVE_SLOT_EMPTY && us_save_slot(63)->state == US_SAVE_SLOT_EMPTY);
    US_TEST_CHECK(us_save_system_due(false)); // the index learnt: the system record is due
}

// A write that fails leaves its slot unreadable (it may be torn); a load that finds a slot empty or valid corrects the
// index.
static void test_failed_write(void) {
    boot(true);
    US_TEST_CHECK(ts_run(US_SAVE_SLOT_SCAN, 0).err == US_OK);
    us_dlg_host_result((int32_t)0x80110385u); // the utility fails the write
    US_TEST_CHECK(ts_run_slot(US_SAVE_MANUAL_SAVE, 7, 1u, NULL).err == US_E_SAVE_FAILED);
    US_TEST_CHECK(us_save_slot(7)->state == US_SAVE_SLOT_UNREADABLE);
    US_TEST_CHECK(ts_run_slot(US_SAVE_MANUAL_LOAD, 7, 0, NULL).err == US_E_SAVE_NO_DATA);
    US_TEST_CHECK(us_save_slot(7)->state == US_SAVE_SLOT_EMPTY);
}

// A section registered optional that a record lacks (written by a build without it) is read with no bytes and layout
// 0; one registered as required is refused.
static void test_optional_section(void) {
    boot(true);
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_SAVE, 3u).err == US_OK);
    boot(false);
    owner_t extra = ts_owner("audio", 4, 9);
    extra.optional = true;
    ts_register(US_SAVE_GAME, &extra);
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_LOAD, 0).err == US_OK && extra.empty_reads == 2u && extra.read_version == 0u);
    boot(false);
    owner_t required = ts_owner("audio", 4, 9);
    ts_register(US_SAVE_GAME, &required);
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_LOAD, 0).err == US_E_SAVE_REVISION);
}

static uint8_t s_icon[US_SAVE_ICON_W * US_SAVE_ICON_H * 4u] __attribute__((aligned(64)));
static const us_dma_buf_t ICON = {.ptr = s_icon, .bytes = sizeof s_icon};

// Runs the request started to its end: its outcome.
static us_save_outcome_t until_done(void) {
    us_save_outcome_t o = {.err = US_E_ASSERT};
    for (uint32_t n = 0; us_save_update(&o) && n < 1000u; n++) {
    }
    return o;
}

// Whether s_icon holds the rows test_icon_read_back wrote into ICON0, opaque.
static bool icon_as_written(void) {
    bool same = true;
    for (uint32_t y = 0; y < US_SAVE_ICON_H; y++) {
        for (uint32_t x = 0; x < US_SAVE_ICON_W; x++) {
            const uint8_t *p = s_icon + (size_t)4u * (y * US_SAVE_ICON_W + x);
            for (uint32_t c = 0; c < 3u; c++) {
                same = same && p[c] == (uint8_t)((3u * x + c) * 3u + y * 7u);
            }
            same = same && p[3] == 0xFFu;
        }
    }
    return same;
}

// A slot's ICON0 read back (the save screen's snapshot): its rows as written, opaque 8888; a slot without a save has
// none; an icon of a form this build does not write is refused.
static void test_icon_read_back(void) {
    boot(true);
    for (uint32_t y = 0; y < US_SAVE_ICON_H; y++) {
        uint8_t *row = us_save_icon_row(y);
        for (uint32_t x = 0; x < US_SAVE_ICON_W * 3u; x++) {
            row[x] = (uint8_t)(x * 3u + y * 7u);
        }
    }
    us_save_meta_t meta = TS_META;
    meta.icon = true;
    us_save_start_slot(US_SAVE_MANUAL_SAVE, 2, &meta);
    US_TEST_CHECK(until_done().err == US_OK);
    us_test_fill(s_icon, 0, sizeof s_icon);
    us_save_start_icon(2, &ICON);
    US_TEST_CHECK(until_done().err == US_OK && icon_as_written());
    us_save_start_icon(3, &ICON); // S04: no save
    US_TEST_CHECK(until_done().err == US_E_SAVE_NO_DATA);
    static uint8_t odd[64];
    us_test_fill(odd, 0x42, sizeof odd);
    const us_dlg_save_t req = {.mode = US_DLG_AUTOSAVE,
                               .game = "USEM00001",
                               .name = "S04",
                               .data = odd,
                               .data_bytes = sizeof odd,
                               .title = "t",
                               .subtitle = "s",
                               .detail = "d",
                               .icon = odd,
                               .icon_bytes = sizeof odd}; // fmt: skip
    us_dlg_result_t r = {.err = US_E_ASSERT};
    us_dlg_save_start(&req);
    for (uint32_t n = 0; us_dlg_update(&r) && n < 1000u; n++) {
    }
    us_save_start_icon(3, &ICON);
    US_TEST_CHECK(until_done().err == US_E_SAVE_CORRUPT);
}

int main(void) {
    test_slots_without_a_dialog();
    test_index_kept();
    test_old_record_and_scan();
    test_failed_write();
    test_optional_section();
    test_icon_read_back();
    return us_test_result("test_save_slots");
}
