// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// save's own sections of the system record (spec/formats.toml save.system): `newest`, the newest game save as save
// knows it (Continue's, ruling LR-56), and `slots`, the slot index (save.h; optional: a system record of a build before
// it has none and the index is then not known): what each manual slot holds as this build's reads and writes found it
// (empty, valid with its generation, unreadable), when this build wrote it (the local time) and the info its writer
// handed over, for the save screen; and the saves' names (the pairs', the manual slots', Continue's scan order). Main
// thread only.

#include <stddef.h>

#include "base/us_assert.h"
#include "diag/diag.h"
#include "save/save_int.h"
#include "sys/sys.h"

_Static_assert(US_SAVE_SLOTS <= 99u, "the manual slots are S01 .. S99 at most");

// The saves' own names in the game's save directory (system.md section 1).
static const char *const PAIR_NAMES[2][2] = {
    [US_SAVE_GAME] = {"QA", "QB"},
    [US_SAVE_SYSTEM] = {"SYSA", "SYSB"},
};

static struct {
    // the newest game save known: its scan index + 1 (0: none known) and its generation
    uint32_t newest_slot;
    uint32_t newest_gen;
    bool known; // the slot index: read from the system record, or learnt by the slot scan
    us_save_slot_t slot[US_SAVE_SLOTS];
    char names[US_SAVE_SLOTS][4]; // the manual slots' names: S01 ...
    us_save_slot_t stamp;         // the time and info of the game record being built (its `slot` section)
} s;

// The system record's `newest` section (spec/formats.toml save.system; save's own): slot u8 (scan index + 1, 0 none),
// pad u8[3], generation u32.
#define NEWEST_VERSION 1u

static void newest_write(us_serial_t *w, void *ctx) {
    (void)ctx;
    us_serial_put_u8(w, (uint8_t)s.newest_slot);
    for (uint32_t i = 0; i < 3u; i++) {
        us_serial_put_u8(w, 0u);
    }
    us_serial_put_u32(w, s.newest_gen);
}

static us_err_t newest_read(us_serial_t *r, bool apply, void *ctx) {
    (void)ctx;
    const uint32_t slot = us_serial_get_u8(r);
    uint32_t pad = 0;
    for (uint32_t i = 0; i < 3u; i++) {
        pad |= us_serial_get_u8(r);
    }
    const uint32_t gen = us_serial_get_u32(r);
    if (slot > SCAN_SAVES || pad != 0u || (slot == 0u) != (gen == 0u)) {
        return US_E_SAVE_CORRUPT;
    }
    if (apply) {
        s.newest_slot = slot;
        s.newest_gen = gen;
    }
    return US_OK;
}

void us_save_newest_register(void) {
    s.newest_slot = 0;
    s.newest_gen = 0;
    const us_save_section_t newest = {
        .name = "newest", .version = NEWEST_VERSION, .write = newest_write, .read = newest_read, .ctx = NULL};
    us_save_register(US_SAVE_SYSTEM, &newest);
}

uint32_t us_save_newest_slot(void) {
    return s.newest_slot;
}

uint32_t us_save_newest_gen(void) {
    return s.newest_gen;
}

void us_save_newest_set(uint32_t slot, uint32_t gen) {
    US_ASSERT(slot <= SCAN_SAVES && (slot == 0u) == (gen == 0u));
    s.newest_slot = slot;
    s.newest_gen = gen;
}

// The system record's `slots` section (spec/formats.toml save.system; save's own, optional: a record of a build before
// it has none, and the index is then not known): known u8, pad u8[3]; when known, per slot: state u8, pad u8[3],
// generation u32, written (year u16, month, day, hour, minute, second, pad: u8 each), info u8[US_SAVE_SLOT_INFO_BYTES].
#define SLOTS_VERSION 1u

