// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module vm (C-TEST-1), part one: the variables and the VM's own ops, the call stack of units
// with the script arena and its prefetch slot, errors with their position, and the sites. Units are hand-assembled
// words (us_test_vm.h); the clock's waits and INV-TIME-4 are in test_vm_clock.c.
//
//   test_vm               the fixed checks
//   test_vm run <file>    T-CODEC's VM side (converter/tests/test_vm_codec.py): units the converter's encoder
//                         wrote (u32 unit count; per unit u32 byte length and its block), run from unit 0 to its
//                         end with WAIT and PAUSE as play times them; one line per op "op <unit> <pc> <name>
//                         <start_us> <end_us>", then "lwork <i> <v>" and "lflag <i>" for every non-zero variable

#include "us_test_vm.h"

// ---- the variables and the VM's own ops --------------------------------------------------------------------

static void test_variables(void) {
    clear_units();
    // sum 1..10 into lwork 0 with a loop on lwork 1
    OP(0, US_OP_SET, LW(1), IMM(1));
    uint32_t loop = OP(0, US_OP_CALC, LW(0), US_CALC_ADD, LW(0), LW(1));
    OP(0, US_OP_CALC, LW(1), US_CALC_ADD, LW(1), IMM(1));
    uint32_t back = OP(0, US_OP_JUMP_IF, LW(1), US_CMP_LE, IMM(10), 0);
    patch(0, back, 3, loop);
    OP(0, US_OP_SET, LF(5), IMM(6));                        // a flag stores a boolean (even: not bit 0)
    OP(0, US_OP_SET, GF(255), LW(0));                       // the last global flag
    OP(0, US_OP_SET, GW(63), IMM(0xFFFFFFF));               // the largest immediate
    OP(0, US_OP_CALC, REG(7), US_CALC_SUB, IMM(0), IMM(1)); // wraps to -1
    OP(0, US_OP_CALC, LW(2), US_CALC_MUL, REG(7), LW(0));   // -55
    OP(0, US_OP_SET, LW(3), SYS(0));                        // skipping
    OP(0, US_OP_SET, LW(4), LF(5));
    OP(0, US_OP_SET, LW(5), IMM(0x7FFFFFF));
    OP(0, US_OP_CALC, LW(5), US_CALC_MUL, LW(5), IMM(32)); // 2^32 - 32: wraps to -32
    OP(0, US_OP_SET, LF(6), IMM(1));
    OP(0, US_OP_SET, LF(6), IMM(0)); // and clears it
    OP0(0, US_OP_END);
    block(0, NULL, 0);
    reset(1, PSP);
    US_TEST_CHECK(us_vm_start(&s_vm, 0, 1) == US_OK);
    us_vm_set_sys(&s_vm, US_SYS_VAL_SKIPPING, 1);
    US_TEST_CHECK(frames(1) == US_OK && us_vm_ended(&s_vm));
    US_TEST_CHECK(s_vm.lwork[0] == 55 && s_vm.lwork[1] == 11 && s_vm.lwork[2] == -55);
    US_TEST_CHECK(us_vm_value(&s_vm, LF(5)) == 1 && us_vm_value(&s_vm, GF(255)) == 1 && us_vm_value(&s_vm, LF(6)) == 0);
    US_TEST_CHECK(us_vm_value(&s_vm, GW(63)) == 0xFFFFFFF && us_vm_value(&s_vm, REG(7)) == -1);
    US_TEST_CHECK(s_vm.lwork[3] == 1 && s_vm.lwork[4] == 1 && s_vm.lwork[5] == -32);
    // every op ran in the first step at time 0; the loop's ops each ended where they started
    US_TEST_CHECK(s_n == 1u + 10u * 3u + 12u && s_trace[s_n - 1].code == US_OP_END && s_trace[s_n - 1].start == 0);
    // a new session clears the session's variables, keeps the system save's
    US_TEST_CHECK(us_vm_start(&s_vm, 0, 1) == US_OK);
    US_TEST_CHECK(s_vm.lwork[0] == 0 && us_vm_value(&s_vm, LF(5)) == 0 && us_vm_value(&s_vm, GF(255)) == 1);
    US_TEST_CHECK(us_vm_value(&s_vm, REG(7)) == 0 && us_vm_value(&s_vm, SYS(0)) == 0 && s_vm.gwork[63] == 0xFFFFFFF);
}

