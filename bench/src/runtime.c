// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// Runtime services for the bench: environment, HOME/exit handling, result buffering and
// file output, the status screen, clocks, system information and the memory probe.
#include <kubridge.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <systemctrl.h>
#include <systemctrl_ark.h>
#include <systemctrl_se.h>

#include <pspctrl.h>
#include <pspdebug.h>
#include <pspdisplay.h>
#include <pspiofilemgr.h>
#include <psploadexec.h>
#include <psppower.h>
#include <psprtc.h>
#include <pspsuspend.h>
#include <pspsysmem.h>

#include "bench.h"
#include "ge.h"
#include "wdlogic.h"

Env g_env;

const Clock CLOCKS[2] = {
    {222, 222, 111, "222"},
    {333, 333, 166, "333"},
};

// ---------------------------------------------------------------------------------------
// Environment

#define EMULATOR_DEVCTL_IS_EMULATOR 3

void env_setup(int argc, char *argv[]) {
    const char *p = (argc > 0 && argv[0]) ? argv[0] : "";
    const char *slash = strrchr(p, '/');
    if (slash && (size_t)(slash - p + 1) < sizeof(g_env.dir)) {
        memcpy(g_env.dir, p, (size_t)(slash - p + 1));
        g_env.dir[slash - p + 1] = '\0';
    } else {
        snprintf(g_env.dir, sizeof(g_env.dir), "ms0:/PSP/GAME/%s/", BENCH_DIR);
    }
    char f[256];
    snprintf(f, sizeof(f), "%ssmoke.txt", g_env.dir);
    SceIoStat st;
    g_env.smoke = sceIoGetstat(f, &st) >= 0;
    unsigned int emu = 0;
    g_env.emulator = sceIoDevctl("emulator:", EMULATOR_DEVCTL_IS_EMULATOR, NULL, 0, &emu, sizeof(emu)) == 0 && emu == 1;
}

// ---------------------------------------------------------------------------------------
// Exit handling

static volatile int g_exit_req;
static volatile int g_main_done;
static void (*g_cleanup)(void);

static int exit_callback(int arg1, int arg2, void *common) {
    (void)arg1;
    (void)arg2;
    (void)common;
    g_exit_req = 1;
    // Give the main thread up to 4 s to reach a checkpoint, clean up and exit itself
    // (it deletes the Memory Stick test file and flushes results). If it is stuck (for
    // example a hung GE list), exit anyway.
    for (int i = 0; i < 400 && !g_main_done; i++) {
        sceKernelDelayThread(10000);
    }
    sceKernelExitGame();
    return 0;
}

static int callback_thread(SceSize args, void *argp) {
    (void)args;
    (void)argp;
    const int cbid = sceKernelCreateCallback("bench_exit", exit_callback, NULL);
    sceKernelRegisterExitCallback(cbid);
    sceKernelSleepThreadCB();
    return 0;
}

void exit_install(void) {
    const SceUID th = sceKernelCreateThread("bench_cb", callback_thread, 0x11, 0x1000, PSP_THREAD_ATTR_USER, NULL);
    if (th >= 0) {
        sceKernelStartThread(th, 0, NULL);
    }
}

void exit_set_cleanup(void (*fn)(void)) {
    g_cleanup = fn;
}

#define MAX_FINISH_HOOKS 8
static void (*g_finish_hooks[MAX_FINISH_HOOKS])(void);
static int g_finish_hook_count;

void exit_on_finish(void (*fn)(void)) {
    if (g_finish_hook_count < MAX_FINISH_HOOKS) {
        g_finish_hooks[g_finish_hook_count++] = fn;
    }
}

static int g_complete;

void exit_mark_complete(void) {
    g_complete = 1;
}

void exit_checkpoint(void) {
    wd_kick();
    if (g_exit_req) {
        // HOME on the final screen is a normal exit, not an abort.
        bench_finish(g_complete ? 0 : 1);
    }
    static uint64_t last_tick;
    const uint64_t now = now_us();
    if (now - last_tick > 1000000) {
        last_tick = now;
        ui_power_tick();
    }
}

static int g_final_page;

void bench_set_final_page(int on) {
    g_final_page = on;
}

// The final screen of an owner-facing title: one page, big letters, then X.
static void final_page(void);

void bench_complete(void) {
    ui_status("Done.");
    res_print_summary();
    ui_status("Results: %s", g_env.result_path);
    if (!g_env.smoke) {
        res_prefix("bench.");
        res_int("measurements_complete", 1);
        res_flush();
        exit_mark_complete();
        if (g_final_page) {
            final_page();
        } else {
            ui_prompt("Press X (or HOME) to exit.");
        }
        ui_wait_button(PSP_CTRL_CROSS, 0xFFFFFFFFu);
    }
    bench_finish(0);
}

