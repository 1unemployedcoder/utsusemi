// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of app (C-TEST-1; synthetic data only, G-DATA-1): the state machine (architecture.md section 9) and the
// frame loop over the real modules on the host platform (a virtual vblank counter and clock, the in-memory card, a
// hand-assembled package written to a temporary folder): the boot and its budget check (INV-MEM-4), the boot's
// system-record load as a dialog driven from gpu's overlay (INV-SYS-6), a session to its end and END's system save,
// the overrun policy (render.md section 6), the residency stall's held clocks, suspend and resume (INV-SYS-2) with the
// mixer parked and resumed on the product's threads and volatile memory released across it (alone and during a
// utility), HOME's exit (INV-SYS-4), an entry's own end through the same exit path (INV-SYS-10), the power tick
// (INV-SYS-7), the fatal
// path and the paths (the wiring of ui and video: test_app_ui.c). Each scenario boots in a child process of its own
// (boot carves partition memory once per process); the loader thread is not started, the test pumps it.

#include <string.h>

#include "io/io.h"
#include "us_test_app.h"

// ---- the scenarios (each in a child) -----------------------------------------------------------------------------

// The state machine (architecture.md section 9).
static void check_states(void) {
    us_app_view_t v = {.state = US_APP_BOOT};
    US_TEST_CHECK(us_app_transition(v, US_APP_EV_ENTER_PLAY).state == US_APP_BOOT); // BOOT opens only the title
    v = us_app_transition(v, US_APP_EV_BOOTED);
    US_TEST_CHECK(v.state == US_APP_TITLE && v.overlays == 0u);
    const us_app_event_t enter[4] = {US_APP_EV_ENTER_PLAY, US_APP_EV_ENTER_MENU, US_APP_EV_ENTER_GALLERY,
                                     US_APP_EV_ENTER_CONFIG};
    const us_app_state_t opened[4] = {US_APP_PLAY, US_APP_MENU, US_APP_GALLERY, US_APP_CONFIG};
    for (uint32_t i = 0; i < 4u; i++) {
        const us_app_view_t in = us_app_transition(v, enter[i]);
        US_TEST_CHECK(in.state == opened[i]);
        US_TEST_CHECK(us_app_transition(in, enter[(i + 1u) % 4u]).state == opened[i]); // no screen from a screen
        US_TEST_CHECK(us_app_transition(in, US_APP_EV_LEAVE).state == US_APP_TITLE);
    }
}

// The overlays (system.md sections 2-6) over a session.
static void check_overlays(void) {
    const us_app_view_t p = {.state = US_APP_PLAY};
    US_TEST_CHECK(us_app_clocks_run(p));
    // INV-SYS-6: a dialog holds the clocks; the state stays; its end releases them
    us_app_view_t d = us_app_transition(p, US_APP_EV_DIALOG_BEGIN);
    US_TEST_CHECK(d.state == US_APP_PLAY && !us_app_clocks_run(d));
    US_TEST_CHECK(us_app_transition(d, US_APP_EV_LEAVE).state == US_APP_PLAY); // no state change under an overlay
    US_TEST_CHECK(us_app_clocks_run(us_app_transition(d, US_APP_EV_DIALOG_END)));
    // a suspend over a dialog: the resume gives the dialog back
    us_app_view_t sd = us_app_transition(d, US_APP_EV_SUSPEND);
    US_TEST_CHECK(sd.overlays == ((uint32_t)US_APP_DIALOG | (uint32_t)US_APP_SUSPENDED));
    US_TEST_CHECK(us_app_transition(sd, US_APP_EV_RESUMED).overlays == (uint32_t)US_APP_DIALOG);
    // the retry screen holds the clocks until the loader reads again
    us_app_view_t r = us_app_transition(p, US_APP_EV_RETRY_BEGIN);
    US_TEST_CHECK(!us_app_clocks_run(r) && us_app_clocks_run(us_app_transition(r, US_APP_EV_RETRY_END)));
    // the error screen takes only HOME's quit; the exit takes nothing more
    us_app_view_t e = us_app_transition(p, US_APP_EV_FATAL);
    US_TEST_CHECK(e.overlays == (uint32_t)US_APP_ERROR && !us_app_clocks_run(e));
    US_TEST_CHECK(us_app_transition(e, US_APP_EV_SUSPEND).overlays == (uint32_t)US_APP_ERROR);
    US_TEST_CHECK(us_app_transition(e, US_APP_EV_RESUMED).overlays == (uint32_t)US_APP_ERROR);
    us_app_view_t x = us_app_transition(e, US_APP_EV_EXIT);
    US_TEST_CHECK((x.overlays & (uint32_t)US_APP_EXITING) != 0u);
    for (uint32_t ev = 0; ev < (uint32_t)US_APP_EVENTS; ev++) {
        const us_app_view_t after = us_app_transition(x, (us_app_event_t)ev);
        US_TEST_CHECK(after.state == x.state && after.overlays == x.overlays);
    }
}

