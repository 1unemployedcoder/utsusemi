// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: PPSSPP answers devctl 3 of the "emulator:" device with 1 (observed by the Stage 0 bench, black box).
// The Check 3 program's entry (README.md beside this file): boot of the engine modules it drives, the converted
// package if the card holds one, the result file and the watchdog, the item menu (or select.txt in smoke mode), the
// items in the order that keeps each one's conditions and lets the owner leave early: item 10 before snd opens its
// decoders, the regression probes and item 13 before the mixer runs (a quarter of a minute), then the owner's items 6
// and 7 behind a page that waits for him with a sound cue (the sleep test first: a PSP that powers off there costs him
// a minute, not his answers), then a page that lets him go, then the automatic items (the card's test file before the
// reader uses it); the final page. Link mode (the Mac over PSPLink, ruling LR-162): only the named automatic entries,
// no page waiting for a button, the results in the program's folder (host0:/<run>/ on the Mac), and at the end the
// program gives back what it holds and unloads itself (unload.c), never back to the system menu.

#include <stdio.h>
#include <string.h>

#include <pspiofilemgr.h>
#include <pspkernel.h>

#include "base/us_assert.h"
#include "diag/diag.h"
#include "dlg/dlg.h"
#include "gen/us_budget.h"
#include "gpu/gpu.h"
#include "hw.h"
#include "hw_int.h"
#include "io/io.h"
#include "pad/pad.h"
#include "sys/sys.h"

PSP_MODULE_INFO("utsusemi_check3", PSP_MODULE_USER, 1, 0);
PSP_MAIN_THREAD_ATTR(THREAD_ATTR_USER);
PSP_MAIN_THREAD_PRIORITY(US_BUDGET_THREAD_US_MAIN_PRIORITY);
PSP_MAIN_THREAD_STACK_SIZE_KB(US_BUDGET_THREAD_US_MAIN_STACK_BYTES / 1024u);
PSP_HEAP_SIZE_KB(64);

#define WORK_BYTES (12u << 20)
#define PATH_BYTES 192u
#define EMULATOR   3

// An entry of the menu: a Check 3 item or the regression probes.
typedef struct entry_t {
    const char *id;    // its name in select.txt and the results
    const char *label; // its line on the menu page (at most 28 characters)
    void (*run)(void);
    bool owner;       // it needs the owner at the PSP
    uint32_t minutes; // about how long it runs, rounded up (owner's items: with his answers)
} entry_t;

static void reg_all(void) {
    hw_reg_ge();
    hw_reg_ge2();
    hw_reg_snd();
    hw_reg_mp3();
    hw_reg_sys();
}

// The order of a whole run; the minutes of the automatic entries from the first PSP run's c3.run.<id>.seconds
// (2026-12-07), the owner's estimated (item 13's: a few dozen grains, before the mixer runs as the probes do).
static const entry_t k_entries[] = {
    {"10", "10 MP3 decoders 5 and 6", hw_item10, false, 1u},
    {"9", "9  eDRAM 4 MiB", hw_item9, false, 1u},
    {"reg", "R  regression probes", reg_all, false, 1u},
    {"13", "13 SAS end flags (key-off)", hw_item13, false, 1u},
    {"6", "6  sleep + dialog (YOU)", hw_item6, true, 3u},
    {"7", "7  ear and eye (YOU)", hw_item7, true, 10u},
    {"8", "8  card tile reads", hw_item8, false, 2u},
    {"2", "2  cross-fades and masks", hw_item2, false, 1u},
    {"1", "1  blur cost and error", hw_item1, false, 15u},
    {"4", "4  colour filter in place", hw_item4, false, 7u},
    {"3", "3  worst frames", hw_item3, false, 19u},
    {"5", "5  movies", hw_item5, false, 22u},
    {"11", "11 save loads (Continue)", hw_item11, false, 1u},
    {"12", "12 GE rates", hw_item12, false, 3u},
};
#define ENTRIES (sizeof k_entries / sizeof k_entries[0])

static struct {
    us_mem_arena_t work;
    us_mem_arena_t snd;
    us_mem_arena_t audio;
    us_dma_buf_t media;
    bool booted;
} s;

us_dma_buf_t hw_take(uint32_t bytes) {
    us_dma_buf_t b = {NULL, 0};
    US_ASSERT(us_mem_arena_take_dma(&s.work, bytes, &b) == US_OK);
    return b;
}

uint32_t hw_mark(void) {
    return s.work.used;
}

void hw_release(uint32_t mark) {
    US_ASSERT(mark <= s.work.used);
    s.work.used = mark;
}