void bench_finish(int aborted) {
    if (g_cleanup) {
        void (*fn)(void) = g_cleanup;
        g_cleanup = NULL;
        fn();
    }
    for (int i = g_finish_hook_count - 1; i >= 0; i--) {
        g_finish_hooks[i]();
    }
    scePowerSetClockFrequency(222, 222, 111);
    wd_record();
    res_prefix("bench.");
    res_int("aborted", aborted);
    res_int("failures", res_failures());
    res_int("done", 1);
    res_flush();
    g_main_done = 1;
    sceKernelExitGame();
    for (;;) {
        sceKernelSleepThread();
    }
}

// ---------------------------------------------------------------------------------------
// Results

static char g_res_buf[96 * 1024];
static KvBuf g_kv;
static int g_res_fd_ok;
static int g_failures;
// Set while the main thread is inside the result buffer or writing it out; the watchdog
// adds the pending lines to its report only when this is clear.
static volatile int g_res_busy;

#define MAX_VERDICTS 96
static char g_verdicts[MAX_VERDICTS][40];
static int g_verdict_pass[MAX_VERDICTS];
static int g_verdict_count;

void res_init(void) {
    kv_init(&g_kv, g_res_buf, sizeof(g_res_buf));
}

int res_open_file(void) {
    char dir[208];
    snprintf(dir, sizeof(dir), "%sresults", g_env.dir);
    sceIoMkdir(dir, 0777);
    ScePspDateTime t;
    memset(&t, 0, sizeof(t));
    sceRtcGetCurrentClockLocalTime(&t);
    snprintf(g_env.result_path, sizeof(g_env.result_path), "%s/%s_%04d%02d%02d_%02d%02d%02d.txt", dir, BENCH_NAME,
             t.year, t.month, t.day, t.hour, t.minute, t.second);
    const SceUID fd = sceIoOpen(g_env.result_path, PSP_O_WRONLY | PSP_O_CREAT | PSP_O_TRUNC, 0777);
    if (fd < 0) {
        g_res_fd_ok = 0;
        return fd;
    }
    sceIoClose(fd);
    g_res_fd_ok = 1;
    return 0;
}

// Appends n bytes to the result file (open, write, close: a close commits the FAT entry, so
// what was written survives a hang that forces the owner to hold POWER).
static void res_append(const char *p, size_t n) {
    const SceUID fd = sceIoOpen(g_env.result_path, PSP_O_WRONLY | PSP_O_CREAT | PSP_O_APPEND, 0777);
    if (fd >= 0) {
        sceIoWrite(fd, p, n);
        sceIoClose(fd);
    }
}

static int g_sync_rc_recorded;

// Flushes the device that holds the result file (e.g. "ms0:"); belt and braces after the close.
static int res_sync(void) {
    char dev[16];
    const char *colon = strchr(g_env.result_path, ':');
    if (!colon || (size_t)(colon - g_env.result_path) + 2 > sizeof(dev)) {
        return -1;
    }
    memcpy(dev, g_env.result_path, (size_t)(colon - g_env.result_path) + 1);
    dev[colon - g_env.result_path + 1] = '\0';
    return sceIoSync(dev, 0);
}

void res_flush(void) {
    wd_kick();
    size_t n;
    const char *p = kv_pending(&g_kv, &n);
    if (n == 0) {
        return;
    }
    g_res_busy = 1;
    // stdout first: PPSSPPHeadless collects it, on hardware it goes nowhere.
    fwrite(p, 1, n, stdout);
    fflush(stdout);
    if (g_res_fd_ok) {
        res_append(p, n);
    }
    const int overflow = g_kv.overflow;
    kv_clear(&g_kv);
    if (overflow) {
        char saved[sizeof(g_kv.prefix)];
        memcpy(saved, g_kv.prefix, sizeof(saved));
        g_kv.prefix[0] = '\0';
        g_kv.overflow = 0;
        kv_int(&g_kv, "bench.result_buffer_overflow", 1);
        memcpy(g_kv.prefix, saved, sizeof(saved));
    }
    g_res_busy = 0;
}

void res_prefix_save(char *buf, size_t n) {
    snprintf(buf, n, "%s", g_kv.prefix);
}

void res_prefix(const char *fmt, ...) {
    char p[96];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(p, sizeof(p), fmt, ap);
    va_end(ap);
    kv_set_prefix(&g_kv, p);
}

