// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The frame-counter build (testing.md T-HW-PERF; PLAN.md Stage 3: 60 fps on the whole slice, residency stalls,
// underruns): the product EBOOT (ui, the title, the player's pad, the product's clocks) with an end hook that writes
// perf.txt in the channel's folder (below) at each end app records (system.md section 6: a session's END or root
// return, the player's title, HOME's quit, a fatal error), never while a session plays (a write there would cost the
// frame it counts): the frames, the frames that missed their vblank, the vblanks they dropped, the most one frame took,
// the frames a stall held, diag's stall, clip-miss and underrun counters, the frame recorder's (app.h us_app_rec_t;
// render.md section 11: lane FLASH), the sessions, then the end record's fields one a line (why the session ended,
// its error and raw code, its root, its last op's unit, file and word, the newest message's and the scene's sites, the
// scene time, the play time, the suspends and resumes) and the channel's counters; and diag.txt beside it, diag's
// newest log lines (the sessions' starts and ends among them). The product's own perf.txt line is diag's (app.h
// us_app_env_t end); here the entry writes the file, so diag is given none. The recorder's dumps go to flash.log beside
// it (the run's first begins it afresh, the others append): the last frames as numbers, each time the recorder finds a
// stale frame (an earlier page shown again) or the run's first raced one, each time the owner marks a flash, and with
// perf.txt. The owner marks a flash by pressing the D-pad's lower-left corner (down and left at once, which nothing
// does while reading); while both are held the D-pad is kept from ui.
//
// The debug channel (us_test_hwlink.h; README.md beside this file): the pad script the Mac's driver writes, the
// telemetry it reads while the build runs (a frame row per frame, an op row per op), a frame dump as a picture when the
// script or a dump.req file beside it asks, the script's QUIT, and its FAULT (the probe of PSPLink's exception path).
// While a session plays main makes no file or link call (lane PERFIO: an open of dump.req main made over PSPLink's
// host0 once a second waited behind the channel's writer, a PSP session window's worst frames): the writer looks for
// dump.req, makes the picture from the frame main holds on screen, appends the recorder's text, puts the stdout events
// (us_test_hlwrite.h hl_errands); main writes perf.txt and diag.txt only at an end, as before. iowatch.c wraps every
// firmware file call the build links and counts main's in a session (perf.txt's hwlink_main_io; tools/slice.py hwcheck
// fails a run with any). The QUIT, and the end once a direct session is done, leave through app's exit path as
// HOME's quit does (us_app_quit, INV-SYS-10): the files written first, then the mixer halted, the loader parked with
// every file closed and the GE drained (the telemetry's `quiet` row). Started from the XMB the run then exits; a link
// run (PSPLink's `ld`: argv[1] given) never does, since PSPLink turns an exit into a reset that suspends every thread
// where it stands (ruling LR-256: a loader left reading the card then left PSPLink silent), but gives everything back
// and unloads itself as the Check 3 program does (linkend.h, ruling LR-257; the `link` row). Its folder, and that of
// every file this build writes, is the one it was started from: the card's title folder, or under PSPLink host0:/<run>/
// on the Mac; argv[1], when given, names the package's folder instead of that one (PSPLink: ms0:/PSP/GAME/<folder>/
// keeps the reads on the card). Events go to stdout too (PSPLink's `psp.sh logs --stream`; nowhere without it). The
// script's `boot first` boots it as a first boot (the card's system record unread: the timeline's start), and the
// telemetry's `system` row says, once the boot is done, whether the card's record was loaded. The script's `session
// <root>` and `var` lines start that session directly once the boot is done (ruling LR-199: a session window), between
// two frames of the product's loop, which this entry runs itself (us_app_run's boot, threads and frames); ui's title
// never shows (the session hook), and once the session has ended and its system save is done the title's call of the
// hook writes the run out as QUIT does.

#include <stdio.h>

#include <pspiofilemgr.h>
#include <pspstdio.h>
#include <pspthreadman.h>

#include "app/app.h"
#include "app/app_int.h"
#include "cache/cache.h"
#include "diag/diag.h"
#include "gen/us_budget.h"
#include "gen/us_ops.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "io/io.h"
#include "iowatch.h"
#include "linkend.h"
#include "loader/loader.h"
#include "pad/pad.h"
#include "sys/sys.h"
#include "ui/ui_int.h"
#include "us_test_hlwrite.h"
#include "us_test_hwlink.h"

