// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module dlg (its shared logic, dlg.c, over the host's in-memory card and scripted
// player, dlg/host/dlg_host.h): automatic and list round trips over frames, the player's pick and cancel,
// the utility's results into us_err_t, the system's language and confirm button handed to the utility as dlg read
// them once (us_dlg_init),
// volatile memory handed to the utility while it runs, the priorities of the utility's threads by whose time a request
// runs in, and the misuses that stop the program. The firmware's own dialogs are T-HW-SYS's.

#include <stdio.h>
#include <string.h>

#include "dlg/dlg.h"
#include "dlg/host/dlg_host.h"
#include "gen/us_budget.h"
#include "mem/us_dma.h"
#include "sys/host/sys_host.h"
#include "us_test.h"
#include "us_test_death.h"
#include "us_test_dlg.h"

// The lowest priority a user thread ran at on the PSP: Stage 0's idle counter (bench/src/avsys.c:108) counted
// 23 584 110 times a second at 333 MHz while nothing else ran (bench/results/2026-11-28/audio_20261128_020712.txt,
// audio.mix.333.idle_per_s).
#define USER_PRIORITY_LOWEST 0x6Fu

static const char *const SLOTS[] = {"S01", "S02", "S03", "S04"};

static uint8_t s_record[4096];
static uint8_t s_back[4096];

static us_dlg_save_t request(us_dlg_mode_t mode, const char *name, uint8_t *data, uint32_t bytes) {
    const bool list = mode == US_DLG_LISTSAVE || mode == US_DLG_LISTLOAD;
    return (us_dlg_save_t){
        .mode = mode,
        .game = "USEM00001",
        .name = name,
        .slots = list ? SLOTS : NULL,
        .slot_count = list ? 4u : 0u,
        .data = data,
        .data_bytes = bytes,
        .title = "A title",
        .subtitle = "A scene",
        .detail = "A comment",
        .icon = NULL,
        .icon_bytes = 0,
    };
}

// Runs a request to its end; the frames it took in `*frames`.
static us_dlg_result_t run(const us_dlg_save_t *req, uint32_t *frames) {
    us_dlg_result_t r = {.err = US_OK};
    us_dlg_save_start(req);
    uint32_t n = 1;
    while (us_dlg_update(&r) && n < 100u) {
        n++;
    }
    if (frames != NULL) {
        *frames = n;
    }
    return r;
}

static void fill(uint32_t seed) {
    for (uint32_t i = 0; i < sizeof s_record; i++) {
        s_record[i] = (uint8_t)(i * 31u + seed);
    }
}

// An automatic save and load round trip over frames, with the system's language and confirm button.
static void test_auto(void) {
    us_sys_host_reset();
    us_dlg_host_reset();
    us_sys_host_set_language(0);
    us_sys_host_set_confirm(1);
    us_dlg_init();
    fill(5);
    uint32_t frames = 0;
    const us_dlg_save_t save = request(US_DLG_AUTOSAVE, "QA", s_record, 3000);
    us_dlg_result_t r = run(&save, &frames);
    US_TEST_CHECK(r.err == US_OK && r.raw == 0 && r.data_bytes == 3000u && strcmp(r.name, "QA") == 0);
    US_TEST_CHECK(frames > 2u && frames < 100u); // it ran over frames, and ended
    const us_dlg_host_seen_t seen = us_dlg_host_seen();
    US_TEST_CHECK(seen.starts == 1u && seen.updates >= 1u && seen.language == 0 && seen.cross_confirms);
    us_test_fill(s_back, 0, sizeof s_back);
    const us_dlg_save_t load = request(US_DLG_AUTOLOAD, "QA", s_back, sizeof s_back);
    r = run(&load, NULL);
    US_TEST_CHECK(r.err == US_OK && r.data_bytes == 3000u && memcmp(s_back, s_record, 3000) == 0);
    const us_dlg_save_t other = request(US_DLG_AUTOLOAD, "QB", s_back, sizeof s_back);
    r = run(&other, NULL);
    US_TEST_CHECK(r.err == US_E_SAVE_NO_DATA && r.raw == (int32_t)0x80110307u && r.data_bytes == 0u);
    const us_dlg_save_t small = request(US_DLG_AUTOLOAD, "QA", s_back, 100);
    r = run(&small, NULL);
    US_TEST_CHECK(r.err == US_E_SAVE_FAILED && r.data_bytes == 0u); // a record larger than the room
    us_sys_host_reset();
}

