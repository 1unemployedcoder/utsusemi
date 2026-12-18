// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// save's requests (save.h; system.md section 1, ADR-0050, ADR-0051): each one a few runs of the savedata utility over
// frames, the generation counter and the two A/B pairs (INV-SYS-1) and the in-RAM last choice (the saves' names are
// save_slots.c's, when the system record is due save_due.c's). A pair's save writes the older of its two saves with the
// counter's next value, after reading the saves this session has not seen yet: the counter lives in the system record,
// and a card write the system record has not yet followed (a power loss in between) would otherwise hand out a
// generation a save on the card already has. A pair's load reads both saves and takes the valid one with the higher
// generation; each buffer is the other record's room for the second read. A game load runs its records' owners' checks,
// the prepare the session registered (its call stack's blocks read in, every key looked up: ruling LR-35) and only then
// their applies (INV-SYS-8). The system record names the newest game save (its `newest` section, save's own: ruling
// LR-56), as save knows it: a game save that completes names itself and makes the system record due at the next safe
// point, and a read that finds a newer valid save names that one. Continue reads the save it names, and when that one
// is missing, broken or of another generation (a save written over it whose system record never followed), reads every
// game save and takes the valid one with the highest generation (INV-SYS-1). The system record's save at a safe point
// writes while the session plays on (system.md section 1): its record is the owners' state as it starts, so it takes
// what is due then, a change made while it writes is due again, and one that fails gives back what it took. Its start
// is spread so that no frame of the reading carries more than one part of it: the owners write the record on the safe
// point's frame, the next frame seals it and starts the utility.

#include <stddef.h>

#include "base/us_assert.h"
#include "diag/diag.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "save/save_int.h"
#include "sys/sys.h"

// The save directories (system.md section 1): the game name, then the saves' own names (save_slots.c).
#define GAME_NAME "USEM00001"

_Static_assert(US_FORMATS_SAVE_GAME_MAX_SIZE == US_FORMATS_SAVE_SYSTEM_MAX_SIZE,
               "each record buffer is the other record's room for a pair's second read");
// The room a read is given: either record's buffer (asserted the same size).
#define RECORD_ROOM US_FORMATS_SAVE_GAME_MAX_SIZE
_Static_assert(US_SAVE_ICON_W * US_SAVE_ICON_H * 4u <= US_BUDGET_UI_THUMB_BYTES,
               "a snapshot's 8888 pixels fit its room");

// What one save of a pair is known to hold this session.
typedef struct slot_t {
    bool known; // read or written this session
    bool valid; // a record whose frame passed: `gen` is its generation
    uint32_t gen;
    us_err_t err; // the last read's error (US_OK when valid)
    us_save_frame_t frame;
} slot_t;

// The steps of a request, in order; each runs the utility once, or is skipped.
typedef enum step_t {
    STEP_PROBE_A = 0, // a pair's save: read save A of the pair, unless known
    STEP_PROBE_B = 1, // and save B
    STEP_WRITE = 2,   // write the record (a pair's older save, or the slot the player picks)
    STEP_READ_A = 3,  // a load: read save A (a manual load: the slot the player picks)
    STEP_READ_B = 4,  // a pair's load: read save B
    STEP_NAMED = 5,   // Continue: read the newest game save the system record names
    STEP_SCAN = 6,    // Continue: read the next game save (QA, QB, then the manual slots)
    STEP_PREPARE = 7, // a game load whose sections passed their checks: the prepare, once per frame
    STEP_SLOTS = 8,   // the slot scan: read the next manual slot
    STEP_ICON = 9,    // a slot's ICON0: read the slot
    STEP_DONE = 10,
} step_t;

