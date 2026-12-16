// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module diag (over the host sys and io, the crash record in a temporary directory): the
// watchdog's logic and its thread end to end (INV-SYS-5), the per-thread log rings and their merge, the
// counters, breadcrumbs and stack marks, and the crash record's text.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "base/us_compiler.h"
#include "diag/diag.h"
#include "gen/us_budget.h"
#include "io/host/io_host.h"
#include "io/io.h"
#include "mem/mem.h"
#include "sys/host/sys_host.h"
#include "sys/sys.h"
#include "us_test.h"
#include "us_test_death.h"

#define PERIOD_US  ((uint64_t)US_BUDGET_DIAG_WATCHDOG_PERIOD_MS * 1000u)
#define TIMEOUT_US ((uint64_t)US_BUDGET_DIAG_WATCHDOG_TIMEOUT_S * 1000000u)
#define GAP_US     ((uint64_t)US_BUDGET_DIAG_WATCHDOG_GAP_MS * 1000u)

static char s_dir[256];
static char s_crash[300];
static char s_end[300];
static US_ALIGNED(64) uint8_t s_region[US_BUDGET_DIAG_BYTES];
static char s_text[2 * US_BUDGET_DIAG_CRASH_RECORD_BYTES];

static bool setup(void) {
    const char *tmp = getenv("TMPDIR");
    us_test_join(s_dir, sizeof s_dir, tmp != NULL ? tmp : "/tmp", "/us_test_diag_XXXXXX");
    if (mkdtemp(s_dir) == NULL) {
        return false;
    }
    us_test_join(s_crash, sizeof s_crash, s_dir, "/crash.txt");
    us_test_join(s_end, sizeof s_end, s_dir, "/perf.txt");
    return true;
}

// diag from scratch over a fresh arena, at virtual time zero, with no crash record on disk.
static void fresh(void) {
    us_sys_host_reset();
    us_io_host_reset();
    (void)remove(s_crash);
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_region, sizeof s_region);
    US_TEST_CHECK(us_diag_init(&a, s_crash) == US_OK);
}

// The crash record on disk (empty when none).
static const char *record(void) {
    s_text[0] = '\0';
    FILE *f = fopen(s_crash, "rb");
    if (f == NULL) {
        return s_text;
    }
    const size_t n = fread(s_text, 1, sizeof s_text - 1u, f);
    s_text[n] = '\0';
    (void)fclose(f);
    return s_text;
}

// Ticks the watchdog every period from `*now` until it fires or `until` passes; the time it fired at, or 0.
static uint64_t tick_until(uint64_t *now, uint64_t until, bool heartbeat) {
    while (*now < until) {
        *now += PERIOD_US;
        if (heartbeat) {
            us_diag_heartbeat();
        }
        if (us_diag_wdog_tick(*now)) {
            return *now;
        }
    }
    return 0;
}

