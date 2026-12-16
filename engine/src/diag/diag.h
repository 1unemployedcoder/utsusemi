// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// What the runtime knows about itself when something goes wrong (ADR-0054, system.md sections 6 and 7): a
// log ring per thread, the frame and op counters, the main thread's breadcrumbs, the threads' stack
// high-water marks (INV-MEM-5), the crash record appended to the card on the fatal path, and the watchdog:
// its logic and its thread's body (INV-SYS-5). Nothing here formats text or locks: a log line is a static
// string with two numbers, each ring and each counter has one writing thread (C-THR-2), and the crash
// record is composed without the C library, so the watchdog's thread and any thread on the fatal path can
// write it (C-THR-4).

#ifndef US_DIAG_H
#define US_DIAG_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "gen/us_formats.h"
#include "mem/mem.h"
#include "sys/sys.h"

// The threads diag knows (spec/modules.toml [meta.threads] but the callbacks thread, which only counts):
// each has its own log ring and its stack high-water mark.
typedef enum us_diag_thread_t {
    US_DIAG_MAIN = 0,
    US_DIAG_LOADER = 1,
    US_DIAG_AUDIO = 2,
    US_DIAG_WDOG = 3,
    US_DIAG_THREADS = 4, // the number of threads above
} us_diag_thread_t;

// The counters (frame/op counters of the module's row); each is counted by one thread, named here.
typedef enum us_diag_counter_t {
    US_DIAG_FRAMES = 0,        // frames the main loop ran (us_diag_heartbeat): the main thread
    US_DIAG_OPS = 1,           // VM ops executed: the main thread
    US_DIAG_VBLANK_MISSES = 2, // frames that missed their vblank (INV-TIME-3): the main thread
    US_DIAG_STALLS = 3,        // residency stalls (INV-SCR-9; none in normal reading, T-HW-PERF): the main thread
    US_DIAG_UNDERRUNS = 4,     // stream underruns (INV-TIME-2, INV-TIME-5): the audio thread
    US_DIAG_CLIP_MISSES = 5,   // plays that found their clip not resident, each a residency stall (INV-IO-1): main
    US_DIAG_COUNTERS = 6,      // the number of counters above
} us_diag_counter_t;

// Starts diag at boot, before the other threads: takes the log rings and the crash record's buffer from
// `arena` (diag's, spec/modules.toml runtime.diag.ram_bytes), keeps `crash_path` (the file the crash record
// is appended to, ms0:/PSP/GAME/<title>/crash.txt by system.md section 6; shorter than io.h US_IO_PATH_BYTES,
// asserted), registers the calling thread as US_DIAG_MAIN, and arms the watchdog's logic (its thread is the
// application's to start, us_diag_wdog_thread). Every counter, ring and breadcrumb starts empty. Errors:
// us_mem_arena_take's (US_E_MEM_SEALED, US_E_MEM_BUDGET); diag then stays off. Boot, main.
US_THREADS(main)
US_MUST_CHECK us_err_t us_diag_init(us_mem_arena_t *arena, const char *crash_path);

// Registers `thread` as `which` once the application has started it: its log lines go to its ring and its
// stack is reported. Lines a thread logs before it is registered are dropped. Boot, main.
US_THREADS(main)
void us_diag_thread_add(us_diag_thread_t which, us_sys_thread_t thread);

// The main loop's heartbeat, once a frame (frame phase 1): counts a frame (US_DIAG_FRAMES) and is progress
// for the watchdog. Main.
US_THREADS(main)
void us_diag_heartbeat(void);

// A breadcrumb before a risky call (system.md section 7): the module, the stage (static strings) and the
// site key of the op being run, or NULL; the crash record shows the last runtime.diag.params.breadcrumbs of
// them, newest first, and the newest one's site. Progress for the watchdog, so a long boot step behind a
// breadcrumb is watched from it on. Main.
US_THREADS(main)
void us_diag_breadcrumb(const char *module, const char *stage, const us_key_site_t *site);

// Logs a line to the calling thread's ring: `what` (a static string, "loader: read"), our error (US_OK for a
// notice) and a number (the firmware's raw code, logged next to ours, or a value), stamped with the frame
// count. The crash record shows the newest runtime.diag.params.crash_log_lines lines over every ring. A
// thread not registered (us_diag_thread_add) logs nothing. Main, loader, audio, the watchdog (an end record's
// append that failed).
US_THREADS(main, loader, audio, wdog)
void us_diag_log(const char *what, us_err_t err, int32_t raw);

// Adds `n` to `counter`, from the thread diag.h names for it only (C-THR-2). Main, audio.
US_THREADS(main, audio)
void us_diag_count(us_diag_counter_t counter, uint32_t n);

// A counter's value as any thread sees it now. Any thread.
US_THREADS(any)
uint32_t us_diag_counter(us_diag_counter_t counter);

// The bytes of `which`'s stack it has never touched, its high-water mark (INV-MEM-5; T-HW-PERF wants a
// quarter of the stack left); 0 when the thread is not registered or the kernel cannot tell. Any thread.
US_THREADS(any)
uint32_t us_diag_stack_free(us_diag_thread_t which);

