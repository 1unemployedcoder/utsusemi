// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of play's MOVIE handler with a player (play/play_movie.c; the bytecode spec's MOVIE doc, script.md section
// 5, video.md section 2) on hand-assembled one-unit packages (us_test_play.h) and a stand-in for app's movie hooks:
// the movie handed over after its lead with whether the player may skip it (always; if_seen once it has been seen),
// the script waiting for its end and for its header's play length (duration_us, ruling LR-87), resuming at the later
// of the two with its tail, the movie marked seen, and skip mode skipping what its rule lets it skip with no wait at
// all.

#include <stdbool.h>
#include <stdint.h>

#include "gen/us_formats.h"
#include "gen/us_ops.h"
#include "pack/pack.h"
#include "play/play.h"
#include "us_test.h"
#include "us_test_pack.h"
#include "us_test_play.h"

enum { CODE_MAX = 64, CALLS = 8, PLAYS_FOR = 30 };

#define MOVIE_A US_PACK_ID(US_ASSET_CLASS_MOVIE, 0u)
#define MOVIE_B US_PACK_ID(US_ASSET_CLASS_MOVIE, 1u)

static uint32_t s_code[CODE_MAX];
static uint32_t s_words;
static uint8_t s_dir_image[1024];
static uint8_t s_block_image[1024];
static uint8_t s_movie_image[2][64]; // the movies' headers ([asset.movie]): MOVIE_A plays 100 ms, MOVIE_B 2 s
static char s_pkg_dir[256];

// What the stand-in player was asked: each movie, whether skippable, the vblank of the step it came in (virtual time:
// the header's read may hold the clocks for a frame); its movie ends after PLAYS_FOR polls.
static struct {
    uint32_t calls;
    uint32_t asset[CALLS];
    bool skippable[CALLS];
    uint64_t vblank[CALLS];
    uint32_t polls; // polls of the movie playing now
    bool playing;
    uint64_t ends[16]; // each traced op's end
    uint32_t codes[16];
    uint32_t ops;
} s;

static void movie_play(void *ctx, uint32_t asset, bool skippable) {
    (void)ctx;
    if (s.calls < CALLS) {
        s.asset[s.calls] = asset;
        s.skippable[s.calls] = skippable;
        s.vblank[s.calls] = us_vm_vblank_us(&s_pt_play.vm);
        s.calls++;
    }
    s.playing = true;
    s.polls = 0;
}

static bool movie_done(void *ctx) {
    (void)ctx;
    if (s.playing && ++s.polls >= PLAYS_FOR) {
        s.playing = false;
    }
    return !s.playing;
}

static void record(void *ctx, uint32_t unit, uint32_t pc, const us_op_t *op, uint64_t start_us, uint64_t end_us) {
    (void)ctx, (void)unit, (void)pc, (void)start_us;
    if (s.ops < 16u) {
        s.codes[s.ops] = (uint32_t)op->code;
        s.ends[s.ops++] = end_us;
    }
}

static void emit(uint32_t code, const uint32_t *operands, uint32_t n) {
    s_code[s_words++] = code | n << 8u;
    for (uint32_t i = 0; i < n; i++) {
        s_code[s_words++] = operands[i];
    }
}

static void movie(uint32_t asset, uint32_t skip, uint32_t lead_ms, uint32_t tail_ms) {
    const uint32_t operands[] = {asset, skip, lead_ms, tail_ms};
    emit(US_OP_MOVIE, operands, 4);
}

// Writes a package of one unit (the code so far) and boots it with the stand-in player (test_play.c's layout).
static bool package(void) {
    us_test_fill(s_block_image, 0, sizeof s_block_image);
    us_test_put32(s_block_image, s_words);
    for (uint32_t i = 0; i < s_words; i++) {
        us_test_put32(s_block_image + 64u + (size_t)4u * i, s_code[i]);
    }
    const uint32_t block = (64u + 4u * s_words + 63u) / 64u * 64u;
    us_test_fill(s_dir_image, 0, sizeof s_dir_image);
    const uint32_t files = 64u, units = 128u, autos = 192u, speeds = 256u;
    us_test_put32(s_dir_image + 0, 1);
    us_test_put32(s_dir_image + 4, 1);
    us_test_put32(s_dir_image + 20, 4096);
    us_test_put32(s_dir_image + 28, autos);
    us_test_put32(s_dir_image + 32, speeds);
    us_test_put32(s_dir_image + 36, 2);
    us_test_put32(s_dir_image + 40, 1);
    us_test_put32(s_dir_image + files + 16, 0);
    us_test_put32(s_dir_image + units + 4, US_PACK_ID(US_ASSET_CLASS_SCRIPT, 1u));
    us_test_put32(s_dir_image + units + 8, block);
    for (uint32_t w = 0; w < 8u; w++) {
        us_test_put32(s_dir_image + autos + (size_t)4u * w, 9000u);
    }
    const us_test_asset_t script[2] = {{s_dir_image, speeds + 12u, 0}, {s_block_image, block, 1}};
    for (uint32_t m = 0; m < 2u; m++) {
        us_test_fill(s_movie_image[m], 0, sizeof s_movie_image[m]);
        us_test_put32(s_movie_image[m] + 12, 25u + 25u * m); // frames at 25 fps: 1 s and 2 s, neither its length
        us_test_put16(s_movie_image[m] + 16, 25);
        us_test_put16(s_movie_image[m] + 18, 1);
        us_test_put32(s_movie_image[m] + 20, m == 0u ? 100000u : 2000000u); // duration_us
    }
    const us_test_asset_t movies[2] = {{s_movie_image[0], 64, 0}, {s_movie_image[1], 64, 0}};
    us_test_package_t pkg = {0};
    us_test_fill(pkg.id, 0x3C, sizeof pkg.id);
    pkg.assets[US_ASSET_CLASS_SCRIPT] = script;
    pkg.count[US_ASSET_CLASS_SCRIPT] = 2;
    pkg.assets[US_ASSET_CLASS_MOVIE] = movies;
    pkg.count[US_ASSET_CLASS_MOVIE] = 2;
    const us_play_hooks_t hooks = {.trace = record, .movie_play = movie_play, .movie_done = movie_done};
    return us_test_tmpdir(s_pkg_dir, sizeof s_pkg_dir, "play_movie") && us_test_package_write(s_pkg_dir, &pkg) &&
           pt_boot(s_pkg_dir, &hooks);
}

