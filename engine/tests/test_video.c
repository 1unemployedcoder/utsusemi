// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work. Format facts: the PSMF header's magic, stream offset and size, and picture size in 16-pixel units
// (analysis note A-7 section 3.2), a pack group's first pack (its system header and AU table, section 3.3), for the
// synthetic movies.
// Host tests of video (C-TEST-1): the schedule's pure rules against a synthetic clock (frame times, the nearest-vblank
// rule, the movie clock on the audio clock between and across grains and when it stops, the system clock, the PSMF
// header's size, a pack group's first pack), then whole movies of a synthetic package (us_test_pack.h) through the
// host's loader, mpeg's model (every 4 packets one picture carrying its frame index) and the GE recorder, one vblank
// of virtual time a frame and the audio grains the clock reaches: every frame drawn once and in order at the vblank
// nearest its time, late frames passed over, the picture starting with its track's first sound however late the
// track's reads land (ruling LR-42), skip, the error paths, the release of the reads, the track and the GE's frames
// before the movie is inactive, and a sleep mid-movie: the restart from the last pack group at or before the frame
// drawn with the track played again from that frame's time (INV-SYS-2's movie part, system.md section 3), a firmware
// error a sleep cut held across it, and pack groups denser than the history the feed keeps. Each case runs in a child
// on a fresh boot.

#include <signal.h>
#include <stdint.h>
#include <sys/wait.h>
#include <unistd.h>

#include "audio/audio.h"
#include "base/us_assert.h"
#include "diag/diag.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "gpu/gpu.h"
#include "gpu/host/gpu_host.h"
#include "io/host/io_host.h"
#include "loader/loader.h"
#include "mem/mem.h"
#include "mpeg/host/mpeg_host.h"
#include "pack/pack.h"
#include "snd/host/snd_host.h"
#include "snd/snd.h"
#include "sys/host/sys_host.h"
#include "us_test.h"
#include "us_test_pack.h"
#include "video/video.h"
#include "video/video_int.h"

#define V    US_VIDEO_VBLANK_US
#define RATE US_BUDGET_AUDIO_MIX_RATE_HZ
// One grain in microseconds.
#define GRAIN_US ((int64_t)US_BUDGET_AUDIO_GRAIN_SAMPLES * 1000000 / (int64_t)RATE)

enum {
    AU = 4,            // packets per access unit in mpeg's model
    FRAMES = 30,       // the synthetic movies' frames at 25 fps
    GROUP = 10,        // frames per pack group (one per IDR) of the movies
    MOVIE_HEAD = 4096, // the movie header's sector and the PSMF header
    TRACK_FRAMES = 48, // the track's MP3 frames (more than the movie's 1.2 s), each starting with its index
    TRACK_DATA = 2048, // its frames from the next sector after its header and index
    MOVIES = 5,        // movie class: [0] with its track [1], [2] without a track, [3] a broken PSMF header, [4] a
                       // pack group per frame without a track
    RAW = -0x7F9EFFF7, // a firmware code the model fails with
    MP3_LOG = 512,     // the track frames the decoder model logs
};

static char s_dir[256];
static US_ALIGNED(64) uint8_t s_media[US_BUDGET_SHARED_MEDIA_BYTES];
static US_ALIGNED(64) uint8_t s_files[US_BUDGET_PACK_BYTES + US_BUDGET_LOADER_BYTES];
static US_ALIGNED(64) uint8_t s_diag[US_BUDGET_DIAG_BYTES];
static US_ALIGNED(64) uint8_t s_gpu[US_BUDGET_GPU_BYTES];
static US_ALIGNED(64) uint8_t s_snd[US_BUDGET_SND_BYTES];
// The mixer's buffers, with the host's wider commands (audio_fixture.h).
static US_ALIGNED(64) uint8_t s_audio[US_BUDGET_AUDIO_BYTES + (64u << 10u)];
static uint8_t s_movie[MOVIE_HEAD + FRAMES * AU * 2048];
static uint8_t s_plain[MOVIE_HEAD + FRAMES * AU * 2048];
static uint8_t s_bad[MOVIE_HEAD + FRAMES * AU * 2048];
static uint8_t s_dense[MOVIE_HEAD + FRAMES * AU * 2048];
static uint8_t s_track[TRACK_DATA + TRACK_FRAMES * 417];
static uint8_t s_still[64];
static us_test_asset_t s_movies[MOVIES];
static us_test_asset_t s_bg[1];

static struct {
    uint32_t events;            // gpu events seen
    uint32_t drawn[2 * FRAMES]; // the frame index each draw showed, in order
    uint32_t draws;
    uint64_t grains;       // audio grains run
    bool mixer_stopped;    // the audio thread runs no grain
    uint32_t mp3[MP3_LOG]; // the track frames the decoder model decoded, in order
    uint32_t mp3_n;
} s;

static void group_pack(uint8_t *p, uint32_t aus);

// ---- the schedule's rules
// --------------------------------------------------------------------------------------------

