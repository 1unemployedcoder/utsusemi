// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Check 3 item 6 (check3.md, system.md section 3): VRAM and volatile memory across a sleep and a savedata dialog.
// Known contents go into FB0 and FB1 (the owner's instruction page, drawn into both), R1 to R3 (the test images
// drawn by the GE into every allocation) and all of volatile memory, locked (a pattern the CPU writes and writes
// back); their CRCs are taken. (a) The owner sleeps the PSP for at least check3.md's time and wakes it; the CRCs are
// taken again. If no suspend comes with volatile memory locked, the lock is released and the owner asked again
// (the branch-6B order: release before the suspend). A PSP that powers off instead of sleeping while volatile memory
// is locked (the second PSP run: it cold-booted) ends the run there: a marker written to results/ just before the
// request and removed when it returns tells the next run, which records that answer for (a) and asks only the
// unlocked sleep; the marker stays, so no later run powers the PSP off again (delete it to ask once more). VRAM and
// volatile memory select 6A or 6B separately. Volatile memory is released right after (a), however it ended. After
// the wake, snd is re-created (us_snd_resume) and a SAS tone must end on time again: the regression probe of SAS
// after a sleep (record 191). (b) A save list dialog is opened and the owner closes it (volatile memory released: with
// it locked the list never opened on the PSP); R1 to R3 are compared again (FB0 and FB1 are redrawn by the frames that
// drive the dialog). (b) changes no branch: recorded. The item brings the mixer up itself (its sounds off), and
// around the sleep the mixer and the loader take the runtime's suspend and resume steps (load.c), so it runs the same
// alone or after item 7 and the automatic items after it keep the mixer's load and the package. In smoke mode the
// sleep and the dialog are skipped, unless pad.txt scripts the sleep page (its TRIANGLE: the owner skips); the dialog
// takes the PSP's own buttons, never a script's.

#include <stdio.h>
#include <string.h>

#include <pspiofilemgr.h>

#include "base/base.h"
#include "dlg/dlg.h"
#include "gen/us_tests.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "hw.h"
#include "hw_int.h"
#include "pad/pad.h"
#include "snd/snd.h"
#include "sys/sys.h"
#include "vram/vram.h"

#define REGIONS         5u
#define WAIT_SUSPEND_MS 120000u
#define WAIT_RESUME_MS  600000u
#define DIALOG_MS       180000u
#define MARKER          "item6_sleep.txt" // in results/: a sleep with volatile memory locked was asked by this run
#define NAME_BYTES      64u

static const char *const k_region[REGIONS] = {"fb0", "fb1", "r1", "r2", "r3"};
static const uint32_t k_offset[REGIONS] = {US_VRAM_FB0_OFFSET, US_VRAM_FB1_OFFSET, US_VRAM_R1_OFFSET, US_VRAM_R2_OFFSET,
                                           US_VRAM_R3_OFFSET};
static const uint32_t k_bytes[REGIONS] = {US_VRAM_FB0_BYTES, US_VRAM_FB1_BYTES, US_VRAM_R1_BYTES, US_VRAM_R2_BYTES,
                                          US_VRAM_R3_BYTES};

static struct {
    us_dma_buf_t vol;
    bool locked;
    uint32_t crc[REGIONS];
    uint32_t vol_crc;
    char powered_off[NAME_BYTES]; // the run that powered off during its locked sleep (the marker's), or ""
} s;

// ---- the marker of a sleep asked with volatile memory locked -------------------------------------------------

static void marker_path(char *out, size_t bytes) {
    (void)snprintf(out, bytes, "%s/results/%s", hw_dir(), MARKER);
}

