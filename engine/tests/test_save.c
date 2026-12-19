// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module save, its requests over dlg's in-memory card and scripted player (dlg/host/dlg_host.h):
// round trips of the game and system records (INV-SCR-3's save part), a record loaded by a build that registers its
// sections in another order (INV-DATA-3's save part), the generations and the A/B pairs across torn and failed
// writes, an old manual save and a reboot before the system record followed (INV-SYS-1), the manual slots, the last
// choice, the system record's schedule (its save written while the session plays on), and Continue: the save the
// system record names, the scan when that one is not the save named (ruling LR-56), the priorities each kind of
// request gives the utility's threads, and the safe point's save spread over frames (its record as it started, byte for
// byte). The frame and section checks, ICON0 and the misuses: test_save_check.c.

#include "us_test_save.h"

static owner_t s_pos;
static owner_t s_scene;
static owner_t s_text;
static owner_t s_flags;
static owner_t s_seen;

static bool same(const owner_t *a, const owner_t *b) {
    if (a->key != b->key || a->count != b->count) {
        return false;
    }
    for (uint32_t i = 0; i < a->count; i++) {
        if (a->value[i] != b->value[i]) {
            return false;
        }
    }
    return true;
}

static void counts_zero(void) {
    ts_counts_zero(&s_pos);
    ts_counts_zero(&s_scene);
    ts_counts_zero(&s_text);
    ts_counts_zero(&s_flags);
    ts_counts_zero(&s_seen);
}

// Three game sections and two system sections with fresh state, registered in that order.
static void owners_register(void) {
    s_pos = ts_owner("position", 20, 1);
    s_scene = ts_owner("scene", 64, 2);
    s_text = ts_owner("text", 3, 3);
    s_flags = ts_owner("flags", 10, 4);
    s_seen = ts_owner("seen", 50, 5);
    ts_register(US_SAVE_GAME, &s_pos);
    ts_register(US_SAVE_GAME, &s_scene);
    ts_register(US_SAVE_GAME, &s_text);
    ts_register(US_SAVE_SYSTEM, &s_flags);
    ts_register(US_SAVE_SYSTEM, &s_seen);
}

// INV-SCR-3 (save's part): a save and a load give every owner back exactly what it wrote, each section checked once
// and applied once, over frames; the system record likewise.
static void test_round_trip(void) {
    ts_boot(true);
    owners_register();
    us_save_outcome_t o = ts_run(US_SAVE_SYSTEM_LOAD, 0);
    US_TEST_CHECK(o.err == US_E_SAVE_NO_DATA && s_flags.checks == 0u && s_flags.applies == 0u); // the first boot
    o = ts_run(US_SAVE_QUICK_SAVE, 123456789012u);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "QA") == 0 && o.generation == 1u);
    US_TEST_CHECK(s_pos.writes == 1u && s_scene.writes == 1u && s_text.writes == 1u && s_flags.writes == 0u);
    US_TEST_CHECK(s_ts.frames > 2u && s_ts.frames < 1000u);
    const owner_t pos = s_pos;
    const owner_t scene = s_scene;
    const owner_t text = s_text;
    s_pos.value[0] ^= 0xFFFFu; // the session moves on
    s_pos.count = 5;
    s_scene.value[63] = 0;
    s_text.key = 0x1007u;
    counts_zero();
    o = ts_run(US_SAVE_QUICK_LOAD, 0);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "QA") == 0 && o.generation == 1u && o.play_ms == 123456789012u);
    US_TEST_CHECK(same(&s_pos, &pos) && same(&s_scene, &scene) && same(&s_text, &text));
    US_TEST_CHECK(s_pos.checks == 1u && s_pos.applies == 1u && s_scene.checks == 1u && s_scene.applies == 1u);
    US_TEST_CHECK(s_text.checks == 1u && s_text.applies == 1u && s_flags.checks == 0u);
    o = ts_run(US_SAVE_SYSTEM_SAVE, 99u);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "SYSA") == 0 && o.generation == 2u && s_flags.writes == 1u);
    const owner_t flags = s_flags;
    const owner_t seen = s_seen;
    s_flags.value[9] = 1;
    s_seen.count = 0;
    o = ts_run(US_SAVE_SYSTEM_LOAD, 0);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "SYSA") == 0 && o.generation == 2u && o.play_ms == 0u);
    US_TEST_CHECK(same(&s_flags, &flags) && same(&s_seen, &seen) && s_pos.applies == 1u);
}