// A line that does not fit forces a flush, then is retried once.
#define RES_EMIT(call)                                                                                                 \
    do {                                                                                                               \
        wd_kick();                                                                                                     \
        g_res_busy = 1;                                                                                                \
        if ((call) != 0) {                                                                                             \
            g_kv.overflow = 0;                                                                                         \
            res_flush();                                                                                               \
            g_res_busy = 1;                                                                                            \
            (void)(call);                                                                                              \
        }                                                                                                              \
        g_res_busy = 0;                                                                                                \
    } while (0)

void res_int(const char *key, long long v) {
    RES_EMIT(kv_int(&g_kv, key, v));
}

void res_hex(const char *key, uint32_t v) {
    RES_EMIT(kv_hex32(&g_kv, key, v));
}

void res_milli(const char *key, long long v) {
    RES_EMIT(kv_milli(&g_kv, key, v));
}

void res_str(const char *key, const char *s) {
    RES_EMIT(kv_str(&g_kv, key, s));
}

void res_summary(const char *key, uint32_t *samples, int n, Summary *out) {
    Summary s;
    summarize(samples, n, &s);
    char k[96];
    snprintf(k, sizeof(k), "%s.n", key);
    res_int(k, s.n);
    snprintf(k, sizeof(k), "%s.min", key);
    res_int(k, s.min);
    snprintf(k, sizeof(k), "%s.p50", key);
    res_int(k, s.p50);
    snprintf(k, sizeof(k), "%s.p99", key);
    res_int(k, s.p99);
    snprintf(k, sizeof(k), "%s.max", key);
    res_int(k, s.max);
    snprintf(k, sizeof(k), "%s.mean", key);
    res_milli(k, s.mean_milli);
    if (out) {
        *out = s;
    }
}

void res_error(const char *msg) {
    char saved[sizeof(g_kv.prefix)];
    memcpy(saved, g_kv.prefix, sizeof(saved));
    g_kv.prefix[0] = '\0';
    res_str("bench.error", msg);
    memcpy(g_kv.prefix, saved, sizeof(saved));
    res_flush();
    ui_status("ERROR: %s", msg);
}

void res_verdict(const char *key, int pass, const char *what) {
    res_str(key, pass ? "pass" : "fail");
    if (!pass) {
        g_failures++;
    }
    if (g_verdict_count < MAX_VERDICTS) {
        snprintf(g_verdicts[g_verdict_count], sizeof(g_verdicts[0]), "%s", what);
        g_verdict_pass[g_verdict_count] = pass;
        g_verdict_count++;
    }
    ui_status("  %s %s", pass ? "PASS" : "FAIL", what);
}

int res_failures(void) {
    return g_failures;
}

void res_print_summary(void) {
    int passed = 0, shown = 0;
    for (int i = 0; i < g_verdict_count; i++) {
        if (g_verdict_pass[i]) {
            passed++;
        } else if (shown < 24) {
            ui_status("FAIL %s", g_verdicts[i]);
            shown++;
        }
    }
    ui_status("%d of %d checks passed", passed, g_verdict_count);
}

// ---------------------------------------------------------------------------------------
// Screen: a scrolling status log on framebuffer 1 (the GE tests render elsewhere). Row 0 is
// the title; an owner-facing title adds a step line and a one-line banner ("NOW: ... - you do
// nothing" / "YOUR TURN: ..."); the bottom row shows the last breadcrumb. ui_page() replaces
// the log with a full-screen instruction in a 16x16 font until the next ui_repaint().

#define UI_LINES 33
#define UI_COLS  60
#define UI_ROWS  34 // 272 / 8
static char g_ui[UI_LINES][UI_COLS + 1];
static int g_ui_head, g_ui_count;
static int g_ui_ready;
static char g_ui_step[UI_COLS + 1];
static char g_ui_banner[UI_COLS + 1];
static int g_ui_banner_turn;
static char g_ui_stage[UI_COLS + 1];
static int g_page_active;

void ui_init(void) {
    pspDebugScreenInitEx(VRAM_UNCACHED(OFF_FB1), PSP_DISPLAY_PIXEL_FORMAT_8888, 0);
    sceDisplaySetMode(0, SCR_W, SCR_H);
    sceDisplaySetFrameBuf(VRAM_UNCACHED(OFF_FB1), FB_STRIDE, PSP_DISPLAY_PIXEL_FORMAT_8888,
                          PSP_DISPLAY_SETBUF_NEXTFRAME);
    g_ui_ready = 1;
    ui_repaint();
}

static void ui_draw_stage_row(void) {
    if (!g_ui_stage[0]) {
        return;
    }
    pspDebugScreenSetBase(VRAM_UNCACHED(OFF_FB1));
    pspDebugScreenSetXY(0, UI_ROWS - 1);
    pspDebugScreenSetBackColor(0xFF000000);
    pspDebugScreenSetTextColor(0xFF909090);
    pspDebugScreenPrintf("%-60.60s", g_ui_stage);
}