// The owner's mark: down and left at once.
#define MARK_BUTTONS (US_PAD_DOWN | US_PAD_LEFT)
#define DPAD         (US_PAD_UP | US_PAD_DOWN | US_PAD_LEFT | US_PAD_RIGHT)
// A dump's text: a header, the columns and a row of numbers per frame (about 100 characters each).
#define DUMP_BYTES (US_APP_REC_FRAMES * 128u + 512u)
// diag's newest log lines as text (each under 100 characters).
#define LOG_BYTES (US_BUDGET_DIAG_CRASH_LOG_LINES * 128u)

// The frame dump's rows the writer converts and appends at once, in room of whole DMA granules (us_io_append writes
// them back first; asserted below).
#define PICTURE_ROWS 14u
#define PICTURE_ROW  ((US_VRAM_SCREEN_W * 3u + 3u) & ~3u)
_Static_assert((PICTURE_ROWS * PICTURE_ROW) % US_DMA_ALIGN == 0u, "the picture's rows in whole DMA granules");

static us_app_env_t s_env;
static bool s_playing;
static us_app_rec_t s_rec;
static char s_log[LOG_BYTES];
static char s_end[US_BUDGET_DIAG_END_LINE_BYTES * 2u];
static US_ALIGNED(64) char s_dump[DUMP_BYTES]; // the recorder's text, the flash job's buffer while handed over
static bool s_logged;                          // flash.log written in this run
static bool s_flash_now;                       // a whole dump of the recorder asked and not yet taken
static bool s_marking;
static hl_t s_hl;
static uint32_t s_vcount;            // the vblank counter after the previous frame's end
static bool s_booted;                // the system row is written (the first frame after the boot)
static uint32_t s_frame;             // the last frame row's frame
static uint64_t s_run[3];            // the main, loader and audio threads' run time at the row before
static bool s_saving[HL_SAVE_KINDS]; // whether each kind of save request ran at the frame before (the `save` rows)
static us_save_starts_t s_starts;    // a background save's utility starts by why, at the frame before (`ustart` rows)

// Why a background save's utility run started in a frame (an `ustart` row, us_test_hwlink.h; save.h us_save_starts_t,
// ruling LR-296): on a still frame, urged by what waits for it, or at the still wait's bound.
typedef enum hl_ustart_kind_t { HL_USTART_STILL, HL_USTART_URGED, HL_USTART_BOUND, HL_USTART_KINDS } hl_ustart_kind_t;
static US_ALIGNED(64) uint8_t s_rows[PICTURE_ROWS * PICTURE_ROW]; // the frame dump's rows (the picture job's)
static bool s_linked;         // started by PSPLink's `ld`: the run ends by giving everything back and unloading itself
static bool s_quitting;       // the run's end was asked: app's exit path runs, no further frame row
static uint32_t s_quit_frame; // the frame the end was asked after
static uint64_t s_quit_us;    // and when
static uint32_t s_quit_files; // io's descriptors open then

// An event on stdout (PSPLink carries it to the Mac): the channel's writer puts it while it takes main's errands (main
// makes no link call while a session plays: lane PERFIO), main itself before the writer starts and once it has stopped.
static void say(const char *what, uint32_t n) {
    char line[HL_SAY_BYTES];
    size_t used = 0;
    hl_cat(line, sizeof line, &used, "hwlink: ");
    hl_cat(line, sizeof line, &used, what);
    hl_num(line, sizeof line, &used, n, false);
    if (!hl_say(&s_hl, line)) {
        (void)printf("%s\n", line);
        (void)fflush(stdout);
    }
}

// The writer's file calls (us_test_hlwrite.h hl_errands; firmware calls on its thread, C-THR-4): the file at `path`
// removed, whether it was there (the dump request; a picture's or flash.log's old file).
static bool take(void *ctx, const char *path) {
    (void)ctx;
    return sceIoRemove(path) >= 0;
}

// ... and a line to stdout.
static void speak(void *ctx, const char *text, uint32_t len) {
    (void)ctx;
    (void)sceIoWrite(sceKernelStdout(), text, (SceSize)len);
}

// Job `k`'s file (a text's `bytes`, or a picture; `fresh`: a new file) to the writer, or written here once the writer
// takes no errands (the run's end).
static void put(hl_job_kind_t k, uint32_t bytes, bool fresh) {
    if (hl_taking(&s_hl)) {
        hl_job_hand(&s_hl, k, bytes, fresh);
        return;
    }
    hl_job_t *j = &s_hl.job[k];
    j->bytes = bytes;
    j->fresh = fresh;
    j->cut = false;
    (void)hl_job_do(&s_hl, j);
}

