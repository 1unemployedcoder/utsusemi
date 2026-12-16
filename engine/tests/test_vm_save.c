// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Host tests of the VM's parts of the saves and of its seen reads (C-TEST-1; hand-assembled units, synthetic data
// only): the exported grid arithmetic, the seen rows read before each op with their hand-offs and marks (ADR-0075),
// a position written at a resumable op inside a called unit and restored into a fresh machine through the loader
// (the call stack's blocks entered bottom-up, the resume op run again at its virtual start), the position's checks
// (INV-SYS-8: a file or revision the package lacks is US_E_SAVE_REVISION, bytes that are not a position
// US_E_SAVE_CORRUPT, a site the block lacks the restore's US_E_SAVE_REVISION) and the system save's flags.

#include "base/base.h"
#include "us_test_vm.h"

static uint32_t s_bits[4]; // the seen registry
static uint8_t s_pos[2048];

static void test_grid(void) {
    const us_vm_grid_t ref = {50000, 3};
    US_TEST_CHECK(us_vm_grid_time(PSP, 2) == 2 * (int64_t)FRAME && us_vm_grid_time(PSP, -1) == -(int64_t)FRAME);
    US_TEST_CHECK(us_vm_grid_frame(PSP, -1) == -1 && us_vm_grid_frame(PSP, (int64_t)FRAME - 1) == 0);
    US_TEST_CHECK(us_vm_grid_time(ref, 1) == 16667 && us_vm_grid_time(ref, -1) == -16666); // ceil, both signs
    US_TEST_CHECK(us_vm_grid_frame(ref, 16667) == 1 && us_vm_grid_frame(ref, -16666) == -1);
    US_TEST_CHECK(us_vm_grid_at(PSP, (int64_t)FRAME) == (int64_t)FRAME && us_vm_grid_at(PSP, 1) == (int64_t)FRAME);
    US_TEST_CHECK(us_vm_grid_yields(PSP, 5, 0) == 5 && us_vm_grid_yields(PSP, 5, 2) == 2 * (int64_t)FRAME);
}

// A loop over three commands, each with a seen row: its second round reads flags the first marked.
static void loop_unit(uint32_t row_bits) {
    clear_units();
    const uint32_t a = OP(0, US_OP_WAIT, 10, 0);
    const uint32_t b = OP(0, US_OP_CALC, LW(0), US_CALC_ADD, LW(0), IMM(1));
    const uint32_t c = OP(0, US_OP_JUMP_IF, LW(0), US_CMP_LT, IMM(2), 0);
    patch(0, c, 3, a);
    const uint32_t d = OP0(0, US_OP_END);
    block(0, NULL, 0);
    const uint32_t rows[4][2] = {{a, 0}, {b, 1}, {c, 2}, {d, row_bits}};
    seen_rows(0, rows, 4);
}

static void test_seen(void) {
    loop_unit(3);
    reset_files(1, PSP);
    US_TEST_CHECK(start(40) == US_OK && us_vm_ended(&s_vm));
    const uint64_t plain = s_trace[3].start; // the second round's WAIT, no registry: no hand-off
    US_TEST_CHECK(s_trace[3].code == US_OP_WAIT && plain == 10u * MS);
    loop_unit(3);
    reset_files(1, PSP);
    for (uint32_t i = 0; i < 4u; i++) {
        s_bits[i] = 0;
    }
    us_vm_seen_attach(&s_vm, s_bits, 4);
    US_TEST_CHECK(start(40) == US_OK && us_vm_ended(&s_vm));
    // round two reads the WAIT's flag set (marked by the read after it) after the JUMP_IF's unset one: a frame yield
    US_TEST_CHECK(s_trace[3].code == US_OP_WAIT && s_trace[3].start == FRAME);
    US_TEST_CHECK(s_bits[0] == 0x7u); // the three commands marked; END, read last, is not (marked after it runs)
    US_TEST_CHECK(!us_vm_seen_last(&s_vm));
    US_TEST_CHECK(us_vm_system_changed(&s_vm) && !us_vm_system_changed(&s_vm)); // told once (LR-52)
    loop_unit(3); // the same bits read again, all marked already: no change of the system save's state
    reset_files(1, PSP);
    us_vm_seen_attach(&s_vm, s_bits, 4);
    US_TEST_CHECK(start(40) == US_OK && s_bits[0] == 0x7u && !us_vm_system_changed(&s_vm));
    // a row beyond the registry: the package is broken
    loop_unit(9);
    reset_files(1, PSP);
    us_vm_seen_attach(&s_vm, s_bits, 4);
    US_TEST_CHECK(start(40) == US_E_VM_BAD_HEADER);
}

