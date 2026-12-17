// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The host harness of app's tests (test_app.c, test_app_ui.c; C-TEST-1; synthetic data only, G-DATA-1): a
// hand-assembled package written to a temporary folder (one unit of the code assembled so far, a background picture,
// a movie for mpeg's host model, an interface text block), the test EBOOT's hooks (sessions, the oracle's input, the
// pad, the trace, the frames, the stop), the loader pumped on a thread of the test's (or the product's threads), the
// boot, one frame and frames until a condition, and the child process each scenario runs in (boot carves partition
// memory once per process).

#ifndef US_TEST_APP_H
#define US_TEST_APP_H

#include <inttypes.h>
#include <pthread.h>
#include <signal.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <unistd.h>

#include "app/app.h"
#include "app/app_int.h"
#include "audio/audio.h"
#include "base/us_assert.h"
#include "diag/diag.h"
#include "dlg/host/dlg_host.h"
#include "fx/fx_effects_int.h"
#include "gpu/host/gpu_host.h"
#include "io/host/io_host.h"
#include "loader/loader.h"
#include "mpeg/host/mpeg_host.h"
#include "pad/host/pad_host.h"
#include "snd/host/snd_host.h"
#include "sys/host/sys_host.h"
#include "ui/ui.h"
#include "us_test.h"
#include "us_test_pack.h"
#include "video/video.h"

enum { CODE_MAX = 256, OPS_MAX = 64, FRAMES_MAX = 1200 };

enum {
    MOVIE_AU = 4,                                              // packets per access unit in mpeg's host model
    MOVIE_FRAMES = 30,                                         // the movie's frames at 25 fps: 1.2 s
    MOVIE_HEAD = 4096,                                         // its header's sector and its PSMF header
    MOVIE_BYTES = MOVIE_HEAD + MOVIE_FRAMES * MOVIE_AU * 2048, // the movie asset
};

static uint32_t s_code[CODE_MAX];
static uint32_t s_words;
static uint32_t s_code_b[CODE_MAX]; // a second unit's code (s_words_b 0: the package has one unit)
static uint32_t s_words_b;
static uint32_t s_entry;                                       // the header's entry: the unit a new game starts at
static uint32_t s_extra = US_FORMATS_SCRIPT_HEADER_EXTRA_NONE; // the header's extra entry: the title's extra root
static uint32_t s_extra_flag;                                  // the global flag that shows it
static uint32_t s_seen_bits;                                   // the header's seen_bits (the registry's bits)
static uint32_t s_speakers;                                    // the voice mute table's speakers (keys 0xC0 + k)
// The second unit's block as given whole (its code, pages and glyphs: a scenario with text) in place of s_code_b's;
// NULL: assembled from s_code_b.
static const uint8_t *s_block_b_raw;
static uint32_t s_block_b_raw_bytes;
// The font class's assets (a glyph table and its atlas pages) and the ui class's (menu definitions); none by default.
static const us_test_asset_t *s_font_assets;
static uint32_t s_font_count;
static const us_test_asset_t *s_ui_assets;
static uint32_t s_ui_count;
static uint8_t s_dir_image[1024];
static uint8_t s_block_image[2048];
static uint8_t s_block_image_b[2048];
static uint8_t s_bg_image[3u * US_TEST_BLOCK];
static uint8_t s_movie_image[MOVIE_BYTES];
static char s_pkg_dir[256];
static uint32_t s_pool_floor;  // the header's pool_floor_blocks
static bool s_with_movie;      // the package holds a movie (class movie, asset 0)
static const uint8_t *s_texts; // the package's interface text block (class text, asset 0): NULL, none
static uint32_t s_texts_bytes;

