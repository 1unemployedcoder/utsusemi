// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The frame loop (architecture.md section 6, spec/modules.toml [[meta.frame_phase]]; ADR-0007, ADR-0041): per frame
// the heartbeat and the callbacks' events, the pad mapped by ui and ui's requests (phase 1), the loader's state and the
// frame's start with the cache's installs (phase 2), the VM step, which advances the scene to the vblank the frame
// shows (phases 3 and 4; play's), fx's particles and rain advanced with it (phase 5), ui's facts, the draw of the
// scene, the window's text unless ui hides it and ui's screens (phase 6; render's, text's and ui's through the hooks),
// and the frame's end at the vblank (phase 7; gpu's, whose overlay drives a running system dialog over the finished
// frame), after which the session's clock moves by the vblanks elapsed (render.md section 6's overrun policy: a late
// frame is the previous one shown once more, a miss counted, no logic skipped). A frame with no session to show (the
// boot's, ui's title and screens, ui's error and retry screens) draws the screens' empty scene under ui; a movie draws
// its own frames (video) while it plays; a suspend, the quiet exit and gpu's debug error screen draw nothing.

#include "app/app.h"
#include "app/app_int.h"
#include "diag/diag.h"
#include "fx/fx.h"
#include "gen/us_budget.h"
#include "gpu/gpu.h"
#include "render/render.h"
#include "save/save.h"
#include "sys/sys.h"
#include "ui/ui.h"
#include "video/video.h"

// ---- the counters ------------------------------------------------------------------------------------------------

uint32_t us_app_overrun(us_app_t *a, uint32_t elapsed, bool held) {
    us_app_stats_t *st = &a->stats;
    st->frames++;
    st->worst = elapsed > st->worst ? elapsed : st->worst;
    if (elapsed > 1u) {
        st->missed++;
        st->dropped += elapsed - 1u;
        us_diag_count(US_DIAG_VBLANK_MISSES, 1u);
    }
    if (held) {
        st->held++;
        return 0u;
    }
    return a->env.test ? 1u : elapsed;
}

void us_app_power_tick(us_app_t *a, uint64_t now_us, bool by_itself) {
    const uint64_t period_us = (uint64_t)US_BUDGET_SYS_POWER_TICK_PERIOD_S * 1000000u;
    if (!by_itself) {
        a->tick_us = now_us; // the player's own input keeps the display on; the period counts from the last of it
        return;
    }
    if (now_us - a->tick_us >= period_us) {
        if (!us_sys_power_tick()) {
            us_diag_log("app: power tick", US_OK, us_sys_last_firmware_code());
        }
        a->tick_us = now_us;
        a->stats.power_ticks++;
    }
}

// ---- the phases' clock -------------------------------------------------------------------------------------------

// Ends phase `k` of the frame for a frame hook (us_app_frame_t phase_us; lane HITCHGE): its wall time since the last
// phase ended; nothing for the product, which has no frame hook.
static void phase(us_app_t *a, us_app_phase_t k) {
    if (a->env.hooks.frame == NULL) {
        return;
    }
    const uint64_t now = us_sys_time_us();
    const uint64_t took = now - a->phase_at;
    a->phase_us[k] += took > UINT32_MAX ? UINT32_MAX : (uint32_t)took;
    a->phase_at = now;
}

_Static_assert(US_APP_DRAW_PARTS == (uint32_t)US_RENDER_PARTS, "app's draw parts are render's");

void us_app_draw_part(uint32_t part) {
    us_app_t *a = us_app_self();
    US_ASSERT(part < US_APP_DRAW_PARTS);
    const uint64_t now = us_sys_time_us();
    const uint64_t took = now - a->draw_at;
    a->draw_us[part] += took > UINT32_MAX ? UINT32_MAX : (uint32_t)took;
    a->draw_at = now;
}

// ---- the title and the input -------------------------------------------------------------------------------------

// A test EBOOT's title: starts the session its hook names; one whose hook names none is done.
static void title(us_app_t *a) {
    if (a->env.hooks.session == NULL || a->view.state != US_APP_TITLE || a->view.overlays != 0u) {
        return;
    }
    uint32_t unit = 0;
    if (!a->env.hooks.session(a->env.hooks.ctx, &unit)) {
        a->sessions_done = true;
        return;
    }
    us_app_session_start(a, unit);
}