// The audio clock of an ideal mixer whose grain from audio sample `start` began at system time `t0`: the samples
// counted out at `t` (the grain from c begins when the clock reaches c + a grain).
static uint64_t ideal(uint64_t start, int64_t t0, int64_t t) {
    const int64_t g = (int64_t)US_BUDGET_AUDIO_GRAIN_SAMPLES * 1000000 / RATE;
    const int64_t n = t >= t0 ? (t - t0) / g : -((t0 - t + g - 1) / g);
    return (uint64_t)((int64_t)start + (n + 1) * (int64_t)US_BUDGET_AUDIO_GRAIN_SAMPLES);
}

// The movie clock on an ideal audio clock read once a vblank: within a grain of the truth at once, within a
// millisecond once the readings have bracketed its grains; at the system's pace while it stops; following it when it
// jumps.
static void clock_on_audio(void) {
    const uint64_t start = (uint64_t)10u * US_BUDGET_AUDIO_GRAIN_SAMPLES;
    const int64_t t0 = 50000; // movie sample 0 plays at 50 ms
    int64_t t = 30000;
    us_video_clock_t c;
    us_video_clock_audio(&c, start, ideal(start, t0, t), (uint64_t)t);
    int64_t worst = 0;
    for (uint32_t i = 0; i < 300u; i++, t += V) {
        const int64_t e = us_video_clock_us(&c, ideal(start, t0, t), (uint64_t)t) - (t - t0);
        const int64_t m = e < 0 ? -e : e;
        US_TEST_CHECK(i >= 120u || m <= GRAIN_US);
        worst = i >= 120u && m > worst ? m : worst;
    }
    US_TEST_CHECK(worst <= 1000);
    const uint64_t stopped = ideal(start, t0, t); // the mixer stops: the movie goes on at the system's pace
    const int64_t at = us_video_clock_us(&c, stopped, (uint64_t)t);
    US_TEST_CHECK(us_video_clock_us(&c, stopped, (uint64_t)(t + 500000)) == at + 500000);
    t += 500000; // ... and when it moves again, it follows the clock
    const uint64_t later = stopped + (uint64_t)3u * US_BUDGET_AUDIO_GRAIN_SAMPLES;
    const int64_t back = us_video_clock_us(&c, later, (uint64_t)t);
    US_TEST_CHECK(back < at + 500000 && back >= at + 3 * GRAIN_US - GRAIN_US - 1);
    // a burst: the clock ahead of the bounds, which start anew from it
    const uint64_t ahead = later + (uint64_t)40u * US_BUDGET_AUDIO_GRAIN_SAMPLES;
    US_TEST_CHECK(us_video_clock_us(&c, ahead, (uint64_t)t) >= back + 40 * GRAIN_US - GRAIN_US - 1);
}

// The statistics' distributions: the 99th percentile by nearest rank, bounded from above within a bin (its last
// microsecond, or the largest value when that is less), the largest value for one in the last bin.
static void test_hist(void) {
    us_video_hist_t h = {.n = 0};
    US_TEST_CHECK(us_video_hist_p99(&h) == 0u);
    us_video_hist_add(&h, 1000);
    US_TEST_CHECK(us_video_hist_p99(&h) == 1000u && h.max == 1000u); // one value: itself
    for (uint32_t i = 0; i < 98u; i++) {
        us_video_hist_add(&h, 1000);
    }
    us_video_hist_add(&h, 30000);
    const uint32_t bin_end = (1000u / US_BUDGET_VIDEO_STATS_BIN_US + 1u) * US_BUDGET_VIDEO_STATS_BIN_US - 1u;
    US_TEST_CHECK(h.n == 100u && us_video_hist_p99(&h) == bin_end); // rank 99 is 1000, its bin's end
    us_video_hist_add(&h, 30000);
    us_video_hist_add(&h, 30000); // 102 values: rank 101 is 30000, its bin's end past the largest
    US_TEST_CHECK(us_video_hist_p99(&h) == 30000u && h.max == 30000u);
    us_video_hist_t far = {.n = 0};
    const uint32_t beyond = US_BUDGET_VIDEO_STATS_BINS * US_BUDGET_VIDEO_STATS_BIN_US + 12345u;
    us_video_hist_add(&far, 10);
    us_video_hist_add(&far, beyond); // the last bin: the largest value
    US_TEST_CHECK(us_video_hist_p99(&far) == beyond && far.bin[US_BUDGET_VIDEO_STATS_BINS - 1u] == 1u);
}