static void slots_write(us_serial_t *w, void *ctx) {
    (void)ctx;
    us_serial_put_u8(w, s.known ? 1u : 0u);
    for (uint32_t i = 0; i < 3u; i++) {
        us_serial_put_u8(w, 0u);
    }
    for (uint32_t k = 0; s.known && k < US_SAVE_SLOTS; k++) {
        const us_save_slot_t *e = &s.slot[k];
        us_serial_put_u8(w, (uint8_t)e->state);
        for (uint32_t i = 0; i < 3u; i++) {
            us_serial_put_u8(w, 0u);
        }
        us_serial_put_u32(w, e->gen);
        us_serial_put_u16(w, e->written.year);
        us_serial_put_u8(w, e->written.month);
        us_serial_put_u8(w, e->written.day);
        us_serial_put_u8(w, e->written.hour);
        us_serial_put_u8(w, e->written.minute);
        us_serial_put_u8(w, e->written.second);
        us_serial_put_u8(w, 0u);
        for (uint32_t i = 0; i < US_SAVE_SLOT_INFO_BYTES; i++) {
            us_serial_put_u8(w, e->info[i]);
        }
    }
}

// Whether `d` is a date the slot index may hold: all zero (unknown), or every field in its range.
static bool date_valid(const us_save_date_t *d) {
    const bool zero =
        d->year == 0u && d->month == 0u && d->day == 0u && d->hour == 0u && d->minute == 0u && d->second == 0u;
    return d->pad == 0u && (zero || (d->month >= 1u && d->month <= 12u && d->day >= 1u && d->day <= 31u &&
                                     d->hour < 24u && d->minute < 60u && d->second < 60u));
}

// Reads one slot's entry into *e; false when it is not one the index writes.
static bool slot_read(us_serial_t *r, us_save_slot_t *e) {
    const uint32_t state = us_serial_get_u8(r);
    uint32_t pad = 0;
    for (uint32_t i = 0; i < 3u; i++) {
        pad |= us_serial_get_u8(r);
    }
    e->state = (us_save_slot_state_t)state;
    e->gen = us_serial_get_u32(r);
    e->written.year = us_serial_get_u16(r);
    e->written.month = us_serial_get_u8(r);
    e->written.day = us_serial_get_u8(r);
    e->written.hour = us_serial_get_u8(r);
    e->written.minute = us_serial_get_u8(r);
    e->written.second = us_serial_get_u8(r);
    e->written.pad = us_serial_get_u8(r);
    for (uint32_t i = 0; i < US_SAVE_SLOT_INFO_BYTES; i++) {
        e->info[i] = us_serial_get_u8(r);
    }
    return state <= (uint32_t)US_SAVE_SLOT_UNREADABLE && pad == 0u &&
           (state == (uint32_t)US_SAVE_SLOT_VALID) == (e->gen != 0u) && date_valid(&e->written);
}

static us_err_t slots_read(us_serial_t *r, bool apply, void *ctx) {
    (void)ctx;
    if (us_save_read_version() == 0u) { // a record of a build before the index: not known
        if (apply) {
            s.known = false;
        }
        return US_OK;
    }
    const uint32_t known = us_serial_get_u8(r);
    uint32_t pad = 0;
    for (uint32_t i = 0; i < 3u; i++) {
        pad |= us_serial_get_u8(r);
    }
    if (known > 1u || pad != 0u) {
        return US_E_SAVE_CORRUPT;
    }
    for (uint32_t k = 0; known == 1u && k < US_SAVE_SLOTS; k++) {
        us_save_slot_t e;
        if (!slot_read(r, &e)) {
            return US_E_SAVE_CORRUPT;
        }
        if (apply) {
            s.slot[k] = e;
        }
    }
    if (apply) {
        s.known = known == 1u;
    }
    return US_OK;
}

// The game record's `slot` section (spec/formats.toml save.game; save's own, optional: a record of a build before it
// has none, and a read of its slot then learns no time): written (year u16, month, day, hour, minute, second, pad: u8
// each), info u8[US_SAVE_SLOT_INFO_BYTES]: the save's own time and info, so a read of the slot (the scan, a load, a
// snapshot) gives them back whatever the system record's index holds (the owner's pass of 2026-12-18: a slot listed
// with no date).
#define SLOT_VERSION 1u
#define SLOT_BYTES   (8u + US_SAVE_SLOT_INFO_BYTES)