// INV-DATA-3 (save's part): a record names its sections by stable ids and holds nothing a build assigns, so a build
// that registers the same sections in another order, over other memory, loads the first build's saves exactly.
static void test_xbuild(void) {
    ts_boot(true);
    owner_t a_pos = ts_owner("position", 8, 6);
    owner_t a_scene = ts_owner("scene", 30, 7);
    owner_t a_text = ts_owner("text", 1, 3);
    ts_register(US_SAVE_GAME, &a_pos);
    ts_register(US_SAVE_GAME, &a_scene);
    ts_register(US_SAVE_GAME, &a_text);
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_SAVE, 7u).err == US_OK);
    US_TEST_CHECK(ts_run_slot(US_SAVE_MANUAL_SAVE, 4, 8u, NULL).err == US_OK);
    ts_boot(false); // build B: the card kept
    owner_t b_text = ts_owner("text", 0, 0);
    owner_t b_pos = ts_owner("position", 0, 0);
    owner_t b_scene = ts_owner("scene", 0, 0);
    ts_register(US_SAVE_GAME, &b_text);
    ts_register(US_SAVE_GAME, &b_pos);
    ts_register(US_SAVE_GAME, &b_scene);
    us_save_outcome_t o = ts_run(US_SAVE_QUICK_LOAD, 0);
    US_TEST_CHECK(o.err == US_OK && o.play_ms == 7u);
    US_TEST_CHECK(same(&b_pos, &a_pos) && same(&b_scene, &a_scene) && same(&b_text, &a_text));
    b_pos = ts_owner("position", 0, 0);
    o = ts_run_slot(US_SAVE_MANUAL_LOAD, 4, 0, NULL);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "S05") == 0 && o.play_ms == 8u && same(&b_pos, &a_pos));
}

// Quick saves alternate between QA and QB, each with the counter's next value, reading only the saves the session
// has not seen; a load takes the newer valid one.
static void generations_alternate(void) {
    const uint32_t starts = us_dlg_host_seen().starts;
    us_save_outcome_t o = ts_run(US_SAVE_QUICK_SAVE, 1u);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "QA") == 0 && o.generation == 1u);
    US_TEST_CHECK(us_dlg_host_seen().starts == starts + 3u); // QA and QB read (none there), then QA written
    s_pos.value[0] = 2;
    o = ts_run(US_SAVE_QUICK_SAVE, 2u);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "QB") == 0 && o.generation == 2u);
    US_TEST_CHECK(us_dlg_host_seen().starts == starts + 4u); // both known now: one write
    s_pos.value[0] = 3;
    o = ts_run(US_SAVE_QUICK_SAVE, 3u);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "QA") == 0 && o.generation == 3u);
    s_pos.value[0] = 0;
    o = ts_run(US_SAVE_QUICK_LOAD, 0);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "QA") == 0 && o.generation == 3u && s_pos.value[0] == 3u);
}

// A power loss that tore the newest save leaves the previous one loadable, and the torn one is the next written; a
// write the utility fails is written again by the next save, which keeps the other, newest valid, record.
static void generations_torn(void) {
    US_TEST_CHECK(ts_card_get("QA"));
    s_ts.card[40] ^= 0xFFu; // a write the power cut short: its CRC32 fails
    US_TEST_CHECK(ts_card_put("QA", s_ts.card_bytes));
    us_save_outcome_t o = ts_run(US_SAVE_QUICK_LOAD, 0);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "QB") == 0 && o.generation == 2u && s_pos.value[0] == 2u);
    s_pos.value[0] = 5;
    us_dlg_host_result((int32_t)0x80110385u); // the utility fails the write (the card untouched)
    o = ts_run(US_SAVE_QUICK_SAVE, 5u);
    US_TEST_CHECK(o.err == US_E_SAVE_FAILED && o.raw == (int32_t)0x80110385u && strcmp(o.slot, "QA") == 0);
    US_TEST_CHECK(o.generation == 4u);
    s_pos.value[0] = 6;
    o = ts_run(US_SAVE_QUICK_SAVE, 6u); // no load between: the session itself knows QA failed
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "QA") == 0 && o.generation == 5u);
    o = ts_run(US_SAVE_QUICK_LOAD, 0);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "QA") == 0 && s_pos.value[0] == 6u);
}

// Critic SB-10: loading an old manual save, playing and quick-saving makes that quick save the newest.
static void generations_old_manual(void) {
    s_pos.value[0] = 7;
    us_save_outcome_t o = ts_run_slot(US_SAVE_MANUAL_SAVE, 0, 7u, NULL);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "S01") == 0 && o.generation == 6u);
    s_pos.value[0] = 8;
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_SAVE, 8u).generation == 7u); // QB
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_SAVE, 9u).generation == 8u); // QA
    o = ts_run_slot(US_SAVE_MANUAL_LOAD, 0, 0, NULL);
    US_TEST_CHECK(o.err == US_OK && o.generation == 6u && s_pos.value[0] == 7u);
    o = ts_run(US_SAVE_QUICK_SAVE, 10u);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "QB") == 0 && o.generation == 9u);
    s_pos.value[0] = 0;
    o = ts_run(US_SAVE_QUICK_LOAD, 0);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "QB") == 0 && s_pos.value[0] == 7u && o.play_ms == 10u);
}

// A reboot before the system record followed the last quick save: the counter on the card is behind that save; the
// first quick save of the session reads both saves and still writes the highest generation.
static void generations_reboot(void) {
    us_save_outcome_t o = ts_run(US_SAVE_SYSTEM_SAVE, 0);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "SYSA") == 0 && o.generation == 10u);
    s_pos.value[0] = 11;
    o = ts_run(US_SAVE_QUICK_SAVE, 11u);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "QA") == 0 && o.generation == 11u);
    ts_boot(false);
    owners_register();
    o = ts_run(US_SAVE_SYSTEM_LOAD, 0);
    US_TEST_CHECK(o.err == US_OK && o.generation == 10u);
    s_pos.value[0] = 12;
    o = ts_run(US_SAVE_QUICK_SAVE, 12u);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "QB") == 0 && o.generation == 12u);
    s_pos.value[0] = 0;
    o = ts_run(US_SAVE_QUICK_LOAD, 0);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "QB") == 0 && s_pos.value[0] == 12u);
}