// Runs the session from the start with input `in` to its end.
static void run(us_play_input_t in) {
    const us_play_config_t config = {.auto_wait = 2, .text_speed = 0, .effects = true};
    s.ops = 0;
    s.calls = 0;
    US_TEST_CHECK(us_play_start(&s_pt_play, 0, 1u, &config) == US_OK);
    US_TEST_CHECK(pt_run(in, false, 600) == US_OK);
}

static uint64_t vblank(uint32_t k) {
    return (uint64_t)k * US_VM_VBLANK_US;
}

// The movie after its lead, the script waiting for its end, its tail from the vblank of the end; seen from then on.
static void plays_after_its_lead(void) {
    s_words = 0;
    movie(MOVIE_A, US_MOVIE_SKIP_NEVER, 100, 200);
    movie(MOVIE_A, US_MOVIE_SKIP_IF_SEEN, 0, 0);
    movie(MOVIE_B, US_MOVIE_SKIP_IF_SEEN, 0, 0);
    movie(MOVIE_B, US_MOVIE_SKIP_ALWAYS, 0, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    US_TEST_CHECK(!(s_pt_play.seen_movie & 1u));
    run((us_play_input_t){0});
    US_TEST_CHECK(s.calls == 4u && s.asset[0] == MOVIE_A && s.asset[1] == MOVIE_A && s.asset[2] == MOVIE_B);
    // the lead of 100 ms: handed over in the step whose frame holds it
    US_TEST_CHECK(s.vblank[0] <= 100000u && 100000u < s.vblank[0] + vblank(1));
    // the movie ended at its PLAYS_FOR-th poll, one a step from the next, after its 100 ms: the op ends with its tail
    // from that vblank
    US_TEST_CHECK(s.ops == 5u && s.codes[0] == US_OP_MOVIE && s.ends[0] == s.vblank[0] + vblank(PLAYS_FOR) + 200000u);
    // MOVIE_B's player ended at its PLAYS_FOR-th poll too, but its play length is 2 s from its start: the op waits on
    // that, not on the player's end nor on its frames / fps (ruling LR-87)
    US_TEST_CHECK(s.codes[2] == US_OP_MOVIE && s.ends[2] == s.ends[1] + 2000000u);
    // never; if_seen once seen (MOVIE_A had played); if_seen unseen (MOVIE_B); always
    US_TEST_CHECK(!s.skippable[0] && s.skippable[1] && !s.skippable[2] && s.skippable[3]);
    US_TEST_CHECK((s_pt_play.seen_movie & 3u) == 3u);
    run((us_play_input_t){0}); // a session later: the seen movies stay seen (the system save's bitset)
    US_TEST_CHECK(s.calls == 4u && s.skippable[2]);
}

// Skip mode skips a movie whose rule lets it skip (always; if_seen once seen) with no wait; others play.
static void skip_mode(void) {
    s_words = 0;
    movie(MOVIE_A, US_MOVIE_SKIP_ALWAYS, 100, 200);
    movie(MOVIE_B, US_MOVIE_SKIP_IF_SEEN, 0, 0);
    movie(MOVIE_B, US_MOVIE_SKIP_IF_SEEN, 0, 0);
    movie(MOVIE_A, US_MOVIE_SKIP_NEVER, 0, 0);
    emit(US_OP_END, NULL, 0);
    US_TEST_CHECK(package());
    run((us_play_input_t){.skip = true});
    // always: skipped at once (its end is its start); if_seen: played while unseen, skipped once seen; never: played
    US_TEST_CHECK(s.ends[0] == 0u && s.calls == 2u && s.asset[0] == MOVIE_B && s.asset[1] == MOVIE_A);
}

int main(void) {
    plays_after_its_lead();
    skip_mode();
    return us_test_result("test_play_movie");
}