typedef struct state_t {
    uint8_t *record[2];  // the game and the system record's buffers, each the other's second room
    uint8_t *last;       // the last choice's record
    uint32_t last_bytes; // its length; 0: none
    uint32_t counter;    // the highest generation known (system.md section 1)
    slot_t pair[2][2];   // [US_SAVE_GAME] QA, QB; [US_SAVE_SYSTEM] SYSA, SYSB
    // the running request
    bool running;
    bool dlg;  // a utility run is going on
    bool hold; // the safe point's save on its start frame: its record's seal waits for a later frame
    // a background run's start (us_save_still): this update's word, a run due waiting in it, updates waited, starts
    bool still;
    bool urged;
    bool deferred;
    uint32_t waited;
    us_save_starts_t starts;
    us_save_op_t op;
    us_save_meta_t meta;
    uint32_t slot;         // a manual slot's request: the slot; the scan: the slot it reads next
    us_dma_buf_t icon_buf; // US_SAVE_SLOT_ICON: the caller's device buffer
    step_t step;
    uint32_t bytes;  // a save: the record's length
    uint32_t target; // a pair's save: which save it writes
    us_save_outcome_t out;
    // a game load's record between its checks and its applies, and the prepare it waits for
    us_save_prepare_t prepare;
    void *prepare_ctx;
    us_save_sections_t held;
    us_save_frame_t held_frame;
    // Continue's scan: the save it reads next (0 QA, 1 QB, 2 ... the manual slots), the newest valid one so far
    uint32_t scan;
    uint8_t *best; // its buffer (the other record buffer takes the next read); NULL: none yet
    us_save_frame_t best_frame;
    char best_name[US_DLG_NAME_BYTES];
    us_err_t scan_err; // of the saves read so far none valid: the first of REVISION, CORRUPT, FAILED, NO_DATA
} state_t;

static state_t s;

static us_save_record_t record_of(us_save_op_t op) {
    return op == US_SAVE_SYSTEM_LOAD || op == US_SAVE_SYSTEM_SAVE ? US_SAVE_SYSTEM : US_SAVE_GAME;
}

static bool is_save(us_save_op_t op) {
    return op == US_SAVE_SYSTEM_SAVE || op == US_SAVE_QUICK_SAVE || op == US_SAVE_MANUAL_SAVE;
}

static bool is_manual(us_save_op_t op) {
    return op == US_SAVE_MANUAL_SAVE || op == US_SAVE_MANUAL_LOAD;
}

// The buffer of the record that is not `rec`: a pair's second room.
static uint8_t *other_buffer(us_save_record_t rec) {
    return s.record[rec == US_SAVE_GAME ? US_SAVE_SYSTEM : US_SAVE_GAME];
}

static void copy_name(char out[US_DLG_NAME_BYTES], const char *name) {
    uint32_t i = 0;
    for (; i + 1u < US_DLG_NAME_BYTES && name[i] != '\0'; i++) {
        out[i] = name[i];
    }
    out[i] = '\0';
}

us_err_t us_save_init(us_mem_arena_t *arena) {
    s = (state_t){.running = false, .prepare = NULL};
    void *game = NULL;
    void *system = NULL;
    void *last = NULL;
    void *icon = NULL;
    us_err_t err = us_mem_arena_take(arena, US_FORMATS_SAVE_GAME_MAX_SIZE, 4u, &game);
    if (err == US_OK) {
        err = us_mem_arena_take(arena, US_FORMATS_SAVE_SYSTEM_MAX_SIZE, 4u, &system);
    }
    if (err == US_OK) {
        err = us_mem_arena_take(arena, US_BUDGET_SAVE_LAST_CHOICE_BYTES, 4u, &last);
    }
    if (err == US_OK) {
        err = us_mem_arena_take(arena, US_SAVE_ICON_BYTES, 4u, &icon);
    }
    if (err != US_OK) {
        return err;
    }
    s.record[US_SAVE_GAME] = game;
    s.record[US_SAVE_SYSTEM] = system;
    s.last = last;
    us_save_record_reset();
    us_save_due_reset();
    us_save_newest_register();
    us_save_slots_register();
    us_save_icon_init(icon);
    return US_OK;
}

// Starts one utility run of the running request.
static void run(us_dlg_mode_t mode, const char *name, uint8_t *data, uint32_t bytes) {
    US_ASSERT(mode == US_DLG_AUTOSAVE || mode == US_DLG_AUTOLOAD); // no dialog of the system's
    const bool save = mode == US_DLG_AUTOSAVE;
    const bool icon_out = s.step == STEP_ICON;
    const us_dlg_save_t req = {
        .mode = mode,
        .game = GAME_NAME,
        .name = name,
        .data = data,
        .data_bytes = bytes,
        .title = save ? s.meta.title : NULL,
        .subtitle = save ? s.meta.subtitle : NULL,
        .detail = save ? s.meta.detail : NULL,
        .icon = save && s.meta.icon ? us_save_icon_seal() : NULL,
        .icon_bytes = save && s.meta.icon ? US_SAVE_ICON_BYTES : 0u,
        .icon_out = icon_out ? (uint8_t *)s.icon_buf.ptr : NULL,
        .icon_room = icon_out ? s.icon_buf.bytes : 0u,
        .background = s.meta.background, // the safe point's save: its reads of the pair too, the session plays on
    };
    us_diag_breadcrumb("save", save ? "write" : "read", NULL);
    us_dlg_save_start(&req);
    s.dlg = true;
}

