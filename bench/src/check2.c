// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// "Subahibi Stage 0 Check 2" (EBOOT subahibi_check2): the owner-proof run of what the first
// hardware session (2026-11-28) left open, in one program, every verdict computed here:
//   1. sceAudiocodec: 3 (and 4) MP3 decoders at once, checked against single decodes
//   2. saving: automatic save + load, then one SAVE dialog and one LOAD dialog, each after a
//      full-screen page that says which buttons to press (the buttons follow the system's
//      confirm-button setting)
//   3. sleep/resume while streaming and playing, after a full-screen page; skipped with the
//      reason recorded if no suspend comes within 120 s
//   4. H.264 path A (PSMF through sceMpeg): probe, then both movies, no viewing question
// Every step shows a banner: "NOW: ... - you do nothing" or "YOUR TURN: ...". The end screen
// says "DONE - connect USB and tell Claude" and waits for X. Breadcrumbs and the watchdog
// (runtime.c) cover every risky call. In smoke mode the dialogs and the sleep are skipped with
// their reason and the countdowns do not wait.
#include <stdio.h>
#include <string.h>

#include <pspkernel.h>
#include <psputility.h>

#include "avsys.h"
#include "bench.h"
#include "ge.h"
#include "media.h"
#include "systest.h"

#define SAVE_PAGE_S      20
#define LOAD_PAGE_S      15
#define INTRO_PAGE_S     10
#define DIALOG_TIMEOUT_S 600
#define SLEEP_TIMEOUT_S  120

// Shows a page and counts down `seconds` on its footer ("<what> in N s"); no wait in smoke mode.
static void countdown_page(const char *title, const char *const *lines, int n, int seconds, const char *what) {
    char footer[48];
    snprintf(footer, sizeof(footer), "%s in %d s", what, seconds);
    ui_page(title, lines, n, footer);
    if (g_env.smoke) {
        return;
    }
    for (int left = seconds; left > 0; left--) {
        ui_page_footer("%s in %d s", what, left);
        const uint64_t t0 = now_us();
        while (now_us() - t0 < 1000000) {
            exit_checkpoint();
            sceKernelDelayThread(50 * 1000);
        }
    }
}

static void intro(void) {
    static const char *const lines[] = {
        "",
        "About 5 minutes in all.",
        "Most steps run by themselves.",
        "",
        "When you must act, a yellow",
        "YOUR TURN page says exactly",
        "what to press.",
        "",
        "Keep the PSP on the charger.",
        "HOME stops the test at any",
        "time; results are kept.",
    };
    countdown_page("SUBAHIBI CHECK 2", lines, (int)(sizeof(lines) / sizeof(lines[0])), INTRO_PAGE_S, "Starting");
    ui_repaint();
}

// The two dialog pages. ok/back: the system's confirm and cancel buttons.
static void dialog_page(int save, const char *ok, const char *back, int seconds) {
    static char l[12][40];
    int n = 0;
    snprintf(l[n++], sizeof(l[0]), "%s", "");
    snprintf(l[n++], sizeof(l[0]), "A system %s box opens.", save ? "save" : "load");
    if (save) {
        snprintf(l[n++], sizeof(l[0]), "It asks if you want to save.");
    } else {
        snprintf(l[n++], sizeof(l[0]), "It asks if you want to load");
        snprintf(l[n++], sizeof(l[0]), "the data you just saved.");
    }
    snprintf(l[n++], sizeof(l[0]), "%s", "");
    snprintf(l[n++], sizeof(l[0]), "1. YES is highlighted.");
    snprintf(l[n++], sizeof(l[0]), "   (If not: press LEFT.)");
    snprintf(l[n++], sizeof(l[0]), "2. Press %s.", ok);
    snprintf(l[n++], sizeof(l[0]), "3. Wait for \"%s completed\".", save ? "Save" : "Load");
    snprintf(l[n++], sizeof(l[0]), "4. Press %s = Back.", back);
    snprintf(l[n++], sizeof(l[0]), "%s", "");
    snprintf(l[n++], sizeof(l[0]), "A wrong button breaks nothing.");
    const char *ptr[12];
    for (int i = 0; i < n; i++) {
        ptr[i] = l[i];
    }
    countdown_page(save ? "YOUR TURN: SAVE BOX" : "YOUR TURN: LOAD BOX", ptr, n, seconds, "The box opens");
}

static void step_audio(void) {
    ui_step("Step 1 of 4: audio decoders");
    ui_banner_auto("testing the audio decoders");
    codec_test();
    exit_checkpoint();
}

static void step_save(void) {
    ui_step("Step 2 of 4: saving");
    ui_banner_auto("automatic save and load");
    if (save_setup() != 0) {
        return;
    }
    save_auto_test();
    exit_checkpoint();
    res_prefix("sys.save.");
    if (g_env.smoke) {
        res_str("dialog", "skipped: smoke mode (dialogs need the owner)");
        dialog_page(1, "X (cross)", "O (circle)", SAVE_PAGE_S); // drawn, not waited for
        ui_repaint();
        res_flush();
        return;
    }
    const int cross = save_confirm_is_cross();
    const char *ok = cross ? "X (cross)" : "O (circle)";
    const char *back = cross ? "O (circle)" : "X (cross)";
    res_str("confirm_button", cross ? "cross" : "circle");
    ui_banner_turn("save box - follow the page");
    dialog_page(1, ok, back, SAVE_PAGE_S);
    const int r = save_dialog_save(DIALOG_TIMEOUT_S);
    res_prefix("sys.save.");
    if (r < 0) {
        // The firmware refused: that is the measurement (the load would only say "no data").
        res_verdict("dialog_roundtrip", 0, "save: dialog save + load, bytes equal");
    } else if (r != 0) {
        res_str("dialog_roundtrip", r == 1 ? "skipped: the save dialog was cancelled"
                                           : "skipped: the save dialog did not close within 10 min");
    } else {
        ui_banner_turn("load box - follow the page");
        dialog_page(0, ok, back, LOAD_PAGE_S);
        save_dialog_load(DIALOG_TIMEOUT_S, r);
    }
    ui_repaint();
    res_flush();
}

static void step_sleep(void) {
    ui_step("Step 3 of 4: sleep");
    ui_banner_auto("preparing the sleep test");
    sleep_test(SLEEP_TIMEOUT_S, 1);
    exit_checkpoint();
}

static void step_video(void) {
    ui_step("Step 4 of 4: movies");
    ui_banner_auto("playing two test movies (about 1 minute)");
    video_suite(0);
    ui_repaint();
}

void check2_suite(void) {
    bench_set_final_page(1);
    res_prefix("check2.");
    res_int("steps", 4);
    bc_stage("check2.load_avcodec");
    const int rc = av_load_module(PSP_MODULE_AV_AVCODEC, "avcodec");
    if (rc != 0 || !media_params()) {
        res_error(rc != 0 ? "check2: avcodec did not load" : "check2: media missing (deploy with make deploy)");
        return;
    }
    ge_init();
    intro();
    step_audio();
    step_save();
    step_sleep();
    step_video();
    ui_step("All steps done");
    ui_banner_turn("connect USB and tell Claude");
}
