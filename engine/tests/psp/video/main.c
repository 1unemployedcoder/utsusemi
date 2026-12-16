// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: the frame-index cells of tools/gen_media.py (16 cells of 30 px across the top band, their centres on row
// 16, bright or dark in luma: 12 bits of the index, most significant first, then a 4-bit check, the complement of the
// index's three nibbles XORed); the smoke package of package.py beside this file.
// The PPSSPP smoke of mpeg and video (the Makefile beside this file, target smoke): the runtime's modules as the
// application boots them (io, pack, the loader and audio on their threads, diag, gpu, snd, video in the shared media
// arena), then movies played to the end one vblank at a time as the application's frame loop will while the scene is
// hidden: the synthetic movie of our muxer on its track's audio clock, every frame read back from the frame buffer on
// screen by its cells (decoded, drawn by the GE and shown in order, none missing), the pspautotests reference PSMF on
// the system clock, a skip, a broken PSMF header, and the synthetic movie again with a sleep mid-movie driven as the
// application will (system.md section 3): the decoder created again on the firmware's calls and the movie restarted
// from the last pack group at or before the frame on screen, every frame from there shown in order; each movie's frame
// count, start error (its first frame against its track's first sound) and display times against its clock (Check 3
// item 5's measures). Writes videosmoke.txt beside its EBOOT in engine/tests/psp/run.sh's format.
// PPSSPP stands in for the firmware's calls (sceMpeg decodes through its own decoder there); the Media Engine's timing
// and A/V on the PSP are Check 3 item 5's.

#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include <pspkernel.h>

#include "audio/audio.h"
#include "base/us_assert.h"
#include "diag/diag.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "gen/us_vram.h"
#include "gpu/gpu.h"
#include "loader/loader.h"
#include "mem/mem.h"
#include "pack/pack.h"
#include "snd/snd.h"
#include "sys/sys.h"
#include "video/video.h"
#include "video/video_int.h"

PSP_MODULE_INFO("videosmoke", PSP_MODULE_USER, 1, 0);
PSP_MAIN_THREAD_ATTR(THREAD_ATTR_USER);
PSP_HEAP_SIZE_KB(256);

#define PATH_LEN     256
#define MOV25        US_PACK_ID(US_ASSET_CLASS_MOVIE, 0u) // package.py's order
#define REFERENCE    US_PACK_ID(US_ASSET_CLASS_MOVIE, 2u)
#define BROKEN       US_PACK_ID(US_ASSET_CLASS_MOVIE, 3u)
#define MOV25_FRAMES 750u
#define REF_FRAMES   190u
#define SYNC_MAX_US  40000 // spec/tests.toml check3.item5.av_offset_ms_max: one frame at 25 fps
#define VBLANKS_MAX  4000u // a movie that has not ended by then has hung
#define CELLS        16u   // tools/gen_media.py's cells: count, width, centre row
#define CELL_W       30u
#define CELL_Y       16u
#define SKIP_AFTER   50u     // frames of the skipped movie shown before the skip
#define SLEEP_AFTER  320u    // frames of the slept movie shown before the sleep: mid-group (its groups are 30 frames)
#define SLEEP_US     200000u // the sleep's pause, nothing running
#define POLL_US      1000u

static struct {
    FILE *out;
    char dir[PATH_LEN];
    int failures;
    uint32_t seen[MOV25_FRAMES]; // vblanks each frame index was on screen
    uint32_t bad_cells;          // vblanks whose cells did not read
    uint32_t backwards;          // an index on screen below the one on screen before it
    int32_t back_from;           // the last such step: from this index
    int32_t back_to;             // ... to this one
    int32_t last;                // the index on screen last
} s;

static void put(const char *key, long v) {
    if (s.out != NULL) {
        (void)fprintf(s.out, "video.%s=%ld\n", key, v);
        (void)fflush(s.out);
    }
}

static int check(const char *key, int ok) {
    if (s.out != NULL) {
        (void)fprintf(s.out, "video.%s=%s\n", key, ok ? "pass" : "fail");
        (void)fflush(s.out);
    }
    s.failures += ok ? 0 : 1;
    return ok;
}

static void on_panic(const us_panic_t *p) {
    if (s.out != NULL) {
        (void)fprintf(s.out, "videosmoke.panic=%s:%lu %s\n", p->file, (unsigned long)p->line, us_err_name(p->err));
        (void)fclose(s.out);
    }
    us_sys_exit();
}

// ---- boot --------------------------------------------------------------------------------------------------------