// The pair save that is not the newer valid one: an invalid or unread one first, A on a tie.
static uint32_t older(const slot_t pair[2]) {
    if (!pair[0].valid) {
        return 0;
    }
    if (!pair[1].valid) {
        return 1;
    }
    return pair[1].gen < pair[0].gen ? 1u : 0u;
}

// A valid game save at scan index `k` of generation `gen` is known from a write or Continue's scan, which see the
// newest: it is the newest one when no newer is known, and then the system record is due (it names the newest).
static void learn(uint32_t k, uint32_t gen) {
    if (k < SCAN_SAVES && (us_save_newest_slot() == 0u || gen > us_save_newest_gen())) {
        us_save_newest_set(k + 1u, gen);
        us_save_due_game();
    }
}

// The same from a read of one save (a pair's, a manual load's), which does not see the others: it names a newer one
// than the newest known, never one when none is known.
static void improve(uint32_t k, uint32_t gen) {
    if (us_save_newest_slot() != 0u) {
        learn(k, gen);
    }
}

// Starts the write of the running save request: the counter's next generation, the header sealed, then the older
// save of the pair, or the slot the player picks.
static void start_write(us_save_record_t rec) {
    uint8_t *own = s.record[rec];
    s.out.generation = ++s.counter; // every card write takes the next value (system.md section 1)
    us_save_record_seal(rec, own, s.bytes, s.out.generation, rec == US_SAVE_GAME ? s.meta.play_ms : 0u);
    // the counter the system record keeps has moved: a game write leaves the system record behind it, a system write
    // carries the new value itself (and leaves it due again if it fails: us_save_update)
    if (rec == US_SAVE_GAME) {
        us_save_system_dirty();
    }
    if (is_manual(s.op)) {
        run(US_DLG_AUTOSAVE, us_save_slot_name(s.slot), own, s.bytes);
    } else {
        s.target = older(s.pair[rec]);
        run(US_DLG_AUTOSAVE, us_save_pair_name(rec, s.target), own, s.bytes);
    }
}

// Whether the request's next utility run may start now, counted by why (us_save_still, ruling LR-296): at once unless
// background; then on a still frame, urged, or after still_wait_frames updates of waiting (else marked waiting).
static bool start_due(void) {
    if (!s.meta.background) {
        return true;
    }
    if (!s.still && !s.urged && s.waited < US_BUDGET_SAVE_STILL_WAIT_FRAMES) {
        s.deferred = true;
        return false;
    }
    s.starts.still += s.still ? 1u : 0u;
    s.starts.urged += !s.still && s.urged ? 1u : 0u;
    s.starts.bound += !s.still && !s.urged ? 1u : 0u;
    s.waited = 0;
    return true;
}

// Reads save `k` of record `rec`'s pair unless known (then the next step); false when due but not to start (start_due).
static bool probe(us_save_record_t rec, uint32_t k) {
    if (s.pair[rec][k].known) {
        s.step = k == 0u ? STEP_PROBE_B : STEP_WRITE;
        return true;
    }
    if (!start_due()) {
        return false;
    }
    run(US_DLG_AUTOLOAD, us_save_pair_name(rec, k), other_buffer(rec), RECORD_ROOM);
    return true;
}

