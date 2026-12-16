// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Check 3 item 11 (check3.md; rulings LR-53, LR-56; system.md section 1): how long the savedata utility's automatic
// load takes on the PSP, of a save that is there and of one that is not. The title's Continue makes one of them, of
// the save the system record names (its fallback, a scan of QA, QB and every manual slot, makes 2 +
// runtime.dlg.params.list_slots_max of them: recorded). Each request runs as the runtime runs it: dlg's request started
// at a frame boundary, its update in gpu's overlay between the fence and the swap once a frame (app's
// us_app_overlay), the frames drawn meanwhile, beside the title's load (the mixer with its music streams, no reader
// thread). A record of the game record's size is saved first (that time is recorded too), then loaded and a missing
// save asked for, each spec/tests.toml check3.item11 loads times. The verdict: the slowest load of the present save
// against check3.item11 load_ms_max (T-PLAYALL's stall bound). 11A: Continue reads the save named when it is chosen;
// 11B: save reads it while the title is shown. Its saves are under the program's own game name (UTSC30000, as
// reg_sys.c's), which the owner deletes afterwards.

#include <stdio.h>
#include <string.h>

#include "dlg/dlg.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "gen/us_tests.h"
#include "gpu/gpu.h"
#include "hw.h"

#define GAME       "UTSC30000"
#define PRESENT    "C3AUTO"                     // the save loaded
#define MISSING    "C3NONE"                     // a save that is never written
#define RUNS       US_TESTS_CHECK3_ITEM11_LOADS // loads of each kind (smoke: SMOKE_RUNS)
#define SMOKE_RUNS 2u
#define DIALOG_MS  60000u // a request still running after this is a hang: recorded, the item open
#define RECORD     US_FORMATS_SAVE_GAME_MAX_SIZE
// The saves Continue's fallback scan reads: QA, QB and the manual slots (save.c's).
#define SCAN_LOADS (2u + US_BUDGET_DLG_LIST_SLOTS_MAX)

// One timed request.
typedef struct timed_t {
    uint32_t us;          // from its start to its outcome
    uint32_t frames;      // frames drawn meanwhile
    uint32_t vblanks;     // vblanks that passed (a frame that missed its vblank: one more than its frames)
    uint32_t call_max_us; // the longest dlg call on the main thread (the start or an update)
    us_dlg_result_t res;
    bool hung; // still running after DIALOG_MS
} timed_t;

static struct {
    bool running; // a timed request runs: the overlay updates it
    uint32_t call_max_us;
    us_dlg_result_t res;
} s;

// gpu's overlay while a request runs: dlg's update once a frame, between the fence and the swap (app's place).
static void overlay(uint32_t fb) {
    (void)fb;
    if (!s.running) {
        return;
    }
    const uint64_t t0 = hw_now_us();
    s.running = us_dlg_update(&s.res);
    const uint32_t took = (uint32_t)(hw_now_us() - t0);
    s.call_max_us = took > s.call_max_us ? took : s.call_max_us;
}

// Runs `req` over frames as the product does and times it.
static timed_t run(const us_dlg_save_t *req) {
    timed_t t;
    memset(&t, 0, sizeof t);
    memset(&s.res, 0, sizeof s.res);
    us_gpu_set_overlay(overlay);
    const uint32_t v0 = us_gpu_vblank_count();
    const uint64_t t0 = hw_now_us();
    us_dlg_save_start(req);
    s.call_max_us = (uint32_t)(hw_now_us() - t0);
    s.running = true;
    while (s.running && hw_now_us() - t0 < (uint64_t)DIALOG_MS * 1000u) {
        us_gpu_frame_begin();
        hw_page_draw();
        us_gpu_frame_end();
        t.frames++;
        hw_tick();
    }
    t.us = (uint32_t)(hw_now_us() - t0);
    t.vblanks = us_gpu_vblank_count() - v0;
    t.hung = s.running;
    s.running = false;
    us_gpu_set_overlay(NULL);
    us_gpu_drain();
    t.call_max_us = s.call_max_us;
    t.res = s.res;
    return t;
}

// The request `mode` of save `name` over `buf` (a save writes `bytes` of it; a load has its room).
static us_dlg_save_t request(us_dlg_mode_t mode, const char *name, const us_dma_buf_t *buf, uint32_t bytes) {
    const us_dlg_save_t r = {.mode = mode,
                             .game = GAME,
                             .name = name,
                             .data = buf->ptr,
                             .data_bytes = bytes,
                             .title = "Utsusemi Check 3",
                             .subtitle = "automatic load test",
                             .detail = "safe to delete"};
    return r;
}

// A kind of load: its results' key, the save it names, the outcome it must have and the bytes it reads (0: none).
typedef struct kind_t {
    const char *key;
    const char *name;
    us_err_t want;
    uint32_t bytes;
} kind_t;