// perf.txt: the counters, the channel's and app's newest end record (us_app_end: the end hook's own, a fatal error's
// before the stop hook, the last session's at the script's QUIT; none before the first end).
static void write_perf(void) {
    const us_diag_end_t *e = us_app_end();
    char path[HL_PATH];
    hl_path(&s_hl, path, sizeof path, "perf.txt");
    FILE *f = fopen(path, "w");
    if (f == NULL) {
        return;
    }
    const us_app_stats_t st = us_app_stats();
    (void)fprintf(f,
                  "frames=%u\nmissed=%u\ndropped=%u\nworst=%u\nstalled=%u\nstalls=%u\nclip_misses=%u\nunderruns=%u\n",
                  (unsigned)st.frames, (unsigned)st.missed, (unsigned)st.dropped, (unsigned)st.worst,
                  (unsigned)st.stalled, (unsigned)us_diag_counter(US_DIAG_STALLS),
                  (unsigned)us_diag_counter(US_DIAG_CLIP_MISSES), (unsigned)us_diag_counter(US_DIAG_UNDERRUNS));
    const unsigned mean_ns = s_rec.frames > 0u ? (unsigned)(s_rec.cost_sum_us * 1000u / s_rec.frames) : 0u;
    (void)fprintf(f, "flash_stale=%u\nflash_races=%u\nflash_marks=%u\nflash_cost_mean_ns=%u\nflash_cost_max_us=%u\n",
                  (unsigned)s_rec.stale, (unsigned)s_rec.races, (unsigned)s_rec.marks, mean_ns,
                  (unsigned)s_rec.cost_max_us);
    (void)fprintf(f, "flash_gpu_ns=%u\nsessions=%u\n", (unsigned)s_rec.gpu_ns, (unsigned)st.sessions);
    (void)fprintf(f, "pool_blocks=%u\n", (unsigned)us_cache_stats().blocks); // the cache's pool (ruling LR-301)
    // the screens of art that showed their provisional list past the hold's bound (runtime.ui.params.art.wait_frames)
    (void)fprintf(f, "ui_art_late=%u\n", (unsigned)us_ui_art_late());
    (void)fprintf(f, "hwlink_presses=%u\nhwlink_bad_lines=%u\nhwlink_dropped=%u\nhwlink_bytes=%u\nhwlink_forced=%u\n",
                  (unsigned)s_hl.pressed, (unsigned)s_hl.bad_lines, (unsigned)s_hl.dropped, (unsigned)s_hl.written,
                  (unsigned)s_hl.forced);
    const iw_t *w = &g_perf_iw; // main's file and link calls while a session played (lane PERFIO)
    (void)fprintf(f, "hwlink_main_io=%u\nhwlink_main_io_frame=%u\nhwlink_main_io_sites=", (unsigned)w->calls,
                  (unsigned)w->first);
    for (uint32_t i = 0; i < w->sites; i++) {
        (void)fprintf(f, "%s%s*%u", i > 0u ? ";" : "", w->site[i].text, (unsigned)w->site[i].n);
    }
    (void)fprintf(f, "\n");
    if (e->reason != NULL) {
        const uint32_t n = us_diag_end_text(e, '\n', s_end, sizeof s_end);
        (void)fwrite(s_end, 1, n, f);
    }
    (void)fclose(f);
}

// diag.txt: diag's newest log lines.
static void write_diag(void) {
    char path[HL_PATH];
    hl_path(&s_hl, path, sizeof path, "diag.txt");
    FILE *f = fopen(path, "w");
    if (f == NULL) {
        return;
    }
    const uint32_t n = us_diag_log_text(s_log, sizeof s_log);
    (void)fwrite(s_log, 1, n, f);
    (void)fclose(f);
}

// The recorder's pending dump (all of it with `now`, or since a dump asked for it) appended to flash.log (the run's
// first begins the file afresh) by the writer. While the writer still appends the last one, a pending dump waits in the
// recorder and a whole one is asked again at the next frame; at a session's or the run's end (`end`: no session plays)
// main waits for the writer instead.
static void write_flash(bool now, bool end) {
    s_flash_now = s_flash_now || now;
    if (!hl_job_free(&s_hl, HL_JOB_FLASH) && !(end && hl_job_wait(&s_hl, HL_JOB_FLASH))) {
        return;
    }
    const uint32_t len = us_app_rec_take(&s_rec, s_flash_now, s_dump, DUMP_BYTES);
    s_flash_now = false;
    if (len > 0u) {
        put(HL_JOB_FLASH, len, !s_logged);
        s_logged = true;
    }
}

// The rows waiting handed over to the channel's writer (at once with `now`), and its last append told as a row: main
// never writes them itself (lane CPUFRAME: its writes over the link took it up to 18 ms in the frames they fell in).
static void flush(uint32_t frame, bool now) {
    (void)hl_flush(&s_hl, now);
    hl_tell(&s_hl, frame);
}

