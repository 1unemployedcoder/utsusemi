// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module vm (C-TEST-1), the unit blocks read ahead (script.md section 2, ADR-0085; ruling LR-102's
// remedy): where a PRELOAD's block goes in the script arena (the running unit's far end, above what that end and the
// level hold), a CALL entering it where it lies (those read after it dropped, those read before it under it), a
// return and a gone level dropping what they hold, a dropped block whose read is out keeping its space until its
// cancel lands. Units are hand-assembled words (us_test_vm.h); the test stands in for play's loader.

#include "us_test_vm.h"

// Reads unit `u`'s block ahead for the running level: its arena offset, its read's id in *id.
static uint32_t ahead(uint32_t u, uint32_t *id) {
    us_dma_buf_t dst;
    US_TEST_CHECK(us_vm_prefetch(&s_vm, u, &dst, id) == US_OK && dst.ptr != NULL && *id != 0u);
    return dst.ptr != NULL ? (uint32_t)((uint8_t *)dst.ptr - (uint8_t *)s_vm.arena.ptr) : 0u;
}

// Unit `u`'s block's bytes in the arena (the section alignment's multiple).
static uint32_t room(uint32_t u) {
    return (s_block_bytes[u] + 63u) & ~63u;
}

// The loader's delivery of read `id` of unit `u`'s block at arena offset `at`.
static void lands(uint32_t u, uint32_t at, uint32_t id) {
    uint8_t *d = (uint8_t *)s_vm.arena.ptr + at;
    const uint8_t *src = (const uint8_t *)s_block[u];
    for (uint32_t i = 0; i < s_block_bytes[u]; i++) {
        d[i] = src[i];
    }
    us_vm_prefetch_landed(&s_vm, id, false);
}

// The root waits for a click, then calls units 1 and 2 in turn; each returns at once.
static void two_calls(void) {
    clear_units();
    OP0(0, US_OP_WAIT_CLICK);
    OP(0, US_OP_CALL, 1, US_CALL_MODE_PUSH);
    OP(0, US_OP_CALL, 2, US_CALL_MODE_PUSH);
    OP0(0, US_OP_END);
    OP0(1, US_OP_RET);
    OP0(2, US_OP_RET);
    for (uint32_t u = 0; u < 3u; u++) {
        block(u, NULL, 0);
    }
    reset(3, PSP);
    US_TEST_CHECK(start(1) == US_OK && s_vm.cur.unit == 0u && s_vm.cur.block == 0u); // the root at the start
}

// Where blocks read ahead go and how CALLs enter them: the root's at the start, so its blocks go to the end, each
// below the one read before; 2 read first lies under 1, which the first CALL enters where it lies; once 1 returns, 2
// is the top again and the second CALL enters it; nothing waits for a block (the seed: a CALL dropping every block the
// level holds, as the one slot did, makes the second CALL want its block).
static void test_calls_enter_their_blocks_where_read(void) {
    two_calls();
    uint32_t id2 = 0;
    uint32_t id1 = 0;
    const uint32_t at2 = ahead(2, &id2);
    const uint32_t at1 = ahead(1, &id1);
    US_TEST_CHECK(at2 + room(2) == s_vm.arena.bytes && at1 + room(1) == at2);
    us_dma_buf_t again;
    uint32_t id = 0;
    US_TEST_CHECK(us_vm_prefetch(&s_vm, 2, &again, &id) == US_OK && again.ptr == NULL); // held: LR-97
    lands(2, at2, id2);
    lands(1, at1, id1);
    us_vm_wake(&s_vm, us_vm_vblank_us(&s_vm));
    uint32_t want = 9;
    US_TEST_CHECK(us_vm_run(&s_vm, &s_h, CAP, 0) == US_OK && !us_vm_stalled(&s_vm));
    US_TEST_CHECK(!us_vm_block_wanted(&s_vm, &want));
    US_TEST_CHECK(us_vm_ended(&s_vm) && s_vm.pf_count == 0u);
    US_TEST_CHECK(at(1)->pc == 1u && at(4)->pc == 4u); // both CALLs ran in the one step
}

