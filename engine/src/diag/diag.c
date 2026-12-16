// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// diag.h: the thread registry, the log rings, the counters, the breadcrumbs, the watchdog's logic and
// thread, the crash record and the session's end records. The crash record is composed by crash_*() into a
// buffer of diag's arena and appended in one write; nothing on that path calls the C library (C-THR-4), so
// the watchdog's thread and any thread on the fatal path can write it. An end record's line is composed on
// the main thread into a slot of a small queue and appended by the watchdog thread at its next wake, so the
// main thread never waits for the card (C-THR-3); main owns the count queued, the watchdog the count written.

#include "diag/diag.h"

#include <stddef.h>

#include "base/us_assert.h"
#include "gen/us_budget.h"
#include "io/io.h"

#define LINES  US_BUDGET_DIAG_CRASH_LOG_LINES
#define CRUMBS US_BUDGET_DIAG_BREADCRUMBS
// The end records' queue: lines, each a DMA buffer of END_BYTES (spec/modules.toml runtime.diag.params).
#define END_LINES US_BUDGET_DIAG_END_LINES
#define END_BYTES US_BUDGET_DIAG_END_LINE_BYTES
_Static_assert(END_BYTES % US_DMA_ALIGN == 0u, "an end line is whole DMA granules: each is appended in one write");
// The watchdog's times in microseconds (spec/modules.toml runtime.diag.params).
#define WD_PERIOD_US  (US_BUDGET_DIAG_WATCHDOG_PERIOD_MS * 1000u)
#define WD_GAP_US     ((uint64_t)US_BUDGET_DIAG_WATCHDOG_GAP_MS * 1000u)
#define WD_TIMEOUT_US ((uint64_t)US_BUDGET_DIAG_WATCHDOG_TIMEOUT_S * 1000000u)

// One log line.
typedef struct line_t {
    uint32_t frame;   // US_DIAG_FRAMES when it was logged
    us_err_t err;     // our code, US_OK for a notice
    int32_t raw;      // the firmware's raw code or a value
    const char *what; // a static string
} line_t;

// One thread's ring: written by that thread only; `written` runs free (the newest line is written - 1).
typedef struct ring_t {
    uint32_t written;
    line_t line[LINES];
} ring_t;

// One breadcrumb.
typedef struct crumb_t {
    const char *module;
    const char *stage;
    us_key_site_t site;
    bool has_site;
} crumb_t;

static const char *const THREAD_NAMES[US_DIAG_THREADS] = {"main", "loader", "audio", "wdog"};
static const char *const COUNTER_NAMES[US_DIAG_COUNTERS] = {"frames", "ops",       "vblank_misses",
                                                            "stalls", "underruns", "clip_misses"};

static struct {
    // Set by us_diag_init on the main thread before the other threads start, read by every thread.
    uint32_t ready;
    char path[US_IO_PATH_BYTES];
    us_dma_buf_t text;
    ring_t *rings;
    // The registry: main writes an entry, then publishes it.
    int32_t reg_id[US_DIAG_THREADS];
    us_sys_thread_t reg_thread[US_DIAG_THREADS];
    uint32_t reg_known[US_DIAG_THREADS]; // owner: main
    // The main thread's.
    uint32_t wd_progress;    // owner: main
    uint32_t crumbs_written; // owner: main
    crumb_t crumb[CRUMBS];
    // Each written by the thread diag.h names for it.
    uint32_t counter[US_DIAG_COUNTERS];
    // The watchdog's own: its thread writes them, us_diag_init sets them before it starts; the longest
    // stall is read by the crash record on any thread.
    uint32_t wd_seen;
    uint32_t wd_fired;
    uint64_t wd_last_us;
    uint64_t wd_stall_us;
    uint32_t wd_max_us;
    // Set once, by any thread: the same value from every writer, so no owner.
    uint32_t disarmed;
    uint32_t crashing;
    // The end records: the file and the slots set at boot; main writes a slot's text and length, then publishes its
    // count queued; the watchdog thread appends the slots below it, then publishes its count written, and says when it
    // has stopped (those two are its own: us_diag_init sets them before it starts).
    char end_path[US_IO_PATH_BYTES];
    us_dma_buf_t end_buf[END_LINES];
    uint32_t end_len[END_LINES];
    uint32_t end_queued; // owner: main
    uint32_t end_written;
    uint32_t wd_stopped;
} s;

