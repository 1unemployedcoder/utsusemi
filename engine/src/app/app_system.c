// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// HOME, sleep and resume, the Memory Stick's retry and the fatal path, each at a frame boundary in the fixed order of
// system.md sections 3, 4 and 6 (ADR-0052): the callbacks only counted what happened (sys), the main loop acts here.
// The exit waits for nothing but a save write in flight (INV-SYS-4); a suspend parks the mixer with its positions, has
// the loader finish its chunk and close its files, lets the GE drain and hands volatile memory to the firmware, the
// clocks held; the resume re-asserts the clock (INV-SYS-9), has the loader reopen the packs and check the package on
// its own thread (INV-TIME-1), locks volatile memory again, re-creates the codecs and the SAS and lets the mixer
// re-seek, ends a running transition whose snapshot may not have survived, and releases the clocks once it reads again
// (INV-SYS-2). The retry screen and the error screen are ui's (their confirms its requests); gpu's debug text shows an
// error only before ui is up.

#include "app/app.h"
#include "app/app_int.h"
#include "audio/audio.h"
#include "diag/diag.h"
#include "gpu/gpu.h"
#include "loader/loader.h"
#include "pad/pad.h"
#include "snd/snd.h"
#include "sys/sys.h"
#include "ui/ui.h"
#include "video/video.h"

// The error screen's text room (gpu's debug screen: a few short lines).
#define SCREEN_BYTES 256u

// ---- events ------------------------------------------------------------------------------------------------------

void us_app_events(us_app_t *a) {
    const us_sys_events_t e = us_sys_poll_events();
    if (e.battery_low) {
        a->battery_low = true;
        us_diag_log("app: battery low", US_OK, 0);
    }
    if (e.suspend) {
        a->stats.suspends++;
        a->view = us_app_transition(a->view, US_APP_EV_SUSPEND);
        a->suspend_stage = US_APP_QUIET_NONE;
    }
    if (e.resume && (a->view.overlays & (uint32_t)US_APP_SUSPENDED) != 0u) {
        // the clock first (system.md section 3, resume step 1), then the loader's reopen on its own thread (step 2);
        // a suspend and its resume seen in one poll (main slept between them) skip the quieting: the reopen closes too
        const us_sys_clock_t clock = us_sys_clock_assert();
        if (!clock.as_requested) {
            us_diag_log("app: clock not as requested after resume", US_OK, (int32_t)clock.cpu_mhz);
        }
        us_loader_resume();
        a->suspend_stage = US_APP_QUIET_REOPEN;
    }
    if (e.exit && (a->view.overlays & ((uint32_t)US_APP_EXITING | (uint32_t)US_APP_ERROR)) == 0u) {
        us_app_end_note(a, US_APP_WHY_HOME, US_OK); // over the error screen the fatal error's record stands
    }
    if (e.exit) {
        a->view = us_app_transition(a->view, US_APP_EV_EXIT);
    }
}

// ---- the mixer (audio.md section 8) -------------------------------------------------------------------------------

bool us_app_audio_park(us_app_t *a) {
    if (!a->audio_running) {
        return true;
    }
    if (!a->audio_asked) {
        us_audio_suspend();
        a->audio_asked = true;
    }
    return us_audio_parked();
}

us_err_t us_app_audio_wake(us_app_t *a) {
    if (!a->audio_asked) {
        return US_OK;
    }
    a->audio_asked = false;
    const us_err_t err = us_snd_resume();
    if (err == US_OK) {
        us_audio_resume();
    }
    return err;
}

// ---- the loader's state (frame phase 2) --------------------------------------------------------------------------

// The retry screen (system.md section 4, INV-SYS-3): ui's, its confirm a request (us_app_requests); shown again while
// the reopen still finds no card.
static void retry_screen(const us_app_t *a, us_err_t err) {
    if (a->ui_up && us_ui_screen() != US_UI_SCREEN_ERROR) {
        us_ui_error_show(err, NULL);
    }
}