// The pad's sample of this frame (phase 1): the test's, else pad's.
static us_pad_t pad_sample(const us_app_t *a) {
    us_pad_t pad = {0};
    if (a->env.hooks.pad != NULL) {
        a->env.hooks.pad(a->env.hooks.ctx, &pad);
    } else if (!a->env.test) {
        pad = us_pad_sample();
    }
    return pad;
}

static bool oracle(const us_app_t *a) {
    return a->env.test && a->env.oracle;
}

// The player's input of this frame (phase 1): the pad mapped by ui (or the trace oracle's input), ui's requests, the
// session's input, blocked while an overlay is up (INV-SCR-8). ui takes nothing while app's own request runs.
static void input(us_app_t *a, const us_pad_t *pad) {
    us_play_input_t in = {.blocked = true};
    if (oracle(a)) {
        in.blocked = false;
        if (a->env.hooks.input != NULL) {
            a->env.hooks.input(a->env.hooks.ctx, us_play_awaits_input(&a->play), &in);
        }
    } else if (!a->saving) {
        const us_ui_reading_t r = us_ui_input(pad);
        in =
            (us_play_input_t){.confirm = r.confirm, .skip = r.skip, .auto_toggle = r.auto_toggle, .blocked = r.blocked};
        us_app_requests(a);
    }
    if (a->view.state == US_APP_PLAY) {
        in.blocked = in.blocked || a->view.overlays != 0u;
        us_play_input(&a->play, &in);
    }
}

// ---- the frame ---------------------------------------------------------------------------------------------------

// A frame that draws nothing: the last frame stays on screen and the vblank is waited for (gpu's debug error screen,
// drawn by the CPU, takes no frame: a vblank's sleep instead).
static void idle(const us_app_t *a) {
    if (a->screen || !a->gpu_up) {
        us_sys_sleep_us(US_VM_VBLANK_US);
        return;
    }
    us_gpu_frame_begin();
    us_gpu_frame_hold();
}

// The end of a frame: the overrun policy, the session's clock, its play time and reading time, its end, the power
// tick, the frame recorder (the window's page drawn from `text`, NULL: none, at scene time `now`), the frame hook.
static void frame_end(us_app_t *a, bool session, bool clocks, bool drawn, uint32_t back, const us_text_t *text,
                      uint64_t now) {
    const uint32_t vcount = us_gpu_vblank_count();
    const uint32_t elapsed = vcount - a->vcount;
    a->vcount = vcount;
    const bool stalled = session && !drawn;
    a->stats.stalled += stalled && clocks ? 1u : 0u;
    const bool held = !clocks || stalled || us_play_stalled(&a->play);
    const uint32_t vblanks = us_app_overrun(a, elapsed, session && held);
    const uint64_t now_us = us_sys_time_us();
    if (session) {
        us_play_advance(&a->play, vblanks);
        a->reading_us += vblanks * US_VM_VBLANK_US; // the session read by the player (no screen of ui held it)
        const uint32_t ms = a->reading_us / 1000u;
        a->reading_us -= ms * 1000u;
        a->play_ms += ms;
        us_save_note_reading(ms);
        if (clocks && us_play_ended(&a->play)) {
            us_app_session_end(a, a->last_code == (uint32_t)US_OP_END ? US_APP_WHY_END : US_APP_WHY_RETURN);
        }
    }
    us_app_power_tick(a, now_us, clocks && session && !us_play_awaits_input(&a->play));
    a->now_us = now_us;
    if (a->env.rec != NULL) {
        us_app_rec_frame(a, elapsed, session && held, drawn ? text : NULL, now);
    }
    if (a->env.hooks.frame != NULL) {
        us_app_frame_t f = {.frame = a->stats.frames - 1u,
                            .vblanks = session ? vblanks : 0u,
                            .elapsed = elapsed,
                            .scene_us = us_play_scene_time(&a->play),
                            .target = back,
                            .view = a->view,
                            .drawn = session && drawn,
                            .session = session};
        for (uint32_t k = 0; k < (uint32_t)US_APP_PHASES; k++) { // the phases' clock (us_app_frame_t phase_us)
            f.phase_us[k] = a->phase_us[k];
            a->phase_us[k] = 0u;
        }
        for (uint32_t k = 0; k < US_APP_DRAW_PARTS; k++) { // and the draw's parts (us_app_frame_t draw_us)
            f.draw_us[k] = a->draw_us[k];
            a->draw_us[k] = 0u;
        }
        a->env.hooks.frame(a->env.hooks.ctx, &f);
    }
}

