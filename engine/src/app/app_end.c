// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The end record (system.md section 6): every session's end, and the program's by HOME's quit or a fatal error, leaves
// one record of why it ended (END, the root level's return, the player's title, HOME, a fatal error with its error and
// the firmware's raw code logged beside it), where (the unit the session started at, the unit and word of its last op
// and that unit's file, the newest message's site, the scene's) and when (the scene time, the play time, the suspends
// and resumes since boot). app keeps it for the entry (us_app_end, the end hook: the frame-counter build's perf.txt),
// logs the end in diag's log beside the session's start, and hands it to diag, whose watchdog thread appends its line
// to the end file (the product's perf.txt): main does no file IO (C-THR-3).

#include "app/app_int.h"
#include "diag/diag.h"
#include "gen/us_formats.h"
#include "text/text.h"

// The reasons as the record names them, by us_app_why_t.
static const char *const REASONS[] = {
    [US_APP_WHY_END] = "END",   [US_APP_WHY_RETURN] = "return", [US_APP_WHY_TITLE] = "title",
    [US_APP_WHY_HOME] = "HOME", [US_APP_WHY_FATAL] = "fatal",   [US_APP_WHY_EXIT] = "exit",
};

// The file of unit `unit` in the script directory (key.site file); 0 for a unit the directory lacks.
static uint64_t file_of(const us_app_t *a, uint32_t unit) {
    if (unit >= a->header.units) {
        return 0;
    }
    us_script_unit_t u;
    us_script_unit_read(a->dir.units + (size_t)unit * sizeof(us_script_unit_t), &u);
    if (u.file >= a->header.files) {
        return 0;
    }
    us_script_file_t f;
    us_script_file_read(a->dir.files + (size_t)u.file * sizeof(us_script_file_t), &f);
    return f.name_hash;
}

void us_app_end_note(us_app_t *a, us_app_why_t why, us_err_t err) {
    const bool session = a->view.state == US_APP_PLAY;
    us_diag_end_t *e = &a->end;
    *e = (us_diag_end_t){.reason = REASONS[why],
                         .err = err,
                         .raw = err != US_OK ? us_diag_raw_of(err) : 0,
                         .unit = UINT32_MAX,
                         .suspends = a->stats.suspends,
                         .resumes = a->stats.resumes};
    if (session) {
        e->session = a->stats.sessions;
        e->root = a->root;
        e->unit = a->last_unit;
        e->word = a->last_pc;
        e->file = file_of(a, a->last_unit);
        us_text_entry_t line;
        if (us_text_backlog_entry(&a->play.text, 0u, &line)) { // the newest message the backlog holds
            e->site = line.site;
        }
        us_key_site_t comment;
        uint32_t date = 0;
        us_play_info(&a->play, &e->scene, &comment, &date);
        e->scene_us = us_play_scene_time(&a->play);
        e->play_ms = a->play_ms;
    }
    us_diag_log(session ? "app: session end" : "app: program end", err, (int32_t)why);
    us_diag_end(e);
    if (a->env.hooks.end != NULL) {
        a->env.hooks.end(a->env.hooks.ctx, e);
    }
}