// Starts the request's next utility run when due (start_due), skipping steps it does not need; past the last, done.
static void advance(void) {
    const us_save_record_t rec = record_of(s.op);
    while (!s.dlg && s.step != STEP_DONE && s.step != STEP_PREPARE) {
        switch (s.step) {
        case STEP_PROBE_A:
        case STEP_PROBE_B:
            if (!probe(rec, s.step == STEP_PROBE_A ? 0u : 1u)) {
                return;
            }
            break;
        case STEP_WRITE:
            if (s.hold || !start_due()) {
                return; // the safe point's frame carries the record's writing alone (us_save_update); a still frame
            }
            start_write(rec);
            break;
        case STEP_READ_A:
            if (is_manual(s.op)) {
                run(US_DLG_AUTOLOAD, us_save_slot_name(s.slot), s.record[rec], RECORD_ROOM);
            } else {
                run(US_DLG_AUTOLOAD, us_save_pair_name(rec, 0), s.record[rec], RECORD_ROOM);
            }
            break;
        case STEP_READ_B:
            run(US_DLG_AUTOLOAD, us_save_pair_name(rec, 1), other_buffer(rec), RECORD_ROOM);
            break;
        case STEP_NAMED:
            run(US_DLG_AUTOLOAD, us_save_scan_name(us_save_newest_slot() - 1u), s.record[rec], RECORD_ROOM);
            break;
        case STEP_SCAN: // into the buffer that does not hold the newest save so far
            run(US_DLG_AUTOLOAD, us_save_scan_name(s.scan), s.best == s.record[rec] ? other_buffer(rec) : s.record[rec],
                RECORD_ROOM);
            break;
        case STEP_SLOTS:
        case STEP_ICON: // the record into the game record's buffer, which no request holds now
            run(US_DLG_AUTOLOAD, us_save_slot_name(s.slot), s.record[US_SAVE_GAME], RECORD_ROOM);
            break;
        case STEP_PREPARE:
        case STEP_DONE:
            break;
        }
    }
}

// Notes what the read of pair save `k` found in `buf`: known unless the utility failed (then nothing is known).
static void note(us_save_record_t rec, uint32_t k, const uint8_t *buf, const us_dlg_result_t *r) {
    us_save_frame_t f = {.bytes = 0, .gen = 0, .play_ms = 0};
    us_err_t err = r->err;
    if (err == US_OK) {
        err = us_save_record_check(rec, buf, r->data_bytes, &f);
    }
    s.pair[rec][k] =
        (slot_t){.known = err != US_E_SAVE_FAILED, .valid = err == US_OK, .gen = f.gen, .err = err, .frame = f};
    if (err == US_OK && f.gen > s.counter) {
        s.counter = f.gen; // a card write the system record has not followed yet
    }
    if (err == US_OK && rec == US_SAVE_GAME) {
        improve(k, f.gen);
    }
}

// Ends a load: `err` of the record whose header is `f`.
static void loaded(us_save_record_t rec, us_err_t err, const us_save_frame_t *f) {
    s.out.err = err;
    if (err != US_OK) {
        us_diag_log("save: load refused", err, (int32_t)rec);
        return;
    }
    s.out.generation = f->gen;
    s.out.play_ms = f->play_ms;
    if (f->gen > s.counter) {
        s.counter = f->gen;
    }
    if (rec == US_SAVE_GAME && s.op != US_SAVE_CHOICE_LOAD) {
        s.last_bytes = 0; // the last choice belongs to the session this load replaces
    }
}

// A game or system record whose frame passed (header `f`, in `buf`): every owner checks its section; a game record
// then waits for the prepare (STEP_PREPARE), the system record is applied at once.
static void begin_load(us_save_record_t rec, const uint8_t *buf, const us_save_frame_t *f) {
    us_err_t err = us_save_record_sections(rec, buf, f->bytes, &s.held);
    if (err == US_OK && rec == US_SAVE_GAME && s.prepare != NULL) {
        s.held_frame = *f;
        s.step = STEP_PREPARE;
        return;
    }
    if (err == US_OK) {
        us_save_record_apply(&s.held);
    }
    loaded(rec, err, f);
    s.step = STEP_DONE;
}

// The first of REVISION, CORRUPT, FAILED, NO_DATA of `a` and `b` (the error of a pair or a scan none of whose saves
// is valid).
static us_err_t first_err(us_err_t a, us_err_t b) {
    static const us_err_t ORDER[] = {US_E_SAVE_REVISION, US_E_SAVE_CORRUPT, US_E_SAVE_FAILED, US_E_SAVE_NO_DATA};
    for (uint32_t i = 0; i < sizeof ORDER / sizeof ORDER[0]; i++) {
        if (a == ORDER[i] || b == ORDER[i]) {
            return ORDER[i];
        }
    }
    return US_E_SAVE_NO_DATA;
}