// Every row written, main writing alone: the writer's last blocks appended and the writer ended (so nothing of it
// runs when the program gives back what it holds), then the rows after them.
static void write_out(void) {
    (void)hl_drain(&s_hl);
    (void)hl_finish(&s_hl);
}

// The frame on screen as hwlink/dump_<frame>.bmp, with the recorder's last frames into flash.log. Main holds the frame:
// it waits here (HL_DRAIN_US at most) while the writer makes the picture from the frame buffer on screen, which no list
// draws until main goes on (lane PERFIO: main makes no file call while a session plays, and the build keeps no picture
// of its own, ruling LR-299). The hold's vblanks fall in the next frame's row (`elapsed`), which the judge leaves out
// with this one (slicekit.hw.dump_held); a hold cut short leaves the picture short. While the writer still makes a
// picture a cut hold left, the dump is taken at a later frame.
static void dump_picture(uint32_t frame) {
    if (!hl_job_free(&s_hl, HL_JOB_PICTURE)) {
        s_hl.dump_due = true;
        return;
    }
    char name[48];
    size_t used = 0;
    hl_cat(name, sizeof name, &used, "hwlink/dump_");
    hl_num(name, sizeof name, &used, frame, true);
    hl_cat(name, sizeof name, &used, ".bmp");
    hl_job_t *j = &s_hl.job[HL_JOB_PICTURE];
    hl_path(&s_hl, j->path, sizeof j->path, name);
    j->px = us_gpu_vram_view(us_gpu_display_offset()); // shown: its list is complete
    put(HL_JOB_PICTURE, 0u, true);
    if (!hl_job_wait(&s_hl, HL_JOB_PICTURE)) {
        US_STORE_REL(&j->cut, true); // the hold's bound: the frame goes on, the picture stays short
    }
    write_flash(true, false);
    hl_event(&s_hl, "dump", frame, NULL, 0u);
    say("dump", frame);
}

// The script's FAULT: the rows written, then a store to an address no memory answers (one the compiler cannot see),
// whose exception PSPLink prints with this function's address (tools/psp.sh exception maps it).
static volatile uintptr_t s_nowhere = 4u;
static void fault(uint32_t frame) {
    iw_end(&g_perf_iw, true);
    say("fault", frame);
    write_out();
    *(volatile uint32_t *)s_nowhere = frame;
}

// The script's QUIT (and the end once a direct session is done): everything written (diag's newest log lines too: a
// failed save's raw code), then app's exit path asked (INV-SYS-10); the frames it takes write no row, and `leave`
// ends the run once it is done. Once.
static void quit(uint32_t frame) {
    if (s_quitting) {
        return;
    }
    s_quitting = true;
    iw_end(&g_perf_iw, true); // the run's end: main writes its files
    s_quit_frame = frame;
    s_quit_us = us_sys_time_us();
    s_quit_files = us_io_stats().descriptors;
    write_perf();
    write_diag();
    write_flash(true, true);
    us_app_quit();
}

// The end of the run once the loop has quit. After a QUIT (app's exit path done): the `quiet` row (the microseconds
// since the QUIT, the files open at it, whether the loader parked, the files open now, whether the mixer's thread still
// runs: INV-SYS-10's facts), and the channel's writer stopped once its last blocks are appended (hl_drain). A link run
// whose threads stopped then gives everything back (le_give_back; ruling LR-257)
// and writes the `link` row (the way, 1 when the movie library, snd and sys gave back without error, the files open,
// the module's threads left, 1 when the user partition is as before boot). Then the end row, the files closed, and the
// way le_way says (linkend.h): the exit (started from the XMB), the unload, or the park (a link run whose threads did
// not stop, or the fatal path's quit), its line on stdout.
US_NORETURN static void leave(void) {
    iw_end(&g_perf_iw, true);
    us_diag_wdog_disarm();
    bool stopped = false;
    if (s_quitting) {
        const us_loader_state_t st = us_loader_state();
        const bool parked = st.phase == US_LOADER_SUSPENDED && st.settled;
        const bool mixer = us_app_self()->audio_running;
        const uint64_t took = us_sys_time_us() - s_quit_us;
        const uint32_t m[5] = {took > UINT32_MAX ? UINT32_MAX : (uint32_t)took, s_quit_files, parked ? 1u : 0u,
                               us_io_stats().descriptors, mixer ? 1u : 0u};
        hl_event(&s_hl, "quiet", s_quit_frame, m, 5u);
        stopped = parked && !mixer;
    }
    (void)hl_drain(&s_hl); // the channel's writer ended before anything is given back; main writes the rows after
    le_way_t way = le_way(s_linked, false, 0u); // the exit, or a link run's park unless it gives everything back
    if (s_linked && stopped) {
        const le_end_t e = le_give_back(true, NULL); // no arena and no other thread after this
        way = le_way(true, stopped, e.threads_left);
        const bool given = e.mpeg == US_OK && e.snd == US_OK && e.term == US_OK;
        const uint32_t m[5] = {(uint32_t)way, given ? 1u : 0u, e.files_open, e.threads_left,
                               e.mem_end == e.mem_boot ? 1u : 0u};
        hl_event(&s_hl, "link", s_quit_frame, m, 5u);
    }
    if (s_quitting) {
        hl_tell(&s_hl, s_quit_frame); // the writer's last append
        hl_event(&s_hl, "end", s_quit_frame, NULL, 0u);
        (void)hl_finish(&s_hl);
        say("end", s_quit_frame);
    }
    le_leave(way,
             way == LE_UNLOAD ? "hwlink: link run unloaded"
             : way == LE_PARK ? "hwlink: link run parked"
                              : NULL,
             false);
}