// HOME's quit, with no error up, ends every change too.
static void check_exit_view(void) {
    const us_app_view_t p = {.state = US_APP_PLAY};
    const us_app_view_t q = us_app_transition(p, US_APP_EV_EXIT);
    US_TEST_CHECK(!us_app_clocks_run(q));
    for (uint32_t ev = 0; ev < (uint32_t)US_APP_EVENTS; ev++) {
        const us_app_view_t after = us_app_transition(q, (us_app_event_t)ev);
        US_TEST_CHECK(after.state == q.state && after.overlays == q.overlays);
    }
}

// The paths from the EBOOT's path.
static void check_paths(void) {
    us_app_env_t env = {0};
    us_app_paths("ms0:/PSP/GAME/UTSUSEMI/EBOOT.PBP", &env);
    US_TEST_CHECK(env.root[0] == 'm' && env.root[22] == '/' && env.root[23] == '\0');
    US_TEST_CHECK(env.crash[23] == 'c' && env.crash[31] == 't' && env.crash[32] == '\0');
    us_app_paths("EBOOT.PBP", &env);
    US_TEST_CHECK(env.root[0] == '\0' && env.crash[0] == 'c');
    us_app_paths(NULL, &env);
    US_TEST_CHECK(env.root[0] == '\0' && env.crash[9] == '\0');
    char longer[US_APP_PATH_BYTES + 8u];
    us_test_fill(longer, 'a', sizeof longer);
    longer[3] = '/';
    longer[sizeof longer - 1u] = '\0';
    us_app_paths(longer, &env); // no terminator within the room: the current folder
    US_TEST_CHECK(env.root[0] == '\0' && env.crash[0] == 'c');
}

// INV-MEM-4: a pool below the header's floor fails the boot with US_E_MEM_BUDGET.
static void check_budget(void) {
    s_words = 0;
    emit(US_OP_END, NULL, 0);
    s_pool_floor = 100000u;
    US_TEST_CHECK(package());
    US_TEST_CHECK(boot(true) == US_E_MEM_BUDGET);
}

static void check_session(void);

// INV-SYS-6: the boot's system-record load is a dialog over frames that keep coming, one per vblank, with the clocks
// held; its end seals boot memory and opens the title, and the session then runs to its end.
static void check_boot_and_session(void) {
    s_words = 0;
    OP(US_OP_WAIT, 100, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot(true) == US_OK);
    US_TEST_CHECK(us_app_view().state == US_APP_BOOT && us_app_view().overlays == (uint32_t)US_APP_DIALOG);
    uint32_t dialog_frames = 0;
    while (us_app_view().state == US_APP_BOOT && dialog_frames < 60u) {
        const uint32_t v0 = us_gpu_vblank_count();
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
        US_TEST_CHECK(us_gpu_vblank_count() == v0 + 1u); // a frame per vblank while the utility runs
        US_TEST_CHECK(!s_h.last.session && s_h.last.vblanks == 0u);
        dialog_frames++;
    }
    US_TEST_CHECK(dialog_frames > 1u && us_dlg_host_seen().starts > 0u);
    check_session();
}

