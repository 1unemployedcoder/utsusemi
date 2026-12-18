// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The save module's internal interface between its files: the requests over the utility and the generations
// (save.c), the record's frame and its sections (save_record.c), ICON0 (save_icon.c), the saves' names and save's
// own sections of the system record (save_slots.c), and the system record's schedule (save_due.c). Not a public header:
// only save's own files include it.

#ifndef US_SAVE_INT_H
#define US_SAVE_INT_H

#include "gen/us_budget.h"
#include "save/save.h"

// The record frame's format version (the header's `version`): the layout of the header and of the section frames.
// Another value is a record this build cannot read (INV-SYS-8).
#define US_SAVE_FRAME_VERSION 1u

// The bytes of ICON0's PNG (spec/modules.toml runtime.save.params.icon0_bytes, the size Stage 0 saved).
#define US_SAVE_ICON_BYTES US_BUDGET_SAVE_ICON0_BYTES

// Forgets every registered section. Boot (us_save_init).
void us_save_record_reset(void);

// Writes the sections of `record` into `buf` (its room, spec/formats.toml save.<record>.max_size) after a header left
// for us_save_record_seal; their bytes and the header's in `*bytes`. Errors: US_E_SAVE_FAILED when they do not fit.
US_MUST_CHECK us_err_t us_save_record_build(us_save_record_t record, uint8_t *buf, uint32_t *bytes);

// Writes the header of the `bytes`-byte record in `buf` (built by us_save_record_build): generation `gen`, the game
// record's play time `play_ms`, the CRC32 over what follows the CRC field.
void us_save_record_seal(us_save_record_t record, uint8_t *buf, uint32_t bytes, uint32_t gen, uint64_t play_ms);

// What a record's header says.
typedef struct us_save_frame_t {
    uint32_t bytes;   // the record's length: the game record's size field, the system record's delivered bytes
    uint32_t gen;     // its generation
    uint64_t play_ms; // the game record's play time; 0 for the system record
} us_save_frame_t;

// Checks the frame of the `bytes` bytes at `buf` the utility delivered: magic (US_E_SAVE_CORRUPT), format version
// (US_E_SAVE_REVISION), size and CRC32 (US_E_SAVE_CORRUPT), flags (US_E_SAVE_REVISION); `*out` is the header's on
// US_OK, zero otherwise.
US_MUST_CHECK us_err_t us_save_record_check(us_save_record_t record, const uint8_t *buf, uint32_t bytes,
                                            us_save_frame_t *out);

// A record being loaded: its bytes, and where each registered section's payload lies (registration order).
struct us_save_sections_t {
    const uint8_t *buf;
    us_save_record_t record;
    uint32_t at[US_SAVE_SECTIONS_MAX];
    uint32_t len[US_SAVE_SECTIONS_MAX];
    uint16_t version[US_SAVE_SECTIONS_MAX]; // each section's layout version as the record holds it
};

// Checks the sections of a record whose frame us_save_record_check passed into *out: every section frame first (an
// unknown id, a registered section missing, another layout version: US_E_SAVE_REVISION; frames that do not tile the
// record or an id twice: US_E_SAVE_CORRUPT), then every owner's check in registration order. Nothing is applied.
US_MUST_CHECK us_err_t us_save_record_sections(us_save_record_t record, const uint8_t *buf, uint32_t bytes,
                                               us_save_sections_t *out);

// Finds section `name` of the `bytes`-byte game record at `buf` whose frame passed (us_save_record_check) by its id,
// walking the section frames only (no owner reads it): a reader over its bytes in *r and the layout version the record
// holds in *version; false when it holds none or its frames do not tile it.
bool us_save_record_find(const uint8_t *buf, uint32_t bytes, const char *name, us_serial_t *r, uint16_t *version);

// Lets every owner apply its section of a record us_save_record_sections passed (and the prepare, for a game
// record): cannot fail on bytes that passed (asserted).
void us_save_record_apply(const us_save_sections_t *s);

// Writes ICON0's fixed PNG frame into `buf` (US_SAVE_ICON_BYTES), rows black. Boot (us_save_init).
void us_save_icon_init(uint8_t *buf);

// Seals ICON0 (the zlib and PNG checksums over the rows as filled) and returns its bytes.
const uint8_t *us_save_icon_seal(void);