void ui_repaint(void) {
    if (!g_ui_ready) {
        return;
    }
    g_page_active = 0;
    pspDebugScreenSetBase(VRAM_UNCACHED(OFF_FB1));
    pspDebugScreenSetBackColor(0xFF000000);
    pspDebugScreenSetTextColor(0xFFFFFFFF);
    pspDebugScreenClear();
    pspDebugScreenSetXY(0, 0);
    pspDebugScreenSetTextColor(0xFF80FFFF);
    pspDebugScreenPrintf("%s%s  HOME = exit\n", BENCH_TITLE, g_env.smoke ? " [smoke]" : "");
    int rows = UI_ROWS - 1 - (g_ui_stage[0] ? 1 : 0);
    if (g_ui_step[0]) {
        pspDebugScreenSetTextColor(0xFFFFFFFF);
        pspDebugScreenPrintf("%.60s\n", g_ui_step);
        rows--;
    }
    if (g_ui_banner[0]) {
        pspDebugScreenSetTextColor(g_ui_banner_turn ? 0xFF00FFFF : 0xFF60FF60); // yellow / green
        pspDebugScreenPrintf("%.60s\n", g_ui_banner);
        rows--;
    }
    const int shown = g_ui_count < rows ? g_ui_count : rows;
    const int start = (g_ui_head - shown + UI_LINES) % UI_LINES;
    for (int i = 0; i < shown; i++) {
        const char *line = g_ui[(start + i) % UI_LINES];
        if (line[0] == '>') {
            pspDebugScreenSetTextColor(0xFF40E0FF); // owner instruction
        } else if (strstr(line, "FAIL")) {
            pspDebugScreenSetTextColor(0xFF6060FF);
        } else if (strstr(line, "PASS")) {
            pspDebugScreenSetTextColor(0xFF60FF60);
        } else {
            pspDebugScreenSetTextColor(0xFFFFFFFF);
        }
        pspDebugScreenPrintf("%s\n", line);
    }
    ui_draw_stage_row();
    sceDisplaySetFrameBuf(VRAM_UNCACHED(OFF_FB1), FB_STRIDE, PSP_DISPLAY_PIXEL_FORMAT_8888,
                          PSP_DISPLAY_SETBUF_NEXTFRAME);
}

void ui_status(const char *fmt, ...) {
    char line[160];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(line, sizeof(line), fmt, ap);
    va_end(ap);
    printf("# %s\n", line);
    size_t n = strlen(line);
    if (n > UI_COLS) {
        n = UI_COLS; // the screen is 60 columns; the full line went to stdout above
    }
    memcpy(g_ui[g_ui_head], line, n);
    g_ui[g_ui_head][n] = '\0';
    g_ui_head = (g_ui_head + 1) % UI_LINES;
    if (g_ui_count < UI_LINES) {
        g_ui_count++;
    }
    if (!g_page_active) { // a full-screen instruction stays up; the line is in the log
        ui_repaint();
    }
    ui_power_tick();
    wd_kick();
}

void ui_step(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(g_ui_step, sizeof(g_ui_step), fmt, ap);
    va_end(ap);
    printf("# == %s\n", g_ui_step);
    if (!g_page_active) {
        ui_repaint();
    }
}

static void ui_banner_set(int turn, const char *text) {
    g_ui_banner_turn = turn;
    snprintf(g_ui_banner, sizeof(g_ui_banner), "%.60s", text);
    printf("# %s\n", g_ui_banner);
    if (!g_page_active) {
        ui_repaint();
    }
}

void ui_banner_auto(const char *fmt, ...) {
    char what[160], line[200];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(what, sizeof(what), fmt, ap);
    va_end(ap);
    snprintf(line, sizeof(line), "NOW: %s - you do nothing", what);
    ui_banner_set(0, line);
}

void ui_banner_turn(const char *fmt, ...) {
    char what[160], line[200];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(what, sizeof(what), fmt, ap);
    va_end(ap);
    snprintf(line, sizeof(line), "YOUR TURN: %s", what);
    ui_banner_set(1, line);
}

// 16x16 text: the pspsdk debug font (libpspdebug's msx, 8 bytes per glyph, MSB = left pixel)
// doubled, written straight into framebuffer 1.
extern unsigned char msx[];

#define PAGE_SCALE 2
#define PAGE_COLS  (SCR_W / (8 * PAGE_SCALE)) // 30
#define PAGE_ROWS  (SCR_H / (8 * PAGE_SCALE)) // 17
#define PAGE_BG    0xFF401808u                // dark blue (ABGR)