static bool arena(uint32_t bytes, us_mem_arena_t *a) {
    void *mem = NULL;
    if (us_sys_mem_alloc(bytes, &mem) != US_OK) {
        return false;
    }
    us_mem_arena_init(a, mem, bytes);
    return true;
}

static bool thread(const char *name, uint32_t priority, uint32_t stack, us_sys_entry_t entry) {
    const us_sys_thread_desc_t d = {.name = name, .priority = priority, .stack_bytes = stack};
    us_sys_thread_t t;
    return us_sys_thread_start(&d, entry, NULL, &t) == US_OK;
}

static void loader_body(void *arg) {
    us_loader_thread(arg);
}

static bool boot(void) {
    us_mem_arena_t files;
    us_mem_arena_t diag;
    us_mem_arena_t gpu;
    us_mem_arena_t snd;
    us_mem_arena_t audio;
    void *media = NULL;
    if (!arena(US_BUDGET_PACK_BYTES + US_BUDGET_LOADER_BYTES, &files) || !arena(US_BUDGET_DIAG_BYTES, &diag) ||
        !arena(US_BUDGET_GPU_BYTES, &gpu) || !arena(US_BUDGET_SND_BYTES, &snd) ||
        !arena(US_BUDGET_AUDIO_BYTES, &audio) || us_sys_mem_alloc(US_BUDGET_SHARED_MEDIA_BYTES, &media) != US_OK) {
        return false;
    }
    char crash[PATH_LEN + sizeof "crash.txt"];
    (void)snprintf(crash, sizeof crash, "%scrash.txt", s.dir);
    if (us_pack_init(&files, s.dir) != US_OK || us_loader_init(&files) != US_OK ||
        us_diag_init(&diag, crash) != US_OK || us_gpu_init(&gpu) != US_OK || us_snd_init(&snd) != US_OK ||
        us_audio_init(&audio) != US_OK) {
        return false;
    }
    if (!thread(US_BUDGET_THREAD_US_LOADER_NAME, US_BUDGET_THREAD_US_LOADER_PRIORITY,
                US_BUDGET_THREAD_US_LOADER_STACK_BYTES, loader_body) ||
        !thread(US_BUDGET_THREAD_US_AUDIO_NAME, US_BUDGET_THREAD_US_AUDIO_PRIORITY,
                US_BUDGET_THREAD_US_AUDIO_STACK_BYTES, us_audio_thread)) {
        return false;
    }
    const us_dma_buf_t m = {media, US_BUDGET_SHARED_MEDIA_BYTES};
    return us_video_init(&m) == US_OK;
}

// ---- the frame on screen
// ---------------------------------------------------------------------------------------------

// The cells' check: the complement of the index's three nibbles XORed (tools/gen_media.py cell_check).
static uint32_t cell_check(uint32_t index) {
    return ~((index >> 8u) ^ (index >> 4u) ^ index) & 0xFu;
}

// A pixel's green channel (0xAABBGGRR): the cells are grey, so it is their luma.
static uint32_t green(const uint32_t *row, uint32_t x) {
    return (row[x] >> 8u) & 0xFFu;
}

// The frame index the frame buffer on screen shows in its cells (bright: three pixels' mean at least half), or -1.
static int32_t on_screen(void) {
    const uint32_t *row = (const uint32_t *)us_gpu_vram_view(us_gpu_display_offset()) + CELL_Y * US_VRAM_STRIDE_PX;
    uint32_t idx = 0;
    uint32_t chk = 0;
    for (uint32_t k = 0; k < CELLS; k++) {
        const uint32_t x = k * CELL_W + CELL_W / 2u;
        const uint32_t bit = (green(row, x - 2u) + green(row, x) + green(row, x + 2u)) / 3u >= 128u ? 1u : 0u;
        if (k < 12u) {
            idx = idx << 1u | bit;
        } else {
            chk = chk << 1u | bit;
        }
    }
    return chk == cell_check(idx) ? (int32_t)idx : -1;
}

// ---- the movies
// ------------------------------------------------------------------------------------------------------

// Waits, polling, until `done()` holds; false after a second.
static bool wait_for(bool (*done)(void)) {
    for (uint32_t i = 0; i < 1000000u / POLL_US; i++) {
        if (done()) {
            return true;
        }
        us_sys_sleep_us(POLL_US);
    }
    return done();
}

static bool loader_closed(void) {
    const us_loader_state_t st = us_loader_state();
    return st.settled && st.phase == US_LOADER_SUSPENDED;
}