// Row `y` of ICON0 (us_save_icon_row, without its request check).
uint8_t *us_save_icon_pixels(uint32_t y);

// The saves Continue may read: QA, QB and the manual slots (scan indices 0 ... SCAN_SAVES - 1).
#define SCAN_SAVES (2u + US_SAVE_SLOTS)

// ---- save's own sections of the system record (save_slots.c) ----

// Forgets the newest game save (none known) and registers its system record section `newest`. Boot (us_save_init).
void us_save_newest_register(void);

// The newest game save known: its place in Continue's scan + 1 (0: none known).
uint32_t us_save_newest_slot(void);

// Its generation (0: none known).
uint32_t us_save_newest_gen(void);

// Names the newest game save: `slot` its place in Continue's scan + 1 (0: none, with `gen` 0), `gen` its generation.
void us_save_newest_set(uint32_t slot, uint32_t gen);

// Forgets the index (not known, every slot empty) and registers its system record section, and the game record's own
// `slot` section (the time and the info of the save, which a read of the slot gives the index back). Boot
// (us_save_init).
void us_save_slots_register(void);

// The time and the info the game record about to be built carries in its `slot` section: the last choice's none
// (`when` and `info` NULL: zeros).
void us_save_slot_stamp(const us_save_date_t *when, const uint8_t info[US_SAVE_SLOT_INFO_BYTES]);

// The same for a save: the local time now (all zero when the clock cannot tell, logged) and its writer's `info` (NULL:
// zeros).
void us_save_slot_stamp_now(const uint8_t info[US_SAVE_SLOT_INFO_BYTES]);

// What a read of manual slot `k` found: `err` US_OK (a valid record of generation `gen`, the `bytes` at `buf`, whose
// `slot` section gives its time and info when it has one), US_E_SAVE_NO_DATA (none), any other (a save there that did
// not pass: never written over blind). A valid slot of the generation the index had keeps its time and info unless the
// record carries them.
void us_save_slot_read(uint32_t k, us_err_t err, uint32_t gen, const uint8_t *buf, uint32_t bytes);

// Manual slot `k` was written: generation `gen` (0: the write failed, the slot may be torn: unreadable), the time and
// the info its record carries (us_save_slot_stamp).
void us_save_slot_written(uint32_t k, uint32_t gen);

// The slot scan has read every slot: the index is known.
void us_save_slots_learnt(void);

// ---- the saves' names (save_slots.c) ----

// The name of save `k` (0 A, 1 B) of record `rec`'s pair: QA, QB; SYSA, SYSB.
const char *us_save_pair_name(us_save_record_t rec, uint32_t k);

// The name of manual slot `k` (below US_SAVE_SLOTS, asserted): S01 ...
const char *us_save_slot_name(uint32_t k);

// The name of the game save Continue reads at scan index `k` (below SCAN_SAVES, asserted: the system record's slot is
// checked as it is read): QA, QB, then the manual slots.
const char *us_save_scan_name(uint32_t k);

// The scan index of game save `name`, SCAN_SAVES when it is none.
uint32_t us_save_scan_index(const char *name);

// ---- the system record's schedule (save_due.c) ----

// Nothing due. Boot (us_save_init).
void us_save_due_reset(void);

// A game save completed, or a newer one was found: the system record names the newest, so it is due.
void us_save_due_game(void);

// A system save's record about to be written holds everything due so far: the schedule starts clean, and what changes
// while it writes is due again (the session plays on: system.md section 1).
void us_save_due_take(void);

// That save failed: what it took is due again, and so is the counter when a write took a generation (`wrote`) that no
// record followed; the next safe point retries (system.md section 4).
void us_save_due_give_back(bool wrote);

// Checks that the `bytes` bytes at `buf` are an ICON0 of the form this build writes (its frame, every row's filter
// byte, both checksums) and unpacks its pixels in place into US_SAVE_ICON_W x US_SAVE_ICON_H 8888 pixels, opaque, rows
// of US_SAVE_ICON_W (`room` holds them, asserted); false, `buf` untouched, when it is not of that form.
bool us_save_icon_unpack(uint8_t *buf, uint32_t bytes, uint32_t room);

#endif // US_SAVE_INT_H