// A pair's load, both saves read: the valid one with the higher generation (A on a tie), or the first of REVISION,
// CORRUPT, FAILED, NO_DATA the reads found.
static void pair_loaded(us_save_record_t rec) {
    const slot_t *pair = s.pair[rec];
    s.step = STEP_DONE;
    if (!pair[0].valid && !pair[1].valid) {
        s.out.err = first_err(pair[0].err, pair[1].err);
        return;
    }
    const uint32_t k = pair[0].valid && (!pair[1].valid || pair[1].gen <= pair[0].gen) ? 0u : 1u;
    const uint8_t *buf = k == 0u ? s.record[rec] : other_buffer(rec);
    copy_name(s.out.slot, us_save_pair_name(rec, k));
    begin_load(rec, buf, &pair[k].frame);
}

// Continue's read at the scan index ended with `r` into `buf`: the newest valid save kept, the next read's buffer the
// other one.
static void scanned(uint8_t *buf, const us_dlg_result_t *r) {
    us_save_frame_t f = {.bytes = 0, .gen = 0, .play_ms = 0};
    us_err_t err = r->err;
    if (err == US_OK) {
        err = us_save_record_check(US_SAVE_GAME, buf, r->data_bytes, &f);
    }
    if (s.scan < 2u) {
        note(US_SAVE_GAME, s.scan, buf, r); // what the pair holds, for the next quick save
    } else {
        us_save_slot_read(s.scan - 2u, err, f.gen, buf, f.bytes);
    }
    if (err == US_OK && f.gen > s.counter) {
        s.counter = f.gen;
    }
    if (err == US_OK) {
        learn(s.scan, f.gen); // the newest valid save names itself
    }
    if (err == US_OK && (s.best == NULL || f.gen > s.best_frame.gen)) {
        s.best = buf;
        s.best_frame = f;
        copy_name(s.best_name, us_save_scan_name(s.scan));
    } else if (err != US_OK && s.best == NULL) {
        s.scan_err = first_err(s.scan_err, err);
    }
    s.scan++;
    if (s.scan < SCAN_SAVES) {
        return;
    }
    s.step = STEP_DONE;
    if (s.best == NULL) {
        s.out.err = s.scan_err;
        return;
    }
    copy_name(s.out.slot, s.best_name);
    begin_load(US_SAVE_GAME, s.best, &s.best_frame);
}

// Continue's read of the save the system record names ended with `r` into `buf`: loaded when it is valid and of the
// generation named; else (missing, broken, or written over since: a crash between its write and the system record's)
// every game save is read (the scan).
static void named(uint8_t *buf, const us_dlg_result_t *r) {
    const uint32_t k = us_save_newest_slot() - 1u;
    us_save_frame_t f = {.bytes = 0, .gen = 0, .play_ms = 0};
    us_err_t err = r->err;
    if (err == US_OK) {
        err = us_save_record_check(US_SAVE_GAME, buf, r->data_bytes, &f);
    }
    if (k < 2u) {
        note(US_SAVE_GAME, k, buf, r); // what the pair holds, for the next quick save
    } else {
        us_save_slot_read(k - 2u, err, f.gen, buf, f.bytes);
    }
    if (err == US_OK && f.gen > s.counter) {
        s.counter = f.gen;
    }
    if (err == US_OK && f.gen == us_save_newest_gen()) {
        copy_name(s.out.slot, us_save_scan_name(k));
        s.step = STEP_DONE;
        begin_load(US_SAVE_GAME, buf, &f);
        return;
    }
    us_diag_log("save: Continue's save is not the one named", err, (int32_t)f.gen);
    us_save_newest_set(0, 0); // the scan names the newest again
    s.step = STEP_SCAN;
}

// A write ended with `r`.
static void written(us_save_record_t rec, const us_dlg_result_t *r) {
    copy_name(s.out.slot, r->name);
    s.out.err = r->err;
    if (!is_manual(s.op)) {
        // a failed write may have torn the save: it is the one to write next, the other is intact (INV-SYS-1)
        s.pair[rec][s.target] =
            (slot_t){.known = true,
                     .valid = r->err == US_OK,
                     .gen = s.out.generation,
                     .err = r->err,
                     .frame = {.bytes = s.bytes, .gen = s.out.generation, .play_ms = s.meta.play_ms}};
    }
    // a game save that completes is the newest, which the system record names from its next write, due now (system.md
    // section 1); a torn one the system record names makes Continue's read of it fall back to the scan. A system
    // save's schedule is settled where its request ends (us_save_update).
    if (r->err == US_OK && rec == US_SAVE_GAME) {
        learn(is_manual(s.op) ? us_save_scan_index(r->name) : s.target, s.out.generation);
    }
    if (is_manual(s.op)) { // the slot index names it; a failed write may have torn it
        us_save_slot_written(s.slot, r->err == US_OK ? s.out.generation : 0u);
        us_save_system_dirty();
    }
}

