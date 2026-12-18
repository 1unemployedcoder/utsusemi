// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The save records (system.md section 1; ADR-0050, ADR-0051, ADR-0017, ADR-0075; spec/formats.toml save.*): save
// frames, checksums and stores the game record ([save.game]: manual slots, quick saves, the in-RAM "back to the last
// choice") and the system record ([save.system]) through the savedata utility's automatic modes (dlg: no dialog of
// the system's), and knows nothing of what the records hold. It keeps the slot index (the system record's `slots`):
// what each manual slot holds, when it was written and the info its writer handed over, for the save screen. Each
// section is written and read by the module that owns it through the base writer (base/us_serial.h), registered here at
// boot under its name in spec/formats.toml; a record stores each section under a stable id (its name's hash) with its
// owner's layout version, so a load finds the sections by id, refuses a record or a section this build cannot read
// before any section is read (INV-SYS-8), and checks every section before it applies any. Generations (INV-SYS-1):
// every card write takes the next value of one counter, quick saves and system data alternate between two saves (QA/QB,
// SYSA/SYSB), and a load takes the valid one with the higher generation. ICON0 is a stored-deflate PNG the caller's
// scaler fills row by row. Main thread only.

#ifndef US_SAVE_H
#define US_SAVE_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "base/us_serial.h"
#include "dlg/dlg.h"
#include "mem/mem.h"

// The most sections one record holds: spec/formats.toml [save.game] lists eight besides its header (its `text` is
// written by no owner: seven registered), [save.system] five.
#define US_SAVE_SECTIONS_MAX 7u

// The manual slots, S01 ... (spec/modules.toml runtime.save.params.slots: the copy's save screen's 8 pages of 8).
#define US_SAVE_SLOTS US_BUDGET_SAVE_SLOTS
// The bytes of a slot's info: what the slot's writer hands save to keep in the slot index (us_save_meta_t info),
// opaque to save.
#define US_SAVE_SLOT_INFO_BYTES 32u

// ICON0's size in pixels (system.md section 1: the size Stage 0 saved on the PSP); its rows are RGB, 3 bytes a pixel.
#define US_SAVE_ICON_W 144u
// ICON0's height in pixels (as US_SAVE_ICON_W).
#define US_SAVE_ICON_H 80u

// The two records (spec/formats.toml save.game, save.system).
typedef enum us_save_record_t {
    US_SAVE_GAME = 0,   // the reading session: manual slots, quick saves, the last choice
    US_SAVE_SYSTEM = 1, // flags, seen registry, configuration: loaded at boot
} us_save_record_t;

// An owner writes its section: everything it stores, through `w` (bounded by the record's room; running out of it
// fails the save with US_E_SAVE_FAILED, us_serial.h). `ctx` is the registration's.
typedef void (*us_save_write_t)(us_serial_t *w, void *ctx);

// An owner reads its section from `r` (exactly the bytes its write stored). Called twice per load: first with
// `apply` false, to read and check every value without changing any state (a key this package does not have:
// US_E_SAVE_REVISION; a value out of its range: US_E_SAVE_CORRUPT); then, once every section of the record has
// passed, with `apply` true, to restore it, which cannot fail on bytes that passed (a failure is a failed US_ASSERT).
// Returns US_OK or the error.
typedef us_err_t (*us_save_read_t)(us_serial_t *r, bool apply, void *ctx);

// One section's registration.
typedef struct us_save_section_t {
    const char *name;      // its name in spec/formats.toml save.<record>.sections ("position"): its stable id
    uint16_t version;      // its layout version: a record holding another is refused (US_E_SAVE_REVISION)
    uint16_t oldest;       // the oldest layout its read takes too (a migration; 0 or `version`: none older), at most
                           // `version`: a record holding one from `oldest` to `version` is read, its owner told which
                           // (us_save_read_version)
    bool optional;         // a record without it (a build's before the section existed) is read all the same: its read
                           // then gets no bytes and us_save_read_version() 0; false: such a record is refused
                           // (US_E_SAVE_REVISION)
    us_save_write_t write; // not NULL
    us_save_read_t read;   // not NULL
    void *ctx;             // handed to both
} us_save_section_t;

// The sections of a game record being loaded, between its owners' check and their apply (us_save_prepare_t).
typedef struct us_save_sections_t us_save_sections_t;

