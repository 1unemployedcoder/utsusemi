// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The vm module's host-test harness (C-TEST-1), shared by test_vm.c and test_vm_clock.c: hand-assembled units and
// their blocks with the script directory, a loader that reads the block the VM wants, handlers that stand in for
// play's (WAIT, PAUSE, WINDOW_HIDE as three waits, WAIT_CLICK, WAIT_FX polled, PAGE drawing, MSG failing), the
// threads' pass and a real-time clock under the test's control, and a trace of every op that ends.

#ifndef US_TEST_VM_H
#define US_TEST_VM_H

#include <inttypes.h>
#include <stddef.h>
#include <stdio.h>

#include "base/us_errors.h"
#include "gen/us_formats.h"
#include "gen/us_ops.h"
#include "mem/mem.h"
#include "us_test.h"
#include "vm/vm.h"

enum {
    UNITS_MAX = 12,
    BLOCK_WORDS = 2048,
    ARENA_BYTES = 65536,
    TRACE_MAX = 512,
    CAP = 4096,
};

static const uint64_t FRAME = 16680; // the PSP's vblank in us
static const uint64_t MS = 1000;     // a millisecond in us

// ---- units and the directory --------------------------------------------------------------------------------

// A unit under assembly: its code words.
typedef struct unit_t {
    uint32_t w[BLOCK_WORDS];
    uint32_t n;
} unit_t;

static unit_t s_unit[UNITS_MAX];
static uint32_t s_block[UNITS_MAX][BLOCK_WORDS]; // the unit blocks as the converter writes them
static uint32_t s_block_bytes[UNITS_MAX];
static uint8_t s_dir[UNITS_MAX * sizeof(us_script_unit_t)];
static uint32_t s_arena_mem[ARENA_BYTES / 4];
static us_mem_arena_t s_arena;
static us_vm_t s_vm;

#define IMM(v) ((uint32_t)(v))
#define LF(i)  ((1u << 28u) | (uint32_t)(i))
#define GF(i)  ((2u << 28u) | (uint32_t)(i))
#define LW(i)  ((3u << 28u) | (uint32_t)(i))
#define GW(i)  ((4u << 28u) | (uint32_t)(i))
#define REG(i) ((5u << 28u) | (uint32_t)(i))
#define SYS(i) ((6u << 28u) | (uint32_t)(i))

// Appends an instruction to unit `u`; returns its word.
static inline uint32_t emit(uint32_t u, uint32_t code, const uint32_t *operands, uint32_t count) {
    unit_t *x = &s_unit[u];
    uint32_t pc = x->n;
    x->w[x->n++] = code | (count << 8u);
    for (uint32_t i = 0; i < count; i++) {
        x->w[x->n++] = operands[i];
    }
    return pc;
}

#define OP(u, code, ...)                                                                                               \
    emit((u), (code), (const uint32_t[]){__VA_ARGS__}, (uint32_t)(sizeof((uint32_t[]){__VA_ARGS__}) / 4u))
#define OP0(u, code) emit((u), (code), NULL, 0)

// Points the label operand `k` of the op at word `at` to word `target` (relative to the word after the op).
static inline void patch(uint32_t u, uint32_t at, uint32_t k, uint32_t target) {
    uint32_t next = at + 1u + (s_unit[u].w[at] >> 8u);
    s_unit[u].w[at + 1u + k] = (uint32_t)((int32_t)target - (int32_t)next);
}

// Writes a little-endian u32.
static inline void put32(uint8_t *p, uint32_t v) {
    for (uint32_t i = 0; i < 4u; i++) {
        p[i] = (uint8_t)(v >> (8u * i));
    }
}

// Lays out unit `u`'s block (formats.toml [unit.block]: header, code at 64, sites after it) with `n` sites at the
// words `sites` (source offsets 0x100 + i), and its directory entry.
static inline void block(uint32_t u, const uint32_t *sites, uint32_t n) {
    uint32_t code = s_unit[u].n;
    uint32_t site_at = (64u + code * 4u + 63u) & ~63u;
    uint8_t *b = (uint8_t *)s_block[u];
    put32(b, code);
    put32(b + 4, n);
    for (uint32_t i = 8; i < 64u; i++) {
        b[i] = 0;
    }
    for (uint32_t i = 0; i < code; i++) {
        s_block[u][16u + i] = s_unit[u].w[i];
    }
    for (uint32_t i = 0; i < n; i++) {
        put32(b + site_at + (size_t)8u * i, sites[i]);
        put32(b + site_at + (size_t)8u * i + 4u, 0x100u + i);
    }
    s_block_bytes[u] = n > 0u ? site_at + 8u * n : 64u + code * 4u;
    uint8_t *d = s_dir + (size_t)u * sizeof(us_script_unit_t);
    put32(d, 0);
    put32(d + 4, (1u << 27u) | u); // the script class's asset
    put32(d + 8, s_block_bytes[u]);
    put32(d + 12, 0);
}

// ---- the handlers play's stand in for -----------------------------------------------------------------------

typedef struct rec_t {
    uint32_t unit;
    uint32_t pc;
    uint32_t code;
    uint64_t start;
    uint64_t end;
} rec_t;