// The read of a manual slot (the scan's or the icon's, into the game record's buffer) ended with `r`: what the slot
// index learns of it, and the record's check.
static us_err_t slot_read_done(const us_dlg_result_t *r) {
    us_save_frame_t f = {.bytes = 0, .gen = 0, .play_ms = 0};
    us_err_t err = r->err;
    if (err == US_OK) {
        err = us_save_record_check(US_SAVE_GAME, s.record[US_SAVE_GAME], r->data_bytes, &f);
    }
    if (err == US_OK && f.gen > s.counter) {
        s.counter = f.gen; // a card write the system record has not followed yet
    }
    us_save_slot_read(s.slot, err, f.gen, s.record[US_SAVE_GAME], f.bytes);
    return err;
}

// The slot scan's read of its slot ended with `r`: the next slot, or the index known.
static void slot_scanned(const us_dlg_result_t *r) {
    (void)slot_read_done(r);
    s.slot++;
    if (s.slot < US_SAVE_SLOTS) {
        return;
    }
    us_save_slots_learnt();
    us_save_due_game(); // the system record keeps the index from its next save on
    s.step = STEP_DONE;
}

// The slot's read for its ICON0 ended with `r`: the icon, of the form this build writes, unpacked in the caller's
// buffer.
static void icon_read(const us_dlg_result_t *r) {
    (void)slot_read_done(r);
    s.out.err = r->err;
    if (r->err == US_OK && !us_save_icon_unpack(s.icon_buf.ptr, r->icon_bytes, s.icon_buf.bytes)) {
        s.out.err = US_E_SAVE_CORRUPT; // the bytes the utility says it read into the snapshot's buffer, logged
        us_diag_log("save: snapshot refused", s.out.err, (int32_t)r->icon_bytes);
    }
    if (s.out.err == US_OK) {
        us_sys_dma_to_device(&s.icon_buf, 0, s.icon_buf.bytes); // the GE samples it (C-MEM-2)
    }
    s.step = STEP_DONE;
}

// The utility run of the current step ended with `r`.
static void step_done(const us_dlg_result_t *r) {
    const us_save_record_t rec = record_of(s.op);
    uint8_t *own = s.record[rec];
    uint8_t *other = other_buffer(rec);
    s.dlg = false;
    s.out.raw = r->raw;
    if (r->err != US_OK && r->err != US_E_SAVE_NO_DATA) { // no save there is no failure (the scan's empty slots)
        us_diag_log("save: utility", r->err, r->raw);
    }
    switch (s.step) {
    case STEP_PROBE_A:
    case STEP_PROBE_B: {
        const uint32_t k = s.step == STEP_PROBE_A ? 0u : 1u;
        note(rec, k, other, r);
        s.step = k == 0u ? STEP_PROBE_B : STEP_WRITE;
        if (!s.pair[rec][k].known) {
            s.out.err = r->err; // a save the utility could not read is never written over blind
            s.step = STEP_DONE;
        }
        break;
    }
    case STEP_WRITE:
        written(rec, r);
        s.step = STEP_DONE;
        break;
    case STEP_READ_A:
        if (is_manual(s.op)) {
            copy_name(s.out.slot, r->name);
            us_save_frame_t f = {.bytes = 0, .gen = 0, .play_ms = 0};
            us_err_t err = r->err;
            if (err == US_OK) {
                err = us_save_record_check(rec, own, r->data_bytes, &f);
            }
            s.step = STEP_DONE;
            us_save_slot_read(s.slot, err, f.gen, own, f.bytes);
            if (err == US_OK) {
                improve(us_save_scan_index(r->name), f.gen);
                begin_load(rec, own, &f);
            } else {
                loaded(rec, err, &f);
            }
        } else {
            note(rec, 0, own, r);
            s.step = STEP_READ_B;
        }
        break;
    case STEP_READ_B:
        note(rec, 1, other, r);
        pair_loaded(rec);
        break;
    case STEP_NAMED:
        named(own, r);
        break;
    case STEP_SCAN:
        scanned(s.best == own ? other : own, r);
        break;
    case STEP_SLOTS:
        slot_scanned(r);
        break;
    case STEP_ICON:
        icon_read(r);
        break;
    case STEP_PREPARE:
    case STEP_DONE:
        break;
    }
}