// What the hooks saw.
static struct {
    uint32_t sessions_left; // sessions the title still starts
    uint32_t ops;
    uint32_t codes[OPS_MAX];
    uint64_t starts[OPS_MAX];
    uint64_t ends[OPS_MAX];
    us_app_frame_t last; // the last frame
    uint32_t frames;
    bool auto_mode; // the input hook toggles auto mode at the first frame
    bool confirm;   // the input hook confirms whenever asked
    bool toggled;
    uint32_t stops;
    us_err_t stop_err;
    uint32_t pump_every; // the loader is pumped every this many frames (0: never)
    uint64_t clock_step; // the host clock advances this many us per frame
    uint32_t held;       // the pad's buttons held at the next sample (the pad hook)
    uint32_t pad_us;     // the microseconds the pad hook takes on the host's clock (the frame's input phase)
    bool movie_seen;     // a frame ran while a movie was active
    bool threads;        // the product's loader and mixer threads run (us_app_threads): nothing is pumped
    bool loader_up;      // the test's loader thread runs (a boot that failed started none: nothing to pump)
    bool titled;         // no session hook: ui's title starts the sessions, as in the product
    us_app_rec_t *rec;   // the frame recorder the boot gives app (NULL: none, as in the product)
    bool product;        // boot as the product: no test mode, no hook at all (the pad is pad's: us_pad_host_set)
    const us_app_hooks_t *product_hooks; // with `product`: an entry's hooks (the frame-counter build's channel)
    const char *end_path;                // the end records' file the boot gives app (NULL: none)
    uint32_t end_calls;                  // end hook calls
    us_diag_end_t end_rec;               // the last record the end hook was given
    bool first_boot;                     // boot as a first boot, the card unread (us_app_env_t first_boot)
    bool quit_at_title;                  // the session hook asks app's exit (us_app_quit) once no session is left
    uint32_t quit_at_ops;                // the frame hook asks it once this many ops have ended (0: never)
    bool quit_asked;                     // either asked it
} s_h;

// ---- the package -------------------------------------------------------------------------------------------------

static inline void emit(uint32_t code, const uint32_t *operands, uint32_t n) {
    s_code[s_words++] = code | n << 8u;
    for (uint32_t i = 0; i < n; i++) {
        s_code[s_words++] = operands[i];
    }
}

#define OP(code, ...) emit((code), (const uint32_t[]){__VA_ARGS__}, (uint32_t)(sizeof((uint32_t[]){__VA_ARGS__}) / 4u))

static inline void put_be32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)(v >> 24u);
    p[1] = (uint8_t)(v >> 16u);
    p[2] = (uint8_t)(v >> 8u);
    p[3] = (uint8_t)v;
}

// A movie asset without a track (formats.toml [asset.movie]): its header, the PSMF header from the next sector, then
// MOVIE_FRAMES access units of MOVIE_AU packets for mpeg's host model (each unit's first packet starting with its
// index), as test_video.c's.
static inline uint32_t movie_image(void) {
    const uint32_t packets = MOVIE_FRAMES * MOVIE_AU;
    us_test_fill(s_movie_image, 0, MOVIE_HEAD);
    us_test_put32(s_movie_image + 0, 2048);                   // psmf_offset
    us_test_put32(s_movie_image + 4, 2048 + packets * 2048u); // psmf_size
    us_test_put32(s_movie_image + 12, MOVIE_FRAMES);          // frames
    us_test_put16(s_movie_image + 16, 25);                    // fps_num
    us_test_put16(s_movie_image + 18, 1);                     // fps_den
    uint8_t *psmf = s_movie_image + 2048;
    us_test_copy(psmf, "PSMF", 4);
    put_be32(psmf + 8, 2048);
    put_be32(psmf + 12, packets * 2048u);
    psmf[0x8E] = 30;
    psmf[0x8F] = 17;
    for (uint32_t j = 0; j < packets; j++) {
        uint8_t *p = s_movie_image + MOVIE_HEAD + (size_t)j * 2048u;
        us_test_fill(p, (uint8_t)j, 2048);
        if (j % MOVIE_AU == 0u) {
            us_test_put32(p, j / MOVIE_AU);
        }
    }
    return MOVIE_BYTES;
}

// A unit block of `words` words of `code` into `image`: its bytes (every section padded, as converted).
static inline uint32_t unit_block(uint8_t *image, const uint32_t *code, uint32_t words) {
    us_test_fill(image, 0, 2048u);
    us_test_put32(image, words); // [unit.block] code_words; the code from the section alignment on
    for (uint32_t i = 0; i < words; i++) {
        us_test_put32(image + 64u + (size_t)4u * i, code[i]);
    }
    return (64u + 4u * words + 63u) / 64u * 64u;
}