// INV-SYS-5: no progress for the timeout of awake time fires the watchdog, once; a heartbeat or a
// breadcrumb is progress; a sleep is not awake time; a disarmed watchdog never fires.
static void test_watchdog_logic(void) {
    fresh();
    uint64_t now = 0;
    US_TEST_CHECK(tick_until(&now, TIMEOUT_US, false) == TIMEOUT_US);
    US_TEST_CHECK(!us_diag_wdog_tick(now + PERIOD_US)); // exactly once
    fresh();
    now = 0;
    US_TEST_CHECK(tick_until(&now, 6u * TIMEOUT_US, true) == 0u); // a heartbeat every wake: never
    US_TEST_CHECK(tick_until(&now, now + TIMEOUT_US - PERIOD_US, false) == 0u);
    us_diag_breadcrumb("test", "step", NULL); // progress one wake before the timeout
    const uint64_t from = now;
    US_TEST_CHECK(tick_until(&now, from + 3u * TIMEOUT_US, false) == from + TIMEOUT_US + PERIOD_US);
    // a stall of all but a second, a sleep far longer than the gap, then the last second of awake time
    fresh();
    now = 0;
    US_TEST_CHECK(tick_until(&now, TIMEOUT_US - 1000000u, false) == 0u);
    now += GAP_US + 30000000u;
    US_TEST_CHECK(!us_diag_wdog_tick(now));
    const uint64_t woke = now;
    US_TEST_CHECK(tick_until(&now, woke + 3u * TIMEOUT_US, false) == woke + 1000000u);
    // a wake as late as the gap still counts
    fresh();
    now = 0;
    US_TEST_CHECK(tick_until(&now, TIMEOUT_US - GAP_US, false) == 0u);
    now += GAP_US;
    US_TEST_CHECK(us_diag_wdog_tick(now));
    // the boundary, to the microsecond: one short of the timeout does not fire, the timeout does
    fresh();
    now = 0;
    for (uint32_t i = 0; i + 1u < US_BUDGET_DIAG_WATCHDOG_TIMEOUT_S; i++) {
        now += 1000000u;
        US_TEST_CHECK(!us_diag_wdog_tick(now));
    }
    now += 999999u;
    US_TEST_CHECK(!us_diag_wdog_tick(now));
    US_TEST_CHECK(us_diag_wdog_tick(now + 1u));
    fresh();
    us_diag_wdog_disarm();
    now = 0;
    US_TEST_CHECK(tick_until(&now, 3u * TIMEOUT_US, false) == 0u);
}

// The watchdog's thread fires on a main thread that stalls, writes the crash record and leaves for the
// system menu (which traps on the host). The main thread here only moves the virtual clock.
static void stall_under_watchdog(void) {
    us_sys_thread_t t;
    const us_sys_thread_desc_t desc = {"us_wdog", 0x10, 65536};
    if (us_sys_thread_start(&desc, us_diag_wdog_thread, NULL, &t) != US_OK) {
        return;
    }
    us_diag_thread_add(US_DIAG_WDOG, t);
    for (uint32_t i = 0; i < 20000u; i++) {
        us_sys_host_advance_us(PERIOD_US / 5u);
        (void)usleep(200);
    }
}

// INV-SYS-5 end to end: the thread body, the crash record, the exit.
static void test_watchdog_thread(void) {
    fresh();
    us_diag_breadcrumb("vm", "step", NULL);
    const us_test_death_t d = us_test_death(stall_under_watchdog, true, false);
    US_TEST_CHECK(d.trapped && d.hook_calls == 0 && !d.returned);
    const char *r = record();
    US_TEST_CHECK(strncmp(r, "crash US_E_WATCHDOG ", 20) == 0 && strstr(r, "crumb vm step\n") != NULL);
    US_TEST_CHECK(strstr(r, "stack main ") != NULL && strstr(r, " wdog ") != NULL && strstr(r, "\nend\n") != NULL);
}

typedef struct logger_t {
    uint32_t lines;
    uint32_t go;
    uint32_t done;
} logger_t;

static void loader_body(void *arg) {
    logger_t *p = arg;
    while (US_LOAD_ACQ(&p->go) == 0u) {
        us_sys_sleep_us(1000);
    }
    for (uint32_t i = 0; i < p->lines; i++) {
        us_diag_log("loader: read", US_E_IO_READ, (int32_t)(0x100u + i));
    }
    US_STORE_REL(&p->done, 1u);
}

// Logs the loader's lines from a thread registered before it logs.
static void log_from_loader(uint32_t lines) {
    logger_t probe = {.lines = lines, .go = 0, .done = 0};
    us_sys_thread_t t;
    const us_sys_thread_desc_t desc = {"us_loader", 0x18, 65536};
    US_TEST_CHECK(us_sys_thread_start(&desc, loader_body, &probe, &t) == US_OK);
    us_diag_thread_add(US_DIAG_LOADER, t);
    US_STORE_REL(&probe.go, 1u);
    while (US_LOAD_ACQ(&probe.done) == 0u) {
        us_sys_sleep_us(1000);
    }
}