// The held game record's prepare, once (a frame): false while it runs; done, the record applied or refused.
static bool prepared(void) {
    bool done = false;
    const us_err_t err = s.prepare(&s.held, &done, s.prepare_ctx);
    if (!done) {
        US_ASSERT(err == US_OK);
        return false;
    }
    if (err == US_OK) {
        us_save_record_apply(&s.held);
    } else {
        us_diag_log("save: prepare refused", err, 0); // the session's prepare: a key its blocks lack
    }
    loaded(US_SAVE_GAME, err, &s.held_frame);
    s.step = STEP_DONE;
    return true;
}

void us_save_register_prepare(us_save_prepare_t prepare, void *ctx) {
    US_ASSERT(prepare != NULL && s.prepare == NULL);
    s.prepare = prepare;
    s.prepare_ctx = ctx;
}

// A save op's metadata: its strings set, and the background only for the system record's save (only the safe point's
// save plays on: system.md section 1).
static void check_meta(us_save_op_t op, const us_save_meta_t *meta) {
    US_ASSERT(meta != NULL && meta->title != NULL && meta->subtitle != NULL && meta->detail != NULL);
    US_ASSERT(!meta->background || op == US_SAVE_SYSTEM_SAVE);
}

// The first step of load op `op` (not a save).
static step_t first_load_step(us_save_op_t op) {
    if (op == US_SAVE_CONTINUE) {
        return us_save_newest_slot() != 0u ? STEP_NAMED : STEP_SCAN;
    }
    return op == US_SAVE_SLOT_SCAN ? STEP_SLOTS : op == US_SAVE_SLOT_ICON ? STEP_ICON : STEP_READ_A;
}

// Starts `op` (us_save_start's), manual slot `slot` when it takes one (else 0).
static void start(us_save_op_t op, uint32_t slot, const us_save_meta_t *meta) {
    US_ASSERT(!s.running);
    US_ASSERT((uint32_t)op <= (uint32_t)US_SAVE_SLOT_ICON && slot < US_SAVE_SLOTS);
    s.slot = slot;
    if (is_save(op)) {
        check_meta(op, meta);
        s.meta = *meta;
        s.step = is_manual(op) ? STEP_WRITE : STEP_PROBE_A;
        if (record_of(op) == US_SAVE_GAME) { // the save's own time and info, its record's `slot` section
            us_save_slot_stamp_now(meta->info);
        }
    } else {
        US_ASSERT(meta == NULL);
        s.meta = (us_save_meta_t){.title = NULL}; // no strings, no icon, no info, not the background's
        s.step = first_load_step(op);
    }
    s.running = true;
    s.dlg = false;
    s.deferred = false;
    s.waited = 0;
    s.op = op;
    s.out = (us_save_outcome_t){.err = US_OK, .raw = 0, .generation = 0, .play_ms = 0, .slot = {0}};
    s.scan = 0;
    s.best = NULL;
    s.scan_err = US_E_SAVE_NO_DATA;
    if (op == US_SAVE_CHOICE_LOAD) { // in RAM: checked at once, then the prepare over frames
        us_save_frame_t f = {.bytes = 0, .gen = 0, .play_ms = 0};
        const us_err_t err =
            s.last_bytes == 0u ? US_E_SAVE_NO_DATA : us_save_record_check(US_SAVE_GAME, s.last, s.last_bytes, &f);
        s.step = STEP_DONE;
        if (err == US_OK) {
            begin_load(US_SAVE_GAME, s.last, &f);
        } else {
            loaded(US_SAVE_GAME, err, &f);
        }
    }
    if (op == US_SAVE_SYSTEM_SAVE) {
        us_save_due_take(); // its record holds what is due so far
    }
    if (is_save(op)) {
        const us_err_t err = us_save_record_build(record_of(op), s.record[record_of(op)], &s.bytes);
        if (err != US_OK) {
            us_diag_log("save: record does not fit", err, (int32_t)record_of(op));
            s.out.err = err;
            s.step = STEP_DONE;
        }
    }
    // the safe point's save plays on: its frame carries the record's writing alone; the seal and each utility run start
    // with a later frame's update, on a still frame (start_due: that update's word of us_save_still)
    s.hold = s.meta.background;
    s.still = false;
    s.urged = false;
    advance();
}