static rec_t s_trace[TRACE_MAX];
static uint32_t s_n;
static uint32_t s_passes;     // the threads' passes the clock asked for
static uint64_t s_pass_at;    // the last one's time
static bool s_request;        // a running effect requests a present at every pass
static uint64_t s_cond;       // WAIT_FX's condition time
static uint32_t s_clock;      // the fake real-time clock
static uint32_t s_clock_step; // what each read adds
static bool s_print;          // the run mode: print each op as it ends

static inline void on_done(void *ctx, uint32_t unit, uint32_t pc, const us_op_t *op, uint64_t start, uint64_t end) {
    (void)ctx;
    if (s_print) {
        (void)printf("op %" PRIu32 " %" PRIu32 " %s %" PRIu64 " %" PRIu64 "\n", unit, pc,
                     us_ops_name((uint32_t)op->code), start, end);
    }
    if (s_n < TRACE_MAX) {
        s_trace[s_n++] = (rec_t){unit, pc, (uint32_t)op->code, start, end};
    }
}

static inline bool on_pass(void *ctx, uint64_t t, bool drawn) {
    (void)ctx;
    s_passes++;
    s_pass_at = t;
    return drawn || s_request;
}

static inline uint32_t on_clock(void *ctx) {
    (void)ctx;
    s_clock += s_clock_step;
    return s_clock;
}

// WAIT: its time (as play times it outside skip mode).
static inline us_err_t h_wait(void *ctx, const us_op_t *op) {
    (void)ctx;
    if (us_vm_phase(&s_vm) == 0u) {
        us_vm_wait_until(&s_vm, us_vm_now(&s_vm) + (uint64_t)op->u.wait.time * MS);
    }
    return US_OK;
}

// PAUSE: its yields (hand-offs with `handoff`), then its time.
static inline us_err_t h_pause(void *ctx, const us_op_t *op) {
    (void)ctx;
    const us_op_pause_t *o = &op->u.pause;
    if (us_vm_phase(&s_vm) == 0u) {
        if ((o->flags & (uint32_t)US_PAUSE_FLAGS_HANDOFF) != 0u) {
            us_vm_wait_handoffs(&s_vm, o->yields);
        } else {
            us_vm_wait_yields(&s_vm, o->yields);
        }
    } else if (us_vm_phase(&s_vm) == 1u) {
        us_vm_wait_until(&s_vm, us_vm_now(&s_vm) + (uint64_t)o->time * MS);
    }
    return US_OK;
}

// WINDOW_HIDE as a procedure of three waits: its lead yields, its fade polled, its tail yields.
static inline us_err_t h_window_hide(void *ctx, const us_op_t *op) {
    (void)ctx;
    const us_op_window_hide_t *o = &op->u.window_hide;
    switch (us_vm_phase(&s_vm)) {
    case 0:
        us_vm_wait_yields(&s_vm, o->lead);
        break;
    case 1:
        us_vm_wait_poll(&s_vm, us_vm_now(&s_vm) + (uint64_t)o->fade * MS);
        break;
    case 2:
        us_vm_wait_yields(&s_vm, o->tail);
        break;
    default:
        break;
    }
    return US_OK;
}

// WAIT_CLICK until the test wakes it; WAIT_FX a yield loop on the condition s_cond.
static inline us_err_t h_wait_other(void *ctx, const us_op_t *op) {
    (void)ctx;
    if (us_vm_phase(&s_vm) == 0u && op->code == US_OP_WAIT_CLICK) {
        us_vm_wait_event(&s_vm);
    } else if (us_vm_phase(&s_vm) == 0u) {
        us_vm_wait_poll(&s_vm, s_cond);
    }
    return US_OK;
}

// PAGE: draws.
static inline us_err_t h_page(void *ctx, const us_op_t *op) {
    (void)ctx;
    (void)op;
    us_vm_draw(&s_vm);
    return US_OK;
}

// MSG: fails, as a handler that finds a broken operand does.
static inline us_err_t h_msg(void *ctx, const us_op_t *op) {
    (void)ctx;
    (void)op;
    return US_E_VM_BAD_OP;
}

static us_vm_handlers_t s_h;

// A fresh VM over `units` units (blocks already laid out) on the grid `grid`, with the test's handlers.
static inline void reset(uint32_t units, us_vm_grid_t grid) {
    us_mem_arena_init(&s_arena, s_arena_mem, sizeof s_arena_mem);
    us_script_header_t hdr = {.units = units, .arena_floor = 16384};
    US_TEST_CHECK(us_vm_init(&s_vm, &s_arena, &hdr, s_dir, NULL, grid) == US_OK);
    s_h = (us_vm_handlers_t){.ctx = NULL, .pass = on_pass, .done = on_done};
    s_h.op[US_OP_WAIT] = h_wait;
    s_h.op[US_OP_PAUSE] = h_pause;
    s_h.op[US_OP_WINDOW_HIDE] = h_window_hide;
    s_h.op[US_OP_WAIT_CLICK] = h_wait_other;
    s_h.op[US_OP_WAIT_FX] = h_wait_other;
    s_h.op[US_OP_PAGE] = h_page;
    s_h.op[US_OP_MSG] = h_msg;
    s_n = 0;
    s_passes = 0;
    s_request = false;
}