void us_app_loader_check(us_app_t *a) {
    const us_loader_state_t st = us_loader_state();
    const bool retrying = (a->view.overlays & (uint32_t)US_APP_RETRY) != 0u;
    if (st.phase != US_LOADER_STOPPED) {
        // the loader reads again: the mixer goes on, then the clocks
        if (st.phase == US_LOADER_RUNNING && st.settled && retrying && us_app_audio_park(a)) {
            const us_err_t err = us_app_audio_wake(a);
            a->view = us_app_transition(a->view, US_APP_EV_RETRY_END);
            if (err != US_OK) {
                us_app_fatal(a, err, NULL, 0u);
            }
        }
        return;
    }
    if (st.err == US_E_IO_MS_REMOVED) {
        // the retry screen within the frame of the first failed read (INV-SYS-3), audio paused with the clocks
        a->view = us_app_transition(a->view, US_APP_EV_RETRY_BEGIN);
        (void)us_app_audio_park(a);
        if (st.settled) {
            retry_screen(a, st.err);
        }
        return;
    }
    if (st.settled) {
        us_app_fatal(a, st.err, NULL, 0u); // another package, or a card that no longer reads: fatal
    }
}

bool us_app_confirm_pressed(us_app_t *a, const us_pad_t *pad) {
    const bool down = (pad->held & US_PAD_CONFIRM) != 0u;
    const bool pressed = down && !a->confirm_held;
    a->confirm_held = down;
    return pressed;
}

// ---- the overlays ------------------------------------------------------------------------------------------------

// The exit path (system.md section 3): a save write in flight finishes first; then the audio thread halts after its
// grain and the loader closes every file; the GE drains; the end record is on the card (diag's watchdog thread
// appends it). True once done.
static bool exit_path(us_app_t *a) {
    if (a->saving && a->save_waits) { // a request not yet started is not a write in flight
        a->saving = false;
        a->save_waits = false;
    }
    if (a->ui_up) {
        us_ui_drop_waiting();
    }
    if (us_app_request_running(a)) {
        return false;
    }
    if (a->exit_stage == US_APP_QUIET_NONE) {
        if (a->audio_running) {
            us_audio_halt();
        }
        us_loader_suspend();
        a->exit_stage = US_APP_QUIET_ASKED;
    }
    const us_loader_state_t st = us_loader_state();
    const bool loader_done = st.settled && st.phase != US_LOADER_RUNNING;
    const bool audio_done = !a->audio_running || us_audio_halted();
    if (a->exit_stage == US_APP_QUIET_ASKED && loader_done && audio_done) {
        a->audio_running = false;
        if (a->gpu_up && !a->screen) {
            us_gpu_drain();
        }
        a->exit_stage = US_APP_QUIET_DONE;
    }
    return a->exit_stage == US_APP_QUIET_DONE && us_diag_end_written();
}

void us_app_quit(void) {
    us_app_t *a = us_app_self();
    a->view = us_app_transition(a->view, US_APP_EV_EXIT);
}

// The resume's end (system.md section 3, resume steps 3, 5 and 6): the codecs, the SAS and the mixer's positions; a
// running transition at its end state (branch 6B: its snapshot may be gone; Check 3 item 6 decides whether VRAM
// survives, so the safe branch until then); the clocks released. Errors: the snd resume's, play's; fatal.
static us_err_t resumed(us_app_t *a) {
    us_err_t err = us_app_audio_wake(a);
    if (err == US_OK) {
        us_video_resume(); // a movie the sleep cut restarts from its last pack group (system.md section 3, step 6)
    }
    if (err == US_OK && a->view.state == US_APP_PLAY) {
        err = us_play_transition_finish(&a->play);
    }
    return err;
}

// A suspend (system.md section 3): the mixer parks after its grain, then the loader finishes its chunk and closes every
// file, the GE drains, volatile memory is handed to the firmware, the clocks are held until the resume; then the
// reopen, whose end locks volatile memory again (unless a utility still runs), resumes the mixer and releases the
// clocks (INV-SYS-2) or raises the retry screen, the mixer still parked.
static void suspend_path(us_app_t *a) {
    if (a->suspend_stage == US_APP_QUIET_NONE && us_app_audio_park(a)) {
        us_video_suspend(); // a movie keeps its last pack group, closes its decoder and cancels its reads
        us_loader_suspend();
        a->suspend_stage = US_APP_QUIET_ASKED;
    }
    const us_loader_state_t st = us_loader_state();
    if (a->suspend_stage == US_APP_QUIET_ASKED && st.settled && st.phase != US_LOADER_RUNNING) {
        if (a->gpu_up) {
            us_gpu_drain();
        }
        // step 4: nothing reads into or draws from volatile memory now; the PSP-3000 powers off instead of sleeping
        // while it is held (Check 3's fourth PSP run), so whatever holds it hands it over
        us_sys_volatile_release(US_SYS_VOLATILE_SUSPEND);
        a->suspend_stage = US_APP_QUIET_DONE;
    }
    // a suspend and its resume seen in one poll (main slept between them) park the mixer here before its resume
    if (a->suspend_stage == US_APP_QUIET_REOPEN && st.settled && us_app_audio_park(a)) {
        us_video_suspend(); // done already unless the suspend's quieting was skipped (us_video_suspend is idempotent)
        us_sys_volatile_release(US_SYS_VOLATILE_SUSPEND); // likewise: what it held counts as lost
        if (!us_sys_volatile_retake(US_SYS_VOLATILE_SUSPEND)) {
            us_diag_log("app: volatile memory not locked again after resume", US_OK, us_sys_last_firmware_code());
        }
        a->suspend_stage = US_APP_QUIET_NONE;
        a->stats.resumes++;
        a->view = us_app_transition(a->view, US_APP_EV_RESUMED);
        if (st.phase == US_LOADER_STOPPED && st.err == US_E_IO_MS_REMOVED) {
            a->view = us_app_transition(a->view, US_APP_EV_RETRY_BEGIN);
            retry_screen(a, st.err);
        } else if (st.phase == US_LOADER_STOPPED) {
            us_app_fatal(a, st.err, NULL, 0u); // another card's package is US_E_PACK_MISMATCH: fatal
        } else {
            const us_err_t err = resumed(a);
            if (err != US_OK) {
                us_app_fatal(a, err, NULL, 0u);
            }
        }
    }
}