void us_save_start(us_save_op_t op, const us_save_meta_t *meta) {
    US_ASSERT(!is_manual(op) && op != US_SAVE_SLOT_ICON); // they take a slot
    start(op, 0, meta);
}

void us_save_start_slot(us_save_op_t op, uint32_t slot, const us_save_meta_t *meta) {
    US_ASSERT(is_manual(op));
    start(op, slot, meta);
}

void us_save_start_icon(uint32_t slot, const us_dma_buf_t *buf) {
    US_ASSERT(buf != NULL && buf->ptr != NULL && buf->bytes >= US_SAVE_ICON_W * US_SAVE_ICON_H * 4u);
    s.icon_buf = *buf;
    start(US_SAVE_SLOT_ICON, slot, NULL);
}

// us_save_update's frame of the running request.
static bool update(us_save_outcome_t *out) {
    if (s.hold) {
        s.hold = false; // the start frame's own update: nothing more on that frame
        return true;
    }
    if (!s.dlg && (s.step == STEP_PROBE_A || s.step == STEP_PROBE_B || s.step == STEP_WRITE)) {
        advance(); // a run that waited: the safe point's seal and start after its record's frame, a still frame
    }
    if (s.dlg) {
        us_dlg_result_t r = {.err = US_OK, .raw = 0, .data_bytes = 0, .name = {0}};
        if (us_dlg_update(&r)) {
            return true;
        }
        step_done(&r);
        advance();
    }
    if (s.dlg || s.deferred) {
        return true; // a run going on, or one due that waits for a still frame
    }
    if (s.step == STEP_PREPARE && !prepared()) {
        return true;
    }
    if (s.op == US_SAVE_SYSTEM_SAVE && s.out.err != US_OK) {
        // nothing of it reached the card for sure: what was due when it started is due again, and so is the counter
        // a write took (generation set) that no record followed; the next safe point retries (system.md section 4)
        us_save_due_give_back(s.out.generation != 0u);
    }
    *out = s.out;
    s.running = false;
    return false;
}

bool us_save_update(us_save_outcome_t *out) {
    US_ASSERT(s.running);
    const bool running = update(out);
    s.waited += s.deferred ? 1u : 0u; // the updates a background run due has waited for a still frame
    s.deferred = false;
    s.still = false; // the word holds for one update
    s.urged = false;
    return running;
}

void us_save_still(bool still, bool urged) {
    s.still = still;
    s.urged = urged;
}

us_save_starts_t us_save_starts(void) {
    return s.starts;
}

// Whether the running request, if any, is the system record's save, which leaves the session playing on and touches
// neither ICON0 nor the last choice (system.md section 1).
static bool idle_for_the_session(void) {
    return !s.running || s.op == US_SAVE_SYSTEM_SAVE;
}

uint8_t *us_save_icon_row(uint32_t y) {
    US_ASSERT(idle_for_the_session());
    return us_save_icon_pixels(y);
}

const uint8_t *us_save_icon_png(uint32_t *bytes) {
    US_ASSERT(idle_for_the_session());
    *bytes = US_SAVE_ICON_BYTES;
    return us_save_icon_seal();
}

us_err_t us_save_last_choice_take(uint64_t play_ms) {
    US_ASSERT(idle_for_the_session());
    s.last_bytes = 0;
    us_save_slot_stamp(NULL, NULL); // no slot's: no time, no info
    uint32_t bytes = 0;
    const us_err_t err = us_save_record_build(US_SAVE_GAME, s.last, &bytes);
    if (err != US_OK) {
        us_diag_log("save: last choice does not fit", err, 0);
        return err;
    }
    // in RAM, not a card write: the counter does not move
    us_save_record_seal(US_SAVE_GAME, s.last, bytes, s.counter, play_ms);
    s.last_bytes = bytes;
    return US_OK;
}

void us_save_last_choice_clear(void) {
    s.last_bytes = 0;
}