// Whether results file `name` of an earlier run ended by itself: HOME, a failed assert or its end (a run the PSP
// powered off has none of their lines). False when it is gone.
static bool run_ended(const char *name) {
    char path[192];
    (void)snprintf(path, sizeof path, "%s/results/%s", hw_dir(), name);
    FILE *f = fopen(path, "r");
    if (f == NULL) {
        return false;
    }
    char line[128];
    bool ended = false;
    while (!ended && fgets(line, sizeof line, f) != NULL) {
        ended = strncmp(line, "c3.exit=", 8) == 0 || strncmp(line, "c3.panic=", 9) == 0 ||
                strncmp(line, "c3.done=", 8) == 0;
    }
    (void)fclose(f);
    return ended;
}

void hw_item6_boot(void) {
    char path[192];
    marker_path(path, sizeof path);
    FILE *f = fopen(path, "r");
    if (f == NULL) {
        return;
    }
    char name[NAME_BYTES] = "";
    if (fgets(name, sizeof name, f) == NULL) {
        name[0] = '\0';
    }
    (void)fclose(f);
    name[strcspn(name, "\r\n")] = '\0';
    if (name[0] == '\0' || run_ended(name)) { // stopped some other way during the request: no answer, asked again
        hw_put("c3.item6.marker", "its run ended by itself during the sleep request: removed, (a) asked again");
        (void)sceIoRemove(path);
        return;
    }
    (void)snprintf(s.powered_off, sizeof s.powered_off, "%s", name);
    char v[160];
    (void)snprintf(v, sizeof v, "the run %s powered off instead of sleeping while volatile memory was locked", name);
    hw_put("c3.item6.a1.cold_boot", v);
}

// Written just before the locked sleep is asked (the results flushed first), removed when the request returns.
static void marker_write(void) {
    hw_flush();
    char path[192];
    marker_path(path, sizeof path);
    FILE *f = fopen(path, "w");
    if (f != NULL) {
        (void)fprintf(f, "%s\n", hw_result_name());
        (void)fclose(f);
    }
}

static void marker_remove(void) {
    char path[192];
    marker_path(path, sizeof path);
    (void)sceIoRemove(path);
}

// The GE draws a test image into every allocation of R1 to R3 (each as a surface of whole rows at the map's stride).
static void fill_regions(void *arg) {
    (void)arg;
    const us_gpu_surface_t back = us_gpu_back_buffer();
    for (uint32_t id = 0; id < US_VRAM_IDS; id++) {
        const us_vram_alloc_t a = us_vram_alloc((us_vram_id_t)id);
        uint32_t rows = a.bytes / (US_VRAM_STRIDE_PX * 4u);
        rows = rows > US_VRAM_SCREEN_H ? US_VRAM_SCREEN_H : rows;
        const us_gpu_surface_t sf = {
            .offset = a.offset, .stride_px = US_VRAM_STRIDE_PX, .w = US_VRAM_SCREEN_W, .h = rows};
        us_gpu_target(&sf);
        hw_image_draw((hw_image_t)(id % HW_IMAGES));
    }
    us_gpu_target(&back);
}

static void fill_volatile(void) {
    uint32_t *p = s.vol.ptr;
    uint32_t seed = 0x0B0B0000u;
    for (uint32_t i = 0; i < s.vol.bytes / 4u; i++) {
        p[i] = hw_rand(&seed);
    }
    us_sys_dma_to_device(&s.vol, 0, s.vol.bytes);
    s.vol_crc = us_base_crc32(0u, s.vol.ptr, s.vol.bytes);
}

static void take_crcs(const char *when) {
    char k[48];
    for (uint32_t r = 0; r < REGIONS; r++) {
        s.crc[r] = hw_crc_vram(k_offset[r], k_bytes[r]);
        (void)snprintf(k, sizeof k, "c3.item6.%s.crc.%s", when, k_region[r]);
        hw_put_x(k, s.crc[r]);
    }
}