// The system pair: SYSA and SYSB alternate; a torn newer one leaves the older at the next boot.
static void generations_system(void) {
    us_save_outcome_t o = ts_run(US_SAVE_SYSTEM_SAVE, 0);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "SYSB") == 0 && o.generation == 13u);
    ts_boot(false);
    owners_register();
    o = ts_run(US_SAVE_SYSTEM_LOAD, 0);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "SYSB") == 0 && o.generation == 13u);
    US_TEST_CHECK(ts_card_get("SYSB") && ts_card_gen() == 13u);
    s_ts.card[20] ^= 0x01u; // a byte of the first section frame
    US_TEST_CHECK(ts_card_put("SYSB", s_ts.card_bytes));
    ts_boot(false);
    owners_register();
    o = ts_run(US_SAVE_SYSTEM_LOAD, 0);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "SYSA") == 0 && o.generation == 10u);
    // the torn one is written next, above the valid one; the quick pair, not read this session yet, does not matter
    // to this pair (its next save reads both of its own first)
    o = ts_run(US_SAVE_SYSTEM_SAVE, 0);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "SYSB") == 0 && o.generation == 11u);
    o = ts_run(US_SAVE_QUICK_SAVE, 13u);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "QA") == 0 && o.generation == 13u);
}

// INV-SYS-1: the pairs and their generations.
static void test_generations(void) {
    ts_boot(true);
    owners_register();
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_LOAD, 0).err == US_E_SAVE_NO_DATA);
    generations_alternate();
    generations_torn();
    generations_old_manual();
    generations_reboot();
    generations_system();
}

// A save the utility could not read is never written over blind: the quick save fails and the card is unchanged.
static void test_probe_failure(void) {
    ts_boot(true);
    owners_register();
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_SAVE, 1u).err == US_OK);
    ts_boot(false);
    owners_register();
    us_dlg_host_result((int32_t)0x80110301u); // reading QA fails
    const uint32_t starts = us_dlg_host_seen().starts;
    const us_save_outcome_t o = ts_run(US_SAVE_QUICK_SAVE, 2u);
    US_TEST_CHECK(o.err == US_E_SAVE_FAILED && o.raw == (int32_t)0x80110301u && o.generation == 0u);
    US_TEST_CHECK(us_dlg_host_seen().starts == starts + 1u); // nothing written
    US_TEST_CHECK(ts_card_get("QA") && ts_card_gen() == 1u && !ts_card_get("QB"));
}

// The manual slots: the slot asked for, an empty slot, the last one.
static void test_manual(void) {
    ts_boot(true);
    owners_register();
    us_save_outcome_t o = ts_run_slot(US_SAVE_MANUAL_SAVE, 2, 1u, NULL);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "S03") == 0);
    const owner_t pos = s_pos;
    s_pos.value[1] = 0;
    o = ts_run_slot(US_SAVE_MANUAL_LOAD, 2, 0, NULL);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "S03") == 0 && same(&s_pos, &pos));
    counts_zero();
    o = ts_run_slot(US_SAVE_MANUAL_LOAD, 7, 0, NULL);
    US_TEST_CHECK(o.err == US_E_SAVE_NO_DATA && strcmp(o.slot, "S08") == 0 && s_pos.applies == 0u);
    o = ts_run_slot(US_SAVE_MANUAL_SAVE, US_SAVE_SLOTS - 1u, 1u, NULL);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "S64") == 0);
}

// The last choice in RAM: taken, loaded again and again (US_SAVE_CHOICE_LOAD), cleared, forgotten by another game load,
// refused when too large.
static void test_last_choice(void) {
    ts_boot(true);
    owners_register();
    US_TEST_CHECK(ts_run(US_SAVE_CHOICE_LOAD, 0).err == US_E_SAVE_NO_DATA);
    US_TEST_CHECK(us_save_last_choice_take(5000u) == US_OK);
    const owner_t pos = s_pos;
    const owner_t scene = s_scene;
    s_pos.value[3] = 0;
    s_scene.count = 1;
    us_save_outcome_t o = ts_run(US_SAVE_CHOICE_LOAD, 0);
    US_TEST_CHECK(o.err == US_OK && o.play_ms == 5000u && s_ts.frames == 1u); // in RAM: no utility run
    US_TEST_CHECK(same(&s_pos, &pos) && same(&s_scene, &scene));
    s_pos.value[3] = 1;
    US_TEST_CHECK(ts_run(US_SAVE_CHOICE_LOAD, 0).err == US_OK && same(&s_pos, &pos));
    us_save_last_choice_clear();
    US_TEST_CHECK(ts_run(US_SAVE_CHOICE_LOAD, 0).err == US_E_SAVE_NO_DATA);
    US_TEST_CHECK(us_save_last_choice_take(6000u) == US_OK);
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_SAVE, 1u).generation == 1u); // taking it moved no generation
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_LOAD, 0).err == US_OK);
    US_TEST_CHECK(ts_run(US_SAVE_CHOICE_LOAD, 0).err == US_E_SAVE_NO_DATA); // another session now
    US_TEST_CHECK(us_save_last_choice_take(7000u) == US_OK);
    s_text.pad_bytes = US_FORMATS_SAVE_GAME_MAX_SIZE;
    US_TEST_CHECK(us_save_last_choice_take(8000u) == US_E_SAVE_FAILED);
    US_TEST_CHECK(ts_run(US_SAVE_CHOICE_LOAD, 0).err == US_E_SAVE_NO_DATA);
    s_text.pad_bytes = 0;
}