static bool playing(void) {
    return us_app_view().state == US_APP_PLAY;
}

// A frame hook is given each phase's wall time (lane HITCHGE: the PSP's frames over the period put to their work): the
// pad's sample taking 1 234 us of the clock is the frame's input phase, and the other phases took none of it.
static void check_phases(void) {
    s_words = 0;
    OP(US_OP_WAIT, 1000, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot_as(true, false) == US_OK); // the pad hook samples (not the oracle's input)
    US_TEST_CHECK(frames_until(playing, FRAMES_MAX) < FRAMES_MAX);
    s_h.pad_us = 1234u;
    US_TEST_CHECK(frame() == US_APP_CONTINUE && s_h.last.drawn);
    s_h.pad_us = 0u;
    uint32_t sum = 0;
    for (uint32_t k = 0; k < (uint32_t)US_APP_PHASES; k++) {
        sum += s_h.last.phase_us[k];
    }
    US_TEST_CHECK(s_h.last.phase_us[US_APP_PHASE_INPUT] == 1234u && sum == 1234u);
}

// A first boot by the entry's choice (us_app_env_t first_boot; the frame-counter build's `boot first`, lane HWRUN3):
// the system record's load never starts, so nothing on the card is read (a record's seen flags and global flags would
// start the session elsewhere than the timeline does); the boot ends at the first frame as a first boot's load does
// (US_E_SAVE_NO_DATA, boot memory sealed, the title), and the session's END still saves the record.
static void check_first_boot(void) {
    s_words = 0;
    OP(US_OP_WAIT, 100, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    s_h.first_boot = true;
    US_TEST_CHECK(boot(true) == US_OK);
    US_TEST_CHECK(frame() == US_APP_CONTINUE);
    US_TEST_CHECK(us_app_view().state == US_APP_TITLE && us_app_view().overlays == 0u);
    US_TEST_CHECK(us_dlg_host_seen().starts == 0u); // the boot read nothing from the card
    check_session();
}

// After boot: the title starts the session, which runs to its end; no further one: the loop quits.
static void check_session(void) {
    US_TEST_CHECK(us_app_view().state == US_APP_TITLE && us_mem_sealed());
    US_TEST_CHECK(us_app_stats().system_load == US_E_SAVE_NO_DATA); // a first boot
    const uint32_t starts = us_dlg_host_seen().starts;
    const uint32_t n = frames_until(never, FRAMES_MAX);
    US_TEST_CHECK(n < FRAMES_MAX && us_app_view().state == US_APP_TITLE); // the session ended; no further one: quit
    US_TEST_CHECK(us_app_stats().sessions == 1u && s_h.ops == 2u);
    US_TEST_CHECK(s_h.codes[0] == US_OP_WAIT && s_h.ends[0] == 100000u);
    US_TEST_CHECK(us_app_stats().missed == 0u && us_app_stats().stalled == 0u);
    // system.md section 1: END saves the system record, driven from gpu's overlay
    US_TEST_CHECK(us_app_stats().system_save == US_OK && us_dlg_host_seen().starts > starts);
    // the XMB's save list shows the game's name (the owner's request of 2026-12-19)
    US_TEST_CHECK(strcmp(us_dlg_host_seen().title, "Subarashiki Hibi ~Furenzoku Sonzai~") == 0);
}

// The overrun policy (render.md section 6, INV-TIME-3): a frame late by two vblanks is counted once as a miss and two
// dropped vblanks; the session's clock moves by the three that elapsed outside test mode, by one in test mode.
static void check_overrun(bool test) {
    s_words = 0;
    OP(US_OP_WAIT, 1000, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot(test) == US_OK);
    (void)frames_until(in_play, 200);
    for (uint32_t i = 0; i < 3u; i++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    const uint64_t t0 = s_h.last.scene_us;
    us_gpu_host_overrun(2);
    US_TEST_CHECK(frame() == US_APP_CONTINUE);
    US_TEST_CHECK(s_h.last.elapsed == 3u && s_h.last.vblanks == (test ? 1u : 3u));
    US_TEST_CHECK(us_app_stats().missed == 1u && us_app_stats().dropped == 2u && us_app_stats().worst == 3u);
    US_TEST_CHECK(us_diag_counter(US_DIAG_VBLANK_MISSES) == 1u);
    US_TEST_CHECK(frame() == US_APP_CONTINUE);
    const uint64_t moved = s_h.last.scene_us - t0; // the late frame's vblanks, then the next frame's one
    US_TEST_CHECK(moved / US_VM_VBLANK_US == (test ? 2u : 4u));
}

// A residency stall (INV-SCR-9 at the loop): with the loader reading only every fifth frame, the stalled frames hold
// the session's clock and draw nothing, and the trace is the unstalled one.
static void check_stall(void) {
    s_words = 0;
    OP(US_OP_BG_FADE, US_PACK_ID(US_ASSET_CLASS_BG, 0u), 0, 0);
    OP(US_OP_WAIT, 50, 0);
    OP(US_OP_WAIT, 70, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    s_h.pump_every = 5;
    US_TEST_CHECK(boot(true) == US_OK);
    uint64_t held_at = UINT64_MAX;
    uint32_t held = 0;
    for (uint32_t n = 0; n < FRAMES_MAX && frame() == US_APP_CONTINUE; n++) {
        if (s_h.last.session && s_h.last.vblanks == 0u) {
            US_TEST_CHECK(!s_h.last.drawn || held_at == s_h.last.scene_us); // nothing drawn or the clock held
            held++;
        }
        held_at = s_h.last.scene_us;
    }
    US_TEST_CHECK(held > 0u && us_app_stats().held == held);
    US_TEST_CHECK(s_h.ops == 4u && s_h.starts[0] == 0u); // the session's clock held through the first stalls
    US_TEST_CHECK(s_h.ends[1] == s_h.starts[1] + 50000u && s_h.ends[2] == s_h.ends[1] + 70000u);
}

static bool suspended_done(void) {
    return (us_app_view().overlays & (uint32_t)US_APP_SUSPENDED) != 0u &&
           us_loader_state().phase == US_LOADER_SUSPENDED && us_loader_state().settled;
}

// INV-SYS-2: a suspend has the loader close its files with the clocks held; the resume re-reads and the session goes
// on where it was: its trace is the uninterrupted run's. Outside test mode, where the clock follows the display's
// vblanks, so that the vblanks the suspend's frames took must not reach it.
static void check_suspend(void) {
    s_words = 0;
    OP(US_OP_WAIT, 200, 0);
    OP(US_OP_WAIT, 300, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot(false) == US_OK);
    (void)frames_until(in_play, 200);
    for (uint32_t i = 0; i < 4u; i++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    us_sys_host_raise(US_SYS_HOST_SUSPEND);
    (void)frames_until(suspended_done, 20);
    const uint64_t at = s_h.last.scene_us;
    const uint32_t closes = us_io_host_calls().closes;
    US_TEST_CHECK(suspended_done() && closes > 0u);
    for (uint32_t i = 0; i < 10u; i++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE); // asleep: nothing moves
    }
    US_TEST_CHECK(us_app_stats().suspends == 1u);
    const uint32_t opens = us_io_host_calls().opens;
    us_sys_host_raise(US_SYS_HOST_RESUME);
    US_TEST_CHECK(frame() == US_APP_CONTINUE); // the reopen is asked; the clocks stay held until it is done
    US_TEST_CHECK((us_app_view().overlays & (uint32_t)US_APP_SUSPENDED) != 0u);
    (void)frames_until(in_play, 20);
    US_TEST_CHECK(in_play() && us_app_stats().resumes == 1u && us_io_host_calls().opens > opens);
    US_TEST_CHECK(us_loader_state().phase == US_LOADER_RUNNING);
    US_TEST_CHECK(frame() == US_APP_CONTINUE);
    US_TEST_CHECK(s_h.last.scene_us - at <= (uint64_t)2u * US_VM_VBLANK_US); // the clocks held while it slept
    (void)frames_until(never, FRAMES_MAX);
    US_TEST_CHECK(s_h.ops == 3u && s_h.ends[0] == 200000u && s_h.ends[1] == 500000u);
}

static bool volatile_released(void) {
    return !us_sys_host_volatile_locked();
}

// INV-SYS-2, system.md section 3 (suspend step 4, resume step 4): volatile memory held at a suspend is released while
// the suspend is quieted, before the resume (Check 3's fourth PSP run: the PSP-3000 powers off instead of sleeping
// while it is locked, and suspends with it released), and locked again once the resume is complete.
static void check_suspend_volatile(void) {
    s_words = 0;
    OP(US_OP_WAIT, 200, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot(false) == US_OK);
    (void)frames_until(in_play, 200);
    us_dma_buf_t v;
    US_TEST_CHECK(
        us_sys_volatile_lock(&v)); // a holder's lock (the runtime takes none of its own: resources.md section 4)
    us_sys_host_raise(US_SYS_HOST_SUSPEND);
    (void)frames_until(suspended_done, 20);
    (void)frames_until(volatile_released, 4);
    US_TEST_CHECK(suspended_done() && volatile_released() && us_app_stats().resumes == 0u);
    us_sys_host_raise(US_SYS_HOST_RESUME);
    (void)frames_until(in_play, 20);
    US_TEST_CHECK(in_play() && us_app_stats().resumes == 1u && us_sys_host_volatile_locked() && us_sys_volatile_held());
}

static bool dialog_up(void) {
    return (us_app_view().overlays & (uint32_t)US_APP_DIALOG) != 0u;
}

// A suspend during a utility (END's system save): volatile memory stays the firmware's until both have ended, in
// whichever order they end, and is locked again after the later one.
static void check_suspend_in_dialog(void) {
    s_words = 0;
    OP(US_OP_WAIT, 200, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 2; // a second session after the save, so that the loop runs on
    US_TEST_CHECK(boot(false) == US_OK);
    (void)frames_until(in_play, 200);
    us_dma_buf_t v;
    US_TEST_CHECK(us_sys_volatile_lock(&v));
    (void)frames_until(dialog_up, 200);
    US_TEST_CHECK(dialog_up() && volatile_released() && us_dlg_host_seen().volatile_held == 0u);
    us_sys_host_raise(US_SYS_HOST_SUSPEND);
    for (uint32_t n = 0; n < 10u; n++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE && volatile_released());
    }
    us_sys_host_raise(US_SYS_HOST_RESUME);
    uint32_t after = 0; // frames run once both had ended
    for (uint32_t n = 0; n < 200u && after < 2u; n++) {
        const bool busy = dialog_up() || (us_app_view().overlays & (uint32_t)US_APP_SUSPENDED) != 0u;
        US_TEST_CHECK(!busy || volatile_released());
        after += busy ? 0u : 1u;
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    US_TEST_CHECK(after == 2u && us_app_stats().resumes == 1u && us_sys_host_volatile_locked());
    US_TEST_CHECK(us_dlg_host_seen().starts >= 1u && us_dlg_host_seen().volatile_held == 0u);
}

static bool stopped(void) {
    return s_h.stops > 0u;
}

static bool parked_and_suspended(void) {
    return suspended_done() && us_audio_parked();
}

// system.md section 3 with the product's threads: a suspend parks the mixer (it outputs nothing) before the loader
// closes its files; the resume re-creates the codecs and the SAS and lets the mixer go on (audio.md section 8), then
// the session goes on where it was. A resume whose codecs cannot be re-created is fatal (US_E_CODEC_INIT).
static void check_suspend_mixer(bool codecs_fail) {
    s_words = 0;
    OP(US_OP_WAIT, 200, 0);
    OP(US_OP_WAIT, 300, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    s_h.threads = true;
    US_TEST_CHECK(boot(false) == US_OK);
    (void)frames_until(in_play, 2000);
    US_TEST_CHECK(in_play() && !us_audio_parked());
    us_sys_host_raise(US_SYS_HOST_SUSPEND);
    (void)frames_until(parked_and_suspended, 2000);
    US_TEST_CHECK(parked_and_suspended());
    const uint32_t outputs = us_snd_host_record()->outputs;
    (void)usleep(20000);
    US_TEST_CHECK(us_snd_host_record()->outputs == outputs); // parked: no grain output
    if (codecs_fail) {
        us_snd_host_fail(US_SND_HOST_SAS_INIT, -1);
    }
    us_sys_host_raise(US_SYS_HOST_RESUME);
    if (codecs_fail) {
        (void)frames_until(stopped, 2000);
        US_TEST_CHECK(s_h.stops == 1u && s_h.stop_err == US_E_CODEC_INIT);
        return;
    }
    (void)frames_until(in_play, 2000);
    US_TEST_CHECK(in_play() && us_app_stats().resumes == 1u);
    for (uint32_t n = 0; n < 1000u && us_audio_parked(); n++) { // the thread takes the resume at its next grain
        (void)usleep(1000);
    }
    US_TEST_CHECK(!us_audio_parked());
    (void)usleep(20000);
    US_TEST_CHECK(us_snd_host_record()->outputs > outputs); // the mixer goes on
    (void)frames_until(never, 4000);
    US_TEST_CHECK(s_h.ops == 3u && s_h.ends[0] == 200000u && s_h.ends[1] == 500000u);
}

static void check_suspend_mixer_ok(void) {
    check_suspend_mixer(false);
}

static void check_suspend_codecs_fail(void) {
    check_suspend_mixer(true);
}

// INV-SYS-4: HOME's quit during a save write in flight (the boot's system-record load) waits for that request, then
// for nothing but the loader closing its files.
static void check_exit(void) {
    s_words = 0;
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot(true) == US_OK);
    us_sys_host_raise(US_SYS_HOST_EXIT);
    uint32_t n = 0;
    while (n < 60u && frame() == US_APP_CONTINUE) {
        n++;
    }
    US_TEST_CHECK(n < 60u && (us_app_view().overlays & (uint32_t)US_APP_EXITING) != 0u);
    US_TEST_CHECK(us_dlg_host_seen().updates > 0u && us_mem_sealed()); // the request ran to its end first
    US_TEST_CHECK(us_loader_state().phase == US_LOADER_SUSPENDED && s_h.stops == 0u);
    US_TEST_CHECK(us_app_stats().sessions == 0u); // under the exit the title never opens
}

// The frames after an entry asked app's exit, until the loop quits (at most 600), checked (INV-SYS-10) to quit with no
// thread of the program inside a firmware call: under the exit overlay, the loader parked with every file closed and
// the mixer's thread returned.
static void quit_quiet(void) {
    uint32_t n = 0;
    while (n < 600u && frame() == US_APP_CONTINUE) {
        n++;
    }
    const us_loader_state_t st = us_loader_state();
    US_TEST_CHECK(n > 0u && n < 600u && (us_app_view().overlays & (uint32_t)US_APP_EXITING) != 0u && "exit path");
    US_TEST_CHECK(st.phase == US_LOADER_SUSPENDED && st.settled && "the loader parked");
    US_TEST_CHECK(us_io_stats().descriptors == 0u && "every file closed");
    US_TEST_CHECK(us_audio_halted() && "the mixer's thread returned");
}

static bool quit_asked(void) {
    return s_h.quit_asked;
}

// INV-SYS-10 (ruling LR-256): the frame-counter build's end once its session is done (the session hook asks app's
// exit, us_app_quit, and declines another session; the product's loader and mixer threads run) quits the loop only
// through the exit path. Before, the declined session quit it at once, the loader still running with its files open.
static void check_entry_end_after_session(void) {
    s_words = 0;
    OP(US_OP_WAIT, 100, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    s_h.threads = true;
    s_h.quit_at_title = true;
    US_TEST_CHECK(boot(false) == US_OK);
    (void)frames_until(quit_asked, 2000);
    US_TEST_CHECK(s_h.quit_asked && us_app_stats().sessions == 1u);
    quit_quiet();
}

// INV-SYS-10: the build's scripted QUIT while the session plays (the frame hook asks app's exit once the first op has
// ended): the session takes no further step and the loop quits through the exit path, quiet as above.
static void check_entry_quit_in_session(void) {
    s_words = 0;
    OP(US_OP_WAIT, 100, 0);
    OP(US_OP_WAIT, 100, 0); // would end within the 600 frames, were the session still stepping
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    s_h.threads = true;
    s_h.quit_at_ops = 1u;
    US_TEST_CHECK(boot(false) == US_OK);
    (void)frames_until(quit_asked, 2000);
    US_TEST_CHECK(s_h.quit_asked && us_app_view().state == US_APP_PLAY && s_h.ops == 1u);
    quit_quiet();
    US_TEST_CHECK(s_h.ops == 1u && "no step after the QUIT");
}

// INV-SYS-7: outside test mode the power tick comes every runtime.sys.params.power_tick_period_s while the session
// plays by itself, and never while it waits for the player.
static void check_power_tick(void) {
    s_words = 0;
    OP(US_OP_WAIT, 1000, 0);
    emit(US_OP_WAIT_CLICK, NULL, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    s_h.auto_mode = true;
    US_TEST_CHECK(boot(false) == US_OK);
    (void)frames_until(in_play, 200);
    const uint32_t ticks0 = us_sys_host_power_ticks();
    s_h.clock_step = 1000000u; // a second of the host's clock per frame
    for (uint32_t i = 0; i < 25u; i++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    US_TEST_CHECK(us_sys_host_power_ticks() - ticks0 == 2u && us_app_stats().power_ticks == 2u);
    s_h.clock_step = 0;
    while (s_h.ops < 1u) { // to the WAIT_CLICK: the player is waited for
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    US_TEST_CHECK(frame() == US_APP_CONTINUE);
    const uint32_t ticks1 = us_sys_host_power_ticks();
    s_h.clock_step = 1000000u;
    for (uint32_t i = 0; i < 25u; i++) {
        US_TEST_CHECK(frame() == US_APP_CONTINUE);
    }
    US_TEST_CHECK(us_sys_host_power_ticks() == ticks1);
}

// The fatal path: an op the session refuses raises the error overlay through the stop hook; a test EBOOT then quits.
static void check_fatal(void) {
    s_words = 0;
    emit(0xEEu, NULL, 0); // no such op
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    s_h.sessions_left = 1;
    US_TEST_CHECK(boot(true) == US_OK);
    (void)frames_until(never, 200);
    US_TEST_CHECK(s_h.stops == 1u && s_h.stop_err != US_OK && us_app_stats().error == s_h.stop_err);
    US_TEST_CHECK((us_app_view().overlays & (uint32_t)US_APP_ERROR) != 0u);
}

static void check_overrun_test(void) {
    check_overrun(true);
}

static void check_overrun_product(void) {
    check_overrun(false);
}

// ---- `run <dir>`: the app smoke's package on the host ------------------------------------------------------------

static uint32_t s_units[8];
static uint32_t s_unit_count;
static uint32_t s_session = UINT32_MAX;

static bool r_session(void *ctx, uint32_t *unit) {
    (void)ctx;
    if (s_session + 1u >= s_unit_count) {
        return false;
    }
    *unit = s_units[++s_session];
    s_h.toggled = false; // auto mode is toggled at each session's first frame
    return true;
}

static void r_trace(void *ctx, uint32_t unit, uint32_t pc, const us_op_t *op, uint64_t start_us, uint64_t end_us) {
    (void)ctx;
    (void)printf("app.op=%" PRIu32 " %" PRIu32 " %" PRIu32 " %s %" PRIu64 " %" PRIu64 "\n", s_session, unit, pc,
                 us_ops_name((uint32_t)op->code), start_us, end_us);
}

// Runs the sessions of <dir>/plan.txt (utsusemi.cli.appsmoke's) in test mode, the player confirming when asked, and
// prints the op trace as the test EBOOT writes it (appsmoke --check reads it): the app smoke's host twin.
static int run(const char *dir) {
    char path[300];
    us_test_join(path, sizeof path, dir, "/plan.txt");
    FILE *f = fopen(path, "r");
    char line[128];
    while (f != NULL && fgets(line, sizeof line, f) != NULL && s_unit_count < 8u) {
        if (line[0] == 's') {
            s_units[s_unit_count++] = (uint32_t)strtoul(line + 8, NULL, 10);
        }
    }
    if (f != NULL) {
        (void)fclose(f);
    }
    us_test_join(s_pkg_dir, sizeof s_pkg_dir, dir, "");
    s_h.auto_mode = true;
    s_h.confirm = true;
    us_sys_host_reset();
    us_io_host_reset();
    us_dlg_host_reset();
    us_pad_host_reset();
    us_app_env_t env = {.test = true,
                        .oracle = true,
                        .hooks = {.session = r_session, .input = h_input, .trace = r_trace, .stop = h_stop}};
    us_test_join(env.root, sizeof env.root, s_pkg_dir, "/");
    us_test_join(env.crash, sizeof env.crash, "/dev/", "null");
    us_err_t err = us_app_boot(&env);
    us_panic_set_hook(panic);
    if (err == US_OK && !loader_start()) {
        err = US_E_THREAD;
    }
    s_h.pump_every = 1;
    for (uint32_t n = 0; err == US_OK && n < 200000u && frame() == US_APP_CONTINUE; n++) {
    }
    (void)printf("app.error=%s\n", us_err_name(err != US_OK ? err : us_app_stats().error));
    return err == US_OK && us_app_stats().error == US_OK ? 0 : 1;
}

int main(int argc, char **argv) {
    if (argc == 3 && argv[1][0] == 'r') {
        return run(argv[2]);
    }
    check_states();
    check_overlays();
    check_exit_view();
    check_paths();
    child(check_budget, "budget");
    child(check_boot_and_session, "boot and session");
    child(check_first_boot, "first boot");
    child(check_phases, "phases");
    child(check_overrun_test, "overrun (test mode)");
    child(check_overrun_product, "overrun");
    child(check_stall, "stall");
    child(check_suspend, "suspend");
    child(check_suspend_volatile, "suspend with volatile memory held");
    child(check_suspend_in_dialog, "suspend during a utility");
    child(check_suspend_mixer_ok, "suspend with the mixer");
    child(check_suspend_codecs_fail, "resume without codecs");
    child(check_exit, "exit");
    child(check_entry_end_after_session, "an entry's end after its session takes the exit path");
    child(check_entry_quit_in_session, "an entry's QUIT in a session takes the exit path");
    child(check_power_tick, "power tick");
    child(check_fatal, "fatal");
    return us_test_result("test_app");
}