// The regions (from `first`) whose CRC changed, and whether volatile memory changed; written under `when`.
static uint32_t compare(const char *when, uint32_t first, uint32_t *vol_changed) {
    char k[48];
    uint32_t changed = 0;
    for (uint32_t r = first; r < REGIONS; r++) {
        const uint32_t now = hw_crc_vram(k_offset[r], k_bytes[r]);
        (void)snprintf(k, sizeof k, "c3.item6.%s.same.%s", when, k_region[r]);
        hw_put_u(k, now == s.crc[r] ? 1u : 0u);
        changed += now != s.crc[r] ? 1u : 0u;
    }
    *vol_changed = 1u;
    if (s.locked) {
        us_sys_dma_from_device(&s.vol, 0, s.vol.bytes);
        *vol_changed = us_base_crc32(0u, s.vol.ptr, s.vol.bytes) != s.vol_crc ? 1u : 0u;
    }
    return changed;
}

// Volatile memory released (the runtime's branch-6B step before a suspend), if it is held.
static void release(void) {
    if (s.locked) {
        us_sys_volatile_unlock();
        s.locked = false;
        hw_put("c3.item6.volatile_released", "1");
    }
}

// The sleep page: `locked` the request with volatile memory locked, else the one without it, `again` after a request
// that brought no suspend.
static void sleep_page(bool locked, bool again) {
    char para[192];
    (void)snprintf(para, sizeof para, "%s: put the PSP to sleep and wake it, within %lu minutes. %s",
                   again ? "It did not sleep. Once more" : "Now", (unsigned long)(WAIT_SUSPEND_MS / 60000u),
                   locked ? "If it switches off instead, that is an answer too: switch it on and start Check 3 again."
                          : "The test then goes on by itself.");
    char l3[32];
    (void)snprintf(l3, sizeof l3, "2. Wait at least %lu s.", (unsigned long)US_TESTS_CHECK3_ITEM6_SLEEP_S_MIN + 5u);
    const char *lines[] = {
        "1. Slide POWER up briefly", "   (under 3 s): it sleeps.", l3, "3. Slide POWER up again:", "   it wakes.",
        "Up, never down (HOLD)."};
    hw_page_para(HW_TONE_TURN, "YOUR TURN: SLEEP TEST", para, lines, 6, "TRIANGLE = skip this test");
}

// How a sleep request ended.
typedef enum sleep_t {
    SLEPT = 0,      // a suspend and a resume came
    NO_SUSPEND = 1, // no suspend came within the wait
    SKIPPED = 2,    // the owner pressed TRIANGLE
} sleep_t;

// One sleep request; *sleep_ms the longest time the program did not run.
static sleep_t one_sleep(uint32_t *sleep_ms) {
    uint32_t su0 = 0;
    uint32_t re0 = 0;
    hw_sleep_counts(&su0, &re0);
    const uint64_t t0 = hw_now_us();
    uint64_t last_wall = hw_wall_ms();
    *sleep_ms = 0;
    while (hw_now_us() - t0 < (uint64_t)(WAIT_SUSPEND_MS + WAIT_RESUME_MS) * 1000u) {
        if (hw_wait_button(US_PAD_TRIANGLE, 50u) != 0u) {
            return SKIPPED;
        }
        uint32_t su = 0;
        uint32_t re = 0;
        hw_sleep_counts(&su, &re);
        const uint64_t wall = hw_wall_ms();
        const uint64_t gap = wall - last_wall;
        *sleep_ms = gap > *sleep_ms ? (uint32_t)gap : *sleep_ms;
        last_wall = wall;
        if (su > su0 && re > re0) {
            hw_stage("item6 compare after the wake");
            return SLEPT;
        }
        if (su == su0 && hw_now_us() - t0 > (uint64_t)WAIT_SUSPEND_MS * 1000u) {
            return NO_SUSPEND;
        }
    }
    return NO_SUSPEND;
}

static void prepare(bool locked, bool again) {
    hw_images_make();
    (void)hw_ge_us(fill_regions, NULL);
    sleep_page(locked, again);
    sleep_page(locked, again); // into the other frame buffer too: both hold the page, the last one shown
    take_crcs(locked ? "a1" : "a2");
}