// A record that does not fit its room is refused before the utility runs.
static void test_too_large(void) {
    ts_boot(true);
    owners_register();
    s_scene.pad_bytes = US_FORMATS_SAVE_GAME_MAX_SIZE - 400u;
    const uint32_t starts = us_dlg_host_seen().starts;
    const us_save_outcome_t o = ts_run(US_SAVE_QUICK_SAVE, 1u);
    US_TEST_CHECK(o.err == US_E_SAVE_FAILED && s_ts.frames == 1u && us_dlg_host_seen().starts == starts);
    US_TEST_CHECK(s_text.writes == 0u); // the owners after the one that did not fit are not asked
    s_scene.pad_bytes = 0;
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_SAVE, 1u).err == US_OK);
}

// When the system record is due: dirty and an interval of reading, a low battery, a game save (it names the newest,
// ruling LR-56); clean once saved.
static void test_schedule(void) {
    const uint32_t interval_ms = US_BUDGET_SAVE_AUTOSAVE_INTERVAL_MIN * 60000u;
    ts_boot(true);
    owners_register();
    US_TEST_CHECK(!us_save_system_due(false) && !us_save_system_due(true));
    us_save_note_reading(interval_ms); // reading while clean does not count
    us_save_system_dirty();
    US_TEST_CHECK(!us_save_system_due(false) && us_save_system_due(true));
    us_save_note_reading(interval_ms - 1u);
    US_TEST_CHECK(!us_save_system_due(false));
    us_save_note_reading(1u);
    US_TEST_CHECK(us_save_system_due(false));
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_SAVE, 0).err == US_OK);
    US_TEST_CHECK(!us_save_system_due(true));
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_SAVE, 1u).err == US_OK); // the newest game save changed
    US_TEST_CHECK(us_save_system_due(false));
    us_dlg_host_result((int32_t)0x80110385u);
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_SAVE, 0).err == US_E_SAVE_FAILED);
    US_TEST_CHECK(us_save_system_due(true)); // still dirty
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_SAVE, 0).err == US_OK && !us_save_system_due(true));
    US_TEST_CHECK(ts_run_slot(US_SAVE_MANUAL_SAVE, 0, 1u, NULL).err == US_OK);
    US_TEST_CHECK(us_save_system_due(false)); // system data follows a manual save
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_SAVE, 0).err == US_OK && !us_save_system_due(true));
}

// The system record's save at a safe point writes while the session plays on (system.md section 1): its record is the
// owners' state when it started, so what changes while it writes leaves the record due once it has ended (the change
// and the reading counted meanwhile); one that fails leaves due what was due when it started; one with no change while
// it wrote leaves it clean.
static void test_system_save_running(void) {
    const uint32_t interval_ms = US_BUDGET_SAVE_AUTOSAVE_INTERVAL_MIN * 60000u;
    ts_boot(true);
    owners_register();
    us_save_system_dirty();
    us_save_note_reading(interval_ms);
    us_save_start(US_SAVE_SYSTEM_SAVE, &TS_META);
    US_TEST_CHECK(s_flags.writes == 1u); // the record is written by its owners as it starts
    s_flags.value[0]++;                  // the session goes on: a flag changes while the record writes
    us_save_system_dirty();
    us_save_note_reading(interval_ms);
    us_save_outcome_t out = {.err = US_E_ASSERT};
    for (uint32_t n = 0; us_save_update(&out) && n < 1000u; n++) {
    }
    US_TEST_CHECK(out.err == US_OK && s_flags.writes == 1u);
    US_TEST_CHECK(us_save_system_due(false)); // the change made while it wrote is not on the card yet
    us_dlg_host_result((int32_t)0x80110385u);
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_SAVE, 0).err == US_E_SAVE_FAILED);
    US_TEST_CHECK(us_save_system_due(false)); // what was due stays due: the next safe point retries
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_SAVE, 0).err == US_OK && !us_save_system_due(true));
    US_TEST_CHECK(ts_card_get("SYSB") && ts_card_gen() == 3u); // the failed write took generation 2 (SYSB's, torn)
}

// A game load's prepare (ruling LR-35): run once a frame between every owner's check and any apply, it finds the
// sections by name; done with US_OK every section is applied, refused nothing is; the system record has none.
static uint32_t s_prep_calls;
static uint32_t s_prep_frames;
static us_err_t s_prep_result;