static void page_text(int row, uint32_t fg, const char *text) {
    uint32_t *fb = (uint32_t *)VRAM_UNCACHED(OFF_FB1);
    const int y0 = row * 8 * PAGE_SCALE;
    for (int col = 0; col < PAGE_COLS; col++) {
        const unsigned char ch = (unsigned char)(text && (size_t)col < strlen(text) ? text[col] : ' ');
        const unsigned char *g = msx + (int)ch * 8;
        const int x0 = col * 8 * PAGE_SCALE;
        for (int r = 0; r < 8 * PAGE_SCALE; r++) {
            uint32_t *line = fb + (y0 + r) * FB_STRIDE + x0;
            const unsigned char bits = g[r / PAGE_SCALE];
            for (int c = 0; c < 8 * PAGE_SCALE; c++) {
                line[c] = (bits & (0x80 >> (c / PAGE_SCALE))) ? fg : PAGE_BG;
            }
        }
    }
}

void ui_page(const char *title, const char *const *lines, int n, const char *footer) {
    if (!g_ui_ready) {
        return;
    }
    g_page_active = 1;
    printf("# [page] %s\n", title);
    for (int i = 0; i < n; i++) {
        printf("#   %s\n", lines[i]);
    }
    for (int row = 0; row < PAGE_ROWS; row++) {
        if (row == 0) {
            page_text(row, 0xFF00FFFF, title); // yellow
        } else if (row >= 1 && row - 1 < n && row < PAGE_ROWS - 1) {
            page_text(row, 0xFFFFFFFF, lines[row - 1]);
        } else if (row == PAGE_ROWS - 1) {
            page_text(row, 0xFFFFFF80, footer ? footer : ""); // light cyan
        } else {
            page_text(row, 0xFFFFFFFF, "");
        }
    }
    sceDisplaySetFrameBuf(VRAM_UNCACHED(OFF_FB1), FB_STRIDE, PSP_DISPLAY_PIXEL_FORMAT_8888,
                          PSP_DISPLAY_SETBUF_NEXTFRAME);
}

void ui_page_footer(const char *fmt, ...) {
    if (!g_page_active) {
        return;
    }
    char text[96];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(text, sizeof(text), fmt, ap);
    va_end(ap);
    page_text(PAGE_ROWS - 1, 0xFFFFFF80, text);
}

static void final_page(void) {
    static char lines[PAGE_ROWS][PAGE_COLS + 1];
    const char *ptr[PAGE_ROWS];
    int n = 0, passed = 0, total = 0;
    snprintf(lines[n++], sizeof(lines[0]), "and tell Claude.");
    snprintf(lines[n++], sizeof(lines[0]), "%s", "");
    for (int i = 0; i < g_verdict_count; i++) {
        passed += g_verdict_pass[i];
        total++;
    }
    snprintf(lines[n++], sizeof(lines[0]), "%d of %d checks passed.", passed, total);
    for (int i = 0; i < g_verdict_count && n < PAGE_ROWS - 2; i++) {
        if (!g_verdict_pass[i]) {
            snprintf(lines[n++], sizeof(lines[0]), "FAIL %.25s", g_verdicts[i]);
        }
    }
    for (int i = 0; i < n; i++) {
        ptr[i] = lines[i];
    }
    ui_page("DONE - connect USB", ptr, n, "Press X to exit.");
}

void ui_power_tick(void) {
    // Keeps the auto-sleep and screen-dim timers from firing during a long run.
    scePowerTick(PSP_POWER_TICK_ALL);
}

void ui_prompt(const char *fmt, ...) {
    char line[160];
    line[0] = '>';
    line[1] = ' ';
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(line + 2, sizeof(line) - 2, fmt, ap);
    va_end(ap);
    ui_status("%s", line);
}

static uint32_t g_pad_prev;

uint32_t ui_poll_buttons(void) {
    static int init;
    if (!init) {
        init = 1;
        sceCtrlSetSamplingCycle(0);
        sceCtrlSetSamplingMode(PSP_CTRL_MODE_DIGITAL);
        SceCtrlData pad;
        sceCtrlPeekBufferPositive(&pad, 1);
        g_pad_prev = pad.Buttons; // buttons held at start do not count as presses
    }
    SceCtrlData pad;
    sceCtrlPeekBufferPositive(&pad, 1);
    const uint32_t pressed = pad.Buttons & ~g_pad_prev;
    g_pad_prev = pad.Buttons;
    return pressed;
}