static void test_compare(void) {
    // each comparison of -1, 0 and 1 with 0 on signed words: a taken jump skips the SET of lwork 1
    static const uint32_t cmp[6] = {US_CMP_EQ, US_CMP_NE, US_CMP_LT, US_CMP_LE, US_CMP_GT, US_CMP_GE};
    for (uint32_t c = 0; c < 6u; c++) {
        for (int32_t a = -1; a <= 1; a++) {
            clear_units();
            if (a < 0) {
                OP(0, US_OP_CALC, LW(0), US_CALC_SUB, IMM(0), IMM(1));
            } else {
                OP(0, US_OP_SET, LW(0), IMM((uint32_t)a));
            }
            uint32_t j = OP(0, US_OP_JUMP_IF, LW(0), cmp[c], IMM(0), 0);
            OP(0, US_OP_SET, LW(1), IMM(1));
            uint32_t end = OP0(0, US_OP_END);
            patch(0, j, 3, end);
            block(0, NULL, 0);
            reset(1, PSP);
            US_TEST_CHECK(start(1) == US_OK && s_vm.lwork[0] == a);
            const bool taken[6] = {a == 0, a != 0, a < 0, a <= 0, a > 0, a >= 0};
            US_TEST_CHECK((s_vm.lwork[1] == 0) == taken[c]);
        }
    }
}

static void test_rand_and_clock(void) {
    clear_units();
    for (uint32_t i = 0; i < 8u; i++) {
        OP(0, US_OP_RAND, LW(i), IMM(6));
    }
    OP(0, US_OP_RAND, LW(8), IMM(0)); // nothing is below 0
    OP(0, US_OP_WAIT, 1234, 0);
    OP(0, US_OP_CLOCK, LW(9));
    OP0(0, US_OP_END);
    block(0, NULL, 0);
    reset(1, PSP);
    US_TEST_CHECK(us_vm_start(&s_vm, 0, 2463534242u) == US_OK && frames(80) == US_OK && us_vm_ended(&s_vm));
    // xorshift32 (13, 17, 5) from 2463534242: 723471715, 2497366906, 2064144800, ... scaled by the high word
    US_TEST_CHECK(s_vm.lwork[0] == (int32_t)(((uint64_t)723471715u * 6u) >> 32u));
    US_TEST_CHECK(s_vm.lwork[1] == (int32_t)(((uint64_t)2497366906u * 6u) >> 32u));
    US_TEST_CHECK(s_vm.lwork[2] == (int32_t)(((uint64_t)2064144800u * 6u) >> 32u));
    bool spread = false;
    for (uint32_t i = 0; i < 8u; i++) {
        US_TEST_CHECK(s_vm.lwork[i] >= 0 && s_vm.lwork[i] < 6);
        spread = spread || s_vm.lwork[i] != s_vm.lwork[0];
    }
    US_TEST_CHECK(spread && s_vm.lwork[8] == 0);
    US_TEST_CHECK(s_vm.lwork[9] == 1234); // the virtual time in ms
    // the same seed draws the same; seed 0 is taken as 1
    int32_t first = s_vm.lwork[0];
    US_TEST_CHECK(us_vm_start(&s_vm, 0, 2463534242u) == US_OK && frames(80) == US_OK && s_vm.lwork[0] == first);
    US_TEST_CHECK(us_vm_start(&s_vm, 0, 0) == US_OK && s_vm.rng == 1u);
}

// ---- units, the call stack, the arena ---------------------------------------------------------------------------

