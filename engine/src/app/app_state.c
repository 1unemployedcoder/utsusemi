// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The top-level state machine (architecture.md section 9): BOOT -> TITLE <-> {PLAY, MENU, GALLERY, CONFIG}, and the
// overlays any state may carry (system.md sections 2-6). Pure: the frame loop feeds it events and reads the view.

#include "app/app.h"

// Whether `state` is one the title opens and that leaves back to it.
static bool opened_by_title(us_app_state_t state) {
    return state == US_APP_PLAY || state == US_APP_MENU || state == US_APP_GALLERY || state == US_APP_CONFIG;
}

// The state an enter event opens from the title (US_APP_BOOT: the event opens none).
static us_app_state_t entered(us_app_event_t e) {
    switch (e) {
    case US_APP_EV_ENTER_PLAY:
        return US_APP_PLAY;
    case US_APP_EV_ENTER_MENU:
        return US_APP_MENU;
    case US_APP_EV_ENTER_GALLERY:
        return US_APP_GALLERY;
    case US_APP_EV_ENTER_CONFIG:
        return US_APP_CONFIG;
    case US_APP_EV_BOOTED:
    case US_APP_EV_LEAVE:
    case US_APP_EV_DIALOG_BEGIN:
    case US_APP_EV_DIALOG_END:
    case US_APP_EV_RETRY_BEGIN:
    case US_APP_EV_RETRY_END:
    case US_APP_EV_SUSPEND:
    case US_APP_EV_RESUMED:
    case US_APP_EV_FATAL:
    case US_APP_EV_EXIT:
    case US_APP_EVENTS:
        break;
    }
    return US_APP_BOOT;
}

// The base state after `e` (overlays aside): only with no overlay up does the state itself change.
static us_app_state_t base_after(us_app_view_t v, us_app_event_t e) {
    if (v.overlays != 0u) {
        return v.state;
    }
    if (e == US_APP_EV_BOOTED && v.state == US_APP_BOOT) {
        return US_APP_TITLE;
    }
    if (v.state == US_APP_TITLE && entered(e) != US_APP_BOOT) {
        return entered(e);
    }
    if (e == US_APP_EV_LEAVE && opened_by_title(v.state)) {
        return US_APP_TITLE;
    }
    return v.state;
}

// The overlay bits after `e`.
static uint32_t overlays_after(uint32_t o, us_app_event_t e) {
    switch (e) {
    case US_APP_EV_DIALOG_BEGIN:
        return o | (uint32_t)US_APP_DIALOG;
    case US_APP_EV_DIALOG_END:
        return o & ~(uint32_t)US_APP_DIALOG;
    case US_APP_EV_RETRY_BEGIN:
        return o | (uint32_t)US_APP_RETRY;
    case US_APP_EV_RETRY_END:
        return o & ~(uint32_t)US_APP_RETRY;
    case US_APP_EV_SUSPEND:
        return o | (uint32_t)US_APP_SUSPENDED;
    case US_APP_EV_RESUMED:
        return o & ~(uint32_t)US_APP_SUSPENDED;
    case US_APP_EV_FATAL:
        return o | (uint32_t)US_APP_ERROR;
    case US_APP_EV_EXIT:
        return o | (uint32_t)US_APP_EXITING;
    case US_APP_EV_BOOTED:
    case US_APP_EV_ENTER_PLAY:
    case US_APP_EV_ENTER_MENU:
    case US_APP_EV_ENTER_GALLERY:
    case US_APP_EV_ENTER_CONFIG:
    case US_APP_EV_LEAVE:
    case US_APP_EVENTS:
        break;
    }
    return o;
}

us_app_view_t us_app_transition(us_app_view_t v, us_app_event_t e) {
    if ((v.overlays & (uint32_t)US_APP_EXITING) != 0u) {
        return v; // the exit path is under way: nothing changes it
    }
    if ((v.overlays & (uint32_t)US_APP_ERROR) != 0u && e != US_APP_EV_EXIT) {
        return v; // the error screen ends in the exit; only HOME's quit is taken over it
    }
    const us_app_view_t out = {.state = base_after(v, e), .overlays = overlays_after(v.overlays, e)};
    return out;
}

bool us_app_clocks_run(us_app_view_t v) {
    return v.state == US_APP_PLAY && v.overlays == 0u;
}