// A CALL drops the blocks read after its own: read, they go; being read, they keep their space until the cancel
// play posts lands, and a block read ahead after that goes below them (the seed: dropped blocks freeing their space
// at once lets the next read go where the cancelled read still lands).
static void test_a_dropped_read_keeps_its_space_until_its_cancel_lands(void) {
    two_calls();
    uint32_t id1 = 0;
    uint32_t id2 = 0;
    const uint32_t at1 = ahead(1, &id1);
    const uint32_t at2 = ahead(2, &id2); // above 1, still being read when 1 is entered
    lands(1, at1, id1);
    us_vm_wake(&s_vm, us_vm_vblank_us(&s_vm));
    US_TEST_CHECK(us_vm_run(&s_vm, &s_h, CAP, 0) == US_OK && us_vm_stalled(&s_vm)); // CALL 2 waits: 2 was dropped
    uint32_t id = 0;
    US_TEST_CHECK(us_vm_prefetch_dropped(&s_vm, &id) && id == id2 && us_vm_prefetch_busy(&s_vm));
    us_vm_prefetch_cancelling(&s_vm, id2);
    US_TEST_CHECK(!us_vm_prefetch_dropped(&s_vm, &id));
    uint32_t want = 9;
    us_dma_buf_t dst;
    US_TEST_CHECK(us_vm_block_wanted(&s_vm, &want) && want == 2u);
    US_TEST_CHECK(us_vm_block_slot(&s_vm, 2, &dst) == US_OK && dst.ptr != NULL);
    const uint32_t slot = dst.ptr != NULL ? (uint32_t)((uint8_t *)dst.ptr - (uint8_t *)s_vm.arena.ptr) : 0u;
    US_TEST_CHECK(slot + room(2) == at2); // below the cancelled read
    us_vm_prefetch_landed(&s_vm, id2, true);
    US_TEST_CHECK(!us_vm_prefetch_busy(&s_vm) && s_vm.pf_count == 0u);
}

// A level's return drops what it read ahead and did not enter; a level gone by a tail call drops it at once (the
// seeds: no drop at the return; no drop of a gone level's blocks).
static void test_a_return_and_a_gone_level_drop_their_blocks(void) {
    clear_units();
    OP(0, US_OP_CALL, 1, US_CALL_MODE_PUSH);
    OP0(0, US_OP_WAIT_CLICK);
    OP0(0, US_OP_END);
    OP0(1, US_OP_WAIT_CLICK);
    OP0(1, US_OP_RET);
    OP0(2, US_OP_RET);
    for (uint32_t u = 0; u < 3u; u++) {
        block(u, NULL, 0);
    }
    reset(3, PSP);
    US_TEST_CHECK(start(3) == US_OK && s_vm.cur.unit == 1u);
    uint32_t id = 0;
    const uint32_t at = ahead(2, &id);
    US_TEST_CHECK(at == s_vm.lo); // unit 1 at the end: its far end is the start, above the root's block
    lands(2, at, id);
    us_vm_wake(&s_vm, us_vm_vblank_us(&s_vm));
    US_TEST_CHECK(frames(2) == US_OK && s_vm.cur.unit == 0u && s_vm.pf_count == 0u); // the root waits again
    clear_units();
    OP(0, US_OP_CALL, 1, US_CALL_MODE_PUSH);
    OP0(0, US_OP_END);
    OP0(1, US_OP_WAIT_CLICK);
    OP(1, US_OP_CALL, 3, US_CALL_MODE_TAIL);
    OP0(2, US_OP_RET);
    OP0(3, US_OP_WAIT_CLICK);
    OP0(3, US_OP_RET);
    for (uint32_t u = 0; u < 4u; u++) {
        block(u, NULL, 0);
    }
    reset(4, PSP);
    US_TEST_CHECK(start(3) == US_OK && s_vm.cur.unit == 1u);
    const uint32_t at2 = ahead(2, &id); // unit 1's, never entered: unit 1 is gone once its tail call enters 3
    lands(2, at2, id);
    us_vm_wake(&s_vm, us_vm_vblank_us(&s_vm));
    US_TEST_CHECK(frames(3) == US_OK && s_vm.cur.unit == 3u && s_vm.pf_count == 0u);
}