static void put_date(us_serial_t *w, const us_save_date_t *d) {
    us_serial_put_u16(w, d->year);
    us_serial_put_u8(w, d->month);
    us_serial_put_u8(w, d->day);
    us_serial_put_u8(w, d->hour);
    us_serial_put_u8(w, d->minute);
    us_serial_put_u8(w, d->second);
    us_serial_put_u8(w, 0u);
}

static void get_date(us_serial_t *r, us_save_date_t *d) {
    d->year = us_serial_get_u16(r);
    d->month = us_serial_get_u8(r);
    d->day = us_serial_get_u8(r);
    d->hour = us_serial_get_u8(r);
    d->minute = us_serial_get_u8(r);
    d->second = us_serial_get_u8(r);
    d->pad = us_serial_get_u8(r);
}

static void stamp_write(us_serial_t *w, void *ctx) {
    (void)ctx;
    put_date(w, &s.stamp.written);
    for (uint32_t i = 0; i < US_SAVE_SLOT_INFO_BYTES; i++) {
        us_serial_put_u8(w, s.stamp.info[i]);
    }
}

// Reads the `slot` section's bytes from `r` into *e; false when they are not what this build writes.
static bool stamp_parse(us_serial_t *r, us_save_slot_t *e) {
    get_date(r, &e->written);
    for (uint32_t i = 0; i < US_SAVE_SLOT_INFO_BYTES; i++) {
        e->info[i] = us_serial_get_u8(r);
    }
    return us_serial_status(r) == US_OK && r->pos == r->size && date_valid(&e->written);
}

static us_err_t stamp_read(us_serial_t *r, bool apply, void *ctx) {
    (void)ctx;
    (void)apply; // a load's slot is told by the read that found the record (us_save_slot_found)
    us_save_slot_t e;
    return us_save_read_version() == 0u || stamp_parse(r, &e) ? US_OK : US_E_SAVE_CORRUPT;
}

void us_save_slot_stamp_now(const uint8_t info[US_SAVE_SLOT_INFO_BYTES]) {
    us_sys_date_t now;
    const bool told = us_sys_local_time(&now);
    const us_save_date_t when = {.year = now.year,
                                 .month = now.month,
                                 .day = now.day,
                                 .hour = now.hour,
                                 .minute = now.minute,
                                 .second = now.second};
    if (!told) {
        us_diag_log("save: no local time", US_E_SAVE_FAILED, 0); // the slot is listed with no date
    }
    us_save_slot_stamp(told ? &when : NULL, info);
}

void us_save_slot_stamp(const us_save_date_t *when, const uint8_t info[US_SAVE_SLOT_INFO_BYTES]) {
    s.stamp.written = when != NULL ? *when : (us_save_date_t){.year = 0};
    for (uint32_t i = 0; i < US_SAVE_SLOT_INFO_BYTES; i++) {
        s.stamp.info[i] = info != NULL ? info[i] : 0u;
    }
}

// The `slot` section of the `bytes`-byte game record at `buf` whose frame passed (us_save_record_check): its time and
// info into *out (state and generation untouched); false, *out untouched, for a record without one (a build's before
// it) or with one this build does not write.
static bool record_slot(const uint8_t *buf, uint32_t bytes, us_save_slot_t *out) {
    us_serial_t r;
    uint16_t version = 0;
    if (!us_save_record_find(buf, bytes, "slot", &r, &version) || version != SLOT_VERSION || r.size != SLOT_BYTES) {
        return false;
    }
    us_save_slot_t e = *out;
    if (!stamp_parse(&r, &e)) {
        return false;
    }
    *out = e;
    return true;
}

void us_save_slots_register(void) {
    s.known = false;
    s.stamp = (us_save_slot_t){.state = US_SAVE_SLOT_EMPTY};
    for (uint32_t k = 0; k < US_SAVE_SLOTS; k++) {
        s.slot[k] = (us_save_slot_t){.state = US_SAVE_SLOT_EMPTY};
        const uint32_t n = k + 1u;
        s.names[k][0] = 'S';
        s.names[k][1] = (char)('0' + n / 10u);
        s.names[k][2] = (char)('0' + n % 10u);
        s.names[k][3] = '\0';
    }
    const us_save_section_t slots = {
        .name = "slots", .version = SLOTS_VERSION, .optional = true, .write = slots_write, .read = slots_read};
    us_save_register(US_SAVE_SYSTEM, &slots);
    const us_save_section_t stamp = {
        .name = "slot", .version = SLOT_VERSION, .optional = true, .write = stamp_write, .read = stamp_read};
    us_save_register(US_SAVE_GAME, &stamp);
}

