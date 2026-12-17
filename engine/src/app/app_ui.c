// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// What ui asks of app and the sessions it starts (ui.md sections 1-3, system.md sections 1, 2 and 6; ADR-0053,
// ADR-0082): ui never calls play, so its requests come here as bits once a frame: the player's settings handed to play
// and to audio's master levels, a game record applied (a load, a quick load, continue, the last choice: the session
// resumes from it), the title's new game, the in-game menu's title, the retry screen's and the error screen's
// confirms. app's own save requests (the boot's system load, END's system save) run as the dialog overlay with the
// clocks held; ui's run under its own screen, which pauses the session, but for the system record's save at a safe
// point, which the session plays on through (system.md section 1); one at a time, so app's waits for ui's to end;
// gpu's overlay drives either.

#include "app/app_int.h"
#include "audio/audio.h"
#include "diag/diag.h"
#include "loader/loader.h"
#include "sys/sys.h"
#include "ui/ui.h"

us_play_config_t us_app_play_config(void) {
    const us_ui_config_t *c = us_ui_config();
    return (us_play_config_t){.auto_wait = c->auto_wait,
                              .text_speed = c->text_speed,
                              .window = c->window,
                              .effects = c->effects,
                              .skip_unread = c->skip_unread,
                              .voice_stop = c->voice_stop};
}

void us_app_config(us_app_t *a) {
    const us_play_config_t config = us_app_play_config();
    us_play_set_config(&a->play, &config);
    const us_ui_config_t *c = us_ui_config();
    us_audio_masters(c->music, c->se, c->voice);
}

void us_app_session_start(us_app_t *a, uint32_t unit) {
    const us_play_config_t config = us_app_play_config();
    const uint32_t seed = a->env.test ? 1u : (uint32_t)us_sys_time_us(); // RAND's seed: fixed for a replay
    const us_err_t err = us_play_start(&a->play, unit, seed, &config);
    if (err != US_OK) {
        us_app_fatal(a, err, NULL, 0u);
        return;
    }
    a->play_ms = 0;
    a->reading_us = 0;
    a->stats.sessions++;
    a->root = unit;
    a->last_unit = UINT32_MAX;
    a->view = us_app_transition(a->view, US_APP_EV_ENTER_PLAY);
    us_diag_log("app: session start", US_OK, (int32_t)unit); // the end record's partner in diag's log
}

void us_app_session_end(us_app_t *a, us_app_why_t why) {
    us_app_end_note(a, why, US_OK);
    us_audio_stop_all();
    a->view = us_app_transition(a->view, US_APP_EV_LEAVE);
    if (a->env.hooks.session == NULL) {
        us_ui_title();
    }
    if (why != US_APP_WHY_TITLE) { // the menu's title: ui saves the system record itself
        us_app_request(a, US_SAVE_SYSTEM_SAVE);
    }
}

bool us_app_request_running(const us_app_t *a) {
    return a->saving || (a->ui_up && us_ui_request_running());
}

// Starts app's request, ui's having ended.
static void request_start(us_app_t *a) {
    a->save_waits = false;
    const us_save_meta_t meta = {
        .title = US_APP_GAME_TITLE, .subtitle = "", .detail = "", .play_ms = 0u, .icon = false};
    us_save_start(a->save_op, a->save_op == US_SAVE_SYSTEM_SAVE ? &meta : NULL);
}

void us_app_request(us_app_t *a, us_save_op_t op) {
    a->saving = true;
    a->save_op = op;
    a->view = us_app_transition(a->view, US_APP_EV_DIALOG_BEGIN);
    a->save_waits = a->ui_up && us_ui_request_running(); // save takes one request at a time
    if (!a->save_waits) {
        request_start(a);
    }
}

void us_app_request_wait(us_app_t *a) {
    if (a->saving && a->save_waits && !us_ui_request_running()) {
        request_start(a);
    }
}

// A game record has been applied (ui's load, quick load, continue, the last choice): the session resumes from it at
// its next step (play stages the record's sections; ruling LR-35's prepare stage, which SESSION builds in play and
// save, is driven from here: the one call site of a load's resume).
static void loaded(us_app_t *a) {
    a->root = UINT32_MAX; // the session runs from a record (a load inside a session replaces its position)
    a->last_unit = UINT32_MAX;
    us_diag_log("app: session load", US_OK, 0);
    if (a->view.state == US_APP_TITLE) {
        a->play_ms = 0; // the record's play time stays ui's (its load outcome)
        a->reading_us = 0;
        a->stats.sessions++;
        a->view = us_app_transition(a->view, US_APP_EV_ENTER_PLAY);
    }
}

// The retry screen's confirm (INV-SYS-3): the loader reopens the packs and checks the package.
static void retry(const us_app_t *a) {
    const us_loader_state_t st = us_loader_state();
    if ((a->view.overlays & (uint32_t)US_APP_RETRY) != 0u && st.settled && st.phase == US_LOADER_STOPPED) {
        us_loader_resume();
    }
}

void us_app_requests(us_app_t *a) {
    const uint32_t r = us_ui_requests();
    if ((r & US_UI_REQ_CONFIG) != 0u) {
        us_app_config(a);
    }
    if ((r & US_UI_REQ_QUIT) != 0u) {
        a->quit = true;
    }
    if ((r & US_UI_REQ_RETRY) != 0u) {
        retry(a);
    }
    if ((r & US_UI_REQ_TITLE) != 0u && a->view.state == US_APP_PLAY) {
        us_app_session_end(a, US_APP_WHY_TITLE);
    }
    if ((r & US_UI_REQ_NEW_GAME) != 0u && a->view.state == US_APP_TITLE) {
        us_app_session_start(a, a->header.entry); // the new-game root the package names (ruling LR-134)
    }
    if ((r & US_UI_REQ_EXTRA) != 0u && a->view.state == US_APP_TITLE &&
        a->header.extra_entry != US_FORMATS_SCRIPT_HEADER_EXTRA_NONE) {
        us_app_session_start(a, a->header.extra_entry); // the title's extra chapter the package names (LR-210)
    }
    if ((r & US_UI_REQ_REPLAY) != 0u && a->view.state == US_APP_TITLE && us_ui_replay_unit() < a->header.units) {
        us_app_session_start(a, us_ui_replay_unit()); // the gallery's scene replay (8ba14d69f5ae208f:141-144)
    }
    if ((r & US_UI_REQ_EXIT) != 0u && (a->view.overlays & (uint32_t)US_APP_EXITING) == 0u) {
        us_app_end_note(a, US_APP_WHY_EXIT, US_OK); // the menus' exit (ruling LR-261): HOME's quit's path
        a->view = us_app_transition(a->view, US_APP_EV_EXIT);
    }
    if ((r & US_UI_REQ_LOADED) != 0u) {
        loaded(a);
    }
}