// A unit of about 8 KiB: many SETs and a RET (the arena holds 16 KiB: two of these do not fit beside each other).
static void big(uint32_t u) {
    for (uint32_t i = 0; i < 670u; i++) {
        OP(u, US_OP_SET, LW(0), IMM(1));
    }
    OP0(u, US_OP_RET);
}

// No room for a block read ahead: a package fault (the converter's floor) unless a dropped block's read still takes
// the room, which the floor never prices: then nothing is read (its CALL reads it later) until the cancel lands (the
// seed: the fault in both cases).
static void test_no_room_waits_only_for_a_landing_read(void) {
    clear_units();
    OP(0, US_OP_CALL, 1, US_CALL_MODE_PUSH);
    OP0(0, US_OP_END);
    OP0(1, US_OP_WAIT_CLICK);
    OP0(1, US_OP_RET);
    big(2);
    big(3);
    for (uint32_t u = 0; u < 4u; u++) {
        block(u, NULL, 0);
    }
    reset(4, PSP);
    US_TEST_CHECK(us_vm_start(&s_vm, 0, 1) == US_OK);
    uint32_t id1 = 0;
    uint32_t id2 = 0;
    serve();                                                                        // the root's block
    US_TEST_CHECK(us_vm_run(&s_vm, &s_h, CAP, 0) == US_OK && us_vm_stalled(&s_vm)); // CALL 1 wants its block
    uint32_t want = 9;
    US_TEST_CHECK(us_vm_block_wanted(&s_vm, &want) && want == 1u);
    serve();
    US_TEST_CHECK(us_vm_run(&s_vm, &s_h, CAP, 0) == US_OK && s_vm.cur.unit == 1u); // unit 1 at the end, waiting
    const uint32_t at2 = ahead(2, &id2);
    lands(2, at2, id2);
    us_dma_buf_t dst;
    uint32_t id = 0;
    US_TEST_CHECK(us_vm_prefetch(&s_vm, 3, &dst, &id) == US_E_MEM_BUDGET); // no room, no read landing: a fault
    reset(4, PSP);
    US_TEST_CHECK(us_vm_start(&s_vm, 0, 1) == US_OK);
    serve();
    US_TEST_CHECK(us_vm_run(&s_vm, &s_h, CAP, 0) == US_OK);
    serve();
    US_TEST_CHECK(us_vm_run(&s_vm, &s_h, CAP, 0) == US_OK && s_vm.cur.unit == 1u);
    (void)ahead(2, &id2);
    us_vm_prefetch_reset(&s_vm); // dropped while being read: its space stays taken
    US_TEST_CHECK(us_vm_prefetch(&s_vm, 3, &dst, &id) == US_OK && dst.ptr == NULL); // nothing read meanwhile
    us_vm_prefetch_landed(&s_vm, id2, true);
    US_TEST_CHECK(us_vm_prefetch(&s_vm, 3, &dst, &id1) == US_OK && dst.ptr != NULL);
}

// Reads unit `u`'s block ahead for the level the running one enters by its CALL of unit `next` (PRELOAD_FOR).
static uint32_t ahead_for(uint32_t u, uint32_t next, uint32_t *id) {
    us_dma_buf_t dst;
    US_TEST_CHECK(us_vm_prefetch_for(&s_vm, u, next, &dst, id) == US_OK && dst.ptr != NULL && *id != 0u);
    return dst.ptr != NULL ? (uint32_t)((uint8_t *)dst.ptr - (uint8_t *)s_vm.arena.ptr) : 0u;
}