// Writes a package of one unit (the code assembled so far; with s_words_b a second unit of s_code_b, each unit its own
// file), one background picture (2 x 1 tiles, 8888), with s_with_movie a movie and with s_texts the interface text
// block into a fresh folder: the script directory (formats.toml [script.header]: no curve, the auto table, one speed,
// the pool floor s_pool_floor, the entry s_entry) and the units' blocks.
static inline bool package(void) {
    const uint32_t count = s_words_b > 0u || s_block_b_raw != NULL ? 2u : 1u;
    const uint32_t block = unit_block(s_block_image, s_code, s_words);
    uint32_t block_b = unit_block(s_block_image_b, s_code_b, s_words_b);
    if (s_block_b_raw != NULL) {
        us_test_copy(s_block_image_b, s_block_b_raw, s_block_b_raw_bytes);
        block_b = s_block_b_raw_bytes;
    }
    us_test_fill(s_dir_image, 0, sizeof s_dir_image);
    const uint32_t files = 64u, units = 128u, chars = 192u, autos = 256u, speeds = 320u;
    us_test_put32(s_dir_image + 0, count);         // units
    us_test_put32(s_dir_image + 4, count);         // files
    us_test_put32(s_dir_image + 12, s_speakers);   // characters
    us_test_put32(s_dir_image + 16, s_seen_bits);  // seen_bits
    us_test_put32(s_dir_image + 20, 4096);         // arena_floor
    us_test_put32(s_dir_image + 24, s_pool_floor); // pool_floor_blocks
    us_test_put32(s_dir_image + 28, autos);        // auto_table_offset
    us_test_put32(s_dir_image + 32, speeds);       // speed_table_offset
    us_test_put32(s_dir_image + 36, 2);            // skip_frames_per_page
    us_test_put32(s_dir_image + 40, 1);            // speeds
    us_test_put32(s_dir_image + 44, s_entry);      // entry
    us_test_put32(s_dir_image + 48, s_extra);      // extra_entry
    us_test_put32(s_dir_image + 52, s_extra_flag); // extra_flag
    for (uint32_t u = 0; u < count; u++) {         // file u (name hash u, sorted) is unit u's
        us_test_put32(s_dir_image + files + (size_t)24u * u, u);
        us_test_put32(s_dir_image + files + (size_t)24u * u + 16u, u);
        us_test_put32(s_dir_image + units + (size_t)16u * u, u);
        us_test_put32(s_dir_image + units + (size_t)16u * u + 4u, US_PACK_ID(US_ASSET_CLASS_SCRIPT, u + 1u));
        us_test_put32(s_dir_image + units + (size_t)16u * u + 8u, u == 0u ? block : block_b);
    }
    for (uint32_t k = 0; k < s_speakers; k++) { // no curves: the characters' section follows the units'
        us_test_put32(s_dir_image + chars + (size_t)8u * k, 0xC0u + k);
    }
    for (uint32_t w = 0; w < 8u; w++) {
        us_test_put32(s_dir_image + autos + (size_t)4u * w, 9000u);
    }
    const us_test_asset_t script[3] = {
        {s_dir_image, speeds + 12u, 0}, {s_block_image, block, 1}, {s_block_image_b, block_b, 2}};
    const uint32_t bg_bytes = us_test_picture(s_bg_image, sizeof s_bg_image, 0, 2, 1, 1, 7);
    const us_test_asset_t bg[1] = {{s_bg_image, bg_bytes, us_test_picture_meta(s_bg_image, 0)}};
    us_test_package_t pkg = {0};
    us_test_fill(pkg.id, 0x5A, sizeof pkg.id);
    pkg.assets[US_ASSET_CLASS_SCRIPT] = script;
    pkg.count[US_ASSET_CLASS_SCRIPT] = 1u + count;
    pkg.assets[US_ASSET_CLASS_BG] = bg;
    pkg.count[US_ASSET_CLASS_BG] = 1;
    const us_test_asset_t movies[1] = {{s_movie_image, s_with_movie ? movie_image() : 0u, 0}};
    pkg.assets[US_ASSET_CLASS_MOVIE] = movies;
    pkg.count[US_ASSET_CLASS_MOVIE] = s_with_movie ? 1u : 0u;
    const us_test_asset_t texts[1] = {{s_texts, s_texts_bytes, 0}};
    pkg.assets[US_ASSET_CLASS_TEXT] = texts;
    pkg.count[US_ASSET_CLASS_TEXT] = s_texts != NULL ? 1u : 0u;
    pkg.assets[US_ASSET_CLASS_FONT] = s_font_assets;
    pkg.count[US_ASSET_CLASS_FONT] = s_font_count;
    pkg.assets[US_ASSET_CLASS_UI] = s_ui_assets;
    pkg.count[US_ASSET_CLASS_UI] = s_ui_count;
    return bg_bytes != 0u && us_test_tmpdir(s_pkg_dir, sizeof s_pkg_dir, "app") &&
           us_test_package_write(s_pkg_dir, &pkg);
}