static us_err_t prepare(const us_save_sections_t *sections, bool *done, void *ctx) {
    (void)ctx;
    us_serial_t r;
    US_TEST_CHECK(us_save_section(sections, "scene", &r) && us_serial_get_u64(&r) == s_scene.key);
    US_TEST_CHECK(!us_save_section(sections, "flags", &r)); // a system section: not in a game record
    US_TEST_CHECK(s_pos.checks == 1u && s_text.checks == 1u && s_pos.applies == 0u && s_text.applies == 0u);
    s_prep_calls++;
    *done = s_prep_calls >= s_prep_frames;
    return *done ? s_prep_result : US_OK;
}

static void test_prepare(void) {
    ts_boot(true);
    owners_register();
    us_save_register_prepare(prepare, NULL);
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_SAVE, 1u).err == US_OK && ts_run(US_SAVE_SYSTEM_SAVE, 0).err == US_OK);
    counts_zero();
    s_prep_calls = 0;
    s_prep_result = US_OK;
    s_prep_frames = 1;
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_LOAD, 0).err == US_OK);
    const uint32_t frames = s_ts.frames; // the load with a prepare done at once
    counts_zero();
    s_prep_calls = 0;
    s_prep_frames = 3;
    us_save_outcome_t o = ts_run(US_SAVE_QUICK_LOAD, 0);
    US_TEST_CHECK(o.err == US_OK && s_prep_calls == 3u && s_ts.frames == frames + 2u); // one frame each
    US_TEST_CHECK(s_pos.applies == 1u && s_scene.applies == 1u && s_text.applies == 1u);
    counts_zero();
    s_prep_calls = 0;
    s_prep_result = US_E_SAVE_REVISION; // a key the blocks lack: refused, nothing applied
    o = ts_run(US_SAVE_QUICK_LOAD, 0);
    US_TEST_CHECK(o.err == US_E_SAVE_REVISION && s_prep_calls == 3u && s_pos.checks == 1u);
    US_TEST_CHECK(s_pos.applies == 0u && s_scene.applies == 0u && s_text.applies == 0u);
    counts_zero();
    s_prep_calls = 0;
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_LOAD, 0).err == US_OK && s_prep_calls == 0u && s_flags.applies == 1u);
    US_TEST_CHECK(us_save_last_choice_take(9u) == US_OK); // the last choice goes through it too
    s_prep_result = US_OK;
    US_TEST_CHECK(ts_run(US_SAVE_CHOICE_LOAD, 0).err == US_OK && s_prep_calls == 3u && s_pos.applies == 1u);
}

// Continue: the newest valid game record of QA, QB and the manual slots (the higher generation, INV-SYS-1), whichever
// kind; none on the card is US_E_SAVE_NO_DATA; a record of another version is passed over for a valid one.
static void test_continue(void) {
    ts_boot(true);
    owners_register();
    US_TEST_CHECK(ts_run(US_SAVE_CONTINUE, 0).err == US_E_SAVE_NO_DATA);
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_SAVE, 10u).generation == 1u);                // QA
    US_TEST_CHECK(ts_run_slot(US_SAVE_MANUAL_SAVE, 5, 20u, NULL).generation == 2u); // S06
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_SAVE, 30u).generation == 3u);                // QB
    const owner_t newest = s_pos;
    US_TEST_CHECK(ts_run_slot(US_SAVE_MANUAL_SAVE, 1, 40u, NULL).generation == 4u); // S02: the newest
    s_pos.value[0] = 0;
    us_save_outcome_t o = ts_run(US_SAVE_CONTINUE, 0);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "S02") == 0 && o.play_ms == 40u && o.generation == 4u);
    US_TEST_CHECK(same(&s_pos, &newest));
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_SAVE, 50u).generation == 5u); // QA again: a quick save newest
    o = ts_run(US_SAVE_CONTINUE, 0);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "QA") == 0 && o.play_ms == 50u);
    ts_boot(false); // after a reboot too: generations are on the card
    owners_register();
    o = ts_run(US_SAVE_CONTINUE, 0);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "QA") == 0 && o.generation == 5u);
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_SAVE, 60u).generation == 6u); // the scan told save the pair's generations
}

// Saves QA (generation 1) and S06 (2), then the system record (3), which names S06; a reboot reads it back.
static void named_setup(void) {
    ts_boot(true);
    owners_register();
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_SAVE, 10u).generation == 1u); // QA
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_SAVE, 0).generation == 2u && !us_save_system_due(false));
    US_TEST_CHECK(ts_run_slot(US_SAVE_MANUAL_SAVE, 5, 20u, NULL).generation == 3u); // S06
    US_TEST_CHECK(us_save_system_due(false)); // the system record names it at the next safe point
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_SAVE, 0).generation == 4u && !us_save_system_due(false));
    ts_boot(false);
    owners_register();
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_LOAD, 0).err == US_OK);
}

// Runs Continue: its outcome, the utility runs it made in *runs.
static us_save_outcome_t continue_runs(uint32_t *runs) {
    const uint32_t starts = us_dlg_host_seen().starts;
    const us_save_outcome_t o = ts_run(US_SAVE_CONTINUE, 0);
    *runs = us_dlg_host_seen().starts - starts;
    return o;
}