// ---- boot and the registry -------------------------------------------------------------------------

us_err_t us_diag_init(us_mem_arena_t *arena, const char *crash_path) {
    s.ready = 0;
    void *rings = NULL;
    us_err_t err = us_mem_arena_take(arena, (uint32_t)(sizeof(ring_t) * US_DIAG_THREADS), 8u, &rings);
    if (err == US_OK) {
        err = us_mem_arena_take_dma(arena, US_BUDGET_DIAG_CRASH_RECORD_BYTES, &s.text);
    }
    for (uint32_t i = 0; i < END_LINES && err == US_OK; i++) {
        err = us_mem_arena_take_dma(arena, END_BYTES, &s.end_buf[i]);
    }
    if (err != US_OK) {
        return err;
    }
    s.rings = rings;
    uint32_t n = 0;
    while (n < US_IO_PATH_BYTES && crash_path[n] != '\0') {
        s.path[n] = crash_path[n];
        n++;
    }
    US_ASSERT(n < US_IO_PATH_BYTES);
    s.path[n] = '\0';
    for (uint32_t i = 0; i < US_DIAG_THREADS; i++) {
        s.rings[i].written = 0;
        for (uint32_t k = 0; k < LINES; k++) {
            s.rings[i].line[k] = (line_t){.frame = 0, .err = US_OK, .raw = 0, .what = NULL};
        }
        US_STORE_REL(&s.reg_known[i], 0u);
    }
    for (uint32_t c = 0; c < US_DIAG_COUNTERS; c++) {
        US_STORE_REL(&s.counter[c], 0u);
    }
    US_STORE_REL(&s.crumbs_written, 0u);
    US_STORE_REL(&s.wd_progress, 0u);
    s.wd_seen = 0;
    s.wd_fired = 0;
    s.wd_last_us = us_sys_time_us();
    s.wd_stall_us = 0;
    US_STORE_REL(&s.wd_max_us, 0u);
    s.disarmed = 0;
    s.crashing = 0;
    s.end_path[0] = '\0';
    US_STORE_REL(&s.end_queued, 0u);
    US_STORE_REL(&s.end_written, 0u);
    US_STORE_REL(&s.wd_stopped, 0u);
    s.ready = 1;
    us_diag_thread_add(US_DIAG_MAIN, us_sys_thread_self());
    return US_OK;
}

void us_diag_thread_add(us_diag_thread_t which, us_sys_thread_t thread) {
    US_ASSERT((uint32_t)which < US_DIAG_THREADS);
    s.reg_id[which] = thread.id;
    s.reg_thread[which] = thread;
    US_STORE_REL(&s.reg_known[which], 1u);
}

// The calling thread's registry slot, or -1.
static int32_t slot_of_caller(void) {
    const int32_t id = us_sys_thread_self().id;
    for (uint32_t i = 0; i < US_DIAG_THREADS; i++) {
        if (US_LOAD_ACQ(&s.reg_known[i]) != 0u && s.reg_id[i] == id) {
            return (int32_t)i;
        }
    }
    return -1;
}

// ---- the main thread's progress, logs, counters --------------------------------------------------------

void us_diag_heartbeat(void) {
    us_diag_count(US_DIAG_FRAMES, 1u);
    US_STORE_REL(&s.wd_progress, s.wd_progress + 1u);
}

void us_diag_breadcrumb(const char *module, const char *stage, const us_key_site_t *site) {
    const uint32_t n = s.crumbs_written;
    crumb_t *c = &s.crumb[n % CRUMBS];
    c->module = module;
    c->stage = stage;
    c->has_site = site != NULL;
    if (site != NULL) {
        c->site = *site;
    }
    US_STORE_REL(&s.crumbs_written, n + 1u);
    US_STORE_REL(&s.wd_progress, s.wd_progress + 1u);
}

void us_diag_log(const char *what, us_err_t err, int32_t raw) {
    const int32_t me = slot_of_caller();
    if (s.ready == 0u || me < 0) {
        return;
    }
    ring_t *r = &s.rings[me];
    const uint32_t n = r->written;
    line_t *l = &r->line[n % LINES];
    l->frame = US_LOAD_ACQ(&s.counter[US_DIAG_FRAMES]);
    l->err = err;
    l->raw = raw;
    l->what = what;
    US_STORE_REL(&r->written, n + 1u); // the line before its count (release)
}