// The sleep asked again with volatile memory released (branch 6B's order): VRAM alone decides; *vram "6A" or "6B".
static void sleep_unlocked(const char **vram) {
    release();
    hw_stage("item6 sleep with volatile memory unlocked");
    uint32_t ms = 0;
    sleep_t got = NO_SUSPEND;
    if (hw_interactive()) {
        prepare(false, s.powered_off[0] == '\0'); // after a request with no suspend: "once more"
        got = one_sleep(&ms);
        (void)us_sys_clock_assert();
    }
    const bool slept = got == SLEPT;
    uint32_t vol_changed = 1;
    const uint32_t vram2 = slept ? compare("a2", 0, &vol_changed) : REGIONS;
    hw_put_u("c3.item6.a2.sleep_ms", ms);
    const uint32_t s2 = hw_measure("c3.item6.a2.suspended", slept ? 1u : 0u);
    if (s2 != 1u) {
        hw_skip("c3.item6.a.vram_kept", got == SKIPPED
                                            ? "the owner skipped the sleep: VRAM unknown, the default 6B stays"
                                            : "no sleep happened: VRAM unknown, the default 6B stays");
        return;
    }
    const uint32_t v2 = hw_measure("c3.item6.a2.vram_changed_regions", vram2);
    hw_verdict("c3.item6.a.vram_kept", v2 == 0u, "VRAM changed across the sleep");
    *vram = v2 == 0u ? "6A" : "6B";
}

// The sleep part: *vram and *vol become "6A" or "6B".
static void sleep_part(const char **vram, const char **vol) {
    *vram = "6B";
    *vol = "6B";
    uint32_t ms = 0;
    if (s.powered_off[0] != '\0') { // the hardware's answer from an earlier run: never asked again
        char why[160];
        (void)snprintf(why, sizeof why, "powered off instead of sleeping while volatile memory was locked (run %s)",
                       s.powered_off);
        hw_put("c3.item6.a1.result", why);
        hw_verdict("c3.item6.a.volatile_kept", false, why);
        sleep_unlocked(vram);
        return;
    }
    hw_stage("item6 sleep with volatile memory locked");
    sleep_t got = NO_SUSPEND;
    if (!hw_interactive()) {
        hw_skip("c3.item6.a1.sleep", "smoke mode (PPSSPPHeadless cannot suspend)");
    } else {
        prepare(true, false);
        marker_write();
        got = one_sleep(&ms);
        marker_remove();
        (void)us_sys_clock_assert();
    }
    if (got == SKIPPED) {
        hw_skip("c3.item6.a", "the owner skipped the sleep: VRAM and volatile memory keep the default 6B");
        return;
    }
    bool slept = got == SLEPT;
    uint32_t vol_changed = 1;
    const uint32_t vram_changed = slept ? compare("a1", 0, &vol_changed) : REGIONS;
    hw_put_u("c3.item6.a1.sleep_ms", ms);
    const uint32_t s1 = hw_measure("c3.item6.a1.suspended", slept ? 1u : 0u);
    if (s1 == 1u) {
        const uint32_t v = hw_measure("c3.item6.a1.vram_changed_regions", vram_changed);
        const uint32_t m = hw_measure("c3.item6.a1.volatile_changed", vol_changed);
        hw_verdict("c3.item6.a.sleep_long_enough", ms >= US_TESTS_CHECK3_ITEM6_SLEEP_S_MIN * 1000u || hw_smoke(),
                   "the PSP slept shorter than check3.md's time");
        hw_verdict("c3.item6.a.vram_kept", v == 0u, "VRAM changed across the sleep");
        hw_verdict("c3.item6.a.volatile_kept", m == 0u, "volatile memory changed across the sleep");
        *vram = v == 0u ? "6A" : "6B";
        *vol = m == 0u ? "6A" : "6B";
        return;
    }
    hw_put("c3.item6.a1.result", "no suspend with volatile memory locked: the lock released, asked again");
    sleep_unlocked(vram);
}