// The frame row: the frame's facts, diag's counters and the GE's (the recorder's frame just added).
static void frame_row(const us_app_frame_t *f, bool waiting) {
    const us_app_rec_frame_t *r = &s_rec.ring[(s_rec.frames - 1u) % US_APP_REC_FRAMES];
    const us_app_rec_frame_t *before = &s_rec.ring[(s_rec.frames + US_APP_REC_FRAMES - 2u) % US_APP_REC_FRAMES];
    uint32_t flags = (f->session ? HL_F_SESSION : 0u) | (f->session && f->vblanks == 0u ? HL_F_HELD : 0u) |
                     (f->drawn ? HL_F_DRAWN : 0u) | (r->done_line != r->end_line ? HL_F_FENCE : 0u) |
                     ((r->flags & US_APP_REC_STALE) != 0u ? HL_F_STALE : 0u) |
                     ((r->flags & US_APP_REC_RACE) != 0u ? HL_F_RACE : 0u) | (waiting ? HL_F_WAITING : 0u) |
                     (s_hl.sampled != 0u ? HL_F_SCRIPT : 0u);
    // the threads' run time since the row before (the kernel's clocks; lane HITCHGE)
    const uint64_t run[3] = {us_sys_thread_run_us(us_sys_thread_self()), us_diag_run_us(US_DIAG_LOADER),
                             us_diag_run_us(US_DIAG_AUDIO)};
    hl_frame_row_t row = {.scene_us = f->scene_us,
                          .frame = f->frame,
                          .elapsed = f->elapsed,
                          .ops = us_diag_counter(US_DIAG_OPS),
                          .stalls = us_diag_counter(US_DIAG_STALLS),
                          .clip_misses = us_diag_counter(US_DIAG_CLIP_MISSES),
                          .underruns = us_diag_counter(US_DIAG_UNDERRUNS),
                          .kick = s_rec.frames > 1u ? before->kick_line : 0u,
                          .vbl = s_rec.frames > 1u ? r->done_vcount - s_vcount : 0u,
                          .done = r->done_line,
                          .flags = flags,
                          .end_vbl = s_rec.frames > 1u ? r->end_vcount - s_vcount : 0u,
                          .end = r->end_line};
    for (uint32_t k = 0; k < (uint32_t)US_APP_PHASES; k++) {
        row.phase_us[k] = f->phase_us[k];
    }
    for (uint32_t k = 0; k < 3u; k++) {
        const uint64_t d = run[k] - s_run[k];
        row.run_us[k] = d > UINT32_MAX ? UINT32_MAX : (uint32_t)d;
        s_run[k] = run[k];
    }
    s_vcount = r->vcount;
    hl_row_frame(&s_hl, &row);
    if (f->phase_us[US_APP_PHASE_DRAW] >= HL_DRAW_ROW_US) { // a heavy draw's parts (lane CPUFRAME)
        hl_event(&s_hl, "draw", f->frame, f->draw_us, US_APP_DRAW_PARTS);
    }
}