static const us_vm_grid_t PSP = {US_VM_VBLANK_US, 1};

// Clears the units under assembly.
static inline void clear_units(void) {
    for (uint32_t u = 0; u < UNITS_MAX; u++) {
        s_unit[u].n = 0;
    }
}

// The loader: reads the block the VM wants, if any, into the slot.
static inline void serve(void) {
    uint32_t u = 0;
    if (!us_vm_block_wanted(&s_vm, &u)) {
        return;
    }
    us_dma_buf_t dst;
    US_TEST_CHECK(us_vm_block_slot(&s_vm, u, &dst) == US_OK && dst.ptr != NULL);
    uint8_t *d = dst.ptr;
    const uint8_t *src = (const uint8_t *)s_block[u];
    for (uint32_t i = 0; i < s_block_bytes[u]; i++) {
        d[i] = src[i];
    }
    us_vm_block_ready(&s_vm, u);
}

// Runs `n` frames as play does: the loader's delivery, the VM step, and the next vblank unless the VM stalls on a
// block (the clocks are held, script.md section 8).
static inline us_err_t frames(uint32_t n) {
    for (uint32_t i = 0; i < n; i++) {
        serve();
        us_err_t err = us_vm_run(&s_vm, &s_h, CAP, 0);
        if (err != US_OK) {
            return err;
        }
        us_vm_advance(&s_vm, us_vm_stalled(&s_vm) ? 0u : 1u);
    }
    return US_OK;
}

// Starts unit 0 with seed 1 and runs `n` frames.
static inline us_err_t start(uint32_t n) {
    US_TEST_CHECK(us_vm_start(&s_vm, 0, 1) == US_OK);
    return frames(n);
}

// The trace's record of the op at word `pc` of unit 0 (the last one there).
static inline const rec_t *at(uint32_t pc) {
    for (uint32_t i = s_n; i > 0u; i--) {
        if (s_trace[i - 1u].unit == 0u && s_trace[i - 1u].pc == pc) {
            return &s_trace[i - 1u];
        }
    }
    static const rec_t none = {UINT32_MAX, 0, 0, 0, 0};
    return &none;
}

// ---- the file table and the seen rows (test_vm_save.c, test_vm_tail.c) ---------------------------------------

// The file table (formats.toml [script.file], sorted by name hash): one file per unit, hash 0x10 + 0x10 x unit.
static uint8_t s_files[UNITS_MAX * sizeof(us_script_file_t)];

static inline uint64_t file_hash(uint32_t u) {
    return 0x10u + 0x10u * (uint64_t)u;
}

// A fresh VM over `units` units with the file table (each file's seen bits from 8 x unit) on grid `grid`.
static inline void reset_files(uint32_t units, us_vm_grid_t grid) {
    for (uint32_t u = 0; u < units; u++) {
        uint8_t *f = s_files + (size_t)u * sizeof(us_script_file_t);
        for (uint32_t i = 0; i < 8u; i++) {
            f[i] = (uint8_t)(file_hash(u) >> (8u * i));
            f[8u + i] = (uint8_t)(0xA0u + u + i); // the revision
        }
        put32(f + 16, u);
        put32(f + 20, 8u * u);
        put32(s_dir + (size_t)u * sizeof(us_script_unit_t), u); // the unit's file
    }
    us_mem_arena_init(&s_arena, s_arena_mem, sizeof s_arena_mem);
    us_script_header_t hdr = {.units = units, .files = units, .arena_floor = 16384};
    US_TEST_CHECK(us_vm_init(&s_vm, &s_arena, &hdr, s_dir, s_files, grid) == US_OK);
    s_h = (us_vm_handlers_t){.ctx = NULL, .pass = on_pass, .done = on_done};
    s_h.op[US_OP_WAIT] = h_wait;
    s_h.op[US_OP_WAIT_CLICK] = h_wait_other;
    s_n = 0;
}

// Appends `n` seen rows (word, rank) to unit `u`'s block laid out by block(): after its sites, section aligned.
static inline void seen_rows(uint32_t u, const uint32_t (*rows)[2], uint32_t n) {
    uint8_t *b = (uint8_t *)s_block[u];
    const uint32_t code = s_unit[u].n;
    const uint32_t sites = us_le32(b + 4);
    const uint32_t site_at = (64u + code * 4u + 63u) & ~63u;
    const uint32_t at = (site_at + 8u * sites + 63u) & ~63u;
    put32(b + 32, n);
    for (uint32_t i = 0; i < n; i++) {
        put32(b + at + (size_t)8u * i, rows[i][0]);
        put32(b + at + (size_t)8u * i + 4u, rows[i][1]);
    }
    s_block_bytes[u] = at + 8u * n;
    put32(s_dir + (size_t)u * sizeof(us_script_unit_t) + 8u, s_block_bytes[u]);
}

#endif // US_TEST_VM_H