void us_diag_count(us_diag_counter_t counter, uint32_t n) {
    US_ASSERT((uint32_t)counter < US_DIAG_COUNTERS);
    US_STORE_REL(&s.counter[counter], s.counter[counter] + n);
}

uint32_t us_diag_counter(us_diag_counter_t counter) {
    US_ASSERT((uint32_t)counter < US_DIAG_COUNTERS);
    return US_LOAD_ACQ(&s.counter[counter]);
}

uint32_t us_diag_stack_free(us_diag_thread_t which) {
    US_ASSERT((uint32_t)which < US_DIAG_THREADS);
    if (US_LOAD_ACQ(&s.reg_known[which]) == 0u) {
        return 0;
    }
    return us_sys_thread_stack_free(s.reg_thread[which]);
}

uint64_t us_diag_run_us(us_diag_thread_t which) {
    US_ASSERT((uint32_t)which < US_DIAG_THREADS);
    if (US_LOAD_ACQ(&s.reg_known[which]) == 0u) {
        return 0;
    }
    return us_sys_thread_run_us(s.reg_thread[which]);
}

// ---- the watchdog (ADR-0054, INV-SYS-5) ----------------------------------------------------------------

bool us_diag_wdog_tick(uint64_t now_us) {
    if (US_LOAD_ACQ(&s.disarmed) != 0u || s.wd_fired != 0u) {
        return false;
    }
    const uint32_t progress = US_LOAD_ACQ(&s.wd_progress);
    const uint64_t since = now_us - s.wd_last_us;
    s.wd_last_us = now_us;
    if (progress != s.wd_seen) {
        s.wd_seen = progress;
        s.wd_stall_us = 0;
        return false;
    }
    // the watchdog outranks every thread of the program and wakes every period: a much longer gap is a
    // suspend, or the firmware holding the program, and that time is not awake time (system.md section 7)
    if (since <= WD_GAP_US) {
        s.wd_stall_us += since;
    }
    if (s.wd_stall_us > US_LOAD_ACQ(&s.wd_max_us)) {
        US_STORE_REL(&s.wd_max_us, (uint32_t)(s.wd_stall_us < UINT32_MAX ? s.wd_stall_us : UINT32_MAX));
    }
    if (s.wd_stall_us >= WD_TIMEOUT_US) {
        s.wd_fired = 1;
        return true;
    }
    return false;
}

void us_diag_wdog_thread(void *arg) {
    (void)arg;
    while (US_LOAD_ACQ(&s.disarmed) == 0u) {
        us_sys_sleep_us(WD_PERIOD_US);
        (void)us_diag_end_flush();
        if (us_diag_wdog_tick(us_sys_time_us())) {
            us_diag_crash(US_E_WATCHDOG, NULL, 0);
            us_sys_exit();
        }
    }
    (void)us_diag_end_flush(); // a line queued before the disarm: a fatal error's
    US_STORE_REL(&s.wd_stopped, 1u);
}

void us_diag_wdog_disarm(void) {
    US_STORE_REL(&s.disarmed, 1u);
}

// ---- the crash record ----------------------------------------------------------------------------------

// The record's text as it is composed: characters past the buffer are dropped.
typedef struct text_t {
    char *p;
    uint32_t room;
    uint32_t len;
} text_t;

static void put_char(text_t *t, char c) {
    if (t->len < t->room) {
        t->p[t->len++] = c;
    }
}

static void put(text_t *t, const char *str) {
    const char *p = str != NULL ? str : "?";
    while (*p != '\0') {
        put_char(t, *p++);
    }
}

static void put_u32(text_t *t, uint32_t v) {
    char d[10];
    uint32_t n = 0;
    do {
        d[n++] = (char)('0' + (char)(v % 10u));
        v /= 10u;
    } while (v != 0u);
    while (n > 0u) {
        put_char(t, d[--n]);
    }
}

static void put_i32(text_t *t, int32_t v) {
    if (v < 0) {
        put_char(t, '-');
        put_u32(t, 0u - (uint32_t)v);
    } else {
        put_u32(t, (uint32_t)v);
    }
}

