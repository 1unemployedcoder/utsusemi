// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the VM's tail and terminal calls (C-TEST-1; hand-assembled units, synthetic data only; ADR-0018,
// spec/bytecode.toml CALL): a session runs as with push calls (the same ops at the same virtual times, the same seen
// registry and hand-offs: the continuation's reads and releases run at the level's return), while the call stack
// holds fewer return points and the arena fewer blocks (a chain of tail calls alternates the arena's ends); a terminal
// call clears the stack; a save inside a tail-called unit keys the levels the stack holds and its load runs on; a
// continuation its mode contradicts is US_E_VM_BAD_OP, more deferrals than limits.deferred US_E_VM_STACK.

#include "us_test_vm.h"

static uint32_t s_bits[4]; // the seen registry: unit u's file has its bits from 8 x u
static uint8_t s_pos[2048];
static rec_t s_ref[TRACE_MAX]; // a push run's trace
static uint32_t s_ref_n;

// PRELOAD: a release takes no time.
static us_err_t h_preload(void *ctx, const us_op_t *op) {
    (void)ctx;
    US_TEST_CHECK(op->u.preload.flags == (uint32_t)US_PRELOAD_FLAGS_RELEASE);
    return US_OK;
}

// A fresh VM with the file table, the seen registry `bits` (its first word) and the release handler.
static void fresh(uint32_t units, uint32_t bits) {
    reset_files(units, PSP);
    s_bits[0] = bits;
    s_bits[1] = s_bits[2] = s_bits[3] = 0;
    us_vm_seen_attach(&s_vm, s_bits, 128);
    s_h.op[US_OP_PRELOAD] = h_preload;
}

// Whether the run's ops but the VM's own equal the push run's: the same names at the same virtual times.
static bool same_as_push(void) {
    uint32_t a = 0;
    uint32_t b = 0;
    for (;;) {
        while (a < s_n && (s_trace[a].code == US_OP_CALL || s_trace[a].code == US_OP_RET ||
                           s_trace[a].code == US_OP_JUMP || s_trace[a].code == US_OP_END)) {
            a++;
        }
        while (b < s_ref_n && (s_ref[b].code == US_OP_CALL || s_ref[b].code == US_OP_RET ||
                               s_ref[b].code == US_OP_JUMP || s_ref[b].code == US_OP_END)) {
            b++;
        }
        if (a == s_n || b == s_ref_n) {
            return a == s_n && b == s_ref_n;
        }
        const rec_t *x = &s_trace[a++];
        const rec_t *y = &s_ref[b++];
        if (x->code != y->code || x->start != y->start || x->end != y->end || x->unit != y->unit || x->pc != y->pc) {
            return false;
        }
    }
}

// The arena bytes of unit `u`'s block (whole sections).
static uint32_t room(uint32_t u) {
    return (s_block_bytes[u] + US_FORMATS_UNIT_BLOCK_SECTION_ALIGN_BYTES - 1u) &
           ~(US_FORMATS_UNIT_BLOCK_SECTION_ALIGN_BYTES - 1u);
}

// Runs frames until unit `u` waits in its WAIT (at most 40).
static bool until_wait_in(uint32_t u) {
    for (uint32_t i = 0; i < 40u; i++) {
        if (s_vm.in_op && s_vm.op.code == US_OP_WAIT && s_vm.cur.unit == u) {
            return true;
        }
        if (frames(1) != US_OK) {
            return false;
        }
    }
    return false;
}

static void keep_push_run(void) {
    for (uint32_t i = 0; i < s_n; i++) {
        s_ref[i] = s_trace[i];
    }
    s_ref_n = s_n;
}