static void after_wake(void) {
    if (!hw_snd_up()) {
        return;
    }
    hw_stage("item6 snd resume");
    const us_err_t err = us_snd_resume();
    hw_put("reg.snd.resume_after_sleep", us_err_name(err));
    hw_put_x("reg.snd.resume_after_sleep_raw", (uint32_t)us_snd_last_firmware_code());
    (void)hw_snd_tone_check("reg.snd.tone_after_sleep");
}

static void dialog_part(void) {
    if (hw_smoke()) {
        hw_skip("c3.item6.b", "smoke mode (dialogs need the owner)");
        return;
    }
    hw_put("c3.item6.b.volatile", "released before the dialog (with it locked the save list never opened on the PSP)");
    (void)hw_ge_us(fill_regions, NULL);
    take_crcs("b");
    char para[96];
    (void)snprintf(para, sizeof para, "A save list opens now. Nothing needs saving: close it with %s (Back).",
                   hw_cancel_name());
    hw_page_para(HW_TONE_TURN, "YOUR TURN: DIALOG TEST", para, NULL, 0, "");
    static const char *const k_slots[] = {"C3TEST"};
    static uint8_t k_data[64];
    const us_dlg_save_t req = {.mode = US_DLG_LISTSAVE,
                               .game = "UTSC30000",
                               .name = "C3TEST",
                               .slots = k_slots,
                               .slot_count = 1u,
                               .data = k_data,
                               .data_bytes = sizeof k_data,
                               .title = "Utsusemi Check 3",
                               .subtitle = "dialog test",
                               .detail = "safe to delete"};
    hw_stage("item6 save dialog");
    us_dlg_save_start(&req);
    us_dlg_result_t res;
    memset(&res, 0, sizeof res);
    const uint64_t t0 = hw_now_us();
    bool running = true;
    while (running && hw_now_us() - t0 < (uint64_t)DIALOG_MS * 1000u) {
        us_gpu_frame_begin();
        hw_page_draw();
        us_gpu_frame_end();
        us_gpu_drain();
        running = us_dlg_update(&res);
        hw_tick();
    }
    hw_put("c3.item6.b.dialog", running ? "timed out" : us_err_name(res.err));
    hw_put_x("c3.item6.b.dialog_raw", (uint32_t)res.raw);
    uint32_t vol_changed = 1;
    const uint32_t changed = compare("b", 2u, &vol_changed);
    hw_put_u("c3.item6.b.r_regions_changed", changed);
    hw_put("c3.item6.b.note", "recorded only: no region needs to survive a dialog (render.md section 4)");
}

void hw_item6(void) {
    hw_load_reader_stop();
    hw_load_quiet(); // the mixer up, its sounds off: the same suspend and resume alone or after item 7
    hw_load_suspend();
    hw_stage("item6 lock volatile memory");
    s.locked = us_sys_volatile_lock(&s.vol);
    hw_put_u("c3.item6.volatile_locked", s.locked ? 1u : 0u);
    hw_put_u("c3.item6.volatile_bytes", s.vol.bytes);
    if (s.locked) {
        fill_volatile();
    }
    const char *vram = "6B";
    const char *vol = "6B";
    sleep_part(&vram, &vol);
    release(); // right after (a), however it ended: the save list does not open while it is held
    if (!hw_smoke()) {
        after_wake(); // snd re-created and its tone, the mixer still parked
    }
    hw_put("c3.item6.resume", us_err_name(hw_load_resume(!hw_smoke() && hw_snd_up())));
    dialog_part();
    char branch[16];
    (void)snprintf(branch, sizeof branch, "%s/%s", vram, vol);
    char why[96];
    (void)snprintf(why, sizeof why, "VRAM %s (a running transition %s), volatile memory %s", vram,
                   vram[1] == 'A' ? "continues" : "jumps to its end", vol);
    hw_branch(6, branch, why);
}
