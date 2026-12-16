// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work; synthetic data only.
// Host tests of play's unit blocks read ahead (C-TEST-1; script.md section 2, resources.md section 6, ruling LR-102's
// remedy): a PRELOAD of a callee's block reads it onto the end of the script arena the running unit's block is not at,
// above what the level read there before, and a CALL enters its callee's block where it was read, so blocks read for
// several CALLs at once (a choice's or a menu's branches, a CALL right after another) are each found by their CALL,
// with no residency stall, when every CALL passed enters a block read after it (INV-IO-1, its runtime side).
// Hand-assembled packages of three units on the play harness (us_test_play.h): the root (unit 0) and two callees (units
// 1 and 2) that return at once.

#include "us_test_play.h"

enum { CODE_MAX = 64, UNITS = 3 };

static uint32_t s_code[UNITS][CODE_MAX];
static uint32_t s_words[UNITS];
static uint8_t s_dir[1024];
static uint8_t s_blocks[UNITS][512];

static void emit(uint32_t unit, uint32_t code, const uint32_t *operands, uint32_t n) {
    s_code[unit][s_words[unit]++] = code | n << 8u;
    for (uint32_t i = 0; i < n; i++) {
        s_code[unit][s_words[unit]++] = operands[i];
    }
}

#define OP(u, code, ...)                                                                                               \
    emit((u), (code), (const uint32_t[]){__VA_ARGS__}, (uint32_t)(sizeof((uint32_t[]){__VA_ARGS__}) / 4u))
#define OP0(u, code) emit((u), (code), NULL, 0u)

// The asset id of unit `u`'s block (the script pack's asset 1 + u; asset 0 is the directory).
static uint32_t block_id(uint32_t u) {
    return US_PACK_ID(US_ASSET_CLASS_SCRIPT, 1u + u);
}

static void clear(void) {
    for (uint32_t u = 0; u < UNITS; u++) {
        s_words[u] = 0;
    }
}

// Writes the three units (each callee's code a RET unless given) as a package and boots it: the directory
// (formats.toml [script.header], three files and units, the auto table, one speed) and one block per unit, each its
// header and code with every later section empty, padded to the section alignment as converted.
static bool package(void) {
    for (uint32_t u = 1; u < UNITS; u++) {
        if (s_words[u] == 0u) {
            OP0(u, US_OP_RET);
        }
    }
    us_test_fill(s_dir, 0, sizeof s_dir);
    const uint32_t files = 64u, units = 192u, autos = 256u, speeds = 320u; // 3 x 24 and 3 x 16 bytes, aligned
    us_test_put32(s_dir + 0, UNITS);
    us_test_put32(s_dir + 4, UNITS);
    us_test_put32(s_dir + 20, 16384); // arena_floor: room for all three and more
    us_test_put32(s_dir + 28, autos);
    us_test_put32(s_dir + 32, speeds);
    us_test_put32(s_dir + 36, 2);
    us_test_put32(s_dir + 40, 1);
    us_test_asset_t script[1 + UNITS] = {{s_dir, speeds + 12u, 0}};
    for (uint32_t u = 0; u < UNITS; u++) {
        us_test_fill(s_blocks[u], 0, sizeof s_blocks[u]);
        us_test_put32(s_blocks[u], s_words[u]); // [unit.block] code_words; the code from the section alignment on
        for (uint32_t i = 0; i < s_words[u]; i++) {
            us_test_put32(s_blocks[u] + 64u + (size_t)4u * i, s_code[u][i]);
        }
        const uint32_t bytes = (64u + 4u * s_words[u] + 63u) / 64u * 64u;
        us_test_put32(s_dir + files + (size_t)24u * u, 0x1000u + u); // name_hash, sorted
        us_test_put32(s_dir + files + (size_t)24u * u + 16u, u);     // the file's unit
        us_test_put32(s_dir + units + (size_t)16u * u, u);           // the unit's file
        us_test_put32(s_dir + units + (size_t)16u * u + 4u, block_id(u));
        us_test_put32(s_dir + units + (size_t)16u * u + 8u, bytes);
        script[1u + u] = (us_test_asset_t){s_blocks[u], bytes, 1u + u};
    }
    for (uint32_t w = 0; w < 8u; w++) {
        us_test_put32(s_dir + autos + (size_t)4u * w, 9000u);
    }
    us_test_package_t pkg = {0};
    us_test_fill(pkg.id, 0x5A, sizeof pkg.id);
    pkg.assets[US_ASSET_CLASS_SCRIPT] = script;
    pkg.count[US_ASSET_CLASS_SCRIPT] = 1u + UNITS;
    const us_play_hooks_t hooks = {0};
    return us_test_tmpdir(s_pt_pkg_dir, sizeof s_pt_pkg_dir, "ahead") && us_test_package_write(s_pt_pkg_dir, &pkg) &&
           pt_boot(s_pt_pkg_dir, &hooks);
}

