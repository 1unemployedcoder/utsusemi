// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: the Stage 0 bench's save dialog (bench/src/systest.c, run on the PSP: the per-frame status
// loop, a result of 1 for a dialog the player cancelled, 0x80110307 for a load of no data); written from it
// and the PSPSDK header psputility_savedata.h (BSD), no code copied.
// The logic of dlg.h both platforms share: the system's settings read once, the request's checks, the utility's thread
// priorities by whose time the request runs in, the per-frame status loop, the utility's result into us_err_t. The
// platform calls are dlg_port.h's.

#include "dlg/dlg.h"

#include <stddef.h>

#include "base/us_assert.h"
#include "dlg/dlg_port.h"
#include "gen/us_budget.h"
#include "sys/sys.h"

// The utility's results dlg tells apart: the player backed out, and a load found no such save.
#define RESULT_CANCELLED 1
#define RESULT_NO_DATA   ((int32_t)0x80110307u)

// The utility's thread priorities (architecture.md section 5): [0] the Stage 0 values, above the runtime's threads, for
// a request the player waits for; [1] the same order below every runtime thread, for the safe point's save that plays
// on (us_dlg_save_t background), which then takes only the time main, the loader and audio leave.
static const us_dlg_port_priorities_t PRIORITIES[2] = {
    {.graphics = (int32_t)US_BUDGET_DLG_UTILITY_GRAPHICS_PRIORITY,
     .access = (int32_t)US_BUDGET_DLG_UTILITY_ACCESS_PRIORITY,
     .font = (int32_t)US_BUDGET_DLG_UTILITY_FONT_PRIORITY,
     .sound = (int32_t)US_BUDGET_DLG_UTILITY_SOUND_PRIORITY},
    {.graphics = (int32_t)US_BUDGET_DLG_UTILITY_BACKGROUND_GRAPHICS_PRIORITY,
     .access = (int32_t)US_BUDGET_DLG_UTILITY_BACKGROUND_ACCESS_PRIORITY,
     .font = (int32_t)US_BUDGET_DLG_UTILITY_BACKGROUND_FONT_PRIORITY,
     .sound = (int32_t)US_BUDGET_DLG_UTILITY_BACKGROUND_SOUND_PRIORITY},
};

static struct {
    bool ready;          // us_dlg_init has run
    int32_t language;    // the system's language and confirm button as it read them (asking the firmware takes main's
    bool cross_confirms; // CPU for most of a frame, ruling LR-229; neither changes while the program runs)
    bool running;        // a request started and its outcome not yet reported
    int32_t start_code;  // the firmware's result of the start (negative: refused)
} s;

// The characters of `str` before its terminator, or `room` when none comes within `room`.
static uint32_t length(const char *str, uint32_t room) {
    uint32_t n = 0;
    while (n < room && str[n] != '\0') {
        n++;
    }
    return n;
}

static bool is_list(us_dlg_mode_t mode) {
    return mode == US_DLG_LISTSAVE || mode == US_DLG_LISTLOAD;
}

static bool is_save(us_dlg_mode_t mode) {
    return mode == US_DLG_AUTOSAVE || mode == US_DLG_LISTSAVE;
}

// The fields of `req` only a save mode or an automatic load reads: a save's strings and icon, a load's ICON0 room.
static void check_icons(const us_dlg_save_t *req) {
    if (is_save(req->mode)) {
        US_ASSERT(req->title != NULL && req->subtitle != NULL && req->detail != NULL);
        US_ASSERT(req->icon == NULL || req->icon_bytes != 0u);
    }
    US_ASSERT(req->icon_out == NULL || (req->mode == US_DLG_AUTOLOAD && req->icon_room != 0u));
}

static void check(const us_dlg_save_t *req) {
    US_ASSERT(req->mode == US_DLG_AUTOSAVE || req->mode == US_DLG_AUTOLOAD || is_list(req->mode));
    US_ASSERT(req->game != NULL && length(req->game, US_DLG_GAME_BYTES) < US_DLG_GAME_BYTES);
    US_ASSERT(req->name != NULL && length(req->name, US_DLG_NAME_BYTES) < US_DLG_NAME_BYTES);
    US_ASSERT(req->data != NULL && req->data_bytes != 0u);
    if (is_list(req->mode)) {
        US_ASSERT(req->slots != NULL && req->slot_count != 0u && req->slot_count <= US_BUDGET_DLG_LIST_SLOTS_MAX);
        for (uint32_t i = 0; i < req->slot_count; i++) {
            US_ASSERT(req->slots[i] != NULL && length(req->slots[i], US_DLG_NAME_BYTES) < US_DLG_NAME_BYTES);
        }
    }
    check_icons(req);
}

void us_dlg_init(void) {
    s.language = us_sys_language();
    s.cross_confirms = us_sys_confirm_button() == US_SYS_CONFIRM_CROSS;
    s.ready = true;
}

void us_dlg_save_start(const us_dlg_save_t *req) {
    US_ASSERT(s.ready && !s.running);
    check(req);
    s.running = true;
    // the utility needs volatile memory: whatever holds it hands it over until the utility has shut down (system.md
    // section 2; Check 3's third PSP run: the save list did not open while the program held it)
    us_sys_volatile_release(US_SYS_VOLATILE_UTILITY);
    const us_dlg_port_priorities_t *priorities = &PRIORITIES[req->background ? 1 : 0];
    s.start_code = us_dlg_port_start(req, priorities, s.language, s.cross_confirms);
}

// Reports the outcome and ends the request.
static bool finish(us_dlg_result_t *out, int32_t raw, uint32_t bytes, uint32_t icon_bytes, const char *name) {
    us_err_t err = US_E_SAVE_FAILED;
    if (raw == 0) {
        err = US_OK;
    } else if (raw == RESULT_CANCELLED) {
        err = US_E_SAVE_CANCELLED;
    } else if (raw == RESULT_NO_DATA) {
        err = US_E_SAVE_NO_DATA;
    }
    out->err = err;
    out->raw = raw;
    out->data_bytes = err == US_OK ? bytes : 0u;
    out->icon_bytes = err == US_OK ? icon_bytes : 0u;
    const uint32_t n = length(name, US_DLG_NAME_BYTES - 1u);
    for (uint32_t i = 0; i < n; i++) {
        out->name[i] = name[i];
    }
    out->name[n] = '\0';
    s.running = false;
    (void)us_sys_volatile_retake(US_SYS_VOLATILE_UTILITY); // refused: its holder runs without (raw code kept)
    return false;
}

bool us_dlg_update(us_dlg_result_t *out) {
    US_ASSERT(s.running);
    if (s.start_code < 0) {
        return finish(out, s.start_code, 0, 0, "");
    }
    const int32_t status = us_dlg_port_status();
    if (status < 0) {
        return finish(out, status, 0, 0, "");
    }
    if (status == US_DLG_PORT_VISIBLE) {
        us_dlg_port_update();
    } else if (status == US_DLG_PORT_QUIT) {
        // a refused shutdown leaves the utility done; the next frame asks again
        (void)us_dlg_port_shutdown();
    } else if (status == US_DLG_PORT_NONE) {
        int32_t raw = 0;
        uint32_t bytes = 0;
        uint32_t icon_bytes = 0;
        char name[US_DLG_NAME_BYTES] = {0};
        us_dlg_port_outcome(&raw, &bytes, &icon_bytes, name);
        return finish(out, raw, bytes, icon_bytes, name);
    }
    return true; // starting or shutting down: the utility works on
}