// The crash record: the error, the source line, the frame count, the site, the breadcrumbs newest first,
// the counters, the stack marks, and the newest log lines over every thread in frame order.
static void test_crash_record(void) {
    fresh();
    const us_key_site_t site = {.file = 0x0123456789ABCDEFull,
                                .revision = {1, 2, 3, 4, 5, 6, 7, 0xFF},
                                .src = 0x00C0FFEEu,
                                .kind = 1,
                                .pad = {0, 0, 0}};
    us_diag_breadcrumb("pack", "open", NULL);
    us_diag_breadcrumb("vm", "step", &site);
    us_diag_breadcrumb("render", "list", NULL);
    us_diag_log("main: early", US_OK, 7);
    us_diag_heartbeat();
    us_diag_heartbeat();
    log_from_loader(3);
    us_diag_heartbeat();
    us_diag_log("main: late", US_E_IO_MS_REMOVED, -0x1234);
    us_diag_count(US_DIAG_OPS, 40);
    us_diag_count(US_DIAG_UNDERRUNS, 2);
    us_diag_crash(US_E_ASSERT, "x.c", 17);
    us_diag_crash(US_E_WATCHDOG, NULL, 0); // the first fatal path writes the record, a later one nothing
    const char *r = record();
    char *rest = NULL;
    US_TEST_CHECK(strncmp(r, "crash US_E_ASSERT ", 18) == 0 && strtol(r + 18, &rest, 10) == (long)US_E_ASSERT);
    static const char AFTER[] = "\nframe 3\nat x.c:17\n";
    US_TEST_CHECK(rest != NULL && strncmp(rest, AFTER, sizeof AFTER - 1u) == 0);
    US_TEST_CHECK(strstr(r, "site 0123456789abcdef:01020304050607ff:00c0ffee:01\n") != NULL);
    US_TEST_CHECK(strstr(r, "crumb render list\ncrumb vm step 0123456789abcdef:01020304050607ff:00c0ffee:01\n"
                            "crumb pack open\n") != NULL);
    US_TEST_CHECK(strstr(r, "count frames 3 ops 40 vblank_misses 0 stalls 0 underruns 2 clip_misses 0\n") != NULL);
    US_TEST_CHECK(strstr(r, "stack main 0 loader ") != NULL); // the process's main stack is the system's
    const char *cb = strstr(r, " cb ");
    US_TEST_CHECK(cb != NULL && strtol(cb + 4, NULL, 10) > 0L); // the callbacks thread's mark, from sys
    const char *a = strstr(r, "log 0 main main: early US_OK 0x00000007\n");
    const char *b = strstr(r, "log 2 loader loader: read US_E_IO_READ 0x00000102\n");
    const char *c = strstr(r, "log 3 main main: late US_E_IO_MS_REMOVED 0xffffedcc\n");
    US_TEST_CHECK(a != NULL && b != NULL && c != NULL && a < b && b < c);
    US_TEST_CHECK(strstr(r, "crash US_E_WATCHDOG") == NULL && strstr(r, "\nend\n") != NULL);
    US_TEST_CHECK(us_diag_stack_free(US_DIAG_LOADER) > 0u && us_diag_stack_free(US_DIAG_AUDIO) == 0u);
}