// ---- the hooks ---------------------------------------------------------------------------------------------------

static inline bool h_session(void *ctx, uint32_t *unit) {
    (void)ctx;
    *unit = 0;
    if (s_h.sessions_left == 0u) {
        if (s_h.quit_at_title && !s_h.quit_asked) {
            s_h.quit_asked = true;
            us_app_quit(); // the frame-counter build's end once its session is done (INV-SYS-10)
        }
        return false;
    }
    s_h.sessions_left--;
    return true;
}

static inline void h_input(void *ctx, bool awaits, us_play_input_t *in) {
    (void)ctx;
    in->auto_toggle = s_h.auto_mode && !s_h.toggled;
    s_h.toggled = s_h.toggled || in->auto_toggle;
    in->confirm = s_h.confirm && awaits;
}

static inline void h_pad(void *ctx, us_pad_t *pad) {
    (void)ctx;
    pad->held = s_h.held;
    us_sys_host_advance_us(s_h.pad_us);
}

static inline void h_trace(void *ctx, uint32_t unit, uint32_t pc, const us_op_t *op, uint64_t start_us,
                           uint64_t end_us) {
    (void)ctx, (void)unit, (void)pc;
    if (s_h.ops < OPS_MAX) {
        s_h.codes[s_h.ops] = (uint32_t)op->code;
        s_h.starts[s_h.ops] = start_us;
        s_h.ends[s_h.ops++] = end_us;
    }
}

static inline void h_frame(void *ctx, const us_app_frame_t *f) {
    (void)ctx;
    s_h.last = *f;
    s_h.frames++;
    s_h.movie_seen = s_h.movie_seen || us_video_active();
    if (s_h.quit_at_ops != 0u && s_h.ops >= s_h.quit_at_ops && !s_h.quit_asked) {
        s_h.quit_asked = true;
        us_app_quit(); // the frame-counter build's scripted QUIT while the session plays (INV-SYS-10)
    }
}

static inline void h_stop(void *ctx, us_err_t err, const char *file, uint32_t line) {
    (void)ctx, (void)file, (void)line;
    s_h.stops++;
    s_h.stop_err = err;
}

static inline void h_end(void *ctx, const us_diag_end_t *e) {
    (void)ctx;
    s_h.end_calls++;
    s_h.end_rec = *e;
}

static inline void panic(const us_panic_t *p) {
    (void)printf("panic %s:%" PRIu32 " %s\n", p->file, p->line, us_err_name(p->err));
    (void)fflush(stdout);
}

// The loader's thread: it does its work when the test asks and the test waits for it (deterministic, and off the main
// thread, as io requires after boot: INV-TIME-1).
static pthread_mutex_t s_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t s_cv = PTHREAD_COND_INITIALIZER;
static uint32_t s_asked;
static uint32_t s_done;

static inline void loader_body(void *arg) {
    (void)arg;
    for (;;) {
        (void)pthread_mutex_lock(&s_mu);
        while (s_asked == s_done) {
            (void)pthread_cond_wait(&s_cv, &s_mu);
        }
        (void)pthread_mutex_unlock(&s_mu);
        for (uint32_t n = 0; us_loader_step() && n < 100000u; n++) {
        }
        (void)pthread_mutex_lock(&s_mu);
        s_done++;
        (void)pthread_cond_broadcast(&s_cv);
        (void)pthread_mutex_unlock(&s_mu);
    }
}

// Starts the test's loader thread after a boot that succeeded (a failed boot starts none: pump then waits for nothing);
// whether it runs.
static inline bool loader_start(void) {
    const us_sys_thread_desc_t loader = {.name = "us_loader", .priority = 24u, .stack_bytes = 65536u};
    us_sys_thread_t th;
    s_h.loader_up = us_sys_thread_start(&loader, loader_body, NULL, &th) == US_OK;
    return s_h.loader_up;
}

// The loader's work, as its thread would do it, waited for; nothing while no loader thread runs (a failed boot).
static inline void pump(void) {
    if (!s_h.loader_up) {
        return;
    }
    (void)pthread_mutex_lock(&s_mu);
    s_asked++;
    (void)pthread_cond_broadcast(&s_cv);
    while (s_done != s_asked) {
        (void)pthread_cond_wait(&s_cv, &s_mu);
    }
    (void)pthread_mutex_unlock(&s_mu);
}