// Continue reads the one save the system record names (ruling LR-56).
static void test_continue_named(void) {
    named_setup();
    s_pos.value[0] = 0;
    uint32_t runs = 0;
    const owner_t want = ts_owner("position", 20, 1);
    us_save_outcome_t o = continue_runs(&runs);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "S06") == 0 && o.play_ms == 20u && o.generation == 3u);
    US_TEST_CHECK(runs == 1u && same(&s_pos, &want) && !us_save_system_due(false));
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_SAVE, 30u).generation == 5u); // QB: the newest, named in RAM at once
    o = continue_runs(&runs);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "QB") == 0 && o.generation == 5u && runs == 1u);
}

// The crash between the two writes (ruling LR-56): a save written over the named one whose system record never
// followed (a reboot before the next safe point) leaves the named save of another generation, and a torn one is no
// save: Continue reads every save, loads the newest valid one and names it (the system record due again).
static void test_continue_fallback(void) {
    named_setup();
    US_TEST_CHECK(ts_run_slot(US_SAVE_MANUAL_SAVE, 5, 40u, NULL).generation == 5u); // S06 written over
    ts_boot(false); // no safe point: the system record still names S06 of generation 3
    owners_register();
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_LOAD, 0).err == US_OK && !us_save_system_due(false));
    uint32_t runs = 0;
    us_save_outcome_t o = continue_runs(&runs);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "S06") == 0 && o.generation == 5u && o.play_ms == 40u);
    US_TEST_CHECK(runs == 1u + 2u + US_SAVE_SLOTS && us_save_system_due(false));
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_SAVE, 0).err == US_OK);
    ts_boot(false);
    owners_register();
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_LOAD, 0).err == US_OK);
    o = continue_runs(&runs);
    US_TEST_CHECK(o.err == US_OK && o.generation == 5u && runs == 1u); // named again
    US_TEST_CHECK(ts_card_get("S06"));
    s_ts.card[40] ^= 0x01u; // torn: its CRC fails
    US_TEST_CHECK(ts_card_put("S06", s_ts.card_bytes));
    o = continue_runs(&runs);
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "QA") == 0 && o.generation == 1u);
    US_TEST_CHECK(runs == 1u + 2u + US_SAVE_SLOTS);
}

// The system record's `newest` section (save's own): a slot beyond the saves is a corrupt record, refused whole (the
// pair's newer one's sections are checked after its frame), never a read of a save that does not exist.
static void test_newest_section(void) {
    named_setup();
    US_TEST_CHECK(ts_card_get("SYSB") && ts_card_gen() == 4u);
    US_TEST_CHECK(s_ts.card[32] == 2u + 6u); // the first section's payload (header 20, frame 12): S06's scan index + 1
    s_ts.card[32] = (uint8_t)(3u + US_SAVE_SLOTS);
    ts_card_reseal(s_ts.card_bytes);
    US_TEST_CHECK(ts_card_put("SYSB", s_ts.card_bytes));
    ts_boot(false);
    owners_register();
    const us_save_outcome_t o = ts_run(US_SAVE_SYSTEM_LOAD, 0);
    US_TEST_CHECK(o.err == US_E_SAVE_CORRUPT && strcmp(o.slot, "SYSB") == 0); // refused: nothing applied
    uint32_t runs = 0;
    const us_save_outcome_t c = continue_runs(&runs); // no save named: the scan
    US_TEST_CHECK(c.err == US_OK && strcmp(c.slot, "S06") == 0 && runs == 2u + US_SAVE_SLOTS);
}

// architecture.md section 5, system.md section 1: every utility run of the safe point's save of the system record,
// which plays on, is a background one (its threads below every runtime thread: the reads of its pair it needs first
// too); every run of a request the player waits for (the boot's and the pair's loads, the quick and manual saves and
// loads, Continue, the system record's save with the clocks held) at the Stage 0 values; both write what they should.
static void test_priorities(void) {
    ts_boot(true);
    owners_register();
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_LOAD, 0).err == US_E_SAVE_NO_DATA);    // starts 0, 1
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_SAVE, 5u).err == US_OK);                // 2, 3: QA, QB read; 4 written
    US_TEST_CHECK(ts_run_as(US_SAVE_SYSTEM_SAVE, 0, true).err == US_OK);       // 5: its pair known
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_SAVE, 0).err == US_OK);                // 6
    US_TEST_CHECK(ts_run_slot(US_SAVE_MANUAL_SAVE, 0, 6u, NULL).err == US_OK); // 7
    US_TEST_CHECK(us_dlg_host_seen().starts == 8u);
    US_TEST_CHECK(td_priorities_all(0, 4, false) && td_priorities(5, true) && td_priorities_all(6, 7, false));
    ts_boot(false); // a reboot: the pairs not read yet
    owners_register();
    const us_save_outcome_t o = ts_run_as(US_SAVE_SYSTEM_SAVE, 0, true); // 8, 9: SYSA, SYSB read; 10 written
    US_TEST_CHECK(o.err == US_OK && strcmp(o.slot, "SYSA") == 0 && s_flags.writes == 1u);
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_LOAD, 0).err == US_OK);                // 11, 12
    US_TEST_CHECK(ts_run_slot(US_SAVE_MANUAL_LOAD, 0, 0, NULL).err == US_OK); // 13
    US_TEST_CHECK(ts_run(US_SAVE_CONTINUE, 0).err == US_OK);                  // 14 ..
    US_TEST_CHECK(us_dlg_host_seen().starts > 14u);
    US_TEST_CHECK(td_priorities_all(8, 10, true) && td_priorities_all(11, US_DLG_HOST_STARTS_KEPT - 1u, false));
}