static void test_rules(void) {
    US_TEST_CHECK(us_video_due_us(0, 25, 1) == 0 && us_video_due_us(25, 25, 1) == 1000000);
    US_TEST_CHECK(us_video_due_us(30, 30000, 1001) == 1001000);
    // the vblank nearest a frame's time: the first one no earlier than half a vblank before it
    US_TEST_CHECK(us_video_due(1000000 - V / 2, 1000000) && !us_video_due(1000000 - V / 2 - 1, 1000000));
    us_video_clock_t c;
    us_video_clock_system(&c, 5000);
    US_TEST_CHECK(us_video_clock_us(&c, 123, 5000) == 0 && us_video_clock_us(&c, 0, 45000) == 40000);
    clock_on_audio();
    uint8_t h[US_FORMATS_META_SECTOR] = {0};
    uint32_t w = 1;
    uint32_t ht = 1;
    US_TEST_CHECK(!us_video_psmf_size(h, &w, &ht) && w == 0u && ht == 0u);
    us_test_copy(h, "PSMF", 4);
    h[0x8E] = 30; // 480 x 272: the screen
    h[0x8F] = 17;
    US_TEST_CHECK(us_video_psmf_size(h, &w, &ht) && w == 480u && ht == 272u);
    h[0x8E] = 31; // wider than the screen
    US_TEST_CHECK(!us_video_psmf_size(h, &w, &ht));
    h[0x8E] = 9; // the reference's 144 x 80
    h[0x8F] = 5;
    US_TEST_CHECK(us_video_psmf_size(h, &w, &ht) && w == 144u && ht == 80u);
    // a frame's track sample: its time at the mixer's rate
    US_TEST_CHECK(us_video_sample_of(10, 25, 1) == 17640u && us_video_sample_of(30, 30000, 1001) == 44144u);
    // a pack group's first pack: its system header and AU table, the table's access unit count
    uint8_t pack[2048] = {0};
    uint32_t aus = 7;
    US_TEST_CHECK(!us_video_group_start(pack, &aus) && aus == 0u);
    group_pack(pack, 300);
    US_TEST_CHECK(us_video_group_start(pack, &aus) && aus == 300u);
    pack[35] = 0xBE; // a padding packet where the table belongs
    US_TEST_CHECK(!us_video_group_start(pack, &aus));
    group_pack(pack, 0); // a table of no access unit
    US_TEST_CHECK(!us_video_group_start(pack, &aus));
    group_pack(pack, 1);
    pack[17] = 0xE0; // a video packet after the pack header, no system header
    US_TEST_CHECK(!us_video_group_start(pack, &aus));
}

// ---- the synthetic package ---------------------------------------------------------------------------------------

static void put_be32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)(v >> 24u);
    p[1] = (uint8_t)(v >> 16u);
    p[2] = (uint8_t)(v >> 8u);
    p[3] = (uint8_t)v;
}

// Marks pack `p` the first pack of a pack group of `aus` access units (A-7 section 3.3: the system header after the
// 14-byte pack header, the AU table after it, its access unit count at its data offset 16).
static void group_pack(uint8_t *p, uint32_t aus) {
    static const uint8_t k_system[4] = {0, 0, 1, 0xBB};
    static const uint8_t k_table[4] = {0, 0, 1, 0xBF};
    us_test_copy(p + 14, k_system, 4);
    us_test_copy(p + 32, k_table, 4);
    p[54] = (uint8_t)(aus >> 8u);
    p[55] = (uint8_t)aus;
}

// A movie asset (formats.toml [asset.movie]): its header, the PSMF header from the next sector, then FRAMES access
// units of AU packets, the first packet of unit k starting with k (mpeg's model shows it), a pack group every `group`
// frames.
static uint32_t movie(uint8_t *out, uint32_t audio, bool good, uint32_t group) {
    const uint32_t packets = FRAMES * AU;
    us_test_fill(out, 0, MOVIE_HEAD);
    us_test_put32(out + 0, 2048);                   // psmf_offset
    us_test_put32(out + 4, 2048 + packets * 2048u); // psmf_size
    us_test_put32(out + 8, audio);                  // audio
    us_test_put32(out + 12, FRAMES);                // frames
    us_test_put16(out + 16, 25);                    // fps_num
    us_test_put16(out + 18, 1);                     // fps_den
    uint8_t *psmf = out + 2048;
    us_test_copy(psmf, good ? "PSMF" : "XSMF", 4);
    put_be32(psmf + 8, 2048);
    put_be32(psmf + 12, packets * 2048u);
    psmf[0x8E] = 30;
    psmf[0x8F] = 17;
    for (uint32_t j = 0; j < packets; j++) {
        uint8_t *p = out + MOVIE_HEAD + (size_t)j * 2048u;
        us_test_fill(p, (uint8_t)j, 2048);
        if (j % AU == 0u) {
            us_test_put32(p, j / AU);
        }
        if (j % (AU * group) == 0u) {
            group_pack(p, group);
        }
    }
    return MOVIE_HEAD + packets * 2048u;
}