// Boots the package in test mode (`test`) with the hooks, as the trace oracle (`oracle`: the input hook's input) or
// with ui and video wired (the pad hook's buttons); the boot's error.
static inline us_err_t boot_as(bool test, bool oracle) {
    us_sys_host_reset();
    us_io_host_reset();
    us_dlg_host_reset();
    us_pad_host_reset();
    us_mpeg_host_reset();
    us_mpeg_host_au_packets(MOVIE_AU);
    us_app_env_t env = {.test = test,
                        .oracle = oracle,
                        .hooks = {.session = s_h.titled ? NULL : h_session,
                                  .input = oracle ? h_input : NULL,
                                  .pad = oracle ? NULL : h_pad,
                                  .trace = h_trace,
                                  .frame = h_frame,
                                  .stop = h_stop,
                                  .end = h_end},
                        .rec = s_h.rec};
    if (s_h.product) {
        env = (us_app_env_t){.test = false, .oracle = false};
        if (s_h.product_hooks != NULL) {
            env.hooks = *s_h.product_hooks;
        }
    }
    env.first_boot = s_h.first_boot;
    us_test_join(env.root, sizeof env.root, s_pkg_dir, "/");
    us_test_join(env.crash, sizeof env.crash, "/dev/", "null");
    if (s_h.end_path != NULL) {
        us_test_join(env.end, sizeof env.end, s_h.end_path, "");
    }
    s_h.pump_every = s_h.pump_every == 0u ? 1u : s_h.pump_every;
    us_snd_host_reset();
    // the product's own mixer ends its voices by the SAS's end flags (a stopped clip's buffer is freed by them, and
    // play's journal waits for that free): the host SAS raises them as the PSP's does (snd_host.h; ruling LR-188)
    us_snd_host_model(s_h.threads);
    const us_err_t err = us_app_boot(&env);
    us_panic_set_hook(panic); // a failed assertion names its place in the child's output
    if (s_h.threads) {
        US_TEST_CHECK(err != US_OK || us_app_threads() == US_OK);
        return err;
    }
    US_TEST_CHECK(err != US_OK || loader_start());
    return err;
}

static inline us_err_t boot(bool test) {
    return boot_as(test, true);
}

// One frame: the loader pumped as set, the host clock advanced; the loop's answer.
static inline us_app_next_t frame(void) {
    if (s_h.threads) {
        (void)usleep(500); // the threads' turn
    } else if (s_h.frames % s_h.pump_every == 0u) {
        pump();
    }
    us_sys_host_advance_us(s_h.clock_step);
    return us_app_frame();
}

// Frames until `done` holds or the loop quits (at most `max`): the frames run.
static inline uint32_t frames_until(bool (*done)(void), uint32_t max) {
    uint32_t n = 0;
    while (n < max && !done() && frame() == US_APP_CONTINUE) {
        n++;
    }
    return n;
}

static inline bool in_play(void) {
    return us_app_view().state == US_APP_PLAY && us_app_view().overlays == 0u;
}

static inline bool never(void) {
    return false;
}

// Runs `fn` in a child process; the parent counts its failures (the child reports them through a pipe and ends
// itself: C-ERR-2 bans exit). The child runs at most US_TEST_CHILD_SECONDS: one that runs past it is ended and fails.
static inline void child(void (*fn)(void), const char *name) {
    int fds[2];
    if (pipe(fds) != 0) {
        us_test_fail(__FILE__, __LINE__, name);
        return;
    }
    (void)fflush(stdout);
    const pid_t pid = fork();
    if (pid == 0) {
        us_test_child_bound(US_TEST_CHILD_SECONDS);
        (void)close(fds[0]);
        s_test_failures = 0;
        fn();
        (void)fflush(stdout);
        const int32_t failures = s_test_failures;
        (void)write(fds[1], &failures, sizeof failures);
        (void)kill(getpid(), SIGKILL);
    }
    (void)close(fds[1]);
    int32_t failures = -1;
    const bool read_all = pid > 0 && read(fds[0], &failures, sizeof failures) == (ssize_t)sizeof failures;
    (void)close(fds[0]);
    int status = 0;
    if (pid > 0) {
        (void)waitpid(pid, &status, 0);
    }
    if (!read_all || failures != 0) {
        if (!us_test_child_timed_out(status, name)) {
            (void)printf("%s: %" PRId32 " failure(s) (-1: the child died)\n", name, failures);
        }
        us_test_fail(__FILE__, __LINE__, name);
    }
}

#endif // US_TEST_APP_H