// The list dialogs: the slot the player picks is the save the outcome names; backing out is a cancel.
static void test_list(void) {
    us_sys_host_reset();
    us_dlg_host_reset();
    fill(9);
    us_dlg_host_pick(2);
    const us_dlg_save_t save = request(US_DLG_LISTSAVE, "S01", s_record, 1000);
    us_dlg_result_t r = run(&save, NULL);
    US_TEST_CHECK(r.err == US_OK && strcmp(r.name, "S03") == 0);
    us_test_fill(s_back, 0, sizeof s_back);
    const us_dlg_save_t load = request(US_DLG_LISTLOAD, "S01", s_back, sizeof s_back);
    r = run(&load, NULL);
    US_TEST_CHECK(r.err == US_OK && strcmp(r.name, "S03") == 0 && memcmp(s_back, s_record, 1000) == 0);
    us_dlg_host_pick(US_DLG_HOST_FOCUS);
    r = run(&load, NULL);
    US_TEST_CHECK(r.err == US_E_SAVE_NO_DATA && strcmp(r.name, "S01") == 0);
    us_dlg_host_pick(US_DLG_HOST_CANCEL);
    r = run(&save, NULL);
    US_TEST_CHECK(r.err == US_E_SAVE_CANCELLED && r.raw == 1);
}

// Results the utility reports, and a start it refuses, into our errors with the raw code kept.
static void test_failures(void) {
    us_sys_host_reset();
    us_dlg_host_reset();
    fill(1);
    const us_dlg_save_t save = request(US_DLG_AUTOSAVE, "SYSA", s_record, 64);
    us_dlg_host_result((int32_t)0x80119999u);
    us_dlg_result_t r = run(&save, NULL);
    US_TEST_CHECK(r.err == US_E_SAVE_FAILED && r.raw == (int32_t)0x80119999u);
    us_dlg_host_fail_start(-0x44);
    uint32_t frames = 0;
    r = run(&save, &frames);
    US_TEST_CHECK(r.err == US_E_SAVE_FAILED && r.raw == -0x44 && frames == 1u);
    us_dlg_host_fail_start(0);
    r = run(&save, NULL);
    US_TEST_CHECK(r.err == US_OK); // the next request runs again
}

// INV-SYS-6, system.md section 2: the utility needs volatile memory (Check 3's third PSP run: the save list did not
// open while the program held it). A start held by a holder releases it before the utility starts, it stays released
// on every frame the utility runs, and it is locked again once the utility has shut down (a refused start as well);
// memory nobody held stays unheld.
static void test_volatile(void) {
    us_sys_host_reset();
    us_dlg_host_reset();
    fill(3);
    us_dma_buf_t v;
    US_TEST_CHECK(us_sys_volatile_lock(&v) && us_sys_host_volatile_locked()); // a holder's lock
    const us_dlg_save_t save = request(US_DLG_LISTSAVE, "S01", s_record, 1000);
    us_dlg_save_start(&save);
    US_TEST_CHECK(us_dlg_host_seen().starts == 1u && us_dlg_host_seen().volatile_held == 0u);
    us_dlg_result_t r = {.err = US_OK};
    for (uint32_t n = 0; n < 100u && us_dlg_update(&r); n++) {
        US_TEST_CHECK(!us_sys_host_volatile_locked());
    }
    US_TEST_CHECK(r.err == US_OK && us_dlg_host_seen().updates > 0u && us_dlg_host_seen().volatile_held == 0u);
    US_TEST_CHECK(us_sys_host_volatile_locked() && us_sys_volatile_held()); // taken again once it shut down
    us_dlg_host_fail_start(-0x44);
    r = run(&save, NULL);
    US_TEST_CHECK(r.err == US_E_SAVE_FAILED && us_dlg_host_seen().volatile_held == 0u && us_sys_host_volatile_locked());
    us_dlg_host_fail_start(0);
    us_sys_volatile_unlock();
    r = run(&save, NULL);
    US_TEST_CHECK(r.err == US_OK && !us_sys_host_volatile_locked() && !us_sys_volatile_held()); // none held: none taken
    us_sys_host_reset();
}

