// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// Shared declarations for the Stage 0 hardware bench (PSP side).
#ifndef BENCH_BENCH_H
#define BENCH_BENCH_H

#include <stdint.h>

#include <pspkernel.h>
#include <psptypes.h>

#include "fmt.h"
#include "pixmath.h"
#include "stats.h"

#ifndef BENCH_MEMSIZE
#define BENCH_MEMSIZE 2
#endif
// Per-variant identity (set by bench/Makefile): result file prefix and bench.variant,
// default card folder, title on screen.
#ifndef BENCH_NAME
#define BENCH_NAME "bench"
#endif
#ifndef BENCH_DIR
#define BENCH_DIR "subahibi_bench"
#endif
#ifndef BENCH_TITLE
#define BENCH_TITLE "Subahibi Stage 0 bench"
#endif

#define BENCH_FORMAT "subahibi-bench/1"
#ifndef BENCH_HEAP_KB
#define BENCH_HEAP_KB 12288
#endif
#define BENCH_STACK_KB 256

typedef struct {
    int smoke;             // reduced sizes/iterations (marker file smoke.txt next to the EBOOT)
    int emulator;          // "emulator:" devctl answered (PPSSPP); 0 on hardware
    char dir[192];         // EBOOT directory, with trailing '/'
    char result_path[320]; // results/<name>.txt
} Env;
extern Env g_env;

typedef struct {
    int pll, cpu, bus;
    const char *tag;
} Clock;
extern const Clock CLOCKS[2];
// Sets the clocks, records the outcome under clock.<tag>.*, returns the set result.
int clock_apply(const Clock *c);

// --- timing ---
static inline uint64_t now_us(void) {
    return (uint64_t)sceKernelGetSystemTimeWide();
}

// --- environment: EBOOT folder, smoke marker, emulator detection ---
void env_setup(int argc, char *argv[]);

// --- exit handling: HOME sets a flag; long loops call exit_checkpoint() ---
void exit_install(void);
void exit_checkpoint(void);
// After this, HOME counts as a normal exit (all measurements are written).
void exit_mark_complete(void);
// One cleanup hook (e.g. close/delete the Memory Stick test file); NULL clears it.
void exit_set_cleanup(void (*fn)(void));
// Hooks run by bench_finish before the final result lines (stop audio, delete temp files).
void exit_on_finish(void (*fn)(void));
void bench_finish(int aborted) __attribute__((noreturn));
// Final screen: summary, then (except in smoke mode) waits for X or HOME; never returns.
void bench_complete(void) __attribute__((noreturn));
// The final screen becomes one full-screen page ("DONE - connect USB and tell Claude").
void bench_set_final_page(int on);

// --- breadcrumbs and watchdog (runtime.c, logic in wdlogic.c) ---
// Writes "stage=<n>:<name>" plus every pending result line to the card (closed and synced)
// before a risky call, feeds the watchdog and shows the stage on the bottom row.
void bc_stage(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
// Progress inside the current stage (e.g. the movie frame), reported if the watchdog fires.
void bc_progress(int v);
// Starts the watchdog thread (every EBOOT, from main). No progress for 20 s of awake time:
// watchdog.* lines are appended and the title returns to the XMB (sceKernelExitGame).
void wd_start(void);
// Progress: called by checkpoints, result writes, status lines and GE syncs.
void wd_kick(void);
// watchdog.max_stall_ms etc., then disarms (bench_finish).
void wd_record(void);

// --- results: key=value lines, buffered in RAM, appended to the file by res_flush() ---
void res_init(void);
int res_open_file(void);
void res_flush(void);
void res_prefix(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
// Copies the current prefix (restore it with res_prefix("%s", buf)).
void res_prefix_save(char *buf, size_t n);
void res_int(const char *key, long long v);
void res_hex(const char *key, uint32_t v);
void res_milli(const char *key, long long v);
void res_str(const char *key, const char *s);
// Writes key.n/.min/.p50/.p99/.max/.mean for samples (sorts them in place).
void res_summary(const char *key, uint32_t *samples, int n, Summary *out);
// Records bench.error=msg (whatever the current prefix) and shows it: the smoke gate fails on it.
void res_error(const char *msg);
// Records a pass/fail verdict under key and in the on-screen summary.
void res_verdict(const char *key, int pass, const char *what);
int res_failures(void);
// Lists failed verdicts and the pass count on screen.
void res_print_summary(void);

// --- screen ---
void ui_init(void);
void ui_status(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
void ui_repaint(void);
void ui_power_tick(void);
// Instruction for the owner: highlighted on screen, logged to the result stream as "# ...".
void ui_prompt(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
// Waits for one of the buttons in mask to be pressed (edge, not held) for up to timeout_ms;
// returns the button bit, or 0 on timeout. Keeps HOME and the power tick alive.
uint32_t ui_wait_button(uint32_t mask, uint32_t timeout_ms);
// Rereads the pad; returns buttons newly pressed since the previous call.
uint32_t ui_poll_buttons(void);
// Owner-facing titles: a step line and a one-line banner under the title.
void ui_step(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
// "NOW: <what> - you do nothing" (green)
void ui_banner_auto(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
// "YOUR TURN: <what>" (yellow)
void ui_banner_turn(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
// Full-screen instruction in a 16x16 font: 30 columns, title on row 0, up to 15 lines, footer
// on the last row (e.g. a countdown). Stays until ui_repaint(); status lines meanwhile only
// go to the log.
void ui_page(const char *title, const char *const *lines, int n, const char *footer);
void ui_page_footer(const char *fmt, ...) __attribute__((format(printf, 1, 2)));

// --- system info / memory ---
void sysinfo_record(void);
typedef struct {
    int total_free_start, max_free_start;
    int heap_preexisting;
} MemEarly;
void mem_early(MemEarly *m);
void mem_record(const MemEarly *m);
long long mem_app_ram_estimate(const MemEarly *m);

// --- suites ---
void audio_suite(void); // audiotest.c (EBOOT subahibi_audio)
// videotest.c (subahibi_vpsmf, subahibi_vnal; path A also in subahibi_check2). owner_check:
// ask the viewing question at the end (not in check2).
void video_suite(int owner_check);
void sys_suite(void);    // systest.c (subahibi_sys)
void check2_suite(void); // check2.c (subahibi_check2)
// codectest.c: sceAudiocodec MP3 concurrency (3 and 4 contexts decoding real streams from
// frame 0, checked against a single-context decode) and the most contexts that open.
// Results under audio.codec.*; needs avcodec loaded.
void codec_test(void);
void ms_suite(const Clock *c);
void sas_init(void);
void sas_set_running(int on);
uint32_t sas_grains(void);

#endif