// `n` timed loads of kind `k` into `buf`: their times' and frames' statistics under its key, the vblanks frames missed
// added to *dropped, their mean and largest time in *mean_us, *max_us; false when one hung or ended otherwise than the
// kind's outcome.
static bool loads(const kind_t *k, uint32_t n, const us_dma_buf_t *buf, uint32_t *mean_us, uint32_t *max_us,
                  uint32_t *dropped) {
    uint32_t us[RUNS];
    uint32_t frames[RUNS];
    uint64_t sum = 0;
    uint32_t call_max = 0;
    bool ok = true;
    char key[64];
    for (uint32_t i = 0; i < n; i++) {
        hw_stage("item11 load");
        const us_dlg_save_t req = request(US_DLG_AUTOLOAD, k->name, buf, RECORD);
        const timed_t t = run(&req);
        us[i] = t.us;
        frames[i] = t.frames;
        sum += t.us;
        call_max = t.call_max_us > call_max ? t.call_max_us : call_max;
        *dropped += t.vblanks > t.frames ? t.vblanks - t.frames : 0u;
        const bool good = !t.hung && t.res.err == k->want && (k->bytes == 0u || t.res.data_bytes == k->bytes);
        if (!good) {
            (void)snprintf(key, sizeof key, "%s.err", k->key);
            hw_put(key, t.hung ? "hung" : us_err_name(t.res.err));
            (void)snprintf(key, sizeof key, "%s.raw", k->key);
            hw_put_x(key, (uint32_t)t.res.raw);
        }
        ok = ok && good;
    }
    if (ok) {
        (void)snprintf(key, sizeof key, "%s.err", k->key);
        hw_put(key, us_err_name(k->want));
    }
    hw_stats_t st = hw_stats(us, n);
    (void)snprintf(key, sizeof key, "%s.us", k->key);
    hw_put_stats(key, &st);
    *max_us = st.max;
    st = hw_stats(frames, n);
    (void)snprintf(key, sizeof key, "%s.frames", k->key);
    hw_put_stats(key, &st);
    (void)snprintf(key, sizeof key, "%s.call_max_us", k->key);
    hw_put_u(key, call_max);
    *mean_us = (uint32_t)(sum / n);
    return ok;
}

void hw_item11(void) {
    if (!hw_load_can_mix(11u)) {
        return;
    }
    hw_load_reader_stop(); // the title's load: the mixer and its music streams, no reader thread
    hw_load_start(true, false);
    const char *lines[] = {"Saving and loading a test", "save: do nothing."};
    hw_page(HW_TONE_AUTO, "NOW: Check 3 item 11", lines, 2, "HOME = stop (results kept)");
    const uint32_t mark = hw_mark();
    const us_dma_buf_t buf = hw_take(RECORD);
    for (uint32_t i = 0; i < RECORD; i++) {
        ((uint8_t *)buf.ptr)[i] = (uint8_t)(i * 13u + 7u);
    }
    hw_stage("item11 save");
    const us_dlg_save_t save = request(US_DLG_AUTOSAVE, PRESENT, &buf, RECORD);
    const timed_t w = run(&save);
    hw_put("c3.item11.save.err", w.hung ? "hung" : us_err_name(w.res.err));
    hw_put_x("c3.item11.save.raw", (uint32_t)w.res.raw);
    hw_put_u("c3.item11.save.us", w.us);
    hw_put_u("c3.item11.save.frames", w.frames);
    const uint32_t n = hw_smoke() ? SMOKE_RUNS : RUNS;
    uint32_t present_us = 0;
    uint32_t present_max = 0;
    uint32_t missing_us = 0;
    uint32_t missing_max = 0;
    uint32_t dropped = 0;
    const kind_t present = {"c3.item11.present", PRESENT, US_OK, RECORD};
    const kind_t missing = {"c3.item11.missing", MISSING, US_E_SAVE_NO_DATA, 0u};
    const bool saved = !w.hung && w.res.err == US_OK;
    const bool ok = saved && loads(&present, n, &buf, &present_us, &present_max, &dropped) &&
                    loads(&missing, n, &buf, &missing_us, &missing_max, &dropped);
    hw_put_u("c3.item11.dropped_vblanks", dropped);
    hw_release(mark);
    if (!ok) {
        hw_branch(11, "open", "a save or a load did not end as asked (c3.item11.*.err): nothing timed");
        return;
    }
    // Continue's fallback, the scan, on a card whose every slot holds a save and on one with the quick saves alone
    hw_put_u("c3.item11.scan_full_us", SCAN_LOADS * present_us);
    hw_put_u("c3.item11.scan_pair_us", 2u * present_us + (SCAN_LOADS - 2u) * missing_us);
    const uint32_t max_us = US_TESTS_CHECK3_ITEM11_LOAD_MS_MAX * 1000u;
    const uint32_t load = hw_measure("c3.item11.load_us", present_max);
    char why[96];
    (void)snprintf(why, sizeof why, "the slowest load %lu us > %lu us", (unsigned long)load, (unsigned long)max_us);
    const bool pass = load <= max_us;
    hw_verdict("c3.item11.load", pass, why);
    if (pass) {
        hw_branch(11, "11A", "one load within the wait bound: Continue reads the save named when it is chosen");
    } else {
        hw_branch(11, "11B", "one load beyond the wait bound: save reads the save named while the title is shown");
    }
}