// Unit 0 sets a work word and a flag and calls unit 1, which waits for a click: the CALL and the wait have sites;
// unit 2 has a wait at the same source offset as unit 1's.
static void call_units(bool call_site) {
    clear_units();
    OP(0, US_OP_SET, LW(5), IMM(7));
    OP(0, US_OP_SET, LF(70), IMM(1));
    const uint32_t call = OP(0, US_OP_CALL, 1, US_CALL_MODE_PUSH);
    OP0(0, US_OP_END);
    OP(1, US_OP_WAIT, 25, 0);
    const uint32_t click = OP0(1, US_OP_WAIT_CLICK);
    OP0(1, US_OP_RET);
    const uint32_t other = OP0(2, US_OP_WAIT_CLICK);
    block(0, &call, call_site ? 1u : 0u);
    block(1, &click, 1);
    block(2, &other, 1);
}

// Runs to the click wait and writes the position there into s_pos; its length.
static uint32_t write_position(void) {
    US_TEST_CHECK(start(10) == US_OK && s_vm.op.code == US_OP_WAIT_CLICK);
    us_serial_t w;
    us_serial_writer(&w, s_pos, sizeof s_pos);
    US_TEST_CHECK(us_vm_position_write(&s_vm, &w, 0x30005u, 1u) == US_OK);
    return w.pos;
}

static us_err_t read_position(uint32_t bytes, bool apply) {
    us_serial_t r;
    us_serial_reader(&r, s_pos, bytes);
    uint32_t modes = 0;
    uint8_t flags = 0;
    us_err_t err = us_vm_position_read(&s_vm, &r, apply, &modes, &flags);
    if (err == US_OK && (r.pos != bytes || modes != 0x30005u || flags != 1u)) {
        err = US_E_ASSERT;
    }
    return err;
}

static void test_position(void) {
    call_units(true);
    reset_files(3, PSP);
    const uint32_t bytes = write_position();
    const uint64_t at = s_vm.op_start_us;
    US_TEST_CHECK(at == 25u * MS);
    reset_files(3, PSP);                                                       // a fresh machine: the load restores it
    US_TEST_CHECK(read_position(bytes, false) == US_OK && s_vm.lwork[5] == 0); // a check changes nothing
    US_TEST_CHECK(read_position(bytes, true) == US_OK && us_vm_restoring(&s_vm) && s_vm.lwork[5] == 7);
    US_TEST_CHECK(s_vm.lflag[70u / 32u] == 1u << (70u % 32u));
    s_n = 0;
    US_TEST_CHECK(frames(2) == US_OK && us_vm_restoring(&s_vm) && us_vm_stalled(&s_vm)); // the root's block entered
    US_TEST_CHECK(frames(1) == US_OK && !us_vm_restoring(&s_vm)); // then the callee's: bottom-up, a stall each
    US_TEST_CHECK(frames(1) == US_OK && s_vm.op.code == US_OP_WAIT_CLICK && s_vm.op_start_us == at);
    US_TEST_CHECK(us_vm_depth(&s_vm) == 1u && s_n == 0u); // the resume op runs again, nothing before it
    us_vm_wake(&s_vm, us_vm_vblank_us(&s_vm));
    US_TEST_CHECK(frames(2) == US_OK && us_vm_ended(&s_vm) && s_vm.lwork[5] == 7); // RET, then END
    // a CALL without a site: no key for its return point, no save there
    call_units(false);
    reset_files(3, PSP);
    US_TEST_CHECK(start(10) == US_OK);
    us_serial_t w;
    us_serial_writer(&w, s_pos, sizeof s_pos);
    US_TEST_CHECK(us_vm_position_write(&s_vm, &w, 0, 0) == US_E_SAVE_FAILED);
}