us_mem_arena_t *hw_arena_snd(void) {
    return &s.snd;
}

us_mem_arena_t *hw_arena_audio(void) {
    return &s.audio;
}

us_dma_buf_t hw_media(void) {
    return s.media;
}

// Link mode: the program's folder holds link.txt (the entries to run, ids separated by spaces or lines): the Mac
// started it over PSPLink with that folder, a Mac folder served as host0:, as its argv[1]. Its measurements read the
// card's data (the package, c3pack.bin, the media) from the card's Check 3 folder, or from the folder link.txt names
// on a line `data <folder>`; the media missing there come from the Mac's folder (hw_file_load).
#define CARD_DIR "ms0:/PSP/GAME/utsusemi_check3"
static bool s_link;

static us_sys_thread_t s_main; // the main thread (the program's end is its)

// The program's end: the system menu, or in link mode the program gives back what it holds and unloads itself, so
// PSPLink's shell carries on and the next link run needs no reset (unload.c; ruling LR-178); the emulator, which has
// no PSPLink, ends the run there.
US_NORETURN static void leave(void) {
    if (!s_link) {
        us_sys_exit();
    }
    hw_link_end();
}

// A failed US_ASSERT: its place in the results and diag's crash record, then the system menu, or in link mode the
// run's end (leave). Another thread's assert in a link run only stops that thread: the main thread's end gives
// everything back (its sweep ends the stopped thread), where two threads ending the run at once could not.
static void on_panic(const us_panic_t *p) {
    char v[96];
    (void)snprintf(v, sizeof v, "%s:%lu %s", p->file, (unsigned long)p->line, us_err_name(p->err));
    hw_put("c3.panic", v);
    hw_flush();
    us_diag_crash(p->err, p->file, p->line);
    if (s_link && us_sys_thread_self().id != s_main.id) {
        for (;;) {
            us_sys_sleep_us(1000000u);
        }
    }
    leave();
}

static bool emulator(void) {
    unsigned int emu = 0;
    return sceIoDevctl("emulator:", EMULATOR, NULL, 0, &emu, sizeof emu) == 0 && emu == 1u;
}

static void arena(uint32_t bytes, us_mem_arena_t *a) {
    void *mem = NULL;
    US_ASSERT(us_sys_mem_alloc(bytes, &mem) == US_OK);
    us_mem_arena_init(a, mem, bytes);
}

static void boot(const char *dir, const char *data) {
    hw_link_boot(); // before anything takes memory or starts a thread
    hw_run_init(dir, data, emulator());
    us_panic_set_hook(on_panic);
    hw_frame_open();
    hw_put("c3.format", "utsusemi-check3/1");
    hw_put("c3.mode", hw_smoke() ? "smoke (PPSSPP: reduced counts, owner steps skipped; not hardware numbers)" : "psp");
    US_ASSERT(us_sys_init() == US_OK);
    us_dlg_init(); // the system's settings the items' saves hand the utility
    const us_sys_clock_t clk = us_sys_clock_assert();
    hw_put_u("c3.clock.cpu_mhz", clk.cpu_mhz);
    hw_put_u("c3.clock.bus_mhz", clk.bus_mhz);
    hw_put_u("c3.clock.as_requested", clk.as_requested ? 1u : 0u);
    hw_put_x("c3.fw", (uint32_t)sceKernelDevkitVersion());
    arena(WORK_BYTES, &s.work);
    us_mem_arena_t a;
    arena(US_BUDGET_GPU_BYTES, &a);
    US_ASSERT(us_gpu_init(&a) == US_OK);
    char crash[PATH_BYTES];
    (void)snprintf(crash, sizeof crash, "%s/results/crash.txt", dir);
    arena(US_BUDGET_DIAG_BYTES, &a);
    US_ASSERT(us_diag_init(&a, crash) == US_OK);
    arena(US_BUDGET_SND_BYTES, &s.snd);
    arena(US_BUDGET_AUDIO_BYTES, &s.audio);
    us_mem_arena_t media;
    arena(US_BUDGET_SHARED_MEDIA_BYTES + US_DMA_ALIGN, &media);
    US_ASSERT(us_mem_arena_take_dma(&media, US_BUDGET_SHARED_MEDIA_BYTES, &s.media) == US_OK);
    hw_pkg_boot(); // pack starts io (C-THR-3); the cache's pool takes what the arenas above left
    // the descriptors the packs share (the firmware refuses an open past its own limit) and those open now
    hw_put_u("c3.io.firmware_open_files", US_BUDGET_IO_FIRMWARE_OPEN_FILES);
    hw_put_u("c3.io.open_files_max", US_BUDGET_IO_OPEN_FILES_MAX);
    hw_put_u("c3.io.descriptors", us_io_stats().descriptors);
    hw_page_init();
    hw_seeds_load();
    hw_item6_boot(); // an earlier run that powered off in item 6's locked sleep
    const us_sys_thread_desc_t wd = {US_BUDGET_THREAD_US_WDOG_NAME, US_BUDGET_THREAD_US_WDOG_PRIORITY,
                                     US_BUDGET_THREAD_US_WDOG_STACK_BYTES};
    us_sys_thread_t th;
    US_ASSERT(us_sys_thread_start(&wd, us_diag_wdog_thread, NULL, &th) == US_OK);
    us_diag_thread_add(US_DIAG_WDOG, th);
    hw_put_u("c3.watchdog_timeout_s", US_BUDGET_DIAG_WATCHDOG_TIMEOUT_S);
    hw_flush();
    s.booted = true;
}