// Unit 0 pushes unit 1 and counts its return; unit 1 calls unit 2 with `m1` and then only releases a pin, its rows
// read on the way (a JUMP to its RET between); unit 2 waits and calls unit 3 with `m2` as its last op (its code's end
// returns, a row there); unit 3 waits and returns. The rows of unit 3 are seen, the others not: the reads at the
// returns hand off.
static void chain_units(uint32_t m1, uint32_t m2) {
    clear_units();
    OP(0, US_OP_SET, LW(0), IMM(1));
    const uint32_t root_call = OP(0, US_OP_CALL, 1, US_CALL_MODE_PUSH);
    OP(0, US_OP_CALC, LW(0), US_CALC_ADD, LW(0), IMM(1));
    OP0(0, US_OP_END);
    OP(1, US_OP_SET, LW(1), IMM(1));
    OP(1, US_OP_CALL, 2, m1);
    const uint32_t rel = OP(1, US_OP_PRELOAD, (1u << 27u) | 7u, 0, US_PRELOAD_FLAGS_RELEASE);
    const uint32_t jump = OP(1, US_OP_JUMP, 0);
    const uint32_t ret = OP0(1, US_OP_RET);
    patch(1, jump, 0, ret);
    OP(2, US_OP_WAIT, 20, 0);
    OP(2, US_OP_CALL, 3, m2);
    const uint32_t end2 = s_unit[2].n;
    const uint32_t wait3 = OP(3, US_OP_WAIT, 30, 0);
    const uint32_t ret3 = OP0(3, US_OP_RET);
    block(0, &root_call, 1);
    block(1, NULL, 0);
    block(2, NULL, 0);
    block(3, &wait3, 1);
    const uint32_t rows1[3][2] = {{rel, 0}, {jump, 1}, {ret, 2}}; // bits 8, 9, 10
    const uint32_t rows2[1][2] = {{end2, 0}};                     // bit 16
    const uint32_t rows3[2][2] = {{wait3, 0}, {ret3, 1}};         // bits 24, 25
    seen_rows(1, rows1, 3);
    seen_rows(2, rows2, 1);
    seen_rows(3, rows3, 2);
}

static void test_tail_runs_as_push(void) {
    chain_units(US_CALL_MODE_PUSH, US_CALL_MODE_PUSH);
    fresh(4, (1u << 24u) | (1u << 25u));
    US_TEST_CHECK(start(40) == US_OK && us_vm_ended(&s_vm) && s_vm.lwork[0] == 2);
    keep_push_run();
    const uint32_t seen = s_bits[0];
    // every row read is marked once the next is read (the last one read, unit 1's at its RET, is not)
    US_TEST_CHECK(seen == ((1u << 8u) | (1u << 9u) | (1u << 16u) | (1u << 24u) | (1u << 25u)));
    chain_units(US_CALL_MODE_TAIL, US_CALL_MODE_TAIL);
    fresh(4, (1u << 24u) | (1u << 25u));
    US_TEST_CHECK(us_vm_start(&s_vm, 0, 1) == US_OK && until_wait_in(3));
    // inside unit 3: one return point (unit 0's CALL), two blocks resident (unit 0's at the arena's start, unit 3's
    // at its end), unit 3's level's deferrals pending: unit 1's three reads and its release, unit 2's read at its end
    US_TEST_CHECK(us_vm_depth(&s_vm) == 1u && s_vm.defers == 5u);
    US_TEST_CHECK(s_vm.lo == room(0) && s_vm.hi + room(3) == s_vm.arena.bytes && s_vm.cur.block == s_vm.hi);
    US_TEST_CHECK(frames(40) == US_OK && us_vm_ended(&s_vm) && s_vm.lwork[0] == 2 && s_vm.defers == 0u);
    US_TEST_CHECK(same_as_push() && s_bits[0] == seen); // the same ops at the same times, the same registry
    US_TEST_CHECK(s_n < s_ref_n);                       // the replaced levels' RET and JUMP ran as nothing
    // mixed: a tail call inside a pushed level
    chain_units(US_CALL_MODE_PUSH, US_CALL_MODE_TAIL);
    fresh(4, (1u << 24u) | (1u << 25u));
    US_TEST_CHECK(start(40) == US_OK && us_vm_ended(&s_vm) && same_as_push() && s_bits[0] == seen);
}

