// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The system's savedata utility (ADR-0051, system.md sections 1 and 2): the list dialogs of the manual saves,
// and the automatic save and load without a dialog that quick saves and system data use, with the
// parameters Stage 0 proved on the PSP (secure version 0 with a fixed game key, the utility's thread
// priorities, the system's language and confirm button); the safe point's save of the system record, which plays
// on, runs the utility's threads below every runtime thread instead. A dialog runs over frames: us_dlg_save_start, then
// us_dlg_update once a frame until it reports the outcome; meanwhile the scene is redrawn with the clocks
// held (INV-SYS-6). The record's bytes, its framing and its icon are save's (dlg owns no buffer). Two
// implementations behind this header: dlg/psp/ (the firmware) and dlg/host/ (macOS: an in-memory card with
// scripted choices, dlg/host/dlg_host.h); the logic both share is dlg.c. The message dialog of the module's
// row arrives with its first user.

#ifndef US_DLG_H
#define US_DLG_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"

// A save or slot name's room, its terminator included (the utility's field).
#define US_DLG_NAME_BYTES 20u
// The game name's room, its terminator included (the utility's field).
#define US_DLG_GAME_BYTES 13u

// What the utility is asked to do (system.md section 1).
typedef enum us_dlg_mode_t {
    US_DLG_AUTOSAVE = 0, // write the named save, no dialog (quick save, system data)
    US_DLG_AUTOLOAD = 1, // read the named save, no dialog (quick load, system data)
    US_DLG_LISTSAVE = 2, // the system's list of the slots: the player picks one to write (manual save)
    US_DLG_LISTLOAD = 3, // the list: the player picks one to read (manual load)
} us_dlg_mode_t;

// One request. Every string ends with a terminator; the buffers stay untouched by the caller until the
// outcome (the utility reads and writes them while it runs).
typedef struct us_dlg_save_t {
    us_dlg_mode_t mode;
    const char *game;         // the game name, the save directory's first part (USEM00001): < US_DLG_GAME_BYTES
    const char *name;         // the save name (QA, SYSB, S01): the auto modes' save, the lists' first focus
    const char *const *slots; // the list modes: the slot names offered, in order (S01 .. S30); else NULL
    uint32_t slot_count;      // the list modes: 1 .. spec/modules.toml runtime.dlg.params.list_slots_max
    uint8_t *data;            // the record: what a save writes, where a load reads
    uint32_t data_bytes;      // a save: the record's bytes; a load: the room at `data`
    const char *title;        // the save modes: the title the system shows (the game's), cut to its field
    const char *subtitle;     // the save modes: the save's own title (the scene's name), cut to its field
    const char *detail;       // the save modes: the detail text (comment, in-game date, play time)
    const uint8_t *icon;      // the save modes: ICON0, a PNG of 144x80 pixels (system.md section 1); NULL: none
    uint32_t icon_bytes;      // its length
    uint8_t *icon_out;  // AUTOLOAD: where the save's ICON0 is read to (the save screen's snapshot); NULL: not read
    uint32_t icon_room; // its room (ICON0 larger: the read fails)
    // the utility's threads run in the session's idle time: below every runtime thread (spec/modules.toml
    // runtime.dlg.params.utility_background_*_priority), for the safe point's save of the system record, which plays on
    // (system.md section 1); false: at the Stage 0 priorities (utility_*_priority), above the runtime's threads, for
    // a request the player waits for (a dialog up, or the clocks held)
    bool background;
} us_dlg_save_t;

// How a request ended.
typedef struct us_dlg_result_t {
    // US_OK; US_E_SAVE_CANCELLED (the player backed out of a list); US_E_SAVE_NO_DATA (a load found no such
    // save); US_E_SAVE_FAILED (anything else: a refused start, a full or missing card)
    us_err_t err;
    int32_t raw;                  // the utility's own result, logged next to err (0 on success)
    uint32_t data_bytes;          // a load: the record's bytes read; a save: those written
    uint32_t icon_bytes;          // AUTOLOAD with icon_out: ICON0's bytes read (0: the save has none)
    char name[US_DLG_NAME_BYTES]; // the save the utility used: in the list modes, the slot the player chose
} us_dlg_result_t;

// Reads the system's language and confirm button, which every request after it hands the utility: asking the firmware
// for them takes main's CPU for most of a frame (in the opening's PSP runs every utility start cost main that much on
// its frame, ruling LR-229), and neither can change while the program runs. Boot, main, before the first request.
US_THREADS(main)
void us_dlg_init(void);

// Starts the utility on `req` (its strings and counts within their rooms, asserted; title, subtitle and
// detail are cut to the utility's fields), volatile memory handed to the firmware first whoever holds it (the
// utility needs it: system.md section 2) until us_dlg_update reports the outcome. Only one request runs at a time
// (asserted): the next starts after us_dlg_update has reported the outcome, and only after us_dlg_init (asserted). A
// start the firmware refuses is reported by the next us_dlg_update as US_E_SAVE_FAILED with its raw code. Main, at a
// frame boundary.
US_THREADS(main)
void us_dlg_save_start(const us_dlg_save_t *req);

// Drives the running request one frame: true while it runs; false once the utility has shut down, `*out`
// then holding the outcome and volatile memory locked again if the start released it (and no suspend needs it). Called
// once a frame after the frame's display list has completed and before the swap: the utility draws over the frame then
// (the Stage 0 bench's order). Main.
US_THREADS(main)
bool us_dlg_update(us_dlg_result_t *out);

#endif // US_DLG_H