static void run_entry(const entry_t *e) {
    char k[32];
    (void)snprintf(k, sizeof k, "c3.run.%s", e->id);
    if (!e->owner) { // the owner's items show their own pages at once
        char l4[32];
        (void)snprintf(l4, sizeof l4, "About %lu min.", (unsigned long)e->minutes);
        const char *lines[] = {
            e->label, "", "Measuring: no buttons.", l4, "", "The screen may show test", "pictures meanwhile."};
        hw_page(HW_TONE_AUTO, "NOW: Check 3", lines, 7, "HOME = stop (results kept)");
    }
    const uint64_t t0 = hw_now_us();
    hw_put(k, "start");
    e->run();
    (void)snprintf(k, sizeof k, "c3.run.%s.seconds", e->id);
    hw_put_u(k, (uint32_t)((hw_now_us() - t0) / 1000000u));
    (void)snprintf(k, sizeof k, "c3.run.%s.io_evictions", e->id); // since boot: each one a reopen
    hw_put_u(k, us_io_stats().evictions);
    hw_flush();
}

static void final_page(void) {
    uint32_t passed = 0;
    uint32_t failed = 0;
    hw_verdict_counts(&passed, &failed);
    static char text[15][32]; // a page's lines (hw_page): three of counts, an item's branch each, the last
    const char *lines[15];
    uint32_t n = 0;
    (void)snprintf(text[n++], sizeof text[0], "%lu checks passed,", (unsigned long)passed);
    (void)snprintf(text[n++], sizeof text[0], "%lu failed (a fail is", (unsigned long)failed);
    (void)snprintf(text[n++], sizeof text[0], "a result too).");
    for (uint32_t i = 1; i < HW_ITEMS && n < 14u; i++) {
        if (hw_branch_of(i)[0] != '\0') {
            (void)snprintf(text[n++], sizeof text[0], "Item %lu: %s", (unsigned long)i, hw_branch_of(i));
        }
    }
    (void)snprintf(text[n++], sizeof text[0], "Send results/ to Claude.");
    for (uint32_t i = 0; i < n; i++) {
        lines[i] = text[i];
    }
    hw_page(HW_TONE_DONE, "DONE - connect USB", lines, n, "START: back to the menu");
}

// The entry of id `word` appended to out[*n] (`automatic`: an owner's entry refused, recorded in c3.link.refused).
static void pick(const char *word, bool automatic, const entry_t **out, uint32_t *n) {
    for (uint32_t i = 0; i < ENTRIES && *n < ENTRIES; i++) {
        if (strcmp(word, k_entries[i].id) != 0) {
            continue;
        }
        if (automatic && k_entries[i].owner) {
            hw_put("c3.link.refused", k_entries[i].id); // the owner is not at the PSP in a link run
            return;
        }
        out[(*n)++] = &k_entries[i];
    }
}

// The entries a file in the program's folder names (select.txt in smoke mode, link.txt for a link run), by id,
// separated by spaces or lines; their count (0: no such file).
static uint32_t read_select(const char *dir, const char *name, bool automatic, const entry_t **out) {
    char path[PATH_BYTES];
    (void)snprintf(path, sizeof path, "%s/%s", dir, name);
    FILE *f = fopen(path, "r");
    if (f == NULL) {
        return 0;
    }
    char word[PATH_BYTES];
    uint32_t n = 0;
    bool folder = false; // the word after `data`: link.txt's data folder (link_data)
    while (n < ENTRIES && fscanf(f, "%191s", word) == 1) {
        if (!folder && strcmp(word, "data") != 0) {
            pick(word, automatic, out, &n);
        }
        folder = !folder && strcmp(word, "data") == 0;
    }
    (void)fclose(f);
    return n;
}