// What a read of manual slot `k` found (its error `err`, the record's generation `gen` and its own time and info `rec`
// when valid): the slot index follows it, the time and the info the record carries, else those of the save it names
// when the generation is the one it had.
static void slot_found(uint32_t k, us_err_t err, uint32_t gen, const us_save_slot_t *rec) {
    US_ASSERT(k < US_SAVE_SLOTS);
    us_save_slot_t *e = &s.slot[k];
    if (err == US_OK) {
        if (e->state != US_SAVE_SLOT_VALID || e->gen != gen) {
            *e = (us_save_slot_t){.state = US_SAVE_SLOT_VALID, .gen = gen};
        }
        if (rec != NULL) {
            e->written = rec->written;
            for (uint32_t i = 0; i < US_SAVE_SLOT_INFO_BYTES; i++) {
                e->info[i] = rec->info[i];
            }
        }
    } else if (err == US_E_SAVE_NO_DATA) {
        *e = (us_save_slot_t){.state = US_SAVE_SLOT_EMPTY};
    } else {
        *e = (us_save_slot_t){.state = US_SAVE_SLOT_UNREADABLE}; // never written over blind
    }
}

void us_save_slot_read(uint32_t k, us_err_t err, uint32_t gen, const uint8_t *buf, uint32_t bytes) {
    us_save_slot_t rec = {.state = US_SAVE_SLOT_VALID, .gen = gen};
    const bool carried = err == US_OK && record_slot(buf, bytes, &rec);
    slot_found(k, err, gen, carried ? &rec : NULL);
}

void us_save_slot_written(uint32_t k, uint32_t gen) {
    US_ASSERT(k < US_SAVE_SLOTS);
    us_save_slot_t *e = &s.slot[k];
    *e = (us_save_slot_t){.state = gen != 0u ? US_SAVE_SLOT_VALID : US_SAVE_SLOT_UNREADABLE, .gen = gen};
    if (gen != 0u) { // the time and the info its record carries
        e->written = s.stamp.written;
        for (uint32_t i = 0; i < US_SAVE_SLOT_INFO_BYTES; i++) {
            e->info[i] = s.stamp.info[i];
        }
    }
}

void us_save_slots_learnt(void) {
    s.known = true;
}

bool us_save_slots_known(void) {
    return s.known;
}

const us_save_slot_t *us_save_slot(uint32_t slot) {
    static const us_save_slot_t EMPTY = {.state = US_SAVE_SLOT_EMPTY};
    US_ASSERT(slot < US_SAVE_SLOTS);
    return s.known ? &s.slot[slot] : &EMPTY;
}

// ---- the saves' names ----------------------------------------------------------------------------------------

const char *us_save_pair_name(us_save_record_t rec, uint32_t k) {
    US_ASSERT((rec == US_SAVE_GAME || rec == US_SAVE_SYSTEM) && k < 2u);
    return PAIR_NAMES[rec][k];
}

const char *us_save_slot_name(uint32_t k) {
    US_ASSERT(k < US_SAVE_SLOTS);
    return s.names[k];
}

const char *us_save_scan_name(uint32_t k) {
    US_ASSERT(k < SCAN_SAVES);
    return k < 2u ? PAIR_NAMES[US_SAVE_GAME][k] : s.names[k - 2u];
}

uint32_t us_save_scan_index(const char *name) {
    uint32_t k = 0;
    while (k < SCAN_SAVES) {
        const char *n = us_save_scan_name(k);
        uint32_t i = 0;
        while (n[i] != '\0' && n[i] == name[i]) {
            i++;
        }
        if (n[i] == '\0' && name[i] == '\0') {
            break;
        }
        k++;
    }
    return k;
}