// The movie's track (formats.toml [asset.stream]): the header, its frame index (no padded frame), its frames.
static uint32_t track(void) {
    us_test_fill(s_track, 0, sizeof s_track);
    us_test_put32(s_track + 0, RATE);
    s_track[4] = 2;
    us_test_put32(s_track + 8, TRACK_FRAMES);
    us_test_put32(s_track + 12, 1105);
    us_test_put32(s_track + 16, TRACK_FRAMES * 1152u - 2000u);
    us_test_put32(s_track + 20, 0xFFFFFFFFu);
    us_test_put32(s_track + 28, 48);
    us_test_put32(s_track + 32, TRACK_DATA);
    for (uint32_t g = 0; g * 32u < TRACK_FRAMES; g++) {
        us_test_put32(s_track + 48 + (size_t)4u * g, g * 32u * 417u);
    }
    for (uint32_t k = 0; k < TRACK_FRAMES; k++) {
        us_test_put32(s_track + TRACK_DATA + (size_t)k * 417u, k);
    }
    return (uint32_t)sizeof s_track;
}

// The MP3 decoder's model: logs which track frame it decoded (its first word), writes silence.
static int32_t mp3_model(const void *ctx, const uint8_t *frame, uint32_t bytes, int16_t *pcm, uint32_t since_init) {
    (void)ctx;
    (void)bytes;
    (void)since_init;
    uint32_t k = 0;
    us_test_copy(&k, frame, sizeof k);
    if (s.mp3_n < MP3_LOG) {
        s.mp3[s.mp3_n++] = k;
    }
    us_test_fill(pcm, 0, US_SND_MP3_PCM_BYTES);
    return 0;
}

static void write_package(void) {
    s_movies[0] =
        (us_test_asset_t){.bytes = s_movie, .size = movie(s_movie, US_PACK_ID(US_ASSET_CLASS_MOVIE, 1), true, GROUP)};
    s_movies[1] = (us_test_asset_t){.bytes = s_track, .size = track()};
    s_movies[2] = (us_test_asset_t){.bytes = s_plain, .size = movie(s_plain, 0, true, GROUP)};
    s_movies[3] = (us_test_asset_t){.bytes = s_bad, .size = movie(s_bad, 0, false, GROUP)};
    s_movies[4] = (us_test_asset_t){.bytes = s_dense, .size = movie(s_dense, 0, true, 1)};
    s_bg[0] = (us_test_asset_t){.bytes = s_still, .size = sizeof s_still};
    us_test_package_t pkg = {0};
    us_test_fill(pkg.id, 7, sizeof pkg.id);
    pkg.assets[US_ASSET_CLASS_MOVIE] = s_movies;
    pkg.count[US_ASSET_CLASS_MOVIE] = MOVIES;
    pkg.assets[US_ASSET_CLASS_BG] = s_bg;
    pkg.count[US_ASSET_CLASS_BG] = 1;
    US_TEST_CHECK(us_test_tmpdir(s_dir, sizeof s_dir, "video") && us_test_package_write(s_dir, &pkg));
}

// ---- the boot and the vblanks
// ----------------------------------------------------------------------------------------

static void boot(bool decoder) {
    us_sys_host_reset();
    us_io_host_reset();
    us_gpu_host_reset();
    us_snd_host_reset();
    us_mpeg_host_reset();
    us_mpeg_host_au_packets(AU);
    us_snd_host_set_decoder(mp3_model);
    if (!decoder) {
        us_mpeg_host_fail(US_MPEG_HOST_INIT, RAW);
    }
    us_mem_arena_t a;
    us_mem_arena_init(&a, s_files, sizeof s_files);
    char root[300];
    us_test_join(root, sizeof root, s_dir, "/");
    US_TEST_CHECK(us_pack_init(&a, root) == US_OK && us_loader_init(&a) == US_OK);
    us_mem_arena_init(&a, s_diag, sizeof s_diag);
    US_TEST_CHECK(us_diag_init(&a, "/dev/null") == US_OK);
    us_mem_arena_init(&a, s_gpu, sizeof s_gpu);
    US_TEST_CHECK(us_gpu_init(&a) == US_OK);
    us_mem_arena_init(&a, s_snd, sizeof s_snd);
    US_TEST_CHECK(us_snd_init(&a) == US_OK);
    us_mem_arena_init(&a, s_audio, sizeof s_audio);
    US_TEST_CHECK(us_audio_init(&a) == US_OK);
    const us_dma_buf_t media = {s_media, sizeof s_media};
    US_TEST_CHECK(us_video_init(&media) == US_OK);
    us_test_fill(&s, 0, sizeof s);
}

static void pump(void) {
    for (uint32_t n = 0; us_loader_step() && n < 10000u; n++) {
    }
}

// One vblank: the loader's reads, a vblank of virtual time, the audio grains it reaches, the movie's frame; the
// frames it drew (the RAM textures bound: the frame index in their first word).
static void vblank(bool loads) {
    if (loads) {
        pump();
    }
    us_sys_host_advance_us((uint64_t)V);
    const uint64_t due = us_sys_time_us() * RATE / 1000000u / US_BUDGET_AUDIO_GRAIN_SAMPLES;
    for (; s.grains < due && !s.mixer_stopped; s.grains++) {
        us_audio_grain();
    }
    us_video_frame();
    uint32_t count = 0;
    const us_gpu_host_event_t *e = us_gpu_host_events(&count);
    for (; s.events < count; s.events++) {
        const uint8_t *ptr = e[s.events].ptr;
        if (e[s.events].kind == US_GPU_HOST_TEX && ptr >= s_media && ptr < s_media + sizeof s_media &&
            s.draws < 2u * FRAMES) {
            uint32_t k = 0;
            us_test_copy(&k, ptr, sizeof k);
            s.drawn[s.draws++] = k;
        }
    }
}