// app's own request ended in the last frame's overlay: the boot's load of the system record opens the title (none on
// a first boot; any other failure leaves the defaults, logged) once boot memory is sealed (INV-MEM-1).
static void request_end(us_app_t *a) {
    if (!a->save_ended) {
        return;
    }
    a->save_ended = false;
    a->view = us_app_transition(a->view, US_APP_EV_DIALOG_END);
    if (a->outcome.err != US_OK) {
        us_diag_log("app: system record", a->outcome.err, a->outcome.raw);
    }
    if (a->save_op == US_SAVE_SYSTEM_SAVE) {
        a->stats.system_save = a->outcome.err;
    } else if (a->view.state == US_APP_BOOT) {
        a->stats.system_load = a->outcome.err;
        us_mem_seal(); // boot is done (INV-MEM-1)
        a->view = us_app_transition(a->view, US_APP_EV_BOOTED);
        us_app_config(a); // the loaded settings, or the first boot's
        if (a->env.hooks.session == NULL) {
            us_ui_title();
        }
    }
}

// Whether the frame shows the session's scene: a session runs and neither ui's error nor its retry screen covers it.
static bool shows_session(const us_app_t *a) {
    return a->view.state == US_APP_PLAY && (a->view.overlays & ((uint32_t)US_APP_ERROR | (uint32_t)US_APP_RETRY)) == 0u;
}

// ui's facts of this frame (after the VM step, before the draw): with a session, its info (a save's subtitle and
// detail) and the player's modes (the reading's mark, the menu's auto).
static void ui_facts(us_app_t *a) {
    const bool session = a->view.state == US_APP_PLAY;
    us_ui_frame_t f = {.scene_us = us_play_scene_time(&a->play),
                       .play_ms = a->play_ms,
                       .session = session,
                       .save_ok = session && us_play_save_allowed(&a->play),
                       .load_ok = session && us_play_load_allowed(&a->play),
                       .extra = a->header.extra_entry != US_FORMATS_SCRIPT_HEADER_EXTRA_NONE &&
                                us_play_gflag(&a->play, a->header.extra_flag), // ruling LR-210
                       .auto_mode = session && us_play_auto_mode(&a->play),
                       .skipping = session && us_play_skipping(&a->play),
                       .gflags = us_play_gflags(&a->play)}; // the gallery's unlocks (ui.md section 2 Gallery)
    f.seen = us_play_seen_words(&a->play, &f.seen_bits);
    for (uint32_t k = 0; k < a->header.characters && k < 32u; k++) { // the config's speakers: each once its flag is set
        const uint32_t flag = us_ui_speaker_flag(k);
        f.speakers |= flag == UINT32_MAX || us_play_gflag(&a->play, flag) ? 1u << k : 0u;
    }
    if (session) {
        us_play_info(&a->play, &f.scene, &f.comment, &f.date);
    }
    us_ui_frame(&f);
}