// Runs the session from unit 0 to its end: the frames in which the VM waited for a unit block once the root's own
// block was entered (its start's read is the load phase's), at most 600 frames.
static uint32_t stalled_frames(void) {
    const us_play_config_t config = {.auto_wait = 2, .text_speed = 0, .effects = true};
    US_TEST_CHECK(us_play_start(&s_pt_play, 0, 1u, &config) == US_OK);
    uint32_t stalled = 0;
    bool entered = false;
    for (uint32_t f = 0; f < 600u && !us_play_ended(&s_pt_play); f++) {
        US_TEST_CHECK(pt_frame((us_play_input_t){0}, false) == US_OK);
        const bool waits = us_vm_stalled(&s_pt_play.vm);
        stalled += entered && waits ? 1u : 0u;
        entered = entered || !waits;
    }
    US_TEST_CHECK(us_play_ended(&s_pt_play));
    return stalled;
}

static void preload(uint32_t unit, uint32_t callee, uint32_t ms) {
    OP(unit, US_OP_PRELOAD, block_id(callee), ms, US_PRELOAD_FLAGS_PIN_UNTIL_USED);
}

// A CALL right after another (877d1f54f90657c6:0x5cf4's shape): the second callee's block read first, before the
// first's, lies under it and is entered when the first returns; neither CALL stalls (the seed: the one prefetch slot of
// before, in which the second PRELOAD read nothing while the first's read was out, stalls both).
static void check_a_call_right_after_another(void) {
    clear();
    preload(0, 2, 400);
    preload(0, 1, 300);
    OP(0, US_OP_WAIT, 200, 0);
    OP(0, US_OP_CALL, 1, US_CALL_MODE_PUSH);
    OP(0, US_OP_CALL, 2, US_CALL_MODE_PUSH);
    OP0(0, US_OP_END);
    US_TEST_CHECK(package());
    const uint32_t stalled = stalled_frames();
    if (stalled != 0u) {
        (void)printf("test_play_ahead: a CALL right after another waited %u frames for its block\n", stalled);
    }
    US_TEST_CHECK(stalled == 0u);
}

// A branch (a choice's or a condition's two CALLs, 226d7b6de7cbed85:0x112ac's shape): both blocks read before it,
// whichever CALL runs finds its block: the one read last on top, the one read first once the block above it is dropped.
static void check_either_branch(void) {
    for (uint32_t taken = 1; taken <= 2u; taken++) {
        clear();
        preload(0, 1, 300);
        preload(0, 2, 300);
        OP(0, US_OP_WAIT, 200, 0);
        OP(0, US_OP_CALL, taken, US_CALL_MODE_PUSH);
        OP0(0, US_OP_END);
        US_TEST_CHECK(package());
        const uint32_t stalled = stalled_frames();
        if (stalled != 0u) {
            (void)printf("test_play_ahead: the branch to unit %u waited %u frames for its block\n", taken, stalled);
        }
        US_TEST_CHECK(stalled == 0u);
    }
}

// The order matters: a CALL drops the blocks read after its own, so a block read after the first CALL's and needed
// after it is gone (the converter puts the later-needed first: `ir.blocks`); and a level's return drops what it holds.
static void check_what_a_call_and_a_return_drop(void) {
    clear();
    preload(0, 1, 300);
    preload(0, 2, 400);
    OP(0, US_OP_WAIT, 200, 0);
    OP(0, US_OP_CALL, 1, US_CALL_MODE_PUSH); // drops 2, read after it
    OP(0, US_OP_CALL, 2, US_CALL_MODE_PUSH);
    OP0(0, US_OP_END);
    US_TEST_CHECK(package());
    US_TEST_CHECK(stalled_frames() > 0u);
    clear();
    preload(1, 2, 300); // unit 1 reads 2 ahead and returns without entering it: its return drops it
    OP(1, US_OP_WAIT, 100, 0);
    OP0(1, US_OP_RET);
    OP(0, US_OP_WAIT, 100, 0);
    OP(0, US_OP_CALL, 1, US_CALL_MODE_PUSH);
    OP(0, US_OP_CALL, 2, US_CALL_MODE_PUSH);
    OP0(0, US_OP_END);
    US_TEST_CHECK(package());
    US_TEST_CHECK(stalled_frames() > 0u);
}

// A CALL right after its level's entry (the title script's, entered by a terminal CALL: ruling LR-188): no item of
// that level can read its callee's block in time, so its caller reads it for that level (PRELOAD_FOR) before calling
// it, and the block is found with no stall (the seed: the caller's plain PRELOAD of it, read on its own far end for its
// own CALLs, which the callee's CALL never finds, stalls).
static void check_a_block_read_for_the_callee_level(void) {
    clear();
    OP(0, US_OP_PRELOAD_FOR, block_id(2), 1, 400);
    preload(0, 1, 300);
    OP(0, US_OP_WAIT, 200, 0);
    OP(0, US_OP_CALL, 1, US_CALL_MODE_TERMINAL);
    OP0(0, US_OP_END);
    OP(1, US_OP_CALL, 2, US_CALL_MODE_PUSH);
    OP0(1, US_OP_RET);
    US_TEST_CHECK(package());
    const uint32_t stalled = stalled_frames();
    if (stalled != 0u) {
        (void)printf("test_play_ahead: the callee's CALL right after its entry waited %u frames for its block\n",
                     stalled);
    }
    US_TEST_CHECK(stalled == 0u);
}

int main(void) {
    check_a_call_right_after_another();
    check_either_branch();
    check_what_a_call_and_a_return_drop();
    check_a_block_read_for_the_callee_level();
    return us_test_result("test_play_ahead");
}