// The crash record keeps the newest crash_log_lines lines; a thread not registered logs nothing.
static void test_log_window(void) {
    fresh();
    for (uint32_t i = 0; i < US_BUDGET_DIAG_CRASH_LOG_LINES + 8u; i++) {
        us_diag_log("main: line", US_OK, (int32_t)i);
        us_diag_heartbeat();
    }
    us_diag_crash(US_E_ASSERT, NULL, 0);
    const char *r = record();
    US_TEST_CHECK(strstr(r, "\nat ") == NULL); // no source line for a stop that is not a panic
    US_TEST_CHECK(strstr(r, "main: line US_OK 0x00000007\n") == NULL);
    US_TEST_CHECK(strstr(r, "main: line US_OK 0x00000008\n") != NULL);
    // the newest line, its number in hex as the record prints it
    static const char HEX[] = "0123456789abcdef";
    const uint32_t newest = US_BUDGET_DIAG_CRASH_LOG_LINES + 7u;
    char last[] = "main: line US_OK 0x00000000\n";
    for (uint32_t i = 0; i < 8u; i++) {
        last[sizeof last - 3u - i] = HEX[(newest >> (4u * i)) & 0xFu];
    }
    US_TEST_CHECK(strstr(r, last) != NULL);
    uint32_t lines = 0;
    for (const char *p = strstr(r, "\nlog "); p != NULL; p = strstr(p + 1, "\nlog ")) {
        lines++;
    }
    US_TEST_CHECK(lines == US_BUDGET_DIAG_CRASH_LOG_LINES);
}

// Across threads the window keeps the newest lines by frame, not each ring's own newest: main's early
// lines give way to the loader's later ones.
static void test_log_window_threads(void) {
    fresh();
    for (uint32_t i = 0; i < 20u; i++) {
        us_diag_log("main: line", US_OK, (int32_t)i);
        us_diag_heartbeat();
    }
    log_from_loader(20);
    us_diag_crash(US_E_ASSERT, NULL, 0);
    const char *r = record();
    US_TEST_CHECK(strstr(r, "main: line US_OK 0x00000007\n") == NULL);
    US_TEST_CHECK(strstr(r, "log 8 main main: line US_OK 0x00000008\n") != NULL);
    US_TEST_CHECK(strstr(r, "log 20 loader loader: read US_E_IO_READ 0x00000100\n") != NULL);
    US_TEST_CHECK(strstr(r, "log 20 loader loader: read US_E_IO_READ 0x00000113\n") != NULL);
}

// ---- the session's end record ------------------------------------------------------------------------------------

// A record of synthetic values: a session that ended at END.
static us_diag_end_t end_record(void) {
    const us_key_site_t msg = {.file = 0x0123456789ABCDEFull, .revision = {0}, .src = 0x1234u, .kind = 1, .pad = {0}};
    const us_key_site_t scene = {.file = 0x0123456789ABCDEFull, .revision = {0}, .src = 0x56u, .kind = 6, .pad = {0}};
    return (us_diag_end_t){.reason = "END",
                           .err = US_OK,
                           .raw = 0,
                           .session = 2,
                           .root = 0,
                           .unit = 5,
                           .word = 321,
                           .file = 0xFEDCBA9876543210ull,
                           .site = msg,
                           .scene = scene,
                           .scene_us = 123456789012ull,
                           .play_ms = 6543210ull,
                           .suspends = 1,
                           .resumes = 1};
}

// The record's text: every field as key=value, one line for the product, one field a line for perf.txt; none for a
// load's root, a session that ran no op, a site of kind 0; a fatal error's name and raw code; cut at its room.
static void test_end_text(void) {
    fresh();
    char out[512];
    const us_diag_end_t e = end_record();
    static const char LINE[] =
        "end=END error=US_OK raw=0x00000000 session=2 root=0 unit=5 file=fedcba9876543210 word=321 "
        "site=0123456789abcdef:0x1234 scene=0123456789abcdef:0x56 scene_us=123456789012 play_ms=6543210 suspends=1 "
        "resumes=1\n";
    US_TEST_CHECK(us_diag_end_text(&e, ' ', out, sizeof out) == sizeof LINE - 1u && strcmp(out, LINE) == 0);
    US_TEST_CHECK(us_diag_end_text(&e, '\n', out, sizeof out) == sizeof LINE - 1u);
    US_TEST_CHECK(strncmp(out, "end=END\nerror=US_OK\nraw=0x00000000\nsession=2\n", 45) == 0 &&
                  strchr(out, ' ') == NULL);
    us_diag_end_t f = e;
    f.reason = "fatal";
    f.err = US_E_IO_MS_REMOVED;
    f.raw = -0x7FFDFCDF;
    f.root = UINT32_MAX;
    f.unit = UINT32_MAX;
    f.site.kind = 0;
    (void)us_diag_end_text(&f, ' ', out, sizeof out);
    US_TEST_CHECK(
        strncmp(out, "end=fatal error=US_E_IO_MS_REMOVED raw=0x80020321 session=2 root=load unit=none ", 80) == 0);
    US_TEST_CHECK(strstr(out, " file=none word=none site=none scene=0123456789abcdef:0x56 ") != NULL);
    US_TEST_CHECK(us_diag_end_text(&e, ' ', out, 8) == 7u && strcmp(out, "end=END") == 0); // cut, terminated
}