// `digits` hex digits of `v`, the most significant first.
static void put_hex(text_t *t, uint32_t v, uint32_t digits) {
    static const char HEX[] = "0123456789abcdef";
    for (uint32_t i = digits; i > 0u; i--) {
        put_char(t, HEX[(v >> (4u * (i - 1u))) & 0xFu]);
    }
}

static void put_u64(text_t *t, uint64_t v) {
    char d[20];
    uint32_t n = 0;
    do {
        d[n++] = (char)('0' + (char)(v % 10u));
        v /= 10u;
    } while (v != 0u);
    while (n > 0u) {
        put_char(t, d[--n]);
    }
}

// `v` in hex with as few digits as it needs (at least one).
static void put_hex_min(text_t *t, uint32_t v) {
    uint32_t digits = 1;
    while (digits < 8u && (v >> (4u * digits)) != 0u) {
        digits++;
    }
    put_hex(t, v, digits);
}

static void put_hex64(text_t *t, uint64_t v) {
    put_hex(t, (uint32_t)(v >> 32u), 8u);
    put_hex(t, (uint32_t)v, 8u);
}

// A site key as file:revision:src:kind, in hex (spec/formats.toml key.site).
static void put_site(text_t *t, const us_key_site_t *k) {
    put_hex(t, (uint32_t)(k->file >> 32u), 8u);
    put_hex(t, (uint32_t)k->file, 8u);
    put_char(t, ':');
    for (uint32_t i = 0; i < sizeof k->revision; i++) {
        put_hex(t, k->revision[i], 2u);
    }
    put_char(t, ':');
    put_hex(t, k->src, 8u);
    put_char(t, ':');
    put_hex(t, k->kind, 2u);
}

static void crash_head(text_t *t, us_err_t err, const char *file, uint32_t line) {
    put(t, "crash ");
    put(t, us_err_name(err));
    put_char(t, ' ');
    put_i32(t, (int32_t)err);
    put(t, "\nframe ");
    put_u32(t, us_diag_counter(US_DIAG_FRAMES));
    put_char(t, '\n');
    if (file != NULL) {
        put(t, "at ");
        put(t, file);
        put_char(t, ':');
        put_u32(t, line);
        put_char(t, '\n');
    }
}

// The breadcrumbs, newest first; the newest one with a site key gives the record's site.
static void crash_crumbs(text_t *t) {
    const uint32_t written = US_LOAD_ACQ(&s.crumbs_written);
    const uint32_t count = written < CRUMBS ? written : CRUMBS;
    const crumb_t *site = NULL;
    for (uint32_t i = 0; i < count && site == NULL; i++) {
        const crumb_t *c = &s.crumb[(written - 1u - i) % CRUMBS];
        site = c->has_site ? c : NULL;
    }
    put(t, "site ");
    if (site != NULL) {
        put_site(t, &site->site);
    } else {
        put(t, "none");
    }
    put_char(t, '\n');
    for (uint32_t i = 0; i < count; i++) {
        const crumb_t *c = &s.crumb[(written - 1u - i) % CRUMBS];
        put(t, "crumb ");
        put(t, c->module);
        put_char(t, ' ');
        put(t, c->stage);
        if (c->has_site) {
            put_char(t, ' ');
            put_site(t, &c->site);
        }
        put_char(t, '\n');
    }
}

static void crash_counts(text_t *t) {
    put(t, "count");
    for (uint32_t c = 0; c < US_DIAG_COUNTERS; c++) {
        put_char(t, ' ');
        put(t, COUNTER_NAMES[c]);
        put_char(t, ' ');
        put_u32(t, us_diag_counter((us_diag_counter_t)c));
    }
    put(t, "\nstack");
    for (uint32_t i = 0; i < US_DIAG_THREADS; i++) {
        if (US_LOAD_ACQ(&s.reg_known[i]) != 0u) {
            put_char(t, ' ');
            put(t, THREAD_NAMES[i]);
            put_char(t, ' ');
            put_u32(t, us_diag_stack_free((us_diag_thread_t)i));
        }
    }
    // the callbacks thread only counts, so it is in no registry slot: its mark comes from sys
    const us_sys_thread_t cb = us_sys_callbacks_thread();
    if (cb.id >= 0) {
        put(t, " cb ");
        put_u32(t, us_sys_thread_stack_free(cb));
    }
    put(t, "\nwdog max_stall_ms ");
    put_u32(t, US_LOAD_ACQ(&s.wd_max_us) / 1000u);
    put_char(t, '\n');
}

