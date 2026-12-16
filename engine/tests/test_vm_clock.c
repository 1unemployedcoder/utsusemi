// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the module vm (C-TEST-1), part two: the virtual clock (script.md section 5: timed waits, frame
// yields, hand-off yields under the presents rule, yield loops on a condition, waits play ends, on the PSP's grid and
// the reference's), the re-entry of an op after each of its waits, and the step's op cap and time budget
// (INV-TIME-4). Units are hand-assembled words (us_test_vm.h); the handlers there stand in for play's.

#include "us_test_vm.h"

// ---- the clock --------------------------------------------------------------------------------------------------

static void test_timed_waits_and_yields(void) {
    clear_units();
    uint32_t w = OP(0, US_OP_WAIT, 100, 0);   // 100 ms: ends at 100 000, in the step of vblank 5 (83 400)
    uint32_t p = OP(0, US_OP_PAUSE, 2, 0, 0); // two frame yields: vblank 7
    uint32_t q = OP(0, US_OP_PAUSE, 1, 5, 0); // a yield to vblank 8, then 5 ms
    uint32_t z = OP(0, US_OP_PAUSE, 0, 0, 0); // no time
    uint32_t e = OP0(0, US_OP_END);
    block(0, NULL, 0);
    reset(1, PSP);
    US_TEST_CHECK(start(5) == US_OK && s_n == 0u); // vblanks 0 .. 4: the wait goes on
    US_TEST_CHECK(frames(1) == US_OK && s_n == 1u && at(w)->end == 100000u);
    US_TEST_CHECK(us_vm_now(&s_vm) == 100000u && s_vm.op_start_us == 100000u); // p started in the same step
    US_TEST_CHECK(frames(2) == US_OK && at(p)->start == 100000u && at(p)->end == 7u * FRAME);
    US_TEST_CHECK(frames(2) == US_OK && at(q)->end == 8u * FRAME + 5000u && at(z)->start == at(z)->end);
    US_TEST_CHECK(at(e)->start == 8u * FRAME + 5000u && us_vm_ended(&s_vm));
}

static void test_handoffs(void) {
    clear_units();
    uint32_t a = OP(0, US_OP_PAUSE, 3, 0, US_PAUSE_FLAGS_HANDOFF); // nothing drawn: three passes at once
    OP(0, US_OP_PAGE, 0, IMM(0));                                  // draws at 0
    uint32_t b = OP(0, US_OP_PAUSE, 3, 0, US_PAUSE_FLAGS_HANDOFF); // the first pass presents, the next two not
    OP(0, US_OP_WAIT, 20, 0);                                      // to 36 680, in the step of vblank 2
    uint32_t c = OP(0, US_OP_PAUSE, 2, 0, US_PAUSE_FLAGS_HANDOFF); // a running effect requests: each pass presents
    OP0(0, US_OP_END);
    block(0, NULL, 0);
    reset(1, PSP);
    US_TEST_CHECK(start(1) == US_OK && at(a)->start == 0u && at(a)->end == 0u);
    US_TEST_CHECK(s_passes == 4u && s_pass_at == 0u && s_vm.wait.until_us == FRAME); // b waits for vblank 1
    US_TEST_CHECK(frames(1) == US_OK && at(b)->end == FRAME && s_passes == 6u && s_pass_at == FRAME);
    s_request = true;
    US_TEST_CHECK(frames(1) == US_OK && s_passes == 7u && s_pass_at == FRAME + 20u * MS);
    US_TEST_CHECK(frames(1) == US_OK && s_passes == 8u && s_pass_at == 3u * FRAME && at(c)->unit == UINT32_MAX);
    US_TEST_CHECK(frames(1) == US_OK && at(c)->start == FRAME + 20u * MS && at(c)->end == 4u * FRAME);
    US_TEST_CHECK(us_vm_ended(&s_vm));
    // without the threads' hook the step presents exactly when an op drew
    reset(1, PSP);
    s_h.pass = NULL;
    US_TEST_CHECK(start(3) == US_OK && us_vm_ended(&s_vm) && at(a)->end == 0u && at(b)->end == FRAME);
    US_TEST_CHECK(at(c)->end == at(c)->start && s_passes == 0u);
}

static void test_poll_and_reentry(void) {
    clear_units();
    uint32_t f0 = OP(0, US_OP_WAIT_FX, 0, 0);        // the condition already holds: one yield
    uint32_t f1 = OP(0, US_OP_WAIT_FX, 0, 0);        // a condition exactly at a vblank: that vblank
    uint32_t f2 = OP(0, US_OP_WAIT_FX, 0, 0);        // between vblanks: the next one
    uint32_t h = OP(0, US_OP_WINDOW_HIDE, 30, 1, 2); // a yield, the fade of 30 ms polled, two yields
    OP0(0, US_OP_END);
    block(0, NULL, 0);
    reset(1, PSP);
    s_cond = 0;
    US_TEST_CHECK(start(1) == US_OK && s_n == 0u);
    s_cond = 3u * FRAME;
    US_TEST_CHECK(frames(1) == US_OK && at(f0)->end == FRAME);
    s_cond = 3u * FRAME + 1u;
    US_TEST_CHECK(frames(2) == US_OK && at(f1)->start == FRAME && at(f1)->end == 3u * FRAME);
    US_TEST_CHECK(frames(1) == US_OK && at(f2)->end == 4u * FRAME);
    // the hide's three waits, the op entered again after each: the lead to vblank 5 (83 400), the fade from there
    // to 113 400 polled to vblank 7 (116 760), the first at or after it, two yields to vblank 9
    US_TEST_CHECK(frames(4) == US_OK && at(h)->unit == UINT32_MAX && s_vm.phase == 2u);
    US_TEST_CHECK(frames(2) == US_OK && at(h)->start == 4u * FRAME && at(h)->end == 9u * FRAME);
    US_TEST_CHECK(us_vm_ended(&s_vm));
}