// Whether `dir` holds link.txt (a link run), and its data folder into data[bytes]: the card's Check 3 folder, or the
// folder of a line `data <folder>` (a trailing slash dropped); the ids are read_select's.
static bool link_data(const char *dir, char *data, size_t bytes) {
    char path[PATH_BYTES];
    (void)snprintf(path, sizeof path, "%s/link.txt", dir);
    FILE *f = fopen(path, "r");
    if (f == NULL) {
        return false;
    }
    (void)snprintf(data, bytes, "%s", CARD_DIR);
    char word[PATH_BYTES];
    bool next = false;
    while (fscanf(f, "%191s", word) == 1) {
        if (next) {
            const size_t len = strlen(word);
            word[len > 0u && word[len - 1u] == '/' ? len - 1u : len] = '\0';
            (void)snprintf(data, bytes, "%s", word);
        }
        next = strcmp(word, "data") == 0;
    }
    (void)fclose(f);
    return true;
}

// The menu's lines on a page (hw_page's 15): with more, the page shows the window of them that holds the cursor.
#define MENU_LINES 15u

static void menu_page(uint32_t cursor) {
    static char text[ENTRIES + 2u][32];
    const char *lines[ENTRIES + 2u];
    uint32_t minutes = 0;
    for (uint32_t i = 0; i < ENTRIES; i++) {
        minutes += k_entries[i].minutes;
    }
    (void)snprintf(text[0], sizeof text[0], "%c ALL (you first; ~%lu min)", cursor == 0u ? '>' : ' ',
                   (unsigned long)minutes);
    for (uint32_t i = 0; i < ENTRIES; i++) {
        (void)snprintf(text[i + 1u], sizeof text[0], "%c %s", cursor == i + 1u ? '>' : ' ', k_entries[i].label);
    }
    (void)snprintf(text[ENTRIES + 1u], sizeof text[0], "%c EXIT", cursor == ENTRIES + 1u ? '>' : ' ');
    const uint32_t total = ENTRIES + 2u;
    const uint32_t first = total > MENU_LINES && cursor >= MENU_LINES ? cursor + 1u - MENU_LINES : 0u;
    const uint32_t shown = total - first < MENU_LINES ? total - first : MENU_LINES;
    for (uint32_t i = 0; i < shown; i++) {
        lines[i] = text[first + i];
    }
    char foot[32];
    (void)snprintf(foot, sizeof foot, "UP/DOWN, %s = run", hw_confirm_name());
    hw_page(HW_TONE_TURN, "CHECK 3 - choose", lines, shown, foot);
}

// The page before the owner's first item: it waits for him without a limit, with a sound cue. `own` and `after`:
// the minutes of his items and of the automatic ones after them.
static void owner_gate(uint32_t own, uint32_t after) {
    hw_load_quiet(); // the mixer up for the cue and item 7's sounds, the load's sounds off
    char para[160];
    (void)snprintf(para, sizeof para,
                   "Questions for you start now: about %lu minutes of listening, looking and a "
                   "sleep test. Then about %lu minutes run by themselves.",
                   (unsigned long)own, (unsigned long)after);
    const char *lines[] = {"Press O or X when you are", "at the PSP. It beeps every", "few seconds until then."};
    hw_page_para(HW_TONE_TURN, "YOUR TURN: COME TO THE PSP", para, lines, 3, "O or X = I am here");
    if (!hw_interactive()) {
        hw_skip("c3.ready", "smoke mode (no owner; pad.txt scripts one)");
        return;
    }
    const uint64_t t0 = hw_now_us();
    const uint32_t b = hw_wait_cued(US_PAD_CONFIRM | US_PAD_CANCEL);
    hw_put("c3.ready", b != 0u ? "the owner is at the PSP" : "no press");
    hw_put_u("c3.ready.wait_s", (uint32_t)((hw_now_us() - t0) / 1000000u));
    hw_flush();
}

// The page after the owner's last item when automatic ones follow (`after` minutes of them): he may leave.
static void owner_done(uint32_t after) {
    char para[160];
    (void)snprintf(para, sizeof para,
                   "The rest runs by itself: about %lu minutes. You can leave the PSP; keep it on "
                   "and charging. At the end it shows DONE.",
                   (unsigned long)after);
    const char *lines[] = {"Just wait - no buttons."};
    hw_page_para(HW_TONE_DONE, "THANK YOU - YOU ARE DONE", para, lines, 1, "no buttons");
    const uint64_t t0 = hw_now_us();
    while (hw_now_us() - t0 < (hw_smoke() ? 500u : 10000u) * 1000ull) {
        hw_tick();
        us_sys_sleep_us(20000u);
    }
}