uint32_t ui_wait_button(uint32_t mask, uint32_t timeout_ms) {
    const uint64_t t0 = now_us();
    ui_poll_buttons();
    while (now_us() - t0 < (uint64_t)timeout_ms * 1000) {
        const uint32_t b = ui_poll_buttons() & mask;
        if (b) {
            return b & (~b + 1); // lowest set bit
        }
        exit_checkpoint();
        sceKernelDelayThread(20 * 1000);
    }
    return 0;
}

// ---------------------------------------------------------------------------------------
// Clocks

int clock_apply(const Clock *c) {
    const int rc = scePowerSetClockFrequency(c->pll, c->cpu, c->bus);
    sceKernelDelayThread(100 * 1000);
    res_prefix("clock.%s.", c->tag);
    res_hex("set_rc", (uint32_t)rc);
    const int cpu = scePowerGetCpuClockFrequencyInt(), bus = scePowerGetBusClockFrequencyInt();
    res_int("cpu_mhz", cpu);
    res_int("bus_mhz", bus);
    // A CFW clock override can make scePowerSetClockFrequency a no-op; then every number
    // under this clock tag was measured at the wrong clock.
    const int ok = rc >= 0 && cpu == c->cpu && bus == c->bus;
    res_int("as_requested", ok);
    if (!ok) {
        ui_status("WARNING: clock %s requested, got cpu %d bus %d", c->tag, cpu, bus);
    }
    return rc;
}

// ---------------------------------------------------------------------------------------
// System information

static const char *model_name(int m) {
    switch (m) {
    case 0:
        return "PSP-1000 (01g)";
    case 1:
        return "PSP-2000 (02g)";
    case 2:
        return "PSP-3000 (03g)";
    case 3:
        return "PSP-3000 (04g)";
    case 4:
        return "PSP Go (05g)";
    case 6:
        return "PSP-3000 (07g)";
    case 8:
        return "PSP-3000 (09g)";
    case 10:
        return "PSP-E1000 (11g)";
    default:
        return "unknown";
    }
}

void sysinfo_record(void) {
    res_prefix("%s", "");
    res_str("format", BENCH_FORMAT);
    res_str("bench.build", __DATE__ " " __TIME__);
    res_str("bench.variant", BENCH_NAME);
    res_int("bench.sfo_memsize", BENCH_MEMSIZE);
    res_int("env.smoke", g_env.smoke);
    res_int("env.emulator", g_env.emulator);
    res_str("env.dir", g_env.dir);

    ScePspDateTime t;
    memset(&t, 0, sizeof(t));
    const int trc = sceRtcGetCurrentClockLocalTime(&t);
    char ts[40];
    snprintf(ts, sizeof(ts), "%04d-%02d-%02dT%02d:%02d:%02d", t.year, t.month, t.day, t.hour, t.minute, t.second);
    res_str("time.local", trc == 0 ? ts : "unavailable");

    const int devkit = sceKernelDevkitVersion();
    res_hex("fw.devkit", (uint32_t)devkit);
    char fw[16];
    snprintf(fw, sizeof(fw), "%d.%d%d", (devkit >> 24) & 0xF, (devkit >> 16) & 0xF, (devkit >> 8) & 0xF);
    res_str("fw.version", fw);

    const int model = kuKernelGetModel();
    res_hex("model.ku_get_model", (uint32_t)model);
    res_str("model.name", model_name(model));

    res_hex("ark.hen_version", (uint32_t)sctrlHENGetVersion());
    res_hex("ark.hen_minor", (uint32_t)sctrlHENGetMinorVersion());
    static SEConfig cfg;
    memset(&cfg, 0, sizeof(cfg));
    const int crc = sctrlSEGetConfigEx(&cfg, (int)sizeof(SEConfigARK));
    res_hex("ark.config_rc", (uint32_t)crc);
    // Raw bytes too, so the layout can be decoded later even if the struct changed.
    char raw[2 * sizeof(SEConfigARK) + 1];
    const uint8_t *b = (const uint8_t *)&cfg;
    for (size_t i = 0; i < sizeof(SEConfigARK); i++) {
        snprintf(raw + 2 * i, 3, "%02x", b[i]);
    }
    res_str("ark.config_raw", raw);
    if (crc >= 0 && cfg.ark.magic == ARK_CONFIG_MAGIC) {
        res_int("ark.cpubus_clock", cfg.ark.cpubus_clock);
        res_int("ark.custom_cpu_clock", cfg.ark.custom_cpu_clock);
        res_int("ark.custom_bus_clock", cfg.ark.custom_bus_clock);
        res_int("ark.msspeed", cfg.ark.msspeed);
        res_int("ark.high_memory_use", cfg.ark.high_memory_use);
        res_int("ark.iso_cache_type", cfg.ark.iso_cache_type);
        res_int("ark.iso_cache_size_kb", cfg.ark.iso_cache_size_kb);
        res_int("ark.iso_cache_num", cfg.ark.iso_cache_num);
        res_int("ark.iso_cache_partition", cfg.ark.iso_cache_partition);
    }
    res_int("clock.start.cpu_mhz", scePowerGetCpuClockFrequencyInt());
    res_int("clock.start.bus_mhz", scePowerGetBusClockFrequencyInt());
}