// A game record's load prepare (system.md section 1, ruling LR-35): the work its owners' keys need before they can be
// looked up and that spans frames (the session's: the record's call stack read into the script arena over the running
// session's blocks, every key of its sections looked up in them). Called once per us_save_update after every section
// passed its check, until it sets *done; `sections` finds each section's bytes (us_save_section). Done with US_OK,
// every section is applied; done with an error (US_E_SAVE_REVISION: a key the blocks lack; US_E_PACK_ASSET), the load
// is refused with it and nothing is applied, the prepare having undone what it changed (the running session goes
// on). `ctx` is its registration's.
typedef us_err_t (*us_save_prepare_t)(const us_save_sections_t *sections, bool *done, void *ctx);

// What a request does (system.md section 1).
typedef enum us_save_op_t {
    US_SAVE_SYSTEM_LOAD = 0, // boot: the newer valid of SYSA/SYSB; none on the card is US_E_SAVE_NO_DATA (first boot)
    US_SAVE_SYSTEM_SAVE = 1, // the system record into the older of SYSA/SYSB
    US_SAVE_QUICK_SAVE = 2,  // the game record into the older of QA/QB, no dialog
    US_SAVE_QUICK_LOAD = 3,  // the newer valid of QA/QB, no dialog
    US_SAVE_MANUAL_SAVE = 4, // the game record into manual slot S01 ... (us_save_start_slot), no dialog; the slot
                             // index then names it (its generation, the time, the info of the request's metadata)
    US_SAVE_MANUAL_LOAD = 5, // manual slot S01 ... (us_save_start_slot), no dialog
    US_SAVE_CONTINUE = 6,    // the newest game record (the higher generation, INV-SYS-1) of QA, QB and the manual
                             // slots, no dialog: the title's Continue (ui.md section 2)
    US_SAVE_CHOICE_LOAD = 7, // the in-RAM last choice (us_save_last_choice_take), no dialog
    // the slot index of a system record that holds none (a build's before the save screen, or no system record:
    // us_save_slots_known false): every manual slot read, no dialog, each found as empty, valid (its generation; the
    // time and the info unknown) or unreadable; the index is then known
    US_SAVE_SLOT_SCAN = 8,
    US_SAVE_SLOT_ICON = 9, // manual slot S01 ...'s ICON0 read, no dialog, into the caller's buffer (us_save_start_icon)
} us_save_op_t;

// When a slot was written: the system's local time at its save (all zero: unknown).
typedef struct us_save_date_t {
    uint16_t year;
    uint8_t month;  // 1 ... 12
    uint8_t day;    // 1 ... 31
    uint8_t hour;   // 0 ... 23
    uint8_t minute; // 0 ... 59
    uint8_t second; // 0 ... 59
    uint8_t pad;
} us_save_date_t;

// What a manual slot holds as the slot index knows it.
typedef enum us_save_slot_state_t {
    US_SAVE_SLOT_EMPTY = 0,      // no save
    US_SAVE_SLOT_VALID = 1,      // a record whose frame passed: its generation
    US_SAVE_SLOT_UNREADABLE = 2, // a save whose record did not pass (broken, another format, a failed write or read)
} us_save_slot_state_t;

// A manual slot in the slot index.
typedef struct us_save_slot_t {
    us_save_slot_state_t state;
    uint32_t gen;                          // a valid slot's generation; 0 otherwise
    us_save_date_t written;                // when this build wrote it (all zero: unknown, found by a read)
    uint8_t info[US_SAVE_SLOT_INFO_BYTES]; // the info its writer handed over (all zero: unknown)
} us_save_slot_t;

// A save request's slot metadata (system.md section 1). The strings and the icon stay untouched by the caller until
// the outcome (the utility reads them while it runs).
typedef struct us_save_meta_t {
    const char *title;    // the title the system shows (the game's)
    const char *subtitle; // the save's own title (the scene's name)
    const char *detail;   // comment, in-game date, play time
    uint64_t play_ms;     // a game record: the play time its header keeps; ignored for the system record
    bool icon;            // ICON0 from the rows us_save_icon_row gave out; false: no icon
    // a manual slot's save: US_SAVE_SLOT_INFO_BYTES the slot index keeps for it (us_save_slot) once it is written;
    // NULL: none (zeros); ignored for the other saves
    const uint8_t *info;
    // the system record's save at a safe point, which plays on (system.md section 1): every utility run of the request
    // in the session's idle time (dlg.h us_dlg_save_t background); only US_SAVE_SYSTEM_SAVE (asserted). False: a
    // request the player waits for (a dialog, or the clocks held), at the utility's Stage 0 priorities
    bool background;
} us_save_meta_t;