// Runs the entries in their order: the owner's gate before his first one, his release after his last one.
static void run_list(const entry_t *const *list, uint32_t n) {
    char order[64] = "";
    uint32_t first = n;
    uint32_t last = n;
    uint32_t own = 0;
    uint32_t after = 0;
    for (uint32_t i = 0; i < n; i++) {
        const size_t len = strlen(order);
        (void)snprintf(order + len, sizeof order - len, "%s%s", len > 0u ? " " : "", list[i]->id);
        first = list[i]->owner && first == n ? i : first;
        last = list[i]->owner ? i : last;
        own += list[i]->owner ? list[i]->minutes : 0u;
    }
    for (uint32_t i = last + 1u; i < n && last < n; i++) {
        after += list[i]->minutes;
    }
    hw_put("c3.run.order", order);
    for (uint32_t i = 0; i < n; i++) {
        if (i == first) {
            owner_gate(own, after);
        }
        run_entry(list[i]);
        if (i == last && after > 0u) {
            owner_done(after);
        }
    }
}

static void run_all(void) {
    const entry_t *list[ENTRIES];
    for (uint32_t i = 0; i < ENTRIES; i++) {
        list[i] = &k_entries[i];
    }
    run_list(list, ENTRIES);
}

static void finish(void) {
    hw_page_report();
    hw_sense_report();
    hw_load_report();
    hw_put("c3.done", "1");
    hw_flush();
}

int main(int argc, char *argv[]) {
    s_main = us_sys_thread_self();
    const char *self = argc > 0 ? argv[0] : "";
    const char *slash = strrchr(self, '/');
    char dir[PATH_BYTES] = CARD_DIR;
    if (slash != NULL && (size_t)(slash - self) < sizeof dir) {
        memcpy(dir, self, (size_t)(slash - self));
        dir[slash - self] = '\0';
    }
    if (argc > 1 && strlen(argv[1]) < sizeof dir) { // the folder the Mac named (PSPLink: host0:/<run>/package/)
        (void)snprintf(dir, sizeof dir, "%s", argv[1]);
        const size_t len = strlen(dir);
        dir[len > 0u && dir[len - 1u] == '/' ? len - 1u : len] = '\0';
    }
    char data[PATH_BYTES];
    boot(dir, link_data(dir, data, sizeof data) ? data : dir);
    const entry_t *list[ENTRIES] = {NULL};
    const uint32_t links = read_select(dir, "link.txt", true, list);
    if (links > 0u) { // the Mac's run over PSPLink: no page waits for the owner; parked at the end (leave)
        s_link = true;
        hw_put("c3.link", "1");
        us_diag_wdog_disarm(); // its timeout returns to the system menu; the Mac watches a link run (psp.sh --follow)
        run_list(list, links);
        finish();
        us_diag_wdog_disarm();
        leave();
    }
    if (hw_smoke()) {
        const uint32_t n = read_select(dir, "select.txt", false, list);
        if (n == 0u) {
            run_all();
        } else {
            run_list(list, n);
        }
        final_page();
        finish();
        us_diag_wdog_disarm();
        us_sys_exit();
    }
    uint32_t cursor = 0;
    for (;;) {
        menu_page(cursor);
        const uint32_t b = hw_wait_button(US_PAD_UP | US_PAD_DOWN | US_PAD_CONFIRM, 3600u * 1000u);
        if (b == US_PAD_UP) {
            cursor = cursor == 0u ? (uint32_t)ENTRIES + 1u : cursor - 1u;
        } else if (b == US_PAD_DOWN) {
            cursor = cursor == ENTRIES + 1u ? 0u : cursor + 1u;
        } else if (b == US_PAD_CONFIRM && cursor == ENTRIES + 1u) {
            break;
        } else if (b == US_PAD_CONFIRM) {
            if (cursor == 0u) {
                run_all();
            } else {
                const entry_t *one = &k_entries[cursor - 1u];
                run_list(&one, 1u);
            }
            final_page();
            (void)hw_wait_button(US_PAD_START | US_PAD_CONFIRM, 600u * 1000u);
        }
    }
    finish();
    us_diag_wdog_disarm();
    us_sys_exit();
}