// architecture.md section 5: a request the player waits for runs the utility's threads at the Stage 0 values, above
// the runtime's; one in the background (the safe point's save of the system record, which plays on: system.md section
// 1) at the same order below every runtime thread ([meta.threads]; lower is higher), so it takes only the time main,
// the loader and audio leave, and still ends; a value no lower than the lowest a user thread ran at on the PSP.
static void test_priorities(void) {
    us_sys_host_reset();
    us_dlg_host_reset();
    fill(9);
    us_dlg_save_t save = request(US_DLG_AUTOSAVE, "SYSA", s_record, 64);
    US_TEST_CHECK(run(&save, NULL).err == US_OK);
    save.background = true;
    save.name = "SYSB";
    US_TEST_CHECK(run(&save, NULL).err == US_OK);
    us_dlg_save_t load = request(US_DLG_AUTOLOAD, "SYSB", s_back, sizeof s_back);
    load.background = true;
    US_TEST_CHECK(run(&load, NULL).err == US_OK && memcmp(s_back, s_record, 64) == 0);
    const us_dlg_save_t list = request(US_DLG_LISTSAVE, "S01", s_record, 64);
    US_TEST_CHECK(run(&list, NULL).err == US_OK);
    US_TEST_CHECK(us_dlg_host_seen().starts == 4u);
    US_TEST_CHECK(td_priorities(0, false) && td_priorities(1, true) && td_priorities(2, true) &&
                  td_priorities(3, false));
    const uint32_t background[] = {
        US_BUDGET_DLG_UTILITY_BACKGROUND_GRAPHICS_PRIORITY, US_BUDGET_DLG_UTILITY_BACKGROUND_ACCESS_PRIORITY,
        US_BUDGET_DLG_UTILITY_BACKGROUND_FONT_PRIORITY, US_BUDGET_DLG_UTILITY_BACKGROUND_SOUND_PRIORITY};
    const uint32_t threads[] = {US_BUDGET_THREAD_US_WDOG_PRIORITY, US_BUDGET_THREAD_US_CB_PRIORITY,
                                US_BUDGET_THREAD_US_AUDIO_PRIORITY, US_BUDGET_THREAD_US_LOADER_PRIORITY,
                                US_BUDGET_THREAD_US_MAIN_PRIORITY};
    for (uint32_t i = 0; i < sizeof background / sizeof background[0]; i++) {
        for (uint32_t j = 0; j < sizeof threads / sizeof threads[0]; j++) {
            US_TEST_CHECK(background[i] > threads[j]); // below every runtime thread
        }
        US_TEST_CHECK(background[i] <= USER_PRIORITY_LOWEST);
    }
}

// Ruling LR-229: asking the firmware for the system's language and confirm button took main most of a frame at every
// utility start (the opening's PSP runs: each save's start, and each read of its pair, missed its frame), so dlg reads
// them once, at boot (us_dlg_init), and every request after hands the utility those: neither can change while the
// program runs, and none is asked again, a background request's no more than one the player waits for.
static void test_settings_once(void) {
    us_sys_host_reset();
    us_dlg_host_reset();
    us_sys_host_set_language(3);
    us_sys_host_set_confirm(0);
    us_dlg_init();
    us_sys_host_set_language(5); // what a query at a request would find
    us_sys_host_set_confirm(1);
    fill(2);
    us_dlg_save_t save = request(US_DLG_AUTOSAVE, "SYSA", s_record, 64);
    US_TEST_CHECK(run(&save, NULL).err == US_OK);
    US_TEST_CHECK(us_dlg_host_seen().language == 3 && !us_dlg_host_seen().cross_confirms);
    save.background = true;
    save.name = "SYSB";
    US_TEST_CHECK(run(&save, NULL).err == US_OK);
    US_TEST_CHECK(us_dlg_host_seen().language == 3 && !us_dlg_host_seen().cross_confirms);
    us_sys_host_reset();
}

static void start_twice(void) {
    const us_dlg_save_t save = request(US_DLG_AUTOSAVE, "QA", s_record, 64);
    us_dlg_save_start(&save);
    us_dlg_save_start(&save);
}

static void long_game(void) {
    us_dlg_save_t save = request(US_DLG_AUTOSAVE, "QA", s_record, 64);
    save.game = "USEM000010000";
    us_dlg_save_start(&save);
}

static void long_name(void) {
    const us_dlg_save_t save = request(US_DLG_AUTOLOAD, "S0123456789012345678", s_back, 64);
    us_dlg_save_start(&save);
}

static void empty_list(void) {
    us_dlg_save_t load = request(US_DLG_LISTLOAD, "S01", s_back, 64);
    load.slot_count = 0;
    us_dlg_save_start(&load);
}

static void long_list(void) {
    us_dlg_save_t load = request(US_DLG_LISTLOAD, "S01", s_back, 64);
    load.slot_count = US_BUDGET_DLG_LIST_SLOTS_MAX + 1u;
    us_dlg_save_start(&load);
}

static void save_without_title(void) {
    us_dlg_save_t save = request(US_DLG_LISTSAVE, "S01", s_record, 64);
    save.title = NULL;
    us_dlg_save_start(&save);
}

static void update_idle(void) {
    us_dlg_result_t r;
    (void)us_dlg_update(&r);
}

static void expect_dlg_assert(void (*fn)(void)) {
    const us_test_death_t d = us_test_death(fn, true, false);
    US_TEST_CHECK(d.hook_calls == 1 && d.err == US_E_ASSERT && strcmp(d.file, "dlg.c") == 0 && !d.returned);
}

static void test_misuse(void) {
    us_sys_host_reset();
    us_dlg_host_reset();
    expect_dlg_assert(start_twice);
    expect_dlg_assert(long_game);
    expect_dlg_assert(long_name);
    expect_dlg_assert(empty_list);
    expect_dlg_assert(long_list);
    expect_dlg_assert(save_without_title);
    expect_dlg_assert(update_idle);
}

int main(void) {
    test_auto();
    test_list();
    test_failures();
    test_volatile();
    test_priorities();
    test_settings_once();
    test_misuse();
    return us_test_result("test_dlg");
}