// A `save` row for each kind of save request that started or ended in this frame (us_test_hwlink.h): app's own (the
// boot's load, END's save: the clocks held), ui's the player waits for, ui's that plays on (the safe point's save of
// the system record, its utility in the background: lane SAVEPRIO's probe).
static void save_rows(uint32_t frame) {
    const us_app_t *a = us_app_self();
    const bool ui = us_ui_sys_running();
    const bool now[HL_SAVE_KINDS] = {[HL_SAVE_APP] = a->saving && !a->save_waits,
                                     [HL_SAVE_PLAYER] = ui && !us_ui_sys_background(),
                                     [HL_SAVE_BACKGROUND] = ui && us_ui_sys_background()};
    for (uint32_t k = 0; k < (uint32_t)HL_SAVE_KINDS; k++) {
        if (now[k] != s_saving[k]) {
            s_saving[k] = now[k];
            const uint32_t m[2] = {k, now[k] ? 1u : 0u};
            hl_event(&s_hl, "save", frame, m, 2u);
            if (k == (uint32_t)HL_SAVE_BACKGROUND && now[k]) { // its first frames sampled by the writer
                US_STORE_REL(&s_hl.watch_until, frame + HL_WATCH_FRAMES);
            }
        }
    }
    // each utility run of a background save that started in this frame's overlay, by why then (ruling LR-296)
    const us_save_starts_t c = us_save_starts();
    const uint32_t why[HL_USTART_KINDS][2] = {[HL_USTART_STILL] = {c.still, s_starts.still},
                                              [HL_USTART_URGED] = {c.urged, s_starts.urged},
                                              [HL_USTART_BOUND] = {c.bound, s_starts.bound}};
    for (uint32_t k = 0; k < (uint32_t)HL_USTART_KINDS; k++) {
        for (uint32_t n = why[k][1]; n != why[k][0]; n++) {
            hl_event(&s_hl, "ustart", frame, &k, 1u);
            US_STORE_REL(&s_hl.watch_until, frame + HL_WATCH_FRAMES); // its start-up's frames sampled by the writer
        }
    }
    s_starts = c;
}

// ---- the writer's sampler (hwlink/threads.txt; lane CPUFRAME) ----------------------------------------------------

#define WHO_MAX    64   // threads looked at a sample
#define WHO_BYTES  4096 // lines kept before an append
#define WHO_MIN_US 100u // a thread's run time in a sample worth a line

// The writer thread's own (us_test_hwlink.h hl_t sample): the last sample's threads and run times, its system time
// (0: none in this watch), the lines not yet appended.
static struct {
    SceUID id[WHO_MAX];
    uint64_t run[WHO_MAX];
    int n;
    uint64_t at;
    uint32_t used;
    char path[HL_PATH];
} s_who;
static US_ALIGNED(64) char s_who_buf[WHO_BYTES];

static void who_cat(const char *text) {
    while (*text != '\0' && s_who.used < WHO_BYTES) {
        s_who_buf[s_who.used++] = *text++;
    }
}

static void who_num(uint64_t v) {
    char d[24];
    size_t used = 0;
    hl_num(d, sizeof d, &used, v, false);
    who_cat(d);
}

static void who_flush(void) {
    const us_dma_buf_t src = {.ptr = s_who_buf, .bytes = WHO_BYTES};
    (void)us_io_append(s_who.path, &src, s_who.used);
    s_who.used = 0;
}

// One `thr` line: the thread's name (letters, digits and '_' kept, the rest '_'), its priority, its run time.
static void who_thread(SceUID id, uint64_t run) {
    SceKernelThreadInfo info = {.size = sizeof info};
    char name[sizeof info.name + 1u];
    uint32_t prio = 0;
    name[0] = '?';
    name[1] = '\0';
    if (sceKernelReferThreadStatus(id, &info) >= 0) {
        size_t k = 0;
        for (; k < sizeof info.name && info.name[k] != '\0'; k++) {
            const char c = info.name[k];
            const bool word = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_';
            name[k] = word ? c : '_';
        }
        name[k] = '\0';
        prio = (uint32_t)info.currentPriority;
    }
    who_cat("thr ");
    who_cat(name);
    who_num(prio);
    who_num(run);
    who_cat("\n");
}

