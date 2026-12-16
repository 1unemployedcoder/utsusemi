// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The save module's host-test harness (C-TEST-1), shared by test_save.c and test_save_check.c: synthetic section
// owners (a key the package must hold, a run of values, counts of their writes, checks and applies), a package of
// keys a revision change replaces, a boot over a fresh arena that keeps or empties dlg's in-memory card, a request
// driven to its end over frames, and the card's records read and planted through dlg itself (a torn write, a
// record of another version). Synthetic data only.

#ifndef US_TEST_SAVE_H
#define US_TEST_SAVE_H

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include "base/base.h"
#include "base/us_serial.h"
#include "dlg/dlg.h"
#include "dlg/host/dlg_host.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "mem/mem.h"
#include "save/save.h"
#include "sys/host/sys_host.h"
#include "us_test.h"
#include "us_test_dlg.h"

#define OWNER_VALUES 64u
#define PACKAGE_KEYS 8u

// A section owner standing in for vm, scene, text, play, ui: its state is a key (a site key's stand-in, which the
// package must hold) and `count` values.
typedef struct owner_t {
    const char *name;
    uint64_t key;
    uint32_t count;
    uint32_t pad_bytes;  // filler its write appends: bytes its read leaves, or a record past its room
    uint32_t over_bytes; // extra bytes its read takes (past its section's end)
    uint32_t writes;     // calls of its write
    uint32_t checks;     // calls of its read with apply false
    uint32_t applies;    // calls of its read with apply true
    uint32_t value[OWNER_VALUES];
    uint16_t version;
    uint16_t oldest;       // the oldest layout its read takes (0: only `version`)
    uint16_t read_version; // the layout its last read was told it reads (us_save_read_version)
    bool fail_apply;       // its apply fails although its check passed (a broken owner)
    bool optional;         // registered optional: a record without it is read all the same
    uint32_t empty_reads;  // reads of it that got no bytes (a record without it)
} owner_t;

static struct {
    uint64_t package[PACKAGE_KEYS]; // the keys the current package holds
    uint8_t arena[US_BUDGET_SAVE_BYTES];
    us_mem_arena_t mem;
    uint8_t card[US_FORMATS_SAVE_GAME_MAX_SIZE]; // a record read off the card
    uint32_t card_bytes;
    uint32_t frames; // frames the last request took
} s_ts;

static inline bool ts_package_has(uint64_t key) {
    for (uint32_t i = 0; i < PACKAGE_KEYS; i++) {
        if (s_ts.package[i] == key) {
            return true;
        }
    }
    return false;
}

static inline void ts_owner_write(us_serial_t *w, void *ctx) {
    owner_t *o = ctx;
    o->writes++;
    us_serial_put_u64(w, o->key);
    us_serial_put_u32(w, o->count);
    for (uint32_t i = 0; i < o->count; i++) {
        us_serial_put_u32(w, o->value[i]);
    }
    for (uint32_t i = 0; i < o->pad_bytes; i++) {
        us_serial_put_u8(w, 0xA5u);
    }
}

static inline us_err_t ts_owner_read(us_serial_t *r, bool apply, void *ctx) {
    owner_t *o = ctx;
    o->read_version = us_save_read_version();
    if (r->size == 0u) { // an optional section the record lacks: nothing to read
        o->empty_reads++;
        return us_save_read_version() == 0u ? US_OK : US_E_SAVE_CORRUPT;
    }
    if (apply) {
        o->applies++;
        if (o->fail_apply) {
            return US_E_SAVE_CORRUPT;
        }
    } else {
        o->checks++;
    }
    const uint64_t key = us_serial_get_u64(r);
    if (!ts_package_has(key)) {
        return US_E_SAVE_REVISION; // a key this package does not have (ADR-0017)
    }
    const uint32_t count = us_serial_get_u32(r);
    if (count > OWNER_VALUES) {
        return US_E_SAVE_CORRUPT;
    }
    for (uint32_t i = 0; i < count; i++) {
        const uint32_t v = us_serial_get_u32(r);
        if (apply) {
            o->value[i] = v;
        }
    }
    for (uint32_t i = 0; i < o->over_bytes; i++) {
        (void)us_serial_get_u8(r);
    }
    if (apply) {
        o->key = key;
        o->count = count;
    }
    return US_OK;
}

// An owner named `name` holding `count` values derived from `seed`, and its key in the package.
static inline owner_t ts_owner(const char *name, uint32_t count, uint32_t seed) {
    owner_t o = {.name = name, .version = 1, .key = 0x1000u + seed, .count = count};
    for (uint32_t i = 0; i < count; i++) {
        o.value[i] = seed * 7919u + i * 104729u;
    }
    return o;
}

static inline void ts_register(us_save_record_t record, owner_t *o) {
    const us_save_section_t sec = {.name = o->name,
                                   .version = o->version,
                                   .oldest = o->oldest,
                                   .optional = o->optional,
                                   .write = ts_owner_write,
                                   .read = ts_owner_read,
                                   .ctx = o};
    us_save_register(record, &sec);
}

static inline void ts_counts_zero(owner_t *o) {
    o->writes = 0;
    o->checks = 0;
    o->applies = 0;
}