// The end file's queue: lines appended in order by the flush (the test is the one writer here: no watchdog thread),
// a line that finds the queue full dropped, nothing queued without an end file.
static void test_end_queue(void) {
    fresh();
    (void)remove(s_end);
    us_diag_end_t e = end_record();
    us_diag_end(&e); // no end file yet: nothing queued
    US_TEST_CHECK(us_diag_end_flush() && us_io_host_calls().appends == 0u);
    us_diag_end_file(s_end);
    for (uint32_t i = 0; i < US_BUDGET_DIAG_END_LINES + 1u; i++) {
        e.session = 10u + i;
        us_diag_end(&e); // the last finds the queue full
    }
    US_TEST_CHECK(us_diag_end_flush() && us_io_host_calls().appends == US_BUDGET_DIAG_END_LINES);
    e.session = 99;
    us_diag_end(&e);
    US_TEST_CHECK(us_diag_end_flush());
    FILE *f = fopen(s_end, "rb");
    char text[4096] = {0};
    const size_t n = f != NULL ? fread(text, 1, sizeof text - 1u, f) : 0u;
    if (f != NULL) {
        (void)fclose(f);
    }
    text[n] = '\0';
    const char *a = strstr(text, " session=10 ");
    const char *b = strstr(text, " session=13 ");
    const char *c = strstr(text, " session=99 ");
    US_TEST_CHECK(a != NULL && b != NULL && c != NULL && a < b && b < c && strstr(text, " session=14 ") == NULL);
    uint32_t lines = 0;
    for (size_t i = 0; i < n; i++) {
        lines += text[i] == '\n' ? 1u : 0u;
    }
    US_TEST_CHECK(lines == US_BUDGET_DIAG_END_LINES + 1u);
    us_diag_end_file("");
    us_diag_end(&e);
    US_TEST_CHECK(us_diag_end_flush() && us_io_host_calls().appends == US_BUDGET_DIAG_END_LINES + 1u);
}

// The watchdog thread is the end file's writer: a queued line is on the card at its next wake, and the queue then
// says written; a registered watchdog that has not written it yet keeps it unwritten.
static void end_under_watchdog(void) {
    us_diag_end_file(s_end);
    const us_diag_end_t e = end_record();
    us_diag_end(&e);
    us_sys_thread_t t;
    const us_sys_thread_desc_t desc = {"us_wdog", 0x10, 65536};
    if (us_sys_thread_start(&desc, us_diag_wdog_thread, NULL, &t) != US_OK) {
        return;
    }
    us_diag_thread_add(US_DIAG_WDOG, t);
    for (uint32_t i = 0; i < 20000u && !us_diag_end_written(); i++) {
        us_diag_heartbeat();
        us_sys_host_advance_us(PERIOD_US / 5u);
        (void)usleep(100);
    }
    us_diag_wdog_disarm();
}