// Whether the record on the card (s_ts.card) is byte for byte the one a system save the player waits for writes of the
// owners' fresh state (owners_register's) on a fresh card after the boot's load.
static bool waited_save_writes_the_card(void) {
    static uint8_t played_on[US_FORMATS_SAVE_SYSTEM_MAX_SIZE];
    const uint32_t bytes = s_ts.card_bytes;
    for (uint32_t i = 0; i < bytes; i++) {
        played_on[i] = s_ts.card[i];
    }
    ts_boot(true);
    owners_register();
    const bool saved = ts_run(US_SAVE_SYSTEM_LOAD, 0).err == US_E_SAVE_NO_DATA &&
                       ts_run(US_SAVE_SYSTEM_SAVE, 0).err == US_OK && ts_card_get("SYSA");
    return saved && s_ts.card_bytes == bytes && memcmp(s_ts.card, played_on, bytes) == 0;
}

// The safe point's save of the system record spreads its start over frames (system.md section 1): on its start frame
// only the owners write its record (their state of that moment); the frame after seals it and starts the utility; what
// it writes is byte for byte what the same state's save the player waits for writes, though the session changed
// meanwhile.
static void test_safe_point_frames(void) {
    ts_boot(true);
    owners_register();
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_LOAD, 0).err == US_E_SAVE_NO_DATA); // the boot's: SYSA and SYSB known
    const uint32_t starts = us_dlg_host_seen().starts;
    us_save_meta_t meta = TS_META;
    meta.background = true;
    us_save_start(US_SAVE_SYSTEM_SAVE, &meta);
    US_TEST_CHECK(s_flags.writes == 1u && s_seen.writes == 1u); // the record, as the session stands
    US_TEST_CHECK(us_dlg_host_seen().starts == starts);         // nothing else on the safe point's frame
    s_flags.value[0]++; // the session goes on: a flag changes after the record was written
    s_seen.value[3] ^= 0x10u;
    us_save_outcome_t out = {.err = US_E_ASSERT};
    us_save_still(true, false);
    US_TEST_CHECK(us_save_update(&out) && us_dlg_host_seen().starts == starts); // the start frame's own update
    us_save_still(true, false);
    US_TEST_CHECK(us_save_update(&out) && us_dlg_host_seen().starts == starts + 1u); // the next, still: sealed, started
    US_TEST_CHECK(td_priorities(starts, true));
    for (uint32_t n = 0; us_save_update(&out) && n < 1000u; n++) {
    }
    US_TEST_CHECK(out.err == US_OK && strcmp(out.slot, "SYSA") == 0 && out.generation == 1u && s_flags.writes == 1u);
    US_TEST_CHECK(ts_card_get("SYSA") && s_ts.card_bytes > 0u && waited_save_writes_the_card());
}

// A save made under another title loads: no load request names one (the utility finds a save by the game's name, the
// save's and the key), so the title a later build gives its saves leaves the older ones as they are.
static void test_a_save_under_another_title_loads(void) {
    ts_boot(true);
    owners_register();
    us_save_meta_t meta = TS_META;
    meta.title = "Utsusemi"; // the title every save had before the owner named the game's
    us_save_start(US_SAVE_QUICK_SAVE, &meta);
    us_save_outcome_t out = {.err = US_E_ASSERT};
    for (uint32_t n = 0; us_save_update(&out) && n < 1000u; n++) {
    }
    US_TEST_CHECK(out.err == US_OK && strcmp(us_dlg_host_seen().title, "Utsusemi") == 0);
    const uint32_t kept = s_pos.value[0];
    s_pos.value[0] = kept + 1;
    out = ts_run(US_SAVE_QUICK_LOAD, 0);
    US_TEST_CHECK(out.err == US_OK && s_pos.value[0] == kept && us_dlg_host_seen().title[0] == '\0');
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_SAVE, 1u).err == US_OK); // the next save, under this build's title
    US_TEST_CHECK(strcmp(us_dlg_host_seen().title, TS_META.title) == 0);
    US_TEST_CHECK(ts_run(US_SAVE_QUICK_LOAD, 0).err == US_OK && us_dlg_host_seen().title[0] == '\0');
}

// Updates of the running request, each with the word (`still`, `urged`), until the utility starts once more than
// `starts` or `n` updates have run: the updates it took (n + 1 when it did not start).
static uint32_t updates_to_start(uint32_t starts, bool still, bool urged, uint32_t n) {
    us_save_outcome_t out = {.err = US_E_ASSERT};
    for (uint32_t k = 1; k <= n; k++) {
        us_save_still(still, urged);
        US_TEST_CHECK(us_save_update(&out));
        if (us_dlg_host_starts() > starts) {
            return k;
        }
    }
    return n + 1u;
}