// PRELOAD_FOR (ruling LR-188): the root reads unit 3's block for the level of unit 1 on its own end, above its block
// (unit 1's far end), read after the root's own blocks: its CALL of another unit (2), entering a block read before it,
// leaves it; its CALL of 1 hands it over and 1's CALL of 3, right after 1's entry, enters it with no stall; a level's
// return drops what it read for a callee (the seeds: no hand-over; the block read on the reader's far end like a
// PRELOAD's; a CALL dropping it with the blocks read after its own).
static void test_a_block_read_for_a_callee_is_handed_over_at_its_call(void) {
    clear_units();
    OP0(0, US_OP_WAIT_CLICK);
    OP(0, US_OP_CALL, 2, US_CALL_MODE_PUSH);
    OP(0, US_OP_CALL, 1, US_CALL_MODE_PUSH);
    OP0(0, US_OP_END);
    OP(1, US_OP_CALL, 3, US_CALL_MODE_PUSH);
    OP0(1, US_OP_RET);
    OP0(2, US_OP_RET);
    OP0(3, US_OP_RET);
    for (uint32_t u = 0; u < 4u; u++) {
        block(u, NULL, 0);
    }
    reset(4, PSP);
    US_TEST_CHECK(start(1) == US_OK && s_vm.cur.unit == 0u && s_vm.cur.block == 0u);
    uint32_t id3 = 0;
    uint32_t id1 = 0;
    uint32_t id2 = 0;
    const uint32_t at1 = ahead(1, &id1);
    const uint32_t at2 = ahead(2, &id2);        // on top of 1: the first CALL's
    const uint32_t at3 = ahead_for(3, 1, &id3); // read after both, on the other end: no CALL of the root drops it
    US_TEST_CHECK(at3 == s_vm.lo);              // the root's own end, above its block
    us_dma_buf_t dst;
    uint32_t id = 0;
    US_TEST_CHECK(us_vm_prefetch_for(&s_vm, 3, 1, &dst, &id) == US_OK && dst.ptr == NULL); // held: LR-97
    US_TEST_CHECK(us_vm_prefetch_for(&s_vm, 3, 9, &dst, &id) == US_E_VM_UNIT);
    lands(3, at3, id3);
    lands(1, at1, id1);
    lands(2, at2, id2);
    us_vm_wake(&s_vm, us_vm_vblank_us(&s_vm));
    uint32_t want = 9;
    US_TEST_CHECK(us_vm_run(&s_vm, &s_h, CAP, 0) == US_OK && !us_vm_stalled(&s_vm) &&
                  !us_vm_block_wanted(&s_vm, &want));
    US_TEST_CHECK(us_vm_ended(&s_vm) && s_vm.pf_count == 0u);
    clear_units();
    OP(0, US_OP_CALL, 1, US_CALL_MODE_PUSH);
    OP0(0, US_OP_WAIT_CLICK);
    OP0(0, US_OP_END);
    OP0(1, US_OP_WAIT_CLICK);
    OP0(1, US_OP_RET);
    OP0(2, US_OP_RET);
    OP0(3, US_OP_RET);
    for (uint32_t u = 0; u < 4u; u++) {
        block(u, NULL, 0);
    }
    reset(4, PSP);
    US_TEST_CHECK(start(3) == US_OK && s_vm.cur.unit == 1u);
    (void)ahead_for(3, 2, &id3); // unit 1 reads for a level it never enters
    us_vm_wake(&s_vm, us_vm_vblank_us(&s_vm));
    US_TEST_CHECK(frames(2) == US_OK && s_vm.cur.unit == 0u);
    uint32_t cancelled = 0;
    US_TEST_CHECK(us_vm_prefetch_dropped(&s_vm, &cancelled) && cancelled == id3); // dropped at its return
}

int main(void) {
    test_calls_enter_their_blocks_where_read();
    test_a_dropped_read_keeps_its_space_until_its_cancel_lands();
    test_a_return_and_a_gone_level_drop_their_blocks();
    test_no_room_waits_only_for_a_landing_read();
    test_a_block_read_for_a_callee_is_handed_over_at_its_call();
    return us_test_result("test_vm_ahead");
}