static void test_calls(void) {
    clear_units();
    // unit 0 calls 1, which calls 2, which falls off its end; 1 returns with RET; 0 ends with RET
    OP(0, US_OP_CALL, 1, US_CALL_MODE_PUSH);
    OP(0, US_OP_CALC, LW(0), US_CALC_ADD, LW(0), IMM(1));
    OP0(0, US_OP_RET);
    OP(1, US_OP_SET, LW(1), IMM(10));
    OP(1, US_OP_CALL, 2, US_CALL_MODE_PUSH);
    OP(1, US_OP_SET, LW(3), LW(2));
    OP0(1, US_OP_RET);
    OP(1, US_OP_SET, LW(1), IMM(99)); // never runs
    OP(2, US_OP_SET, LW(2), IMM(20));
    for (uint32_t u = 0; u < 3u; u++) {
        block(u, NULL, 0);
    }
    reset(3, PSP);
    US_TEST_CHECK(us_vm_start(&s_vm, 0, 1) == US_OK);
    // the root's block is wanted first: a stall until the loader reads it
    uint32_t want = 9;
    US_TEST_CHECK(us_vm_run(&s_vm, &s_h, CAP, 0) == US_OK && us_vm_stalled(&s_vm));
    US_TEST_CHECK(us_vm_block_wanted(&s_vm, &want) && want == 0u && us_vm_block(&s_vm, &want) == NULL);
    US_TEST_CHECK(frames(1) == US_OK && us_vm_stalled(&s_vm) && us_vm_block_wanted(&s_vm, &want) && want == 1u);
    US_TEST_CHECK(frames(1) == US_OK && us_vm_block_wanted(&s_vm, &want) && want == 2u);
    US_TEST_CHECK(frames(1) == US_OK && us_vm_ended(&s_vm));
    US_TEST_CHECK(s_vm.lwork[0] == 1 && s_vm.lwork[1] == 10 && s_vm.lwork[3] == 20);
    US_TEST_CHECK(s_vm.lo == 0u && s_vm.hi == s_vm.arena.bytes && s_vm.depth == 0u); // every block given back
}

static void test_prefetch(void) {
    // a prefetched block is entered at once (the units of test_calls)
    reset(3, PSP);
    uint32_t want = 9;
    US_TEST_CHECK(us_vm_start(&s_vm, 0, 1) == US_OK);
    us_dma_buf_t dst;
    US_TEST_CHECK(us_vm_block_slot(&s_vm, 0, &dst) == US_OK && dst.ptr == s_vm.arena.ptr && dst.bytes == 64u + 64u);
    US_TEST_CHECK(((uintptr_t)dst.ptr % US_DMA_ALIGN) == 0u && dst.bytes % US_DMA_ALIGN == 0u);
    us_dma_buf_t busy;
    US_TEST_CHECK(us_vm_block_slot(&s_vm, 1, &busy) == US_OK && busy.ptr == NULL); // a load still reads into it
    uint8_t *d = dst.ptr;
    for (uint32_t i = 0; i < s_block_bytes[0]; i++) {
        d[i] = ((const uint8_t *)s_block[0])[i];
    }
    us_vm_block_ready(&s_vm, 0);
    us_dma_buf_t again = {.ptr = (uint8_t *)1, .bytes = 1};
    // a PRELOAD of the block the slot holds reads nothing again (ruling LR-97): the slot stays read, entered at once
    US_TEST_CHECK(us_vm_block_slot(&s_vm, 0, &again) == US_OK && again.ptr == NULL && again.bytes == 0u);
    US_TEST_CHECK(us_vm_run(&s_vm, &s_h, CAP, 0) == US_OK && s_vm.cur.unit == 0u && s_vm.lwork[0] == 0);
    US_TEST_CHECK(us_vm_stalled(&s_vm) && us_vm_block_wanted(&s_vm, &want) && want == 1u); // its CALL waits
    uint32_t bytes = 0;
    US_TEST_CHECK(us_vm_block(&s_vm, &bytes) == (const uint8_t *)s_vm.arena.ptr && bytes == s_block_bytes[0]);
}