// Runs the active movie to its end (at most `limit` vblanks); the vblanks it took.
static uint32_t run(uint32_t limit) {
    uint32_t n = 0;
    while (us_video_active() && n < limit) {
        vblank(true);
        n++;
    }
    return n;
}

static bool in_order(void) {
    for (uint32_t i = 1; i < s.draws; i++) {
        if (s.drawn[i] <= s.drawn[i - 1u]) {
            return false;
        }
    }
    return true;
}

// A failed US_ASSERT in a child: said where, then the child stops with a failing verdict.
static void on_panic(const us_panic_t *p) {
    (void)printf("panic: %s:%lu %s\n", p->file, (unsigned long)p->line, us_err_name(p->err));
    (void)fflush(stdout);
    (void)kill(getpid(), SIGUSR2);
}

// Runs fn() in a child process; a failed check there fails the parent's run, and so does a child that runs past
// US_TEST_CHILD_SECONDS (us_test.h).
static void isolated(void (*fn)(void)) {
    (void)fflush(stdout);
    const pid_t pid = fork();
    if (pid == 0) {
        us_test_child_bound(US_TEST_CHILD_SECONDS);
        s_test_failures = 0;
        us_panic_set_hook(on_panic);
        fn();
        (void)fflush(stdout);
        (void)kill(getpid(), s_test_failures == 0 ? SIGUSR1 : SIGUSR2);
    }
    int status = 0;
    US_TEST_CHECK(pid > 0 && waitpid(pid, &status, 0) == pid);
    (void)us_test_child_timed_out(status, "isolated");
    US_TEST_CHECK(WIFSIGNALED(status) && WTERMSIG(status) == SIGUSR1);
}

// ---- whole movies
// ----------------------------------------------------------------------------------------------------

// Without a track, on the system clock: every frame drawn once, in order, at the vblank nearest its time.
static void plays_on_the_system_clock(void) {
    boot(true);
    us_video_play(US_PACK_ID(US_ASSET_CLASS_MOVIE, 2), false);
    US_TEST_CHECK(us_video_active());
    const uint32_t n = run(400);
    const us_video_stats_t st = us_video_stats();
    US_TEST_CHECK(!us_video_active() && st.err == US_OK && !st.track && !st.skipped);
    US_TEST_CHECK(st.frames == FRAMES && st.decoded == FRAMES && st.shown == FRAMES && st.dropped == 0u);
    US_TEST_CHECK(s.draws == FRAMES && s.drawn[0] == 0u && s.drawn[FRAMES - 1] == FRAMES - 1u && in_order());
    US_TEST_CHECK(st.synced >= FRAMES - 2u && st.sync_min_us >= -V / 2 && st.sync_max_us <= V / 2);
    // every decode timed (the host's model takes no time); the A/V offset's 99th percentile of fewer than 100 frames
    // is their largest magnitude
    const int32_t mag = -st.sync_min_us > st.sync_max_us ? -st.sync_min_us : st.sync_max_us;
    US_TEST_CHECK(st.decode_timed == st.decoded && st.decode_p99_us == 0u && st.decode_max_us == 0u);
    US_TEST_CHECK(mag > 0 && st.sync_p99_us == (uint32_t)mag);
    // the movie's 1.2 s, its opening's reads and its closing: no stall, no wait past its end
    US_TEST_CHECK((int64_t)n * V >= us_video_due_us(FRAMES, 25, 1) &&
                  (int64_t)n * V < us_video_due_us(FRAMES + 3, 25, 1));
    US_TEST_CHECK(us_mpeg_host_record()->teardowns == 1u && us_gpu_host_list_overwrites() == 0u);
}

// The start error's bound (ruling LR-42): the first frame is drawn in the vblank after the grain that sounded the
// track's first sample (main sees audio's answer at most a vblank late, the clock bounds that sample within a grain)
// and shows two vblanks after it is drawn.
#define START_MAX_US (US_VIDEO_LATENCY_US + V + GRAIN_US)

// With its track: the track plays on the movie channel from its first sample, the frames on its clock: the first
// drawn once the track has sounded (never passed over), the rest at the vblank nearest their times.
static void plays_on_the_track(void) {
    boot(true);
    us_video_play(US_PACK_ID(US_ASSET_CLASS_MOVIE, 0), false);
    (void)run(400);
    const us_video_stats_t st = us_video_stats();
    US_TEST_CHECK(st.err == US_OK && st.track && st.shown == FRAMES && st.dropped == 0u && in_order());
    US_TEST_CHECK(s.drawn[0] == 0u && st.start_us >= US_VIDEO_LATENCY_US - GRAIN_US && st.start_us <= START_MAX_US);
    US_TEST_CHECK(st.sync_min_us >= -V / 2 - GRAIN_US && st.sync_max_us <= START_MAX_US);
    const int32_t mag = -st.sync_min_us > st.sync_max_us ? -st.sync_min_us : st.sync_max_us;
    US_TEST_CHECK(st.decode_timed == st.decoded && st.sync_p99_us == (uint32_t)mag); // fewer than 100: the largest
    US_TEST_CHECK(s.mp3_n > 0u && s.mp3[0] == 0u);                                   // the track from its first frame
    US_TEST_CHECK(us_audio_finished(US_AUDIO_MOVIE, 0) == 1u); // stopped and finished before the movie let go
}