// Line `k` (counted from the first ever written) of ring `i`.
static const line_t *ring_line(uint32_t i, uint32_t k) {
    return &s.rings[i].line[k % LINES];
}

static void crash_line(text_t *t, uint32_t thread, const line_t *l) {
    put(t, "log ");
    put_u32(t, l->frame);
    put_char(t, ' ');
    put(t, THREAD_NAMES[thread]);
    put_char(t, ' ');
    put(t, l->what);
    put_char(t, ' ');
    put(t, us_err_name(l->err));
    put(t, " 0x");
    put_hex(t, (uint32_t)l->raw, 8u);
    put_char(t, '\n');
}

// The newest LINES lines over every ring, oldest first (by frame; a ring's own lines in their order).
static void crash_log(text_t *t) {
    uint32_t written[US_DIAG_THREADS];
    uint32_t take[US_DIAG_THREADS];
    for (uint32_t i = 0; i < US_DIAG_THREADS; i++) {
        written[i] = US_LOAD_ACQ(&s.rings[i].written);
        take[i] = 0;
    }
    // choose the newest lines: each step takes the ring whose next-newest line is the latest
    for (uint32_t n = 0; n < LINES; n++) {
        uint32_t best = US_DIAG_THREADS;
        for (uint32_t i = 0; i < US_DIAG_THREADS; i++) {
            const bool more = take[i] < written[i] && take[i] < LINES;
            if (more && (best == US_DIAG_THREADS || ring_line(i, written[i] - 1u - take[i])->frame >
                                                        ring_line(best, written[best] - 1u - take[best])->frame)) {
                best = i;
            }
        }
        if (best == US_DIAG_THREADS) {
            break;
        }
        take[best]++;
    }
    // print them oldest first: each step prints the ring whose oldest chosen line is the earliest
    for (;;) {
        uint32_t best = US_DIAG_THREADS;
        for (uint32_t i = 0; i < US_DIAG_THREADS; i++) {
            if (take[i] > 0u && (best == US_DIAG_THREADS || ring_line(i, written[i] - take[i])->frame <
                                                                ring_line(best, written[best] - take[best])->frame)) {
                best = i;
            }
        }
        if (best == US_DIAG_THREADS) {
            break;
        }
        crash_line(t, best, ring_line(best, written[best] - take[best]));
        take[best]--;
    }
}

// ---- the session's end record ----------------------------------------------------------------------------------

void us_diag_end_file(const char *path) {
    uint32_t n = 0;
    while (path != NULL && n < US_IO_PATH_BYTES && path[n] != '\0') {
        s.end_path[n] = path[n];
        n++;
    }
    US_ASSERT(n < US_IO_PATH_BYTES);
    s.end_path[n] = '\0';
}

// A field's start: the separator before every field but the first, its key and '='.
static void put_field(text_t *t, char sep, const char *key) {
    put_char(t, sep);
    put(t, key);
    put_char(t, '=');
}

// A site as its file and source offset (formats.toml key.site; the tools' <hash>:0x<offset>), or none.
static void put_where(text_t *t, const us_key_site_t *k) {
    if (k->kind == 0u) {
        put(t, "none");
        return;
    }
    put_hex64(t, k->file);
    put(t, ":0x");
    put_hex_min(t, k->src);
}

static void end_compose(text_t *t, const us_diag_end_t *e, char sep) {
    put(t, "end=");
    put(t, e->reason);
    put_field(t, sep, "error");
    put(t, us_err_name(e->err));
    put_field(t, sep, "raw");
    put(t, "0x");
    put_hex(t, (uint32_t)e->raw, 8u);
    put_field(t, sep, "session");
    put_u32(t, e->session);
    put_field(t, sep, "root");
    if (e->root == UINT32_MAX) {
        put(t, "load");
    } else {
        put_u32(t, e->root);
    }
    put_field(t, sep, "unit");
    if (e->unit == UINT32_MAX) { // no op ran
        put(t, "none");
        put_field(t, sep, "file");
        put(t, "none");
        put_field(t, sep, "word");
        put(t, "none");
    } else {
        put_u32(t, e->unit);
        put_field(t, sep, "file");
        put_hex64(t, e->file);
        put_field(t, sep, "word");
        put_u32(t, e->word);
    }
    put_field(t, sep, "site");
    put_where(t, &e->site);
    put_field(t, sep, "scene");
    put_where(t, &e->scene);
    put_field(t, sep, "scene_us");
    put_u64(t, e->scene_us);
    put_field(t, sep, "play_ms");
    put_u64(t, e->play_ms);
    put_field(t, sep, "suspends");
    put_u32(t, e->suspends);
    put_field(t, sep, "resumes");
    put_u32(t, e->resumes);
    put_char(t, '\n');
}