// A boot: save over a fresh arena, no section registered; the card emptied when `fresh_card`, else kept (a reboot);
// the package holds the keys 0x1000 + 0 .. PACKAGE_KEYS - 1.
static inline void ts_boot(bool fresh_card) {
    us_sys_host_reset();
    if (fresh_card) {
        us_dlg_host_reset();
    }
    for (uint32_t i = 0; i < PACKAGE_KEYS; i++) {
        s_ts.package[i] = 0x1000u + i;
    }
    us_mem_arena_init(&s_ts.mem, s_ts.arena, sizeof s_ts.arena);
    US_TEST_CHECK(us_save_init(&s_ts.mem) == US_OK);
    us_dlg_init();                                     // the system's settings, as the boot reads them
    US_TEST_CHECK(us_mem_arena_left(&s_ts.mem) == 0u); // save takes exactly its manifest budget
}

static const us_save_meta_t TS_META = {
    .title = "A title", .subtitle = "A scene", .detail = "A comment", .play_ms = 0, .icon = false};

// Runs `op` to its end (a save op with TS_META, `play_ms` and `background`: the safe point's save of the system record,
// which plays on); the frames it took in s_ts.frames.
static inline us_save_outcome_t ts_run_as(us_save_op_t op, uint64_t play_ms, bool background) {
    us_save_meta_t meta = TS_META;
    meta.play_ms = play_ms;
    meta.background = background;
    const bool save = op == US_SAVE_SYSTEM_SAVE || op == US_SAVE_QUICK_SAVE || op == US_SAVE_MANUAL_SAVE;
    us_save_start(op, save ? &meta : NULL);
    us_save_outcome_t out = {.err = US_E_ASSERT};
    s_ts.frames = 1;
    us_save_still(background, false); // a background run starts on a still frame: the test's frames show nothing
    while (us_save_update(&out) && s_ts.frames < 1000u) {
        s_ts.frames++;
        us_save_still(background, false);
    }
    return out;
}

// Runs `op` (US_SAVE_MANUAL_SAVE or US_SAVE_MANUAL_LOAD) of manual slot `slot` to its end, a save with TS_META,
// `play_ms` and `info` (NULL: none); the frames it took in s_ts.frames.
static inline us_save_outcome_t ts_run_slot(us_save_op_t op, uint32_t slot, uint64_t play_ms, const uint8_t *info) {
    us_save_meta_t meta = TS_META;
    meta.play_ms = play_ms;
    meta.info = info;
    us_save_start_slot(op, slot, op == US_SAVE_MANUAL_SAVE ? &meta : NULL);
    us_save_outcome_t out = {.err = US_E_ASSERT};
    s_ts.frames = 1;
    while (us_save_update(&out) && s_ts.frames < 1000u) {
        s_ts.frames++;
    }
    return out;
}

// Runs `op` to its end as a request the player waits for (ts_run_as).
static inline us_save_outcome_t ts_run(us_save_op_t op, uint64_t play_ms) {
    return ts_run_as(op, play_ms, false);
}

// Runs one dlg request of the test's own (no save request running).
static inline us_dlg_result_t ts_dlg(us_dlg_mode_t mode, const char *name, uint8_t *data, uint32_t bytes) {
    const us_dlg_save_t req = {.mode = mode,
                               .game = "USEM00001",
                               .name = name,
                               .data = data,
                               .data_bytes = bytes,
                               .title = "t",
                               .subtitle = "s",
                               .detail = "d"};
    us_dlg_result_t r = {.err = US_E_ASSERT};
    us_dlg_save_start(&req);
    for (uint32_t n = 0; us_dlg_update(&r) && n < 1000u; n++) {
    }
    return r;
}

// Reads save `name` off the card into s_ts.card.
static inline bool ts_card_get(const char *name) {
    const us_dlg_result_t r = ts_dlg(US_DLG_AUTOLOAD, name, s_ts.card, sizeof s_ts.card);
    s_ts.card_bytes = r.data_bytes;
    return r.err == US_OK;
}

// Writes the first `bytes` bytes of s_ts.card to the card as save `name` (none: a read before it failed).
static inline bool ts_card_put(const char *name, uint32_t bytes) {
    return bytes != 0u && ts_dlg(US_DLG_AUTOSAVE, name, s_ts.card, bytes).err == US_OK;
}

static inline uint32_t ts_le32(const uint8_t *p) {
    return (uint32_t)p[0] | (uint32_t)p[1] << 8u | (uint32_t)p[2] << 16u | (uint32_t)p[3] << 24u;
}

static inline void ts_put_le32(uint8_t *p, uint32_t v) {
    for (uint32_t i = 0; i < 4u; i++) {
        p[i] = (uint8_t)(v >> (8u * i));
    }
}

// Recomputes the CRC32 of the `bytes`-byte record in s_ts.card (spec/formats.toml save.*: of the record after the
// CRC field, which is at byte 8), as a build that wrote these bytes would have.
static inline void ts_card_reseal(uint32_t bytes) {
    ts_put_le32(s_ts.card + 8, us_base_crc32(0, s_ts.card + 12, bytes - 12u));
}

// The generation in a record's header (after its size, in both records).
static inline uint32_t ts_card_gen(void) {
    return ts_le32(s_ts.card + 16u);
}

#endif // US_TEST_SAVE_H