// However late the track's first reads land, the picture waits for its sound (ruling LR-42): with the loader held
// for ten vblanks after the track's play, nothing is drawn until the track has sounded, and the first frame then shows
// within the start error's bound of the clock sample audio says the track's first sample sounded at.
static void starts_with_its_track(void) {
    boot(true);
    us_video_play(US_PACK_ID(US_ASSET_CLASS_MOVIE, 0), false);
    for (uint32_t i = 0; i < 3u; i++) {
        vblank(true); // the headers land, the decoder opens, the first picture decodes, the track is played
    }
    US_TEST_CHECK(us_audio_sounded(US_AUDIO_MOVIE, 0, 1) == UINT64_MAX);
    for (uint32_t i = 0; i < 10u; i++) {
        vblank(false); // the track's header and frames do not land
    }
    US_TEST_CHECK(s.draws == 0u && us_audio_sounded(US_AUDIO_MOVIE, 0, 1) == UINT64_MAX);
    (void)run(400);
    const us_video_stats_t st = us_video_stats();
    const uint64_t at = us_audio_sounded(US_AUDIO_MOVIE, 0, 1);
    US_TEST_CHECK(at != UINT64_MAX && at >= (uint64_t)13u * V * RATE / 1000000u);
    US_TEST_CHECK(st.err == US_OK && st.track && st.shown == FRAMES && st.dropped == 0u && in_order());
    US_TEST_CHECK(st.track_wait_us >= 10u * V && st.start_us >= 0 && st.start_us <= START_MAX_US);
}

// A clock that jumps ahead: the frames whose slots have gone are passed over, the rest drawn in order.
static void passes_over_late_frames(void) {
    boot(true);
    us_video_play(US_PACK_ID(US_ASSET_CLASS_MOVIE, 2), false);
    for (uint32_t i = 0; i < 20u; i++) {
        vblank(true);
    }
    us_sys_host_advance_us(200000); // five frames' time lost
    (void)run(400);
    const us_video_stats_t st = us_video_stats();
    // five frames' time lost: some passed over (at most two decodes a vblank catch up), none drawn out of order
    US_TEST_CHECK(st.err == US_OK && st.decoded == FRAMES && st.dropped >= 3u && st.dropped <= 5u);
    US_TEST_CHECK(st.shown + st.dropped == FRAMES);
    US_TEST_CHECK(s.draws == st.shown && in_order() && s.drawn[s.draws - 1u] == FRAMES - 1u);
}

// A skippable movie ends at the player's skip; one that is not plays on.
static void skips(void) {
    boot(true);
    us_video_play(US_PACK_ID(US_ASSET_CLASS_MOVIE, 2), true);
    for (uint32_t i = 0; i < 20u; i++) {
        vblank(true);
    }
    us_video_skip();
    US_TEST_CHECK(run(10) <= 3u && !us_video_active());
    us_video_stats_t st = us_video_stats();
    US_TEST_CHECK(st.skipped && st.err == US_OK && st.shown > 0u && st.shown < FRAMES);
    us_video_play(US_PACK_ID(US_ASSET_CLASS_MOVIE, 2), false);
    for (uint32_t i = 0; i < 20u; i++) {
        vblank(true);
    }
    us_video_skip();
    (void)run(400);
    st = us_video_stats();
    US_TEST_CHECK(!st.skipped && st.shown == FRAMES);
}

// A decode error ends the movie, logged, with the firmware's code; the script would go on (video.md section 3).
static void ends_on_a_decode_error(void) {
    boot(true);
    us_video_play(US_PACK_ID(US_ASSET_CLASS_MOVIE, 2), false);
    for (uint32_t i = 0; i < 12u; i++) {
        vblank(true);
    }
    us_mpeg_host_fail(US_MPEG_HOST_DECODE, RAW);
    US_TEST_CHECK(run(10) <= 4u && !us_video_active());
    const us_video_stats_t st = us_video_stats();
    US_TEST_CHECK(st.err == US_E_VIDEO_DECODE && st.raw == RAW && st.shown < FRAMES);
    US_TEST_CHECK(us_mpeg_host_record()->teardowns == 1u);
}