static bool loader_settled(void) {
    return us_loader_state().settled;
}

// A sleep at a frame boundary as the application drives it (system.md section 3; LR-34's order): audio parks after
// its grain, video suspends, the loader closes its files; a pause with nothing running; then the loader reopens and
// checks the package, snd and audio resume, video resumes. PPSSPP does not sleep: the decoder's re-creation and the
// restart from a pack group run on the firmware's calls, the Media Engine's lost state is the PSP's (Check 3 item 6).
static bool sleep_now(void) {
    us_audio_suspend();
    const bool parked = wait_for(us_audio_parked);
    us_video_suspend();
    us_loader_suspend();
    const bool closed = wait_for(loader_closed);
    us_sys_sleep_us(SLEEP_US);
    us_loader_resume();
    const bool reopened = wait_for(loader_settled) && us_loader_state().phase == US_LOADER_RUNNING;
    const bool snd = us_snd_resume() == US_OK;
    us_audio_resume();
    us_video_resume();
    return parked && closed && reopened && snd;
}

// Plays `asset` to its end, one vblank at a time; with `cells`, reads the frame on screen after every vblank; skips
// once `skip_after` frames are on screen (0: never); sleeps once `sleep_after` frames are on screen (0: never; *slept
// whether it slept as asked). The vblanks it took.
static uint32_t play(uint32_t asset, bool skippable, bool cells, uint32_t skip_after, uint32_t sleep_after,
                     bool *slept) {
    memset(s.seen, 0, sizeof s.seen);
    s.bad_cells = 0;
    s.backwards = 0;
    s.back_from = s.back_to = -1;
    s.last = -1;
    int32_t stale = cells ? on_screen() : -1; // a frame the movie before left on screen, until this one's first shows
    us_video_play(asset, skippable);
    uint32_t n = 0;
    uint32_t distinct = 0;
    bool started = false;
    bool asleep = false;
    for (; us_video_active() && n < VBLANKS_MAX; n++) {
        if (skip_after != 0u && distinct >= skip_after) {
            us_video_skip();
        }
        if (sleep_after != 0u && distinct >= sleep_after && !asleep) {
            asleep = true;
            *slept = sleep_now();
        }
        us_video_frame();
        us_diag_heartbeat();
        if (!cells) {
            continue;
        }
        int32_t k = on_screen();
        stale = k == stale ? stale : -1;
        k = stale >= 0 ? -1 : k;
        started = started || k >= 0;
        if (k < 0 || (uint32_t)k >= MOV25_FRAMES) {
            s.bad_cells += started && us_video_stats().shown > 0u ? 1u : 0u;
            continue;
        }
        distinct += s.seen[k] == 0u ? 1u : 0u;
        s.seen[k]++;
        if (k < s.last) {
            s.backwards++;
            s.back_from = s.last;
            s.back_to = k;
        }
        s.last = k;
    }
    return n;
}

static void report(const char *name, uint32_t vblanks) {
    const us_video_stats_t st = us_video_stats();
    char key[64];
    const struct {
        const char *what;
        long v;
    } lines[] = {{"vblanks", (long)vblanks},
                 {"frames", (long)st.frames},
                 {"decoded", (long)st.decoded},
                 {"shown", (long)st.shown},
                 {"dropped", (long)st.dropped},
                 {"synced", (long)st.synced},
                 {"sync_min_us", (long)st.sync_min_us},
                 {"sync_max_us", (long)st.sync_max_us},
                 {"sync_mean_abs_us", st.synced != 0u ? (long)(st.sync_abs_us / st.synced) : 0L},
                 {"start_us", (long)st.start_us},
                 {"track_wait_us", (long)st.track_wait_us},
                 {"restarts", (long)st.restarts},
                 {"err", (long)st.err},
                 {"raw", (long)st.raw}};
    for (uint32_t i = 0; i < sizeof lines / sizeof lines[0]; i++) {
        (void)snprintf(key, sizeof key, "%s.%s", name, lines[i].what);
        put(key, lines[i].v);
    }
}

static bool synced(const us_video_stats_t *st) {
    return st->synced > 0u && st->sync_min_us >= -SYNC_MAX_US && st->sync_max_us <= SYNC_MAX_US;
}