// The sampler (firmware calls only: the writer's thread, C-THR-4): while a background save's first frames run, each
// thread's run time since the sample before, and the time none of them ran. The lines are appended only with `room`
// (the GE idle: us_test_hlwrite.h hl_room), once the watch has ended or they near the buffer's end; a sample that finds
// the buffer near its end is not taken and the next begins afresh (the gap shows in the `who` rows' frames).
static void who_sample(void *ctx, bool room) {
    hl_t *h = ctx;
    if (room && s_who.used > 0u && (s_who.at == 0u || s_who.used + 1024u > WHO_BYTES)) {
        who_flush();
    }
    const uint32_t until = US_LOAD_ACQ(&h->watch_until);
    const uint32_t frame = US_LOAD_ACQ(&h->frame_now);
    if (until == 0u || frame > until || s_who.used + 1024u > WHO_BYTES) {
        s_who.at = 0;
        return;
    }
    SceUID ids[WHO_MAX];
    int n = 0;
    if (sceKernelGetThreadmanIdList(SCE_KERNEL_TMID_Thread, ids, WHO_MAX, &n) < 0) {
        return;
    }
    n = n < WHO_MAX ? n : WHO_MAX;
    const uint64_t now = (uint64_t)sceKernelGetSystemTimeWide();
    uint64_t run[WHO_MAX];
    for (int i = 0; i < n; i++) {
        SceKernelThreadRunStatus st = {.size = sizeof st};
        run[i] = sceKernelReferThreadRunStatus(ids[i], &st) >= 0 ? ((uint64_t)st.runClocks.hi << 32u | st.runClocks.low)
                                                                 : 0u;
    }
    if (s_who.at != 0u) {
        uint64_t ran = 0;
        for (int i = 0; i < n; i++) {
            for (int j = 0; j < s_who.n; j++) {
                if (s_who.id[j] == ids[i] && run[i] >= s_who.run[j]) {
                    const uint64_t d = run[i] - s_who.run[j];
                    ran += d;
                    if (d >= WHO_MIN_US) {
                        who_thread(ids[i], d);
                    }
                    break;
                }
            }
        }
        const uint64_t wall = now - s_who.at;
        who_cat("who");
        who_num(frame);
        who_num(wall);
        who_num(wall > ran ? wall - ran : 0u);
        who_cat("\n");
    }
    for (int i = 0; i < n; i++) {
        s_who.id[i] = ids[i];
        s_who.run[i] = run[i];
    }
    s_who.n = n;
    s_who.at = now;
}

// gpu's idle word (us_app_hooks_t idle): the GE idle until the next hand-over, the display at `line`; the channel's
// writer may append until HL_WRITE_ROOM_US before that vblank (hl_idle).
static void idle(void *ctx, uint32_t line) {
    (void)ctx;
    hl_idle(&s_hl, line, us_sys_time_us());
}

static void frame(void *ctx, const us_app_frame_t *f) {
    (void)ctx;
    if (s_quitting) {
        return; // the exit path's frames (a save in flight finishing): the rows end at the QUIT's frame
    }
    s_frame = f->frame;
    iw_frame(&g_perf_iw, f->frame, f->view.state == US_APP_PLAY);
    const bool playing = f->view.state == US_APP_PLAY && f->session;
    const bool ended = s_playing && !playing;
    write_flash(false, false); // the end's dump is the end hook's
    if (playing && !s_playing) {
        say("session", us_app_stats().sessions);
    }
    s_playing = playing;
    if (!s_booted && f->view.state != US_APP_BOOT) { // the session's start state: the card's record or a first boot's
        s_booted = true;
        const uint32_t loaded = us_app_stats().system_load == US_OK ? 1u : 0u;
        hl_event(&s_hl, "system", f->frame, &loaded, 1u);
    }
    const hl_facts_t facts = hl_app_facts(f, hl_waits(us_app_self()));
    frame_row(f, facts.waiting);
    US_STORE_REL(&s_hl.frame_now, f->frame);
    save_rows(f->frame);
    hl_frame(&s_hl, &facts);
    if (hl_asked(&s_hl)) { // the writer found a dump.req (us_test_hlwrite.h hl_poll)
        s_hl.dump_due = true;
    }
    if (s_hl.dump_due) {
        s_hl.dump_due = false;
        dump_picture(f->frame);
    }
    if (s_hl.fault_due) {
        s_hl.fault_due = false;
        fault(f->frame);
    }
    if (s_hl.quit_due) {
        quit(f->frame);
    }
    flush(f->frame, ended);
}

// Each end app records (system.md section 6): perf.txt, diag.txt and the recorder's whole dump.
static void end(void *ctx, const us_diag_end_t *e) {
    (void)ctx, (void)e;        // e is us_app_end()'s record, which write_perf reads
    iw_end(&g_perf_iw, false); // the session's end record: main writes its files
    write_perf();
    write_diag();
    write_flash(true, true);
}

// The player's pad (app's sample in the product) with the script's buttons joined, the owner's mark taken out of it.
static void pad(void *ctx, us_pad_t *p) {
    (void)ctx;
    *p = us_pad_sample();
    p->held |= hl_pad(&s_hl) | hl_skip_key(&s_hl, us_app_self()); // the script's buttons and its skip key
    const bool marking = (p->held & MARK_BUTTONS) == MARK_BUTTONS;
    if (marking && !s_marking) {
        us_app_rec_mark(&s_rec);
    }
    s_marking = marking;
    if (marking) {
        p->held &= ~(uint32_t)DPAD;
    }
}