// Assets that do not play: another class's, a broken PSMF header, one past the class's assets.
static void refuses(void) {
    boot(true);
    us_video_play(US_PACK_ID(US_ASSET_CLASS_BG, 0), true);
    US_TEST_CHECK(!us_video_active() && us_video_stats().err == US_E_PACK_ASSET);
    us_video_play(US_PACK_ID(US_ASSET_CLASS_MOVIE, 3), true);
    US_TEST_CHECK(us_video_active());
    (void)run(10);
    US_TEST_CHECK(!us_video_active() && us_video_stats().err == US_E_PACK_ASSET && us_video_stats().shown == 0u);
    us_video_play(US_PACK_ID(US_ASSET_CLASS_MOVIE, MOVIES), true); // past the class's assets
    US_TEST_CHECK(!us_video_active() && us_video_stats().err == US_E_PACK_ASSET);
}

// A decoder that did not start at boot: every movie ends at once.
static void no_decoder(void) {
    boot(false);
    us_video_play(US_PACK_ID(US_ASSET_CLASS_MOVIE, 2), true);
    US_TEST_CHECK(!us_video_active() && us_video_stats().err == US_E_VIDEO_DECODE);
}

// A synthetic sleep (system.md section 3) from the vblank boundary: audio parks after its grain, video suspends, the
// loader closes its files, the Media Engine's state is lost, `us` pass with the clocks held (the audio clock does not
// move: no grain); then the loader reopens, snd and audio resume, video resumes.
static void sleep_for(uint64_t us) {
    us_audio_suspend();
    us_audio_grain();
    US_TEST_CHECK(us_audio_parked());
    us_video_suspend();
    us_loader_suspend();
    pump();
    us_mpeg_host_sleep();
    us_sys_host_advance_us(us);
    s.grains = us_sys_time_us() * RATE / 1000000u / US_BUDGET_AUDIO_GRAIN_SAMPLES; // no grain ran meanwhile
    us_loader_resume();
    pump();
    US_TEST_CHECK(us_snd_resume() == US_OK);
    us_audio_resume();
    us_video_resume();
}

// The index in s.drawn of the first draw that goes back (a restart), or s.draws.
static uint32_t first_back(void) {
    for (uint32_t i = 1; i < s.draws; i++) {
        if (s.drawn[i] <= s.drawn[i - 1u]) {
            return i;
        }
    }
    return s.draws;
}

// A sleep mid-movie (video.md section 2, system.md section 3 resume step 6; INV-SYS-2's movie part): the movie
// restarts from the last pack group at or before the frame drawn (frame 10 for frame 15), every frame from there drawn
// in order to the end, the decoder created again, the track played again from that frame's time (its decode begins
// two priming frames before the frame holding sample 17 640 plus the decoder's delay: frame 14) once audio has
// resumed, with nothing of the old position sounding first, and the picture waiting for it as at a start.
static void restarts_after_a_sleep(void) {
    boot(true);
    us_video_play(US_PACK_ID(US_ASSET_CLASS_MOVIE, 0), false);
    for (uint32_t i = 0; i < 80u && (s.draws == 0u || s.drawn[s.draws - 1u] < 15u); i++) {
        vblank(true);
    }
    US_TEST_CHECK(s.draws == 16u && s.drawn[15] == 15u);
    const uint32_t logged = s.mp3_n;
    sleep_for(3000000);
    (void)run(400);
    const us_video_stats_t st = us_video_stats();
    const uint32_t back = first_back();
    US_TEST_CHECK(st.err == US_OK && st.restarts == 1u && st.track && back == 16u && s.draws == 16u + (FRAMES - 10u));
    bool order = true;
    for (uint32_t i = back; i < s.draws; i++) {
        order = order && s.drawn[i] == 10u + (i - back);
    }
    US_TEST_CHECK(order && st.dropped == 0u);
    US_TEST_CHECK(us_mpeg_host_record()->opens == 2u && us_mpeg_host_record()->teardowns == 2u);
    US_TEST_CHECK(logged < s.mp3_n && s.mp3[logged] == 14u); // the restart's track, never the old position first
    US_TEST_CHECK(us_audio_sounded(US_AUDIO_MOVIE, 0, 2) != UINT64_MAX && st.start_us <= START_MAX_US);
    US_TEST_CHECK(st.sync_min_us >= -V / 2 - GRAIN_US && st.sync_max_us <= START_MAX_US);
}

// A firmware error a sleep cut (the decoder lost its state before the app saw the suspend) is held for a frame: the
// suspend that follows restarts the movie, which ends without an error; without a suspend it ends the movie
// (ends_on_a_decode_error).
static void holds_a_fault_across_a_sleep(void) {
    boot(true);
    us_video_play(US_PACK_ID(US_ASSET_CLASS_MOVIE, 2), false);
    for (uint32_t i = 0; i < 20u; i++) {
        vblank(true);
    }
    us_mpeg_host_sleep();
    const uint32_t gets = us_mpeg_host_record()->calls[US_MPEG_HOST_AU_GET];
    for (uint32_t i = 0; i < 4u && us_mpeg_host_record()->calls[US_MPEG_HOST_AU_GET] == gets; i++) {
        vblank(true); // until a decode was tried on the lost decoder
    }
    US_TEST_CHECK(us_mpeg_host_record()->calls[US_MPEG_HOST_AU_GET] > gets && us_video_active());
    sleep_for(1000000);
    (void)run(400);
    const us_video_stats_t st = us_video_stats();
    US_TEST_CHECK(st.err == US_OK && st.restarts == 1u && !st.track && s.drawn[s.draws - 1u] == FRAMES - 1u);
}