static void test_call_depth(void) {
    clear_units();
    // unit u calls u + 1 up to unit 9: nine units on the stack need nine frames, one more than the call depth
    for (uint32_t u = 0; u < 10u; u++) {
        if (u < 9u) {
            OP(u, US_OP_CALL, u + 1u, US_CALL_MODE_PUSH);
        }
        OP(u, US_OP_CALC, LW(0), US_CALC_ADD, LW(0), IMM(1));
        block(u, NULL, 0);
    }
    reset(10, PSP);
    us_err_t err = start(12);
    US_TEST_CHECK(err == US_E_VM_STACK && s_vm.depth == US_LIMIT_CALL_DEPTH);
    uint32_t unit = 0;
    uint32_t pc = 1;
    us_vm_pos(&s_vm, &unit, &pc);
    US_TEST_CHECK(unit == 8u && pc == 0u); // the CALL that failed
    // eight return points are the limit: unit 0 .. 8 run and return
    clear_units();
    for (uint32_t u = 0; u < 9u; u++) {
        if (u < 8u) {
            OP(u, US_OP_CALL, u + 1u, US_CALL_MODE_PUSH);
        }
        OP(u, US_OP_CALC, LW(0), US_CALC_ADD, LW(0), IMM(1));
        block(u, NULL, 0);
    }
    reset(9, PSP);
    US_TEST_CHECK(start(12) == US_OK && us_vm_ended(&s_vm) && s_vm.lwork[0] == 9);
}

static void test_errors(void) {
    // a CALL of a unit beyond the directory's
    clear_units();
    OP(0, US_OP_CALL, 5, US_CALL_MODE_PUSH);
    block(0, NULL, 0);
    reset(1, PSP);
    US_TEST_CHECK(start(2) == US_E_VM_UNIT);
    US_TEST_CHECK(us_vm_start(&s_vm, 1, 1) == US_E_VM_UNIT);
    us_dma_buf_t dst;
    US_TEST_CHECK(us_vm_block_slot(&s_vm, 3, &dst) == US_E_VM_UNIT && dst.ptr == NULL);
    // a word no op has, after two good ops: the position names it
    clear_units();
    OP(0, US_OP_SET, LW(0), IMM(1));
    OP(0, US_OP_SET, LW(0), IMM(2));
    s_unit[0].w[s_unit[0].n++] = 0xEEu;
    block(0, NULL, 0);
    reset(1, PSP);
    US_TEST_CHECK(start(1) == US_E_VM_BAD_OP);
    uint32_t unit = 9;
    uint32_t pc = 0;
    us_vm_pos(&s_vm, &unit, &pc);
    US_TEST_CHECK(unit == 0u && pc == 6u && s_vm.lwork[0] == 2);
    // a reserved header bit
    clear_units();
    s_unit[0].w[s_unit[0].n++] = (uint32_t)US_OP_END | 0x10000u;
    block(0, NULL, 0);
    reset(1, PSP);
    US_TEST_CHECK(start(1) == US_E_VM_BAD_HEADER);
    // a handler's error stops the step at its op
    clear_units();
    OP(0, US_OP_SET, LW(0), IMM(1));
    OP(0, US_OP_MSG, IMM(0), 0, 0, 0, 1);
    block(0, NULL, 0);
    reset(1, PSP);
    US_TEST_CHECK(start(1) == US_E_VM_BAD_OP);
    us_vm_pos(&s_vm, &unit, &pc);
    US_TEST_CHECK(pc == 3u);
    // a block whose code does not fit its bytes
    clear_units();
    OP0(0, US_OP_END);
    block(0, NULL, 0);
    put32((uint8_t *)s_block[0], 100); // 100 code words in a 68-byte block
    reset(1, PSP);
    US_TEST_CHECK(start(1) == US_E_VM_BAD_HEADER);
    // a block beyond the arena
    clear_units();
    OP0(0, US_OP_END);
    block(0, NULL, 0);
    put32(s_dir + 8, 16384u + 1u);
    reset(1, PSP);
    US_TEST_CHECK(us_vm_start(&s_vm, 0, 1) == US_OK && us_vm_block_slot(&s_vm, 0, &dst) == US_E_MEM_BUDGET);
    // an arena floor that is not whole sections, and one the arena cannot give
    us_mem_arena_init(&s_arena, s_arena_mem, sizeof s_arena_mem);
    us_script_header_t bad = {.units = 1, .arena_floor = 100};
    US_TEST_CHECK(us_vm_init(&s_vm, &s_arena, &bad, s_dir, NULL, PSP) == US_E_VM_BAD_HEADER);
    bad.arena_floor = 2u * ARENA_BYTES;
    US_TEST_CHECK(us_vm_init(&s_vm, &s_arena, &bad, s_dir, NULL, PSP) == US_E_MEM_BUDGET);
}