uint32_t us_diag_end_text(const us_diag_end_t *e, char sep, char *out, uint32_t bytes) {
    if (bytes == 0u) {
        return 0;
    }
    text_t t = {.p = out, .room = bytes - 1u, .len = 0};
    end_compose(&t, e, sep);
    out[t.len] = '\0';
    return t.len;
}

void us_diag_end(const us_diag_end_t *e) {
    const uint32_t queued = s.end_queued;
    if (s.ready == 0u || s.end_path[0] == '\0' || queued - US_LOAD_ACQ(&s.end_written) >= END_LINES) {
        return; // no end file, or the queue is full: the line is dropped
    }
    const uint32_t k = queued % END_LINES;
    text_t t = {.p = s.end_buf[k].ptr, .room = END_BYTES, .len = 0};
    end_compose(&t, e, ' ');
    s.end_len[k] = t.len;
    US_STORE_REL(&s.end_queued, queued + 1u); // the slot before its count (release)
}

bool us_diag_end_written(void) {
    if (s.ready == 0u || US_LOAD_ACQ(&s.end_written) == s.end_queued) {
        return true;
    }
    // no watchdog thread registered (none started), or it has stopped: nothing will write the rest
    return US_LOAD_ACQ(&s.reg_known[US_DIAG_WDOG]) == 0u || US_LOAD_ACQ(&s.wd_stopped) != 0u;
}

bool us_diag_end_flush(void) {
    if (s.ready == 0u) {
        return true;
    }
    const uint32_t queued = US_LOAD_ACQ(&s.end_queued);
    uint32_t written = s.end_written;
    while (written != queued) {
        const uint32_t k = written % END_LINES;
        if (!us_io_append(s.end_path, &s.end_buf[k], s.end_len[k])) {
            us_diag_log("diag: end record not written", US_OK, us_io_last_firmware_code());
        }
        written++;
        US_STORE_REL(&s.end_written, written); // the slot is free again
    }
    return true;
}

uint32_t us_diag_log_text(char *out, uint32_t bytes) {
    if (bytes == 0u || s.ready == 0u) {
        if (bytes > 0u) {
            out[0] = '\0';
        }
        return 0;
    }
    text_t t = {.p = out, .room = bytes - 1u, .len = 0};
    crash_log(&t);
    out[t.len] = '\0';
    return t.len;
}

int32_t us_diag_raw_of(us_err_t err) {
    int32_t raw = 0;
    uint32_t frame = 0;
    bool found = false;
    for (uint32_t i = 0; s.ready != 0u && i < US_DIAG_THREADS; i++) {
        const uint32_t written = US_LOAD_ACQ(&s.rings[i].written);
        const uint32_t count = written < LINES ? written : LINES;
        for (uint32_t k = 0; k < count; k++) { // newest first: the ring's newest line with it
            const line_t *l = ring_line(i, written - 1u - k);
            if (l->err == err) {
                if (!found || l->frame >= frame) {
                    raw = l->raw;
                    frame = l->frame;
                    found = true;
                }
                break;
            }
        }
    }
    return raw;
}

void us_diag_crash(us_err_t err, const char *file, uint32_t line) {
    us_diag_wdog_disarm();
    // the first fatal path writes the record; two threads reaching it in the same instant is not guarded
    // (no lock on any path, C-THR-2): the record would then be the first writer's or a mix, never a hang
    if (s.ready == 0u || US_LOAD_ACQ(&s.crashing) != 0u) {
        return;
    }
    US_STORE_REL(&s.crashing, 1u);
    text_t t = {.p = s.text.ptr, .room = s.text.bytes, .len = 0};
    crash_head(&t, err, file, line);
    crash_crumbs(&t);
    crash_counts(&t);
    crash_log(&t);
    put(&t, "end\n");
    (void)us_io_append(s.path, &s.text, t.len);
}
