// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The switches and records of dlg's host implementation (dlg/host/dlg_host.c), for host tests and the host
// build's driver only: an in-memory card the automatic and list modes write and read, the player's pick in
// a list, and failures. The utility runs over frames as on the PSP: starting, shown (the save or load
// happens at its first update), done, shut down. Not part of dlg.h: nothing on the PSP has them.

#ifndef US_DLG_HOST_H
#define US_DLG_HOST_H

#include <stdbool.h>
#include <stdint.h>

// The player's pick in a list dialog: a slot's index, or one of these.
#define US_DLG_HOST_FOCUS  (-1) // the slot the request names (the dialog's first focus)
#define US_DLG_HOST_CANCEL (-2) // the player backs out

// The utility's fields a save's title, subtitle and detail go to (the PSPSDK's SceUtilitySavedataSFOParam title,
// savedataTitle and detail, which dlg_psp.c copies them into).
#define US_DLG_HOST_TITLE_BYTES    128u
#define US_DLG_HOST_SUBTITLE_BYTES 128u
#define US_DLG_HOST_DETAIL_BYTES   1024u

// The starts whose utility thread priorities are kept (us_dlg_host_seen_t priority), from the first since the reset.
#define US_DLG_HOST_STARTS_KEPT 16u

// The priorities one start gave the utility's threads (dlg_port.h us_dlg_port_priorities_t's, as dlg.c chose them).
typedef struct us_dlg_host_priorities_t {
    int32_t graphics;
    int32_t access;
    int32_t font;
    int32_t sound;
} us_dlg_host_priorities_t;

// What the last start was given.
typedef struct us_dlg_host_seen_t {
    uint32_t starts;                                            // starts since the last reset
    us_dlg_host_priorities_t priority[US_DLG_HOST_STARTS_KEPT]; // the first US_DLG_HOST_STARTS_KEPT starts' priorities
    uint32_t updates;                                           // frames the shown utility ran
    uint32_t volatile_held;                    // starts and frames that found volatile memory held (system.md
                                               // section 2: the utility needs it)
    int32_t language;                          // the language it was started with
    bool cross_confirms;                       // the confirm button it was started with
    char title[US_DLG_HOST_TITLE_BYTES];       // the request's title ("": it has none, as a load's must not)
    char subtitle[US_DLG_HOST_SUBTITLE_BYTES]; // a save mode's subtitle as the utility's field holds it ("": a load)
    char detail[US_DLG_HOST_DETAIL_BYTES];     // and its detail
} us_dlg_host_seen_t;

// Empties the card and puts every switch back: the player takes the focused slot, nothing fails.
void us_dlg_host_reset(void);

// Makes starts fail with `code` (negative) from now on; 0 makes them succeed.
void us_dlg_host_fail_start(int32_t code);

// Makes the next request end with the utility's result `raw` without touching the card; 0 clears it.
void us_dlg_host_result(int32_t raw);

// Makes each utility started from now on stay starting for `n` status polls (frames) before it shows: the PSP's utility
// starts up over frames (lane SAVEKICK: its first thread ran 2 to 5 frames after the start), so a test can keep a
// request running across frames it watches; 0, the reset's, shows it at the first poll.
void us_dlg_host_start_frames(uint32_t n);

// Sets the player's pick in the list dialogs.
void us_dlg_host_pick(int32_t pick);

// The record of the starts.
us_dlg_host_seen_t us_dlg_host_seen(void);

// The starts since the last reset (us_dlg_host_seen's count, without the record: a test's loop that asks every frame).
uint32_t us_dlg_host_starts(void);

#endif // US_DLG_HOST_H