// Unit 0 pushes unit 1 and would count its return; unit 1 calls unit 2 with `mode`, then releases a pin and ends the
// session (rows on the way); unit 2 waits and returns.
static void terminal_units(uint32_t mode) {
    clear_units();
    OP(0, US_OP_CALL, 1, US_CALL_MODE_PUSH);
    OP(0, US_OP_SET, LW(0), IMM(5)); // never runs: the session ends in unit 1
    OP0(0, US_OP_RET);
    OP(1, US_OP_CALL, 2, mode);
    const uint32_t rel = OP(1, US_OP_PRELOAD, (1u << 27u) | 9u, 0, US_PRELOAD_FLAGS_RELEASE);
    const uint32_t end = OP0(1, US_OP_END);
    const uint32_t wait = OP(2, US_OP_WAIT, 40, 0);
    for (uint32_t u = 0; u < 3u; u++) {
        block(u, u == 2u ? &wait : NULL, u == 2u ? 1u : 0u);
    }
    const uint32_t rows1[2][2] = {{rel, 0}, {end, 1}}; // bits 8, 9
    const uint32_t rows2[1][2] = {{wait, 0}};          // bit 16
    seen_rows(1, rows1, 2);
    seen_rows(2, rows2, 1);
}

static void test_terminal_clears_the_stack(void) {
    terminal_units(US_CALL_MODE_PUSH);
    fresh(3, 1u << 16u);
    US_TEST_CHECK(start(20) == US_OK && us_vm_ended(&s_vm) && s_vm.lwork[0] == 0);
    keep_push_run();
    const uint32_t seen = s_bits[0];
    terminal_units(US_CALL_MODE_TERMINAL);
    fresh(3, 1u << 16u);
    US_TEST_CHECK(us_vm_start(&s_vm, 0, 1) == US_OK && until_wait_in(2));
    // unit 2 runs as the session's root with unit 1's two reads and its release pending; the cleared levels' blocks
    // stay below the ends' bounds
    US_TEST_CHECK(us_vm_depth(&s_vm) == 0u && s_vm.defers == 3u);
    US_TEST_CHECK(s_vm.lo == room(0) + room(2) && s_vm.hi + room(1) == s_vm.arena.bytes);
    us_serial_t w; // a save there keys no return point
    us_serial_writer(&w, s_pos, sizeof s_pos);
    US_TEST_CHECK(us_vm_position_write(&s_vm, &w, 0, 0) == US_OK && s_pos[24] == 0u);
    US_TEST_CHECK(frames(20) == US_OK && us_vm_ended(&s_vm) && s_vm.lwork[0] == 0);
    US_TEST_CHECK(same_as_push() && s_bits[0] == seen);
}

static void test_a_tail_chain_alternates_the_arenas_ends(void) {
    // units 1 .. 8 each call the next as their last op; three blocks' room holds the root, the running unit and the
    // slot, where a push chain would need nine
    clear_units();
    OP(0, US_OP_CALL, 1, US_CALL_MODE_PUSH);
    OP0(0, US_OP_END);
    for (uint32_t u = 1; u < 8u; u++) {
        OP(u, US_OP_CALL, u + 1u, US_CALL_MODE_TAIL);
        OP0(u, US_OP_RET);
    }
    OP(8, US_OP_SET, LW(0), IMM(8));
    OP0(8, US_OP_RET);
    for (uint32_t u = 0; u < 9u; u++) {
        block(u, NULL, 0);
    }
    us_mem_arena_init(&s_arena, s_arena_mem, sizeof s_arena_mem);
    us_script_header_t hdr = {.units = 9, .arena_floor = 3u * 128u};
    US_TEST_CHECK(us_vm_init(&s_vm, &s_arena, &hdr, s_dir, NULL, PSP) == US_OK);
    s_n = 0;
    US_TEST_CHECK(us_vm_start(&s_vm, 0, 1) == US_OK);
    for (uint32_t i = 0; i < 20u && !us_vm_ended(&s_vm); i++) {
        US_TEST_CHECK(frames(1) == US_OK && (us_vm_ended(&s_vm) || us_vm_depth(&s_vm) <= 1u));
    }
    // END keeps the root's block
    US_TEST_CHECK(us_vm_ended(&s_vm) && s_vm.lwork[0] == 8 && s_vm.lo == 128u && s_vm.hi == s_vm.arena.bytes);
}