// Pack groups denser than the history the feed keeps (one per frame): the feed waits for the frames drawn (at the
// first frame's draw it has fed no further than the groups it keeps, though the whole stream has landed) and never
// starves the decoder, and a sleep restarts at the frame drawn, its own group's.
static void dense_groups(void) {
    boot(true);
    us_video_play(US_PACK_ID(US_ASSET_CLASS_MOVIE, 4), false);
    for (uint32_t i = 0; i < 20u && s.draws == 0u; i++) {
        vblank(true);
    }
    US_TEST_CHECK(s.draws == 1u && us_mpeg_host_record()->packets_in <= US_VIDEO_GROUPS * AU);
    for (uint32_t i = 0; i < 80u && s.drawn[s.draws - 1u] < 22u; i++) {
        vblank(true);
    }
    US_TEST_CHECK(s.draws == 23u && in_order());
    sleep_for(500000);
    (void)run(400);
    const us_video_stats_t st = us_video_stats();
    US_TEST_CHECK(st.err == US_OK && st.restarts == 1u && st.dropped == 0u && first_back() == 23u);
    US_TEST_CHECK(s.drawn[23] == 22u && s.draws == 23u + (FRAMES - 22u));
}

// A movie lets go of the arena only once its reads have ended: skipped while its first read is still queued, it
// stays active until the loader has ended the cancelled read.
static void releases_its_reads(void) {
    boot(true);
    us_video_play(US_PACK_ID(US_ASSET_CLASS_MOVIE, 2), true);
    us_video_skip();
    for (uint32_t i = 0; i < 3u && us_video_active(); i++) {
        vblank(false); // the loader does not run: the read stays queued
    }
    US_TEST_CHECK(us_video_active());
    US_TEST_CHECK(run(3) <= 2u);
    US_TEST_CHECK(!us_video_active() && us_video_stats().skipped && us_video_stats().shown == 0u);
}

// ... and only once its track's play has finished: skipped while the mixer runs no grain, it stays active until the
// mixer has taken the stop (audio may still read the track's chunk until then).
static void releases_its_track(void) {
    boot(true);
    us_video_play(US_PACK_ID(US_ASSET_CLASS_MOVIE, 0), true);
    for (uint32_t i = 0; i < 20u; i++) {
        vblank(true);
    }
    US_TEST_CHECK(us_video_stats().track);
    s.mixer_stopped = true;
    us_video_skip();
    for (uint32_t i = 0; i < 4u && us_video_active(); i++) {
        vblank(true);
    }
    US_TEST_CHECK(us_video_active());
    s.mixer_stopped = false;
    US_TEST_CHECK(run(4) <= 2u && !us_video_active() && us_audio_finished(US_AUDIO_MOVIE, 0) == 1u);
}

// ... and only once the GE has copied its last frame: skipped in the vblank after a draw (every read landed, no
// track), it stays active until that frame's list is done.
static void releases_the_ge(void) {
    boot(true);
    us_video_play(US_PACK_ID(US_ASSET_CLASS_MOVIE, 2), true);
    uint32_t draws = 0;
    for (uint32_t i = 0; i < 40u && (i < 20u || s.draws == draws); i++) {
        draws = s.draws;
        vblank(true);
    }
    US_TEST_CHECK(s.draws == draws + 1u); // the last vblank drew a frame
    us_video_skip();
    vblank(true);
    US_TEST_CHECK(us_video_active());
    if (us_video_active()) {
        vblank(true);
    }
    US_TEST_CHECK(!us_video_active());
}

// The arena short of the player's need is the boot's budget error.
static void short_arena(void) {
    us_sys_host_reset();
    us_mpeg_host_reset();
    const us_dma_buf_t media = {s_media, US_BUDGET_VIDEO_ARENA_NEED_BYTES - US_DMA_ALIGN};
    US_TEST_CHECK(us_video_init(&media) == US_E_MEM_BUDGET);
}

int main(void) {
    test_rules();
    test_hist();
    write_package();
    isolated(plays_on_the_system_clock);
    isolated(plays_on_the_track);
    isolated(starts_with_its_track);
    isolated(restarts_after_a_sleep);
    isolated(holds_a_fault_across_a_sleep);
    isolated(dense_groups);
    isolated(passes_over_late_frames);
    isolated(skips);
    isolated(ends_on_a_decode_error);
    isolated(refuses);
    isolated(no_decoder);
    isolated(releases_its_reads);
    isolated(releases_its_track);
    isolated(releases_the_ge);
    isolated(short_arena);
    return us_test_result("test_video");
}