// Phases 2-7 of a frame render draws: the session's (its step when its clocks run and no screen of ui pauses it, fx's
// update after the scene's advance, its scene and its window's text unless ui hides it) or the screens' empty scene.
static us_err_t drawn_frame(us_app_t *a) {
    const bool session = a->view.state == US_APP_PLAY;
    const bool scene = shows_session(a);
    if (session) {
        us_app_loader_check(a);
    }
    const bool clocks = scene && us_app_clocks_run(a->view) && !us_ui_pauses_session();
    us_err_t err = us_render_frame_begin();
    const uint32_t back = us_gpu_back_buffer().offset;
    phase(a, US_APP_PHASE_LOADER);
    if (err == US_OK && clocks) {
        err = us_play_step(&a->play);
    }
    if (err == US_OK && session && a->ui_up && us_ui_screen() == US_UI_SCREEN_BACKLOG) {
        bool done = false; // ui shows the view once none is left; the session takes no step while it is open
        err = us_play_backlog_step(&a->play, &done); // a loaded backlog's lines found again (text.md section 6)
    }
    phase(a, US_APP_PHASE_STEP);
    const uint64_t now = us_play_scene_time(&a->play);
    if (scene && !us_video_active()) { // phase 5: the particles and the rain (a starting movie has their memory)
        us_fx_effects_update(&a->play.scene, now);
    }
    phase(a, US_APP_PHASE_EFFECTS);
    ui_facts(a);
    // a safe point (system.md section 1): the system record's save, when due, writes while the session plays on
    if (session && us_play_msg_wait(&a->play) && !a->saving && us_ui_safe_point(a->battery_low)) {
        a->battery_low = false; // the low battery's save has started
    }
    phase(a, US_APP_PHASE_UI);
    // the frame is drawn whatever the step did (render's frame ends only after its draw); the first error stands; a
    // screen of ui whose art is still being read draws nothing, the last frame staying on screen (us_ui_holds_frame)
    const us_text_t *text = us_ui_window_hidden() ? NULL : &a->play.text;
    a->draw_at = a->phase_at; // the draw's parts count from the draw phase's start (us_app_draw_part)
    const bool hold = a->ui_up && us_ui_holds_frame();
    us_err_t drew = US_OK;
    if (hold) {
        us_render_hold();
    } else {
        drew = scene ? us_render_draw(&a->play.scene, text, now) : us_render_draw(a->blank, NULL, 0u);
    }
    err = err != US_OK ? err : drew;
    err = err != US_OK || !a->ui_up ? err : us_ui_error();
    phase(a, US_APP_PHASE_DRAW);
    const bool drawn = scene && err == US_OK && !us_render_stalled() && !hold;
    us_render_frame_end(); // gpu's overlay: the running system dialog over the finished frame
    frame_end(a, session, clocks, drawn, back, text, now);
    return err;
}

// A frame of a movie (architecture.md section 6 while the scene is hidden): the confirm skips it (us_video_skip
// decides whether it may), the session steps on its clocks (its MOVIE polls the movie's end) and video draws.
static us_err_t movie_frame(us_app_t *a, const us_pad_t *pad) {
    if (us_app_confirm_pressed(a, pad)) {
        us_video_skip();
    }
    us_app_loader_check(a);
    const bool clocks = us_app_clocks_run(a->view);
    us_err_t err = US_OK;
    if (clocks) {
        err = us_play_step(&a->play);
    }
    us_video_frame();
    frame_end(a, true, clocks, true, us_gpu_display_offset(), NULL, 0u);
    return err;
}

// A movie that has ended gives fx's particles their memory back: their fields restart from the parameters kept at its
// start (the effects section's read, as a load restarts them).
static void movie_end(us_app_t *a) {
    if (!a->movie || us_video_active()) {
        return;
    }
    a->movie = false;
    us_serial_t r;
    us_serial_reader(&r, a->fx_keep, a->fx_kept);
    const us_err_t err = us_fx_effects_read(&r, true, NULL);
    US_ASSERT(err == US_OK); // the bytes fx wrote at the movie's start
}

us_app_next_t us_app_frame(void) {
    us_app_t *a = us_app_self();
    us_diag_heartbeat(); // phase 1: progress for the watchdog
    if (a->booted) {
        us_app_events(a);
    }
    // a test EBOOT's last session done quits at once, unless its entry asked the exit path (us_app_quit): then only the
    // exit path's end quits (INV-SYS-10); once up, the exit overlay stays
    const bool exiting = (a->view.overlays & (uint32_t)US_APP_EXITING) != 0u;
    if (us_app_overlays(a) || (a->sessions_done && a->view.state == US_APP_TITLE && !exiting)) {
        return US_APP_QUIT;
    }
    const bool suspended = (a->view.overlays & (uint32_t)US_APP_SUSPENDED) != 0u;
    if (!a->booted || a->screen || suspended || (exiting && !us_app_request_running(a))) {
        idle(a);
        a->vcount = us_gpu_vblank_count(); // held: these vblanks never reach the session's clock
        return US_APP_CONTINUE;
    }
    movie_end(a);
    a->phase_at = a->env.hooks.frame != NULL ? us_sys_time_us() : 0u;
    const us_pad_t pad = pad_sample(a);
    us_err_t err = US_OK;
    if (a->movie && a->view.state == US_APP_PLAY) {
        err = movie_frame(a, &pad);
    } else {
        input(a, &pad);
        title(a);
        phase(a, US_APP_PHASE_INPUT);
        err = drawn_frame(a);
    }
    if (err != US_OK) {
        us_app_fatal(a, err, NULL, 0u);
    }
    request_end(a);
    us_app_request_wait(a);
    return US_APP_CONTINUE;
}