// Runs the running request to its end with the still word every frame.
static us_save_outcome_t finish_still(void) {
    us_save_outcome_t out = {.err = US_E_ASSERT};
    for (uint32_t n = 0; n < 1000u; n++) {
        us_save_still(true, false);
        if (!us_save_update(&out)) {
            break;
        }
    }
    return out;
}

// INV-SYS-11 (system.md section 1, ruling LR-296): each utility run of the safe point's save (background) starts only
// in an update whose word says the frame is still, or that something waits for the request, or once it has waited
// still_wait_frames updates for one; each start is counted by its reason. The reads of its pair it needs first wait the
// same way. A request the player waits for starts at once, whatever the word.
static void test_still_start(void) {
    ts_boot(true);
    owners_register();
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_LOAD, 0).err == US_E_SAVE_NO_DATA); // the boot's: SYSA and SYSB known
    us_save_meta_t meta = TS_META;
    meta.background = true;
    // never still for 40 frames, then still: the run starts in the still frame's update
    uint32_t starts = us_dlg_host_starts();
    us_save_start(US_SAVE_SYSTEM_SAVE, &meta);
    US_TEST_CHECK(updates_to_start(starts, false, false, 40u) == 41u && us_dlg_host_starts() == starts);
    US_TEST_CHECK(updates_to_start(starts, true, false, 1u) == 1u);
    US_TEST_CHECK(finish_still().err == US_OK);
    us_save_starts_t c = us_save_starts();
    US_TEST_CHECK(c.still == 1u && c.urged == 0u && c.bound == 0u);
    // never still: the run starts once it has waited still_wait_frames updates, counted as such
    starts = us_dlg_host_starts();
    us_save_start(US_SAVE_SYSTEM_SAVE, &meta);
    const uint32_t bound = US_BUDGET_SAVE_STILL_WAIT_FRAMES;
    const uint32_t k = updates_to_start(starts, false, false, bound + 10u);
    US_TEST_CHECK(k >= bound && k <= bound + 2u); // the start frame's own update, then the bound's
    US_TEST_CHECK(finish_still().err == US_OK);
    c = us_save_starts();
    US_TEST_CHECK(c.still == 1u && c.urged == 0u && c.bound == 1u);
    // something waits for it: at once
    starts = us_dlg_host_starts();
    us_save_start(US_SAVE_SYSTEM_SAVE, &meta);
    US_TEST_CHECK(updates_to_start(starts, false, true, 3u) <= 2u);
    US_TEST_CHECK(finish_still().err == US_OK);
    c = us_save_starts();
    US_TEST_CHECK(c.still == 1u && c.urged == 1u && c.bound == 1u);
    // a request the player waits for: its runs start at once, not counted
    starts = us_dlg_host_starts();
    meta.background = false;
    us_save_start(US_SAVE_SYSTEM_SAVE, &meta);
    US_TEST_CHECK(us_dlg_host_starts() == starts + 1u);
    US_TEST_CHECK(finish_still().err == US_OK);
    c = us_save_starts();
    US_TEST_CHECK(c.still == 1u && c.urged == 1u && c.bound == 1u);
}

// INV-SYS-11 likewise for the reads of its pair the safe point's save needs first (a reboot: the pair not read yet):
// each starts only on a still frame, not on the safe point's.
static void test_still_probes(void) {
    us_save_meta_t meta = TS_META;
    ts_boot(true);
    owners_register();
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_LOAD, 0).err == US_E_SAVE_NO_DATA);
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_SAVE, 0).err == US_OK); // a card with both saves of the pair on it
    US_TEST_CHECK(ts_run(US_SAVE_SYSTEM_SAVE, 0).err == US_OK);
    // a reboot: the pair not read yet; each of its reads waits for a still frame too
    ts_boot(false);
    owners_register();
    meta.background = true;
    const uint32_t starts = us_dlg_host_starts();
    us_save_start(US_SAVE_SYSTEM_SAVE, &meta);
    US_TEST_CHECK(us_dlg_host_starts() == starts); // not on the safe point's frame
    US_TEST_CHECK(updates_to_start(starts, false, false, 20u) == 21u);
    US_TEST_CHECK(updates_to_start(starts, true, false, 1u) == 1u); // SYSA's read
    US_TEST_CHECK(updates_to_start(starts + 1u, false, false, 200u) == 201u &&
                  us_dlg_host_starts() == starts + 1u); // SYSB's waits for the next still frame
    US_TEST_CHECK(updates_to_start(starts + 1u, true, false, 1u) == 1u);
    US_TEST_CHECK(finish_still().err == US_OK && us_dlg_host_starts() == starts + 3u); // SYSA, SYSB read; one written
    US_TEST_CHECK(us_save_starts().still == 3u); // counted since the reboot's us_save_init
}

int main(void) {
    test_continue_named();
    test_continue_fallback();
    test_newest_section();
    test_round_trip();
    test_prepare();
    test_continue();
    test_xbuild();
    test_generations();
    test_probe_failure();
    test_manual();
    test_last_choice();
    test_too_large();
    test_schedule();
    test_system_save_running();
    test_priorities();
    test_safe_point_frames();
    test_still_start();
    test_still_probes();
    test_a_save_under_another_title_loads();
    return us_test_result("test_save");
}