static void test_events_and_wake(void) {
    clear_units();
    uint32_t c = OP0(0, US_OP_WAIT_CLICK);
    uint32_t w = OP(0, US_OP_WAIT, 1000, US_WAIT_FLAGS_CLICKABLE);
    uint32_t l = OP(0, US_OP_WAIT, 10, 0);
    OP0(0, US_OP_END);
    block(0, NULL, 0);
    reset(1, PSP);
    US_TEST_CHECK(start(10) == US_OK && s_n == 0u && !us_vm_ended(&s_vm)); // the player's wait goes on
    us_vm_wake(&s_vm, us_vm_vblank_us(&s_vm));                             // input in the step of vblank 10
    US_TEST_CHECK(frames(1) == US_OK && at(c)->end == 10u * FRAME && us_vm_now(&s_vm) == 10u * FRAME);
    US_TEST_CHECK(frames(5) == US_OK && at(w)->unit == UINT32_MAX);
    us_vm_wake(&s_vm, us_vm_vblank_us(&s_vm)); // a click ends the clickable wait at vblank 16
    US_TEST_CHECK(frames(1) == US_OK && at(w)->start == 10u * FRAME && at(w)->end == 16u * FRAME);
    US_TEST_CHECK(at(l)->start == 16u * FRAME && us_vm_ended(&s_vm));
    // a wake after the wait's own end leaves its end
    reset(1, PSP);
    US_TEST_CHECK(start(1) == US_OK);
    us_vm_wake(&s_vm, 0);
    US_TEST_CHECK(frames(1) == US_OK);
    us_vm_wake(&s_vm, 5000u * MS);
    US_TEST_CHECK(frames(80) == US_OK && at(c)->end == 0u && at(w)->end == 1000u * MS && us_vm_ended(&s_vm));
}

static void test_reference_grid(void) {
    // the reference's frame, 1000 / 60 ms: vblank k at ceil(k x 50 000 / 3) us
    clear_units();
    uint32_t p = OP(0, US_OP_PAUSE, 1, 0, 0);
    uint32_t q = OP(0, US_OP_PAUSE, 2, 0, 0);
    uint32_t w = OP(0, US_OP_WAIT, 50, 0);
    uint32_t r = OP(0, US_OP_PAUSE, 1, 0, 0);
    OP0(0, US_OP_END);
    block(0, NULL, 0);
    reset(1, (us_vm_grid_t){50000, 3});
    US_TEST_CHECK(start(8) == US_OK && us_vm_ended(&s_vm));
    US_TEST_CHECK(at(p)->end == 16667u && at(q)->end == 50000u && at(w)->end == 100000u);
    US_TEST_CHECK(at(r)->end == 116667u); // 100 000 is vblank 6 itself: the next is vblank 7
}

// INV-TIME-4: one VM step stays within its op cap and its time budget; the step yields and the next goes on.
static void test_step_bounds(void) {
    clear_units();
    uint32_t loop = OP(0, US_OP_JUMP, 0);
    patch(0, loop, 0, loop); // a loop with no wait
    block(0, NULL, 0);
    reset(1, PSP);
    US_TEST_CHECK(us_vm_start(&s_vm, 0, 1) == US_OK && frames(1) == US_OK); // enters the root
    s_n = 0;
    US_TEST_CHECK(us_vm_run(&s_vm, &s_h, 100, 0) == US_OK && s_n == 100u && us_vm_now(&s_vm) == 0u);
    US_TEST_CHECK(us_vm_run(&s_vm, &s_h, 100, 0) == US_OK && s_n == 200u);
    // the budget: a clock 100 us further at every read, a budget of 1 000 us: ten reads, one per 16 ops
    s_h.clock_us = on_clock;
    s_clock_step = 100;
    s_n = 0;
    US_TEST_CHECK(us_vm_run(&s_vm, &s_h, CAP, 1000) == US_OK && s_n == 160u);
    // a clock that wraps between reads still counts the time spent
    s_clock = UINT32_MAX - 150u;
    s_n = 0;
    US_TEST_CHECK(us_vm_run(&s_vm, &s_h, CAP, 1000) == US_OK && s_n == 160u);
}

int main(void) {
    test_timed_waits_and_yields();
    test_handoffs();
    test_poll_and_reentry();
    test_events_and_wake();
    test_reference_grid();
    test_step_bounds();
    return us_test_result("test_vm_clock");
}