static void test_a_save_inside_a_tail_called_unit(void) {
    chain_units(US_CALL_MODE_TAIL, US_CALL_MODE_TAIL);
    fresh(4, 0);
    US_TEST_CHECK(us_vm_start(&s_vm, 0, 1) == US_OK && until_wait_in(3));
    const uint64_t at = s_vm.op_start_us;
    us_serial_t w;
    us_serial_writer(&w, s_pos, sizeof s_pos);
    US_TEST_CHECK(us_vm_position_write(&s_vm, &w, 0, 0) == US_OK && s_pos[24] == 1u); // one return point: unit 0's
    const uint32_t bytes = w.pos;
    fresh(4, 0);
    us_serial_t r;
    us_serial_reader(&r, s_pos, bytes);
    uint32_t modes = 0;
    uint8_t flags = 0;
    US_TEST_CHECK(us_vm_position_read(&s_vm, &r, true, &modes, &flags) == US_OK && us_vm_restoring(&s_vm));
    for (uint32_t i = 0; i < 8u && us_vm_restoring(&s_vm); i++) {
        US_TEST_CHECK(frames(1) == US_OK);
    }
    US_TEST_CHECK(!us_vm_restoring(&s_vm) && s_vm.cur.unit == 3u && s_vm.now_us == at);
    US_TEST_CHECK(us_vm_depth(&s_vm) == 1u && s_vm.defers == 0u);                   // a save keeps no deferral
    US_TEST_CHECK(frames(40) == US_OK && us_vm_ended(&s_vm) && s_vm.lwork[0] == 2); // back to unit 0, which counts
}

// Unit 0 calls unit 1 with `mode`, then runs `next` (0: nothing) and `last`; unit 1 returns.
static us_err_t contradicted(uint32_t mode, uint32_t next, uint32_t last) {
    clear_units();
    OP(0, US_OP_CALL, 1, mode);
    if (next == US_OP_SET) {
        OP(0, US_OP_SET, LW(0), IMM(1));
    } else if (next == US_OP_JUMP) {
        const uint32_t j = OP(0, US_OP_JUMP, 0);
        patch(0, j, 0, j); // onto itself: a continuation that never ends
    }
    OP0(0, last);
    OP0(1, US_OP_RET);
    block(0, NULL, 0);
    block(1, NULL, 0);
    fresh(2, 0);
    return start(4);
}

static void test_a_continuation_its_mode_contradicts(void) {
    US_TEST_CHECK(contradicted(US_CALL_MODE_TAIL, US_OP_SET, US_OP_RET) == US_E_VM_BAD_OP); // its caller computes on
    US_TEST_CHECK(contradicted(US_CALL_MODE_TERMINAL, 0, US_OP_RET) == US_E_VM_BAD_OP);     // it returns
    US_TEST_CHECK(contradicted(US_CALL_MODE_TAIL, 0, US_OP_END) == US_E_VM_BAD_OP);         // it ends the session
    US_TEST_CHECK(contradicted(US_CALL_MODE_TAIL, US_OP_JUMP, US_OP_RET) == US_E_VM_BAD_OP);
    US_TEST_CHECK(contradicted(US_CALL_MODE_TAIL, 0, US_OP_RET) == US_OK && us_vm_ended(&s_vm)); // the control
    // more deferrals than the table holds: limits.deferred + 1 rows at the RET a tail call's continuation ends in
    clear_units();
    OP(0, US_OP_CALL, 1, US_CALL_MODE_TAIL);
    const uint32_t ret = OP0(0, US_OP_RET);
    OP0(1, US_OP_RET);
    block(0, NULL, 0);
    block(1, NULL, 0);
    static uint32_t rows[US_LIMIT_DEFERRED + 1u][2];
    for (uint32_t i = 0; i <= US_LIMIT_DEFERRED; i++) {
        rows[i][0] = ret;
        rows[i][1] = i % 8u;
    }
    seen_rows(0, rows, US_LIMIT_DEFERRED + 1u);
    fresh(2, 0);
    US_TEST_CHECK(start(4) == US_E_VM_STACK);
    seen_rows(0, rows, US_LIMIT_DEFERRED); // as many as it holds: the call runs
    fresh(2, 0);
    US_TEST_CHECK(start(4) == US_OK && us_vm_ended(&s_vm));
}

int main(void) {
    test_tail_runs_as_push();
    test_terminal_clears_the_stack();
    test_a_tail_chain_alternates_the_arenas_ends();
    test_a_save_inside_a_tail_called_unit();
    test_a_continuation_its_mode_contradicts();
    return us_test_result("test_vm_tail");
}