static void test_sites(void) {
    clear_units();
    OP(0, US_OP_SET, LW(0), IMM(1));
    uint32_t b = OP(0, US_OP_WAIT_CLICK);
    OP(0, US_OP_SET, LW(0), IMM(2));
    uint32_t c = OP(0, US_OP_WAIT_CLICK);
    const uint32_t sites[3] = {b, b + 1u, c}; // the SET after the wait has one too (an oracle build's)
    block(0, sites, 3);
    reset(1, PSP);
    us_unit_site_t site;
    US_TEST_CHECK(!us_vm_site(&s_vm, &site)); // no session
    US_TEST_CHECK(start(1) == US_OK);
    US_TEST_CHECK(us_vm_site(&s_vm, &site) && site.pc == b && site.src == 0x100u); // the waiting op's own
    us_vm_wake(&s_vm, us_vm_vblank_us(&s_vm));
    US_TEST_CHECK(frames(1) == US_OK && us_vm_site(&s_vm, &site) && site.pc == c && site.src == 0x102u);
}

static void test_prefetch_dropped(void) {
    clear_units();
    // unit 0 prefetches 2 (the test claims the slot), then calls 1: 1 stalls and is wanted at the same top
    OP(0, US_OP_CALL, 1, US_CALL_MODE_PUSH);
    OP0(0, US_OP_END);
    OP(1, US_OP_SET, LW(0), IMM(1));
    OP(2, US_OP_SET, LW(0), IMM(2));
    for (uint32_t u = 0; u < 3u; u++) {
        block(u, NULL, 0);
    }
    reset(3, PSP);
    US_TEST_CHECK(start(1) == US_OK);
    us_dma_buf_t dst;
    US_TEST_CHECK(us_vm_block_slot(&s_vm, 2, &dst) == US_OK && dst.ptr != NULL);
    US_TEST_CHECK(us_vm_run(&s_vm, &s_h, CAP, 0) == US_OK && us_vm_stalled(&s_vm));
    uint32_t want = 9;
    US_TEST_CHECK(!us_vm_block_wanted(&s_vm, &want)); // the slot's load is in flight: wait for it
    us_vm_block_ready(&s_vm, 2);
    US_TEST_CHECK(us_vm_run(&s_vm, &s_h, CAP, 0) == US_OK && us_vm_block_wanted(&s_vm, &want) && want == 1u);
    US_TEST_CHECK(frames(1) == US_OK && us_vm_ended(&s_vm) && s_vm.lwork[0] == 1);
    // a block read where the slot went for a unit that has returned since is not where the slot goes now (the end
    // the running unit's block is not at): wanted again there
    clear_units();
    OP(0, US_OP_CALL, 1, US_CALL_MODE_PUSH);
    OP(0, US_OP_CALL, 2, US_CALL_MODE_PUSH);
    OP0(0, US_OP_END);
    OP0(1, US_OP_WAIT_CLICK);
    OP0(1, US_OP_RET);
    OP(2, US_OP_SET, LW(0), IMM(2));
    for (uint32_t u = 0; u < 3u; u++) {
        block(u, NULL, 0);
    }
    reset(3, PSP);
    US_TEST_CHECK(start(3) == US_OK && s_vm.cur.unit == 1u); // unit 1 waits for a click
    uint32_t above = s_vm.lo; // unit 0's block at the start, unit 1's at the end: the slot goes above unit 0's
    US_TEST_CHECK(s_vm.cur.block == s_vm.hi && s_vm.hi + 128u == s_vm.arena.bytes);
    US_TEST_CHECK(us_vm_block_slot(&s_vm, 2, &dst) == US_OK && dst.ptr == (uint8_t *)s_vm.arena.ptr + above);
    us_vm_wake(&s_vm, us_vm_vblank_us(&s_vm));
    US_TEST_CHECK(us_vm_run(&s_vm, &s_h, CAP, 0) == US_OK && us_vm_stalled(&s_vm) && s_vm.hi == s_vm.arena.bytes);
    us_vm_block_ready(&s_vm, 2);
    US_TEST_CHECK(us_vm_run(&s_vm, &s_h, CAP, 0) == US_OK && us_vm_block_wanted(&s_vm, &want) && want == 2u);
    US_TEST_CHECK(frames(1) == US_OK && us_vm_ended(&s_vm) && s_vm.lwork[0] == 2);
}