// How a request ended.
typedef struct us_save_outcome_t {
    // US_OK; US_E_SAVE_CANCELLED (the player backed out of a list); US_E_SAVE_NO_DATA (no such save); US_E_SAVE_CORRUPT
    // (a record that fails its frame: magic, size, CRC32; or a section that does not parse); US_E_SAVE_REVISION (a
    // record of another format version, a section of another layout version or a section this build lacks or does not
    // know, or a key this package does not have: INV-SYS-8); US_E_SAVE_FAILED (the utility failed; the record did not
    // fit its room). Of a pair's two loads none valid: the first of REVISION, CORRUPT, FAILED, NO_DATA that occurred.
    us_err_t err;
    int32_t raw;                  // the utility's raw result of the request's last run (logged next to err)
    uint32_t generation;          // the record's generation: the one written, or the loaded one's
    uint64_t play_ms;             // a game load: the record's play time
    char slot[US_DLG_NAME_BYTES]; // the save written or read (QB, SYSA, the slot the player chose); "" if none
} us_save_outcome_t;

// Takes save's buffers from `arena` (save's, spec/modules.toml runtime.save.ram_bytes: a game and a system record,
// the last choice, ICON0), forgets every registration, and starts with no generation known and no last choice. Errors:
// us_mem_arena_take's (US_E_MEM_SEALED, US_E_MEM_BUDGET); save is then unusable. Boot, main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_save_init(us_mem_arena_t *arena);

// Registers an owner's section of `record`, at boot before the first request: its name not empty and not already
// registered in that record, both functions set, at most US_SAVE_SECTIONS_MAX per record (all asserted). Sections are
// written, checked and applied in the order they were registered. Main.
US_THREADS(main)
void us_save_register(us_save_record_t record, const us_save_section_t *section);

// The layout version of the section being read: valid only inside an owner's read (us_save_read_t), where it is the
// version the record holds, from the registration's `oldest` to its `version`. Main.
US_THREADS(main)
uint16_t us_save_read_version(void);

// Registers the game record's load prepare (us_save_prepare_t; at most one, asserted), at boot before the first
// request: every game load then runs it between its owners' check and their apply. Main.
US_THREADS(main)
void us_save_register_prepare(us_save_prepare_t prepare, void *ctx);

// Finds section `name` of the record being loaded (the prepare's `sections`): a reader over its bytes in *r; false
// when the record holds none of that name (no such section is registered). Main.
US_THREADS(main)
bool us_save_section(const us_save_sections_t *sections, const char *name, us_serial_t *r);

// Starts `op` (none running, asserted; neither a slot's op, us_save_start_slot, nor US_SAVE_SLOT_ICON): a save op has
// its record written by the owners now (the state of this moment) and needs `meta` (strings set, asserted; `background`
// only for US_SAVE_SYSTEM_SAVE); a load op takes NULL. Every utility run of the request is a background one when `meta`
// says so (the safe point's save: dlg.h us_dlg_save_t background), else one the player waits for. The request then runs
// over frames through us_save_update: a game load reads its record, lets every owner check its section, runs the
// prepare (us_save_register_prepare) and only then lets every owner apply its section (INV-SYS-8). Main, at a frame
// boundary with the clocks held (system.md section 2), or, the system record's save, at a safe point of the reading
// (a MSG wait), which plays on while it writes (system.md section 1): its record is the state of that moment.
US_THREADS(main)
void us_save_start(us_save_op_t op, const us_save_meta_t *meta);

// Starts US_SAVE_MANUAL_SAVE or US_SAVE_MANUAL_LOAD of manual slot `slot` (below US_SAVE_SLOTS; asserted), as
// us_save_start does the other ops. Main.
US_THREADS(main)
void us_save_start_slot(us_save_op_t op, uint32_t slot, const us_save_meta_t *meta);

// Starts US_SAVE_SLOT_ICON: manual slot `slot`'s ICON0 read into device buffer `buf` (room for US_SAVE_ICON_W x
// US_SAVE_ICON_H 8888 pixels, asserted; left untouched by the caller until the outcome). Ending with US_OK, `buf` holds
// ICON0's pixels, 0xAABBGGRR opaque, rows of US_SAVE_ICON_W, written back for the GE to sample (C-MEM-2);
// US_E_SAVE_CORRUPT: an icon not of the form this build writes; else the read's error. The slot index learns what the
// read found of the slot's record. Main.
US_THREADS(main)
void us_save_start_icon(uint32_t slot, const us_dma_buf_t *buf);