// ---------------------------------------------------------------------------------------
// Memory

extern SceUID __psp_heap_blockid; // libcglue: the heap block, created on the first malloc
extern char _ftext[], _end[];

void mem_early(MemEarly *m) {
    m->total_free_start = sceKernelTotalFreeMemSize();
    m->max_free_start = sceKernelMaxFreeMemSize();
    m->heap_preexisting = __psp_heap_blockid > 0;
}

// The pointer escapes through a volatile so the compiler cannot fold malloc/free away.
static void *volatile g_probe_sink;

static int largest_malloc(void) {
    int lo = 0, hi = 64 * 1024 * 1024;
    while (hi - lo > 4096) {
        const int mid = lo + (hi - lo) / 2;
        g_probe_sink = malloc((size_t)mid);
        if (g_probe_sink) {
            free(g_probe_sink);
            g_probe_sink = NULL;
            lo = mid;
        } else {
            hi = mid;
        }
    }
    return lo;
}

static int largest_partition_block(void) {
    int lo = 0, hi = 64 * 1024 * 1024;
    while (hi - lo > 4096) {
        const int mid = lo + (hi - lo) / 2;
        const SceUID id = sceKernelAllocPartitionMemory(2, "bench_probe", PSP_SMEM_Low, (SceSize)mid, NULL);
        if (id >= 0) {
            sceKernelFreePartitionMemory(id);
            lo = mid;
        } else {
            hi = mid;
        }
    }
    return lo;
}

long long mem_app_ram_estimate(const MemEarly *m) {
    return (long long)m->total_free_start + (m->heap_preexisting ? BENCH_HEAP_KB * 1024 : 0) + BENCH_STACK_KB * 1024 +
           (long long)(_end - _ftext);
}

void mem_record(const MemEarly *m) {
    res_prefix("mem.");
    // At main() the user partition already holds this EBOOT's image, its main thread
    // stack and the fixed libc heap; everything else is free.
    res_int("total_free_at_start", m->total_free_start);
    res_int("max_free_at_start", m->max_free_start);
    res_int("heap_created_before_main", m->heap_preexisting);
    res_int("libc_heap_bytes", BENCH_HEAP_KB * 1024);
    res_int("main_stack_bytes", BENCH_STACK_KB * 1024);
    res_int("image_bytes", (long long)(_end - _ftext));
    // What an application of this size can use: free memory plus what the bench itself
    // holds (heap if already created, stack, image). Kernel-side per-module structures
    // are not counted.
    res_int("app_ram_estimate", mem_app_ram_estimate(m));
    res_int("malloc_largest_in_heap", largest_malloc());
    res_int("partition2_largest_block", largest_partition_block());
    void *vptr = NULL;
    int vsize = 0;
    const int vrc = sceKernelVolatileMemTryLock(0, &vptr, &vsize);
    res_hex("volatile_lock_rc", (uint32_t)vrc);
    if (vrc == 0) {
        res_hex("volatile_addr", (uint32_t)(uintptr_t)vptr);
        res_int("volatile_size", vsize);
        sceKernelVolatileMemUnlock(0);
    }
}

// ---------------------------------------------------------------------------------------
// Breadcrumbs and the watchdog
//
// bc_stage() writes "stage=<n>:<name>" and every pending result line to the card (file closed,
// device synced) before a risky call: after a hang the last stage line names the call that
// never returned. The watchdog thread (highest priority of the program) fires when the main
// thread makes no progress for WD_TIMEOUT_S of awake time: it appends watchdog.* lines and
// returns to the XMB with sceKernelExitGame, so the owner does not have to hold POWER (which
// unloads ARK-4). Progress = any breadcrumb, checkpoint, result line, status line or GE sync;
// owner prompts and long measurements all pass through those. A hang with interrupts off
// (a CPU exception, for one) stops the watchdog too; the breadcrumbs still tell where.

#define WD_TIMEOUT_S 20
#define WD_TICK_US   250000u
#define WD_GAP_US    2000000u

static volatile int g_stage_no;
static char g_stage_name[96];
static volatile int g_progress;
static WdState g_wd;
static volatile int g_wd_started;

void wd_kick(void) {
    if (g_wd_started) {
        wd_feed(&g_wd, sceKernelGetSystemTimeLow());
    }
}

void bc_progress(int v) {
    g_progress = v;
}