// The cells of mov25 read on screen: none missing, none unread, and `backs` steps back (a restart's).
static void cells(const char *name, uint32_t backs) {
    uint32_t missing = 0;
    for (uint32_t k = 0; k < MOV25_FRAMES; k++) {
        missing += s.seen[k] == 0u ? 1u : 0u;
    }
    char key[64];
    (void)snprintf(key, sizeof key, "%s.cells_missing", name);
    put(key, (long)missing);
    (void)snprintf(key, sizeof key, "%s.cells_unread", name);
    put(key, (long)s.bad_cells);
    (void)snprintf(key, sizeof key, "%s.cells_back", name);
    put(key, (long)s.backwards);
    (void)snprintf(key, sizeof key, "%s.cells", name);
    check(key, missing == 0u && s.backwards == backs && s.bad_cells == 0u);
}

// The start error: the first frame shows after its track's first sample sounded, by no more than the picture's two
// vblanks of latency, the vblank main may see audio's answer late in, and the grain the clock bounds it within.
static bool start_ok(const us_video_stats_t *st) {
    const int64_t grain_us = (int64_t)US_BUDGET_AUDIO_GRAIN_SAMPLES * 1000000 / US_BUDGET_AUDIO_MIX_RATE_HZ;
    return st->start_us >= 0 && st->start_us <= US_VIDEO_LATENCY_US + US_VIDEO_VBLANK_US + grain_us;
}

static void movies(void) {
    bool slept = false;
    uint32_t n = play(MOV25, false, true, 0, 0, &slept);
    report("mov25", n);
    us_video_stats_t st = us_video_stats();
    check("mov25.played", !us_video_active() && st.err == US_OK && st.frames == MOV25_FRAMES &&
                              st.decoded == MOV25_FRAMES && st.shown == MOV25_FRAMES && st.dropped == 0u);
    check("mov25.track", st.track && start_ok(&st));
    check("mov25.sync", synced(&st));
    cells("mov25", 0);

    n = play(REFERENCE, false, false, 0, 0, &slept);
    report("reference", n);
    st = us_video_stats();
    check("reference.played", !us_video_active() && st.err == US_OK && !st.track && st.decoded == REF_FRAMES &&
                                  st.shown == REF_FRAMES && st.dropped == 0u);
    check("reference.sync", synced(&st));

    n = play(MOV25, true, true, SKIP_AFTER, 0, &slept);
    report("skip", n);
    st = us_video_stats();
    check("skip", !us_video_active() && st.skipped && st.err == US_OK && st.shown >= SKIP_AFTER &&
                      st.shown < SKIP_AFTER + 10u && s.backwards == 0u);

    n = play(BROKEN, true, false, 0, 0, &slept);
    report("broken", n);
    st = us_video_stats();
    check("broken", !us_video_active() && st.err != US_OK && st.shown == 0u && n < 10u);

    n = play(MOV25, false, true, 0, SLEEP_AFTER, &slept);
    report("sleep", n);
    st = us_video_stats();
    put("sleep.back_from", (long)s.back_from);
    put("sleep.back_to", (long)s.back_to);
    // restarted once, from the group at or before the frame on screen (30 frames each), to the end in order
    const bool group =
        s.back_to >= 0 && s.back_to % 30 == 0 && s.back_to <= s.back_from && s.back_from - s.back_to < 30;
    check("sleep.played", slept && !us_video_active() && st.err == US_OK && st.restarts == 1u && st.track && group &&
                              st.dropped == 0u && start_ok(&st));
    check("sleep.sync", synced(&st));
    cells("sleep", 1);
}

int main(int argc, char *argv[]) {
    const char *self = argc > 0 ? argv[0] : "";
    const char *slash = strrchr(self, '/');
    const size_t len = slash != NULL ? (size_t)(slash - self) + 1u : 0u;
    if (len == 0u || len + sizeof "videosmoke.txt" > sizeof s.dir) {
        us_sys_exit();
    }
    memcpy(s.dir, self, len);
    s.dir[len] = '\0';
    char path[PATH_LEN + sizeof "videosmoke.txt"];
    (void)snprintf(path, sizeof path, "%svideosmoke.txt", s.dir);
    s.out = fopen(path, "w");
    us_panic_set_hook(on_panic);
    if (s.out != NULL) {
        (void)fprintf(s.out, "videosmoke.format=utsusemi-psptest/1\n");
    }
    const bool booted = boot();
    check("init", booted);
    if (booted) {
        movies();
    }
    put("failures", s.failures);
    if (s.out != NULL) {
        (void)fprintf(s.out, "videosmoke.done=1\n");
        (void)fclose(s.out);
    }
    us_audio_halt();
    us_sys_exit();
}