static void trace(void *ctx, uint32_t unit, uint32_t pc, const us_op_t *op, uint64_t start_us, uint64_t end_us) {
    (void)ctx;
    hl_row_op(&s_hl, unit, pc, us_ops_name((uint32_t)op->code), start_us, end_us);
}

// The fatal path: the error and where, the rows written before the crash record and the exit.
static void stop(void *ctx, us_err_t err, const char *file, uint32_t line) {
    (void)ctx;
    iw_end(&g_perf_iw, true);
    char row[HL_ROW];
    size_t used = 0;
    hl_cat(row, sizeof row, &used, "stop ");
    hl_cat(row, sizeof row, &used, us_err_name(err));
    hl_cat(row, sizeof row, &used, " ");
    hl_cat(row, sizeof row, &used, file != NULL ? file : "-");
    hl_cat(row, sizeof row, &used, ":");
    hl_num(row, sizeof row, &used, line, true);
    hl_row(&s_hl, row);
    (void)printf("hwlink: %s\n", row);
    (void)fflush(stdout);
    write_perf();
    write_flash(true, true);
    write_out();
}

// The title's call once the script's session has ended and app's requests are done (the session hook): the run
// written out and ended, as QUIT does; no further session.
static bool session_end(void *ctx, uint32_t *unit) {
    (void)ctx, (void)unit;
    quit(s_frame);
    return false;
}

int main(int argc, char *argv[]) {
    le_boot();                // before anything takes memory or starts a thread (le_end_t mem_boot)
    iw_watch_start(s_hl.dir); // main's file and link calls watched from here (lane PERFIO)
    s_linked = argc > 1;      // PSPLink's `ld` (or the smoke's stand-in) names the package's folder: a link run
    us_app_paths(argc > 0 ? argv[0] : NULL, &s_env); // the channel's folder: the one started from
    hl_open(&s_hl, s_env.root);
    if (argc > 1) { // the package's folder named apart (PSPLink: the card's)
        size_t used = 0;
        hl_cat(s_env.root, sizeof s_env.root, &used, argv[1]);
    }
    s_env.end[0] = '\0';                // perf.txt is this entry's to write (the end hook), not diag's
    s_env.first_boot = s_hl.first_boot; // the pad script's `boot first`: the card's system record unread
    say("boot", s_hl.presses);
    s_env.hooks.frame = frame;
    s_env.hooks.idle = idle; // the writer appends only while the GE is idle (lane CPUFRAME)
    s_env.hooks.end = end;
    s_env.hooks.pad = pad;
    s_env.hooks.trace = trace;
    s_env.hooks.stop = stop;
    s_env.hooks.session = s_hl.direct ? session_end : NULL; // the script's session: ui's title never shows
    s_env.rec = &s_rec;
    us_err_t err = us_app_boot(&s_env); // us_app_run's loop, the direct start between its frames
    err = err == US_OK ? us_app_threads() : err;
    hl_path(&s_hl, s_who.path, sizeof s_who.path, "hwlink/threads.txt"); // the writer's sampler (lane CPUFRAME)
    FILE *who = fopen(s_who.path, "w");                                  // begun empty: the writer appends
    if (who != NULL) {
        (void)fclose(who);
    }
    s_hl.sample = who_sample;
    s_hl.sample_ctx = &s_hl;
    s_hl.take = take; // the writer's errands (lane PERFIO): the dump request, the files main hands over, stdout
    s_hl.speak = speak;
    s_hl.job[HL_JOB_PICTURE].src = s_rows;
    s_hl.job[HL_JOB_PICTURE].room = sizeof s_rows;
    s_hl.job[HL_JOB_FLASH].src = s_dump;
    s_hl.job[HL_JOB_FLASH].room = DUMP_BYTES;
    hl_path(&s_hl, s_hl.job[HL_JOB_FLASH].path, sizeof s_hl.job[HL_JOB_FLASH].path, "flash.log");
    err = err == US_OK ? hl_writer_start(&s_hl) : err; // the channel's writer, below every runtime thread
    if (err != US_OK) {
        us_app_fatal(us_app_self(), err, NULL, 0u);
    }
    while (us_app_frame() == US_APP_CONTINUE) {
        if (hl_start(&s_hl, us_app_self())) {
            const uint32_t m[2] = {s_hl.root, s_hl.vars};
            hl_event(&s_hl, "start", s_frame, m, 2u);
            say("start", s_hl.root);
        }
    }
    leave(); // after a QUIT, or the error screen's quit (the stop hook wrote the rows)
}