void bc_stage(const char *fmt, ...) {
    char name[96];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(name, sizeof(name), fmt, ap);
    va_end(ap);
    memcpy(g_stage_name, name, sizeof(g_stage_name)); // the name first: the watchdog reads it by number
    g_progress = 0;
    g_stage_no++;
    char line[128];
    snprintf(line, sizeof(line), "%d:%s", g_stage_no, name);
    char saved[sizeof(g_kv.prefix)];
    res_prefix_save(saved, sizeof(saved));
    res_prefix("%s", "");
    res_str("stage", line);
    res_flush();
    if (g_res_fd_ok) {
        const int rc = res_sync();
        if (!g_sync_rc_recorded) {
            g_sync_rc_recorded = 1;
            res_hex("bench.io_sync_rc", (uint32_t)rc); // goes out with the next flush
        }
    }
    res_prefix("%s", saved);
    snprintf(g_ui_stage, sizeof(g_ui_stage), "stage %.54s", line);
    if (g_ui_ready && !g_page_active) {
        ui_draw_stage_row();
    }
    wd_kick();
}

static void wd_fire(uint32_t stalled_us) {
    static char buf[1024];
    static KvBuf kb;
    kv_init(&kb, buf, sizeof(buf));
    char st[128];
    snprintf(st, sizeof(st), "%d:%s", g_stage_no, g_stage_no ? g_stage_name : "(none)");
    kv_int(&kb, "watchdog.fired", 1);
    kv_str(&kb, "watchdog.stage", st);
    kv_int(&kb, "watchdog.progress", g_progress);
    kv_int(&kb, "watchdog.stalled_ms", stalled_us / 1000);
    kv_int(&kb, "watchdog.timeout_s", WD_TIMEOUT_S);
    kv_int(&kb, "bench.watchdog_exit", 1);
    size_t n;
    if (g_res_fd_ok) {
        // The main thread is stuck; if it is not inside the result buffer, its pending lines
        // (measured since the last flush) go out first.
        if (!g_res_busy) {
            size_t pn;
            const char *pp = kv_pending(&g_kv, &pn);
            if (pn) {
                res_append(pp, pn);
            }
        }
        const char *p = kv_pending(&kb, &n);
        res_append(p, n);
        res_sync();
    }
    const char *p = kv_pending(&kb, &n);
    fwrite(p, 1, n, stdout);
    fflush(stdout);
    char l3[40], l4[40];
    snprintf(l3, sizeof(l3), "Stuck at stage %d:", g_stage_no);
    snprintf(l4, sizeof(l4), "%.30s", g_stage_no ? g_stage_name : "(none)");
    const char *lines[] = {
        "", "No progress for 20 seconds.", "", l3, l4, "", "Results are saved.", "Going back to the PSP menu."};
    ui_page("WATCHDOG", lines, (int)(sizeof(lines) / sizeof(lines[0])), "Then tell Claude.");
    sceKernelDelayThread(4 * 1000 * 1000);
    sceKernelExitGame();
}

static int wd_thread(SceSize args, void *argp) {
    (void)args;
    (void)argp;
    for (;;) {
        sceKernelDelayThread(WD_TICK_US);
        if (!g_wd_started) {
            continue; // disarmed: the title is exiting
        }
        const uint32_t now = sceKernelGetSystemTimeLow();
        if (wd_tick(&g_wd, now, g_stage_no)) {
            wd_fire(now - g_wd.last_feed);
        }
    }
    return 0;
}

void wd_start(void) {
    wd_init(&g_wd, sceKernelGetSystemTimeLow(), WD_TIMEOUT_S * 1000000u, WD_GAP_US);
    // 0x10: above every other thread of the bench (callbacks 0x11, audio 0x12).
    const SceUID th = sceKernelCreateThread("bench_watchdog", wd_thread, 0x10, 0x4000, PSP_THREAD_ATTR_USER, NULL);
    const int rc = th >= 0 ? sceKernelStartThread(th, 0, NULL) : th;
    g_wd_started = th >= 0 && rc >= 0;
    char saved[sizeof(g_kv.prefix)];
    res_prefix_save(saved, sizeof(saved));
    res_prefix("watchdog.");
    res_int("armed", g_wd_started);
    res_int("timeout_s", WD_TIMEOUT_S);
    res_prefix("%s", saved);
}

void wd_record(void) {
    res_prefix("watchdog.");
    res_int("max_stall_ms", g_wd.max_stall_us / 1000);
    res_int("max_stall_stage", g_wd.max_stall_stage);
    res_int("suspend_gaps", g_wd.suspend_gaps);
    g_wd_started = 0; // bench_finish: the run is over, the exit itself is not watched
}