bool us_app_overlays(us_app_t *a) {
    const uint32_t o = a->view.overlays;
    if ((o & (uint32_t)US_APP_EXITING) != 0u) {
        return exit_path(a);
    }
    if ((o & (uint32_t)US_APP_ERROR) != 0u) {
        if (a->env.test) {
            return true; // a test EBOOT quits at once
        }
        if (!a->ui_up) {
            const us_pad_t pad = us_pad_sample(); // gpu's debug text: the confirm button
            a->quit = us_app_confirm_pressed(a, &pad) || a->quit;
        }
        return a->quit && us_diag_end_written(); // ui's error screen's confirm (US_UI_REQ_QUIT), the record written
    }
    if ((o & (uint32_t)US_APP_SUSPENDED) != 0u) {
        suspend_path(a);
    }
    return false;
}

// ---- the fatal path ----------------------------------------------------------------------------------------------

// Appends `src` to the screen's text at *at.
static void append(char *dst, uint32_t *at, const char *src) {
    for (uint32_t i = 0; src[i] != '\0' && *at + 1u < SCREEN_BYTES; i++) {
        dst[(*at)++] = src[i];
    }
    dst[*at] = '\0';
}

// The error screen's text (system.md section 6): the message with the confirm button's glyph for {confirm}, the code,
// the quit line. ASCII: gpu's debug screen.
static void screen_text(us_err_t err, char *out) {
    static const char k_mark[] = "{confirm}";
    const char *glyph = us_pad_cross_confirms() ? "X" : "O";
    const char *msg = us_err_message(err);
    uint32_t at = 0;
    out[0] = '\0';
    for (uint32_t i = 0; msg[i] != '\0';) {
        uint32_t k = 0;
        while (k_mark[k] != '\0' && msg[i + k] == k_mark[k]) {
            k++;
        }
        if (k_mark[k] == '\0') {
            append(out, &at, glyph);
            i += k;
            continue;
        }
        const char one[2] = {msg[i], '\0'};
        append(out, &at, one);
        i++;
    }
    append(out, &at, "\n");
    append(out, &at, us_err_name(err));
    append(out, &at, "\nPress ");
    append(out, &at, glyph);
    append(out, &at, " to quit.");
}

void us_app_fatal(us_app_t *a, us_err_t err, const char *file, uint32_t line) {
    if ((a->view.overlays & (uint32_t)US_APP_ERROR) != 0u) {
        return; // the first fatal error is the one shown
    }
    us_app_end_note(a, US_APP_WHY_FATAL, err); // queued before the crash record disarms the watchdog: it writes it last
    a->stats.error = err;
    a->view = us_app_transition(a->view, US_APP_EV_FATAL);
    if (a->env.hooks.stop != NULL) {
        a->env.hooks.stop(a->env.hooks.ctx, err, file, line);
    }
    us_diag_crash(err, file, line);
    if (a->env.test) {
        return;
    }
    if (a->ui_up) {
        us_ui_error_show(err, NULL); // ui's error screen over the screens' empty scene (system.md section 6)
    } else if (a->gpu_up) {
        char text[SCREEN_BYTES]; // the font is not up yet: gpu's debug text
        screen_text(err, text);
        us_gpu_debug_text(text);
        a->screen = true;
    }
}