// Whether the slot index is known: read from the system record, or learnt by US_SAVE_SLOT_SCAN; false at boot until
// then. Main.
US_THREADS(main)
bool us_save_slots_known(void);

// Manual slot `slot` (below US_SAVE_SLOTS, asserted) as the slot index has it (empty while the index is not known).
// Main.
US_THREADS(main)
const us_save_slot_t *us_save_slot(uint32_t slot);

// Drives the running request one frame (it calls us_dlg_update: once a frame, after the frame's display list has
// completed and before the swap): true while it runs; false once it has ended, `*out` then holding the outcome. A load
// has applied every section of the record when it ends with US_OK, and none otherwise. Main.
US_THREADS(main)
bool us_save_update(us_save_outcome_t *out);

// This frame's word for the next utility run of a background request (the safe point's save; system.md section 1,
// ruling LR-296): `still`, the session's picture stays as drawn through the next
// spec/modules.toml runtime.save.params.still_horizon_frames vblanks (the utility's start-up costs main a frame a few
// frames after it starts, which a still screen does not show); `urged`, something waits for the request (the player's
// request or app's own behind it, the exit). Such a run starts only in an update with either word, or once it has
// waited runtime.save.params.still_wait_frames updates for one (each start counted by its reason: us_save_starts); a
// request the player waits for starts its runs at once. The word holds for the next us_save_update only. Main, before
// that update.
US_THREADS(main)
void us_save_still(bool still, bool urged);

// The utility runs of background requests started since us_save_init, by why they started then (us_save_still).
typedef struct us_save_starts_t {
    uint32_t still; // on a still frame
    uint32_t urged; // not still, something waiting for the request
    uint32_t bound; // neither, after still_wait_frames updates
} us_save_starts_t;

// The counts of us_save_starts_t. Main.
US_THREADS(main)
us_save_starts_t us_save_starts(void);

// Row `y` (below US_SAVE_ICON_H, asserted) of ICON0: US_SAVE_ICON_W pixels of 3 bytes (R, G, B) to fill, inside the
// PNG itself (no separate picture buffer). Not while a request other than the system record's save runs (asserted:
// that one carries no icon). Main.
US_THREADS(main)
uint8_t *us_save_icon_row(uint32_t y);

// ICON0 as its rows stand now, sealed (its checksums written): the PNG and, in *bytes, its length, for a request made
// through dlg directly (the Check 3 program's own save). Not while a request other than the system record's save runs
// (asserted). Main.
US_THREADS(main)
const uint8_t *us_save_icon_png(uint32_t *bytes);

// Takes the in-RAM "back to the last choice" record (system.md section 1): the owners write the game record now into
// save's own buffer, replacing the previous one, with play time `play_ms`. Not while a request other than the system
// record's save runs (asserted: the session plays on while that one writes, and its buffers are not the last choice's).
// Errors: US_E_SAVE_FAILED when the record does not fit (no last choice is then kept). Main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_save_last_choice_take(uint64_t play_ms);

// Forgets the last choice (a new session from the title, a CHOICE whose state play could not capture). A game load
// forgets it too; the request US_SAVE_CHOICE_LOAD loads the last choice (US_E_SAVE_NO_DATA when none is kept). Main.
US_THREADS(main)
void us_save_last_choice_clear(void);

// Notes that the system record's content changed (a configuration, a global flag, a seen bit): it is due once
// runtime.save.params.autosave_interval_min of reading has passed (us_save_system_due). Main.
US_THREADS(main)
void us_save_system_dirty(void);

// Counts `ms` of reading (the session playing, no menu) toward the dirty system record's next save. Main.
US_THREADS(main)
void us_save_note_reading(uint32_t ms);

// Whether the system record should be saved at this safe point (a MSG wait, system.md section 1): it is dirty (an
// owner said so, or a card write moved the generation counter it keeps) and runtime.save.params.autosave_interval_min
// of reading have passed, or the battery is low, or a manual save has completed since its last save. A system save
// takes what is due as it starts (its record holds it): what changes while it writes is due again; one that fails
// leaves due what was due before it, and the counter it moved. Main.
US_THREADS(main)
bool us_save_system_due(bool battery_low);

#endif // US_SAVE_H