// The microseconds `which` has run since it started (us_sys_thread_run_us); 0 when it is not registered or the kernel
// cannot tell. Any thread.
US_THREADS(any)
uint64_t us_diag_run_us(us_diag_thread_t which);

// The watchdog thread's body (spec/modules.toml [meta.threads] us_wdog `entry`, started by the application
// after us_diag_init): wakes every runtime.diag.params.watchdog_period_ms, and when us_diag_wdog_tick fires
// writes the crash record (US_E_WATCHDOG) and returns to the system menu. Returns once disarmed. Watchdog.
US_THREADS(wdog)
void us_diag_wdog_thread(void *arg);

// One watchdog wake at `now_us` (us_sys_time_us): true exactly once, when the main thread has made no
// progress (heartbeat or breadcrumb) for runtime.diag.params.watchdog_timeout_s of awake time (INV-SYS-5).
// A wake more than runtime.diag.params.watchdog_gap_ms after the previous one means the PSP slept (or was
// inside the firmware with the program stopped): that time does not count. False once disarmed. Watchdog.
US_THREADS(wdog)
bool us_diag_wdog_tick(uint64_t now_us);

// Disarms the watchdog for good: the fatal path (us_diag_crash does it first) and the exit after HOME, which
// may wait on the player or the firmware without a heartbeat. Any thread.
US_THREADS(any)
void us_diag_wdog_disarm(void);

// ---- the session's end record (system.md section 6) -------------------------------------------------------------

// A session's end, or the program's (HOME's quit, a fatal error) with no session running, as app gives it: why, where
// and when. A site key of kind 0 is none. Numbers and static strings only.
typedef struct us_diag_end_t {
    const char *reason;  // why: "END", "return" (the root level returned), "fatal", "title" (the player's), "HOME"
    us_err_t err;        // the fatal error (US_OK otherwise)
    int32_t raw;         // the firmware's raw code logged beside that error (0: none)
    uint32_t session;    // the number of the session that ended since boot (0: none ran)
    uint32_t root;       // the unit it started at (UINT32_MAX: it runs from a loaded record)
    uint32_t unit;       // the unit of its last op (UINT32_MAX: none ran)
    uint32_t word;       // that op's word in its unit
    uint64_t file;       // that unit's file (key.site file)
    us_key_site_t site;  // the newest message's site (the backlog's newest line)
    us_key_site_t scene; // the scene's site (its SAVE_INFO scene name)
    uint64_t scene_us;   // the scene time it ended at
    uint64_t play_ms;    // its play time
    uint32_t suspends;   // the suspends since boot
    uint32_t resumes;    // the resumes since boot
} us_diag_end_t;

// Sets the file the end records are appended to (the product's perf.txt beside the EBOOT; shorter than io.h
// US_IO_PATH_BYTES, asserted); "" or NULL: none, us_diag_end queues nothing. Boot, main.
US_THREADS(main)
void us_diag_end_file(const char *path);

// Record `e` as text into `out` (`bytes` of room, cut there, always terminated): its key=value fields (end, error, raw,
// session, root, unit, file, word, site, scene, scene_us, play_ms, suspends, resumes; a site as its file and source
// offset in hex) separated by `sep` (' ' for the product's line, '\n' for the frame-counter build's perf.txt) and
// ended by a newline; its length. Main.
US_THREADS(main)
uint32_t us_diag_end_text(const us_diag_end_t *e, char sep, char *out, uint32_t bytes);

// Queues record `e` as one line (us_diag_end_text with ' ') for the end file: the watchdog thread appends it at its
// next wake (C-THR-3: main does no file IO after boot). Nothing without an end file; a line that finds the queue
// (runtime.diag.params.end_lines) full is dropped. Main.
US_THREADS(main)
void us_diag_end(const us_diag_end_t *e);

// Whether every queued line is on the card, or no watchdog thread is left to write one: the exit waits for it. Main.
US_THREADS(main)
bool us_diag_end_written(void);

// Appends the queued lines to the end file, each in one write: the watchdog thread at each wake and once more as it
// stops (its one writer); a host test that runs no watchdog thread calls it itself. True when none is left. Watchdog.
US_THREADS(wdog)
bool us_diag_end_flush(void);

// The newest runtime.diag.params.crash_log_lines log lines over every ring, oldest first, as the crash record prints
// them (`log <frame> <thread> <what> <error> 0x<raw>`), into `out` (cut there, always terminated): its length (the
// frame-counter build's diag.txt). Main.
US_THREADS(main)
uint32_t us_diag_log_text(char *out, uint32_t bytes);

// The raw code of the newest line logged with `err` over every ring (0: none): the firmware's code beside our error.
// Main.
US_THREADS(main)
int32_t us_diag_raw_of(us_err_t err);

// Disarms the watchdog and appends the crash record to the card (system.md section 6): `err`, the source file
// and line of a failed US_ASSERT or panic (`file` NULL when the stop is not one), the frame count, the
// newest breadcrumb's site key and the breadcrumbs, the counters, the registered threads' stack marks, the
// watchdog's longest stall and the newest log lines. The first fatal path writes it; a later one, or one
// before us_diag_init, writes nothing. Returning to the system menu is the caller's. Any thread, on the
// fatal path only.
US_THREADS(any)
void us_diag_crash(us_err_t err, const char *file, uint32_t line);

#endif // US_DIAG_H