static void test_end_watchdog(void) {
    fresh();
    (void)remove(s_end);
    const us_test_death_t d = us_test_death(end_under_watchdog, true, false);
    US_TEST_CHECK(d.returned && d.hook_calls == 0);
    FILE *f = fopen(s_end, "rb");
    char text[512] = {0};
    const size_t n = f != NULL ? fread(text, 1, sizeof text - 1u, f) : 0u;
    if (f != NULL) {
        (void)fclose(f);
    }
    text[n] = '\0';
    US_TEST_CHECK(strncmp(text, "end=END error=US_OK raw=0x00000000 session=2 ", 45) == 0);
}

// The log as text (the frame-counter build's diag.txt): the crash record's log lines; the raw code beside an error.
static void test_log_text(void) {
    fresh();
    us_diag_log("main: early", US_OK, 7);
    us_diag_heartbeat();
    us_diag_log("main: read", US_E_IO_READ, -5);
    us_diag_heartbeat();
    us_diag_log("main: read", US_E_IO_READ, -6);
    us_diag_log("main: late", US_E_IO_MS_REMOVED, 9);
    char out[1024];
    const uint32_t n = us_diag_log_text(out, sizeof out);
    static const char WANT[] =
        "log 0 main main: early US_OK 0x00000007\nlog 1 main main: read US_E_IO_READ 0xfffffffb\n"
        "log 2 main main: read US_E_IO_READ 0xfffffffa\nlog 2 main main: late US_E_IO_MS_REMOVED "
        "0x00000009\n";
    US_TEST_CHECK(n == sizeof WANT - 1u && strcmp(out, WANT) == 0);
    US_TEST_CHECK(us_diag_log_text(out, 6) == 5u && strcmp(out, "log 0") == 0);
    US_TEST_CHECK(us_diag_raw_of(US_E_IO_READ) == -6 && us_diag_raw_of(US_E_IO_MS_REMOVED) == 9);
    US_TEST_CHECK(us_diag_raw_of(US_E_PACK_ASSET) == 0);
}

static void long_path(void) {
    char p[US_IO_PATH_BYTES + 1];
    us_test_fill(p, 'a', sizeof p - 1u);
    p[sizeof p - 1u] = '\0';
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_region, sizeof s_region);
    (void)us_diag_init(&a, p);
}

// Counters, an arena too small, a crash before init, a path too long.
static void test_boot_and_counters(void) {
    fresh();
    us_diag_heartbeat();
    us_diag_count(US_DIAG_STALLS, 1);
    us_diag_count(US_DIAG_VBLANK_MISSES, 3);
    US_TEST_CHECK(us_diag_counter(US_DIAG_FRAMES) == 1u && us_diag_counter(US_DIAG_STALLS) == 1u);
    US_TEST_CHECK(us_diag_counter(US_DIAG_VBLANK_MISSES) == 3u && us_diag_counter(US_DIAG_OPS) == 0u);
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_region, 256);
    US_TEST_CHECK(us_diag_init(&a, s_crash) == US_E_MEM_BUDGET);
    us_diag_crash(US_E_ASSERT, NULL, 0);
    US_TEST_CHECK(record()[0] == '\0' && us_io_host_calls().appends == 0u); // diag is off: nothing written
    const us_test_death_t d = us_test_death(long_path, true, false);
    US_TEST_CHECK(d.hook_calls == 1 && d.err == US_E_ASSERT && strcmp(d.file, "diag.c") == 0);
}

int main(void) {
    US_TEST_CHECK(setup());
    US_TEST_CHECK(us_sys_init() == US_OK); // the callbacks thread, whose stack mark the record shows
    test_watchdog_logic();
    test_watchdog_thread();
    test_crash_record();
    test_log_window();
    test_log_window_threads();
    test_boot_and_counters();
    test_end_text();
    test_end_queue();
    test_end_watchdog();
    test_log_text();
    (void)remove(s_crash);
    (void)remove(s_end);
    (void)rmdir(s_dir);
    return us_test_result("test_diag");
}