// ---- T-CODEC: units the converter's encoder wrote -----------------------------------------------------------

static uint8_t s_file[UNITS_MAX * BLOCK_WORDS * 4 + 64];

// Reads the units of `path` (u32 unit count; per unit u32 byte length and its block) into the blocks and the
// directory; their count, or 0 when the file is not one.
static uint32_t load_file(const char *path) {
    FILE *f = fopen(path, "rb");
    if (f == NULL) {
        return 0;
    }
    size_t size = fread(s_file, 1, sizeof s_file, f);
    if (fclose(f) != 0 || size < 4u || size == sizeof s_file) {
        return 0;
    }
    uint32_t units = us_le32(s_file);
    size_t at = 4;
    for (uint32_t u = 0; u < units && u < UNITS_MAX; u++) {
        uint32_t bytes = at + 4u <= size ? us_le32(s_file + at) : UINT32_MAX;
        if (bytes > BLOCK_WORDS * 4u || bytes > size - at - 4u) {
            return 0;
        }
        uint8_t *b = (uint8_t *)s_block[u];
        for (uint32_t i = 0; i < bytes; i++) {
            b[i] = s_file[at + 4u + i];
        }
        s_block_bytes[u] = bytes;
        uint8_t *d = s_dir + (size_t)u * sizeof(us_script_unit_t);
        put32(d, 0);
        put32(d + 4, (1u << 27u) | u);
        put32(d + 8, bytes);
        put32(d + 12, 0);
        at += 4u + bytes;
    }
    return units <= UNITS_MAX ? units : 0u;
}

static int run_file(const char *path) {
    uint32_t units = load_file(path);
    if (units == 0u) {
        return 2;
    }
    reset(units, PSP);
    s_print = true;
    US_TEST_CHECK(us_vm_start(&s_vm, 0, 1) == US_OK);
    for (uint32_t i = 0; i < 1000000u && !us_vm_ended(&s_vm); i++) {
        us_err_t err = frames(1);
        if (err != US_OK) {
            (void)printf("err %s\n", us_err_name(err));
            return 1;
        }
    }
    for (uint32_t i = 0; i < US_LIMIT_LWORK; i++) {
        if (s_vm.lwork[i] != 0) {
            (void)printf("lwork %" PRIu32 " %" PRId32 "\n", i, s_vm.lwork[i]);
        }
    }
    for (uint32_t i = 0; i < US_LIMIT_LFLAG; i++) {
        if (us_vm_value(&s_vm, LF(i)) != 0) {
            (void)printf("lflag %" PRIu32 "\n", i);
        }
    }
    return us_vm_ended(&s_vm) && s_test_failures == 0 ? 0 : 1;
}

int main(int argc, char **argv) {
    if (argc == 3) {
        return run_file(argv[2]);
    }
    US_TEST_CHECK(US_VM_VBLANK_US == FRAME); // the PSP's vblank, from the gpu's parameter
    test_variables();
    test_compare();
    test_rand_and_clock();
    test_calls();
    test_prefetch();
    test_call_depth();
    test_errors();
    test_sites();
    test_prefetch_dropped();
    return us_test_result("test_vm");
}