static void test_position_refused(void) {
    call_units(true);
    reset_files(3, PSP);
    const uint32_t bytes = write_position();
    uint8_t keep[sizeof s_pos];
    for (uint32_t i = 0; i < bytes; i++) {
        keep[i] = s_pos[i];
    }
    // (the byte to change, its new value, the outcome): the resume key's revision and file, its kind, the depth,
    // the return point's kind, rng, the flags
    const uint32_t rng_at = 24u + 1u + 24u + US_LIMIT_LFLAG / 8u + US_LIMIT_LWORK * 4u;
    const struct {
        uint32_t at;
        uint8_t v;
        us_err_t err;
    } cases[] = {
        {9, 0x55, US_E_SAVE_REVISION}, {0, 0x99, US_E_SAVE_REVISION}, {20, 9, US_E_SAVE_CORRUPT},
        {24, 9, US_E_SAVE_CORRUPT},    {45, 1, US_E_SAVE_CORRUPT},    {bytes - 1u, 2, US_E_SAVE_CORRUPT},
    };
    for (uint32_t c = 0; c < sizeof cases / sizeof cases[0]; c++) {
        for (uint32_t i = 0; i < bytes; i++) {
            s_pos[i] = keep[i];
        }
        s_pos[cases[c].at] = cases[c].v;
        US_TEST_CHECK(read_position(bytes, false) == cases[c].err);
    }
    for (uint32_t i = 0; i < bytes; i++) {
        s_pos[i] = keep[i];
    }
    for (uint32_t i = 0; i < 4u; i++) {
        s_pos[rng_at + i] = 0; // xorshift32 has no zero state
    }
    US_TEST_CHECK(read_position(bytes, false) == US_E_SAVE_CORRUPT);
    for (uint32_t i = 0; i < bytes; i++) {
        s_pos[i] = keep[i];
    }
    US_TEST_CHECK(read_position(bytes - 1u, false) == US_E_SAVE_CORRUPT); // short
    s_pos[16] ^= 0x01u; // the resume op's source offset: the file and revision hold, the block has no such site
    US_TEST_CHECK(read_position(bytes, false) == US_OK && read_position(bytes, true) == US_OK);
    US_TEST_CHECK(frames(3) == US_E_SAVE_REVISION); // found when the callee's block is in
    for (uint32_t i = 0; i < bytes; i++) {
        s_pos[i] = keep[i];
    }
    // the resume op in unit 2, which the return point's CALL does not call: a level may run a unit its callee
    // tail-called (ADR-0018), so the stack restores with it
    for (uint32_t i = 0; i < 16u; i++) {
        s_pos[i] = s_files[2u * sizeof(us_script_file_t) + i];
    }
    US_TEST_CHECK(read_position(bytes, false) == US_OK && read_position(bytes, true) == US_OK);
    US_TEST_CHECK(frames(3) == US_OK && !us_vm_restoring(&s_vm) && s_vm.cur.unit == 2u && us_vm_depth(&s_vm) == 1u);
    s_pos[25u + 16u] ^= 0x01u; // the return point's source offset (after the resume key and the depth): unit 0 lacks it
    US_TEST_CHECK(read_position(bytes, false) == US_OK && read_position(bytes, true) == US_OK);
    US_TEST_CHECK(frames(3) == US_E_SAVE_REVISION);
}

static void test_flags(void) {
    call_units(true);
    reset_files(3, PSP);
    s_vm.gflag[3] = 0x80000001u;
    s_vm.gwork[7] = -5;
    uint8_t buf[512];
    us_serial_t w;
    us_serial_writer(&w, buf, sizeof buf);
    US_TEST_CHECK(us_vm_flags_write(&s_vm, &w) == US_OK && w.pos == US_LIMIT_GFLAG / 8u + US_LIMIT_GWORK * 4u);
    reset_files(3, PSP);
    us_serial_t r;
    us_serial_reader(&r, buf, w.pos);
    US_TEST_CHECK(us_vm_flags_read(&s_vm, &r, false) == US_OK && s_vm.gflag[3] == 0u);
    us_serial_reader(&r, buf, w.pos);
    US_TEST_CHECK(us_vm_flags_read(&s_vm, &r, true) == US_OK && s_vm.gflag[3] == 0x80000001u && s_vm.gwork[7] == -5);
    us_serial_reader(&r, buf, w.pos - 1u);
    US_TEST_CHECK(us_vm_flags_read(&s_vm, &r, false) == US_E_SAVE_CORRUPT);
}

int main(void) {
    test_grid();
    test_seen();
    test_position();
    test_position_refused();
    test_flags();
    return us_test_result("test_vm_save");
}
