// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The virtual clock, the waits, the variables, the VM's own ops and the step (script.md sections 1, 4 and 5; the
// bytecode spec's JUMP ... CLOCK docs). Behaviour: the design and the bytecode spec (no code was read for it).

#include <stddef.h>

#include "base/us_assert.h"
#include "vm/vm_int.h"

// A `val` or `var` word (spec/bytecode.toml types val): kind in bits 28..31, payload in bits 0..27.
#define VAL_KIND_SHIFT   28u
#define VAL_PAYLOAD_MASK 0x0FFFFFFFu

// The step reads the real-time clock once per this many ops: its budget is checked often enough to stop within a
// few microseconds of it, and the clock's own cost stays a small part of a step of the op cap's length.
#define BUDGET_EVERY 16u

// ---- the clock ------------------------------------------------------------------------------------------------

// a / b rounded toward minus infinity (b > 0).
static int64_t floor_div(int64_t a, int64_t b) {
    const int64_t q = a / b;
    return a % b != 0 && a < 0 ? q - 1 : q;
}

int64_t us_vm_grid_time(us_vm_grid_t g, int64_t k) {
    return -floor_div(-k * (int64_t)g.num, (int64_t)g.den);
}

int64_t us_vm_grid_frame(us_vm_grid_t g, int64_t t) {
    return floor_div(t * (int64_t)g.den, (int64_t)g.num);
}

int64_t us_vm_grid_at(us_vm_grid_t g, int64_t t) {
    const int64_t k = us_vm_grid_frame(g, t);
    return us_vm_grid_time(g, k) == t ? t : us_vm_grid_time(g, k + 1);
}

int64_t us_vm_grid_yields(us_vm_grid_t g, int64_t t, uint32_t n) {
    return n == 0u ? t : us_vm_grid_time(g, us_vm_grid_frame(g, t) + (int64_t)n);
}

// Vblank k's time (the session's vblanks: k and the result are never negative here).
static uint64_t grid_time(const us_vm_t *vm, uint64_t k) {
    return (uint64_t)us_vm_grid_time(vm->grid, (int64_t)k);
}

// The last vblank at or before `t`: the step that runs an op whose virtual start is `t`.
static uint64_t grid_frame(const us_vm_t *vm, uint64_t t) {
    return (uint64_t)us_vm_grid_frame(vm->grid, (int64_t)t);
}

// The end of `n` frame yields from `t`.
static uint64_t grid_yields(const us_vm_t *vm, uint64_t t, uint32_t n) {
    return (uint64_t)us_vm_grid_yields(vm->grid, (int64_t)t, n);
}

void us_vm_wait_set(us_vm_t *vm, us_vm_wait_kind_t kind, uint64_t until_us, uint32_t count) {
    US_ASSERT(vm->wait.kind == (uint8_t)US_VM_WAIT_NONE);
    vm->wait = (us_vm_wait_t){.start_us = vm->now_us, .until_us = until_us, .count = count, .kind = (uint8_t)kind};
}

void us_vm_wait_until(us_vm_t *vm, uint64_t t_us) {
    us_vm_wait_set(vm, US_VM_WAIT_UNTIL, t_us > vm->now_us ? t_us : vm->now_us, 0);
}

void us_vm_wait_yields(us_vm_t *vm, uint32_t n) {
    us_vm_wait_set(vm, US_VM_WAIT_UNTIL, grid_yields(vm, vm->now_us, n), 0);
}

void us_vm_wait_handoffs(us_vm_t *vm, uint32_t n) {
    us_vm_wait_set(vm, US_VM_WAIT_HANDOFF, vm->now_us, n);
}

void us_vm_wait_poll(us_vm_t *vm, uint64_t cond_us) {
    const uint64_t at = (uint64_t)us_vm_grid_at(vm->grid, (int64_t)cond_us);
    const uint64_t one = grid_yields(vm, vm->now_us, 1u);
    us_vm_wait_set(vm, US_VM_WAIT_UNTIL, at > one ? at : one, 0);
}

void us_vm_wait_event(us_vm_t *vm) {
    us_vm_wait_set(vm, US_VM_WAIT_EVENT, 0, 0);
}

void us_vm_wake(us_vm_t *vm, uint64_t t_us) {
    us_vm_wait_t *w = &vm->wait;
    US_ASSERT(w->kind == (uint8_t)US_VM_WAIT_UNTIL || w->kind == (uint8_t)US_VM_WAIT_EVENT);
    uint64_t t = t_us > w->start_us ? t_us : w->start_us;
    if (w->kind == (uint8_t)US_VM_WAIT_UNTIL && t > w->until_us) {
        t = w->until_us; // a wait woken after its end ended at its end
    }
    w->until_us = t;
    w->woken = 1;
}

void us_vm_draw(us_vm_t *vm) {
    vm->drawn_us = vm->now_us;
    vm->drawn_any = true;
}

// The hand-off yields of the current wait due before `next`: each a pass of the threads at the time it starts,
// ending at the next vblank when the step presents (something drawn since the vblank before it, or the pass's own
// answer), else at once. True when the last has ended before `next`, the clock at its end.
static bool handoffs(us_vm_t *vm, const us_vm_handlers_t *h, uint64_t next) {
    us_vm_wait_t *w = &vm->wait;
    while (w->count > 0u && w->until_us < next) {
        const uint64_t t = w->until_us;
        const uint64_t k = grid_frame(vm, t);
        const bool drawn = vm->drawn_any && vm->drawn_us >= grid_time(vm, k);
        const bool presents = h->pass != NULL ? h->pass(h->ctx, t, drawn) : drawn;
        w->count--;
        if (presents) {
            w->until_us = grid_time(vm, k + 1u);
        }
    }
    if (w->count > 0u || w->until_us >= next) {
        return false;
    }
    vm->now_us = w->until_us;
    return true;
}

// Ends the current wait when it ends before the next vblank `next` (the clock at its end; a stall's end and the
// player's input resume where play says); the op is then entered again. False while it goes on.
static bool wait_end(us_vm_t *vm, const us_vm_handlers_t *h, uint64_t next) {
    us_vm_wait_t *w = &vm->wait;
    switch (w->kind) {
    case US_VM_WAIT_HANDOFF:
        if (!handoffs(vm, h, next)) {
            return false;
        }
        break;
    case US_VM_WAIT_BLOCK:
        if (us_vm_slot_pending(vm, w->count)) {
            return false; // a residency stall: play holds the clocks, so the op goes on at its own time
        }
        break;
    case US_VM_WAIT_EVENT:
    case US_VM_WAIT_UNTIL:
        if ((w->kind == (uint8_t)US_VM_WAIT_EVENT && w->woken == 0u) || w->until_us >= next) {
            return false;
        }
        vm->now_us = w->until_us > vm->now_us ? w->until_us : vm->now_us;
        break;
    default:
        break;
    }
    w->kind = (uint8_t)US_VM_WAIT_NONE;
    vm->phase++;
    return true;
}

void us_vm_advance(us_vm_t *vm, uint32_t vblanks) {
    vm->vblank += vblanks;
}

uint64_t us_vm_vblank_us(const us_vm_t *vm) {
    return grid_time(vm, vm->vblank);
}

uint64_t us_vm_now(const us_vm_t *vm) {
    return vm->now_us;
}

uint32_t us_vm_phase(const us_vm_t *vm) {
    return vm->phase;
}

bool us_vm_ended(const us_vm_t *vm) {
    return vm->ended;
}

void us_vm_pos(const us_vm_t *vm, uint32_t *unit, uint32_t *pc) {
    *unit = vm->in_op ? vm->op_unit : vm->cur.unit;
    *pc = vm->in_op ? vm->op_pc : vm->cur.pc;
}

// ---- the variables --------------------------------------------------------------------------------------------

static int32_t bit_get(const uint32_t *bits, uint32_t i) {
    return (int32_t)((bits[i / 32u] >> (i % 32u)) & 1u);
}

static void bit_set(uint32_t *bits, uint32_t i, bool on) {
    const uint32_t m = 1u << (i % 32u);
    bits[i / 32u] = on ? bits[i / 32u] | m : bits[i / 32u] & ~m;
}

int32_t us_vm_value(const us_vm_t *vm, uint32_t val) {
    const uint32_t i = val & VAL_PAYLOAD_MASK;
    switch (val >> VAL_KIND_SHIFT) {
    case US_VAL_KIND_IMM:
        return (int32_t)i;
    case US_VAL_KIND_LFLAG:
        US_ASSERT(i < US_LIMIT_LFLAG);
        return bit_get(vm->lflag, i);
    case US_VAL_KIND_GFLAG:
        US_ASSERT(i < US_LIMIT_GFLAG);
        return bit_get(vm->gflag, i);
    case US_VAL_KIND_LWORK:
        US_ASSERT(i < US_LIMIT_LWORK);
        return vm->lwork[i];
    case US_VAL_KIND_GWORK:
        US_ASSERT(i < US_LIMIT_GWORK);
        return vm->gwork[i];
    case US_VAL_KIND_REG:
        US_ASSERT(i < US_LIMIT_REGS);
        return vm->reg[i];
    case US_VAL_KIND_SYS:
        US_ASSERT(i < US_VM_SYS_VALUES);
        return vm->sys[i];
    default:
        US_ASSERT(false); // a kind the decoder refuses
        return 0;
    }
}

void us_vm_store(us_vm_t *vm, uint32_t var, int32_t v) {
    const uint32_t i = var & VAL_PAYLOAD_MASK;
    switch (var >> VAL_KIND_SHIFT) {
    case US_VAL_KIND_LFLAG:
        US_ASSERT(i < US_LIMIT_LFLAG);
        bit_set(vm->lflag, i, v != 0);
        return;
    case US_VAL_KIND_GFLAG: {
        US_ASSERT(i < US_LIMIT_GFLAG);
        const uint32_t was = vm->gflag[i / 32u];
        bit_set(vm->gflag, i, v != 0);
        vm->system_changed = vm->system_changed || vm->gflag[i / 32u] != was; // the system save's (LR-52)
        return;
    }
    case US_VAL_KIND_LWORK:
        US_ASSERT(i < US_LIMIT_LWORK);
        vm->lwork[i] = v;
        return;
    case US_VAL_KIND_GWORK:
        US_ASSERT(i < US_LIMIT_GWORK);
        vm->system_changed = vm->system_changed || vm->gwork[i] != v;
        vm->gwork[i] = v;
        return;
    case US_VAL_KIND_REG:
        US_ASSERT(i < US_LIMIT_REGS);
        vm->reg[i] = v;
        return;
    default:
        US_ASSERT(false); // an immediate or a system value is not writable: the decoder refuses it
        return;
    }
}

void us_vm_set_sys(us_vm_t *vm, uint32_t which, int32_t v) {
    US_ASSERT(which < US_VM_SYS_VALUES);
    vm->sys[which] = v;
}

// ---- the session ----------------------------------------------------------------------------------------------

// Clears the session's variables (lflag, lwork, the registers, the system values).
static void clear_session(us_vm_t *vm) {
    for (uint32_t i = 0; i < US_LIMIT_LFLAG / 32u; i++) {
        vm->lflag[i] = 0;
    }
    for (uint32_t i = 0; i < US_LIMIT_LWORK; i++) {
        vm->lwork[i] = 0;
    }
    for (uint32_t i = 0; i < US_LIMIT_REGS; i++) {
        vm->reg[i] = 0;
    }
    for (uint32_t i = 0; i < US_VM_SYS_VALUES; i++) {
        vm->sys[i] = 0;
    }
}

us_err_t us_vm_init(us_vm_t *vm, us_mem_arena_t *arena, const us_script_header_t *header, const uint8_t *units,
                    const uint8_t *files, us_vm_grid_t grid) {
    US_ASSERT(grid.num != 0u && grid.den != 0u);
    if (header->arena_floor == 0u || header->arena_floor % US_FORMATS_UNIT_BLOCK_SECTION_ALIGN_BYTES != 0u) {
        return US_E_VM_BAD_HEADER;
    }
    us_err_t err = us_mem_arena_take_dma(arena, header->arena_floor, &vm->arena);
    if (err != US_OK) {
        return err;
    }
    clear_session(vm);
    for (uint32_t i = 0; i < US_LIMIT_GFLAG / 32u; i++) {
        vm->gflag[i] = 0;
    }
    for (uint32_t i = 0; i < US_LIMIT_GWORK; i++) {
        vm->gwork[i] = 0;
    }
    vm->units = units;
    vm->unit_count = header->units;
    vm->files = files;
    vm->file_count = header->files;
    vm->grid = grid;
    vm->seen = NULL;
    vm->seen_bits = 0;
    vm->seen_rows = NULL;
    vm->seen_count = 0;
    vm->rs = (us_vm_restore_t){.on = false};
    vm->pr = (us_vm_prepare_t){.state = US_VM_PREP_NONE};
    vm->system_changed = false;
    vm->slot = (us_vm_slot_t){.state = US_VM_SLOT_NONE};
    vm->pf_count = 0;
    vm->serials = 0;
    vm->pf_ids = 0;
    vm->wait = (us_vm_wait_t){.kind = (uint8_t)US_VM_WAIT_NONE};
    vm->code = NULL;
    vm->code_words = 0;
    vm->lo = 0;
    vm->hi = vm->arena.bytes;
    vm->defers = 0;
    vm->draining = false;
    vm->in_op = false;
    vm->entered = false;
    vm->ended = true; // no session yet
    return US_OK;
}

us_err_t us_vm_start(us_vm_t *vm, uint32_t unit, uint32_t seed) {
    if (unit >= vm->unit_count) {
        return US_E_VM_UNIT;
    }
    clear_session(vm);
    vm->rng = seed != 0u ? seed : 1u;
    vm->depth = 0;
    vm->defers = 0;
    vm->draining = false;
    vm->cur = (us_vm_frame_t){.unit = unit, .pc = 0, .block = 0, .defer = 0, .serial = 0};
    vm->code = NULL;
    vm->code_words = 0;
    us_vm_prefetch_reset(vm); // the last session's blocks read ahead (a read one keeps its space until it lands)
    vm->root = unit;
    vm->entered = false;
    vm->ended = false;
    vm->in_op = false;
    vm->drawn_any = false;
    vm->drawn_us = 0;
    vm->phase = 0;
    vm->vblank = 0;
    vm->now_us = 0;
    vm->wait = (us_vm_wait_t){.kind = (uint8_t)US_VM_WAIT_NONE};
    vm->lo = 0;
    vm->hi = vm->arena.bytes;
    vm->seen_now = UINT32_MAX; // a session starts with none read
    vm->seen_last = false;
    vm->rows_done = false;
    vm->rs.on = false;
    vm->pr.state = US_VM_PREP_NONE; // a prepare held for a load that did not happen is gone
    if (vm->slot.state == US_VM_SLOT_WANTED) {
        vm->slot.state = US_VM_SLOT_NONE; // a load in flight, or a block read for the start, stays
    }
    us_err_t err = us_vm_enter(vm, unit, US_VM_ENTER_ROOT); // the root's block, or a wait for it (us_vm_block_wanted)
    vm->entered = err == US_OK && vm->wait.kind == (uint8_t)US_VM_WAIT_NONE;
    return err;
}

// ---- the VM's own ops -----------------------------------------------------------------------------------------

static bool compare(int32_t a, uint32_t cmp, int32_t b) {
    switch (cmp) {
    case US_CMP_EQ:
        return a == b;
    case US_CMP_NE:
        return a != b;
    case US_CMP_LT:
        return a < b;
    case US_CMP_LE:
        return a <= b;
    case US_CMP_GT:
        return a > b;
    case US_CMP_GE:
        return a >= b;
    default:
        return false; // the decoder admits no other
    }
}

// a op b on wrapping i32 (CALC's doc): computed on the u32 bit patterns.
static int32_t calc(uint32_t op, int32_t a, int32_t b) {
    const uint32_t x = (uint32_t)a;
    const uint32_t y = (uint32_t)b;
    switch (op) {
    case US_CALC_ADD:
        return (int32_t)(x + y);
    case US_CALC_SUB:
        return (int32_t)(x - y);
    default: // US_CALC_MUL, the decoder admits no other
        return (int32_t)(x * y);
    }
}

// RAND: the next xorshift32 output (shifts 13, 17, 5) scaled below n by its high word, 0 for n <= 0.
static int32_t rand_below(us_vm_t *vm, int32_t n) {
    uint32_t x = vm->rng;
    x ^= x << 13u;
    x ^= x >> 17u;
    x ^= x << 5u;
    vm->rng = x;
    return n > 0 ? (int32_t)(uint32_t)(((uint64_t)x * (uint64_t)(uint32_t)n) >> 32u) : 0;
}

// The word a label operand names: relative to the word after the op (the decoder checked it lies in the unit).
static uint32_t label(const us_vm_t *vm, int32_t rel) {
    return (uint32_t)((int64_t)vm->next_pc + rel);
}

// Runs the current op: the VM's own, or its handler.
static us_err_t dispatch(us_vm_t *vm, const us_vm_handlers_t *h) {
    const us_op_t *op = &vm->op;
    switch ((uint32_t)op->code) {
    case US_OP_JUMP:
        vm->next_pc = label(vm, op->u.jump.target);
        return US_OK;
    case US_OP_JUMP_IF:
        if (compare(us_vm_value(vm, op->u.jump_if.a), op->u.jump_if.cmp, us_vm_value(vm, op->u.jump_if.b))) {
            vm->next_pc = label(vm, op->u.jump_if.target);
        }
        return US_OK;
    case US_OP_SET:
        us_vm_store(vm, op->u.set.dst, us_vm_value(vm, op->u.set.src));
        return US_OK;
    case US_OP_CALC:
        us_vm_store(vm, op->u.calc.dst,
                    calc(op->u.calc.op, us_vm_value(vm, op->u.calc.a), us_vm_value(vm, op->u.calc.b)));
        return US_OK;
    case US_OP_CALL:
        return us_vm_enter(vm, op->u.call.unit, (int32_t)op->u.call.mode);
    case US_OP_RET:
        us_vm_leave(vm);
        return US_OK;
    case US_OP_END:
        vm->ended = true;
        return US_OK;
    case US_OP_RAND:
        us_vm_store(vm, op->u.rand.dst, rand_below(vm, us_vm_value(vm, op->u.rand.n)));
        return US_OK;
    case US_OP_CLOCK:
        us_vm_store(vm, op->u.clock.dst, (int32_t)(uint32_t)(vm->now_us / 1000u)); // the virtual time in ms
        return US_OK;
    default: {
        const us_op_handler_t f = h->op[(uint32_t)op->code];
        US_ASSERT(f != NULL); // play registers a handler for every op that is not the VM's own
        return f(h->ctx, op);
    }
    }
}

// One deferral of a returning level (ADR-0018, vm_unit.c): a seen read, whose differing flag holds a frame yield as
// before an op, or a release, run as an op (its handler, `done`) and then dropped; with none left the level returns.
static us_err_t drain(us_vm_t *vm, const us_vm_handlers_t *h) {
    if (!vm->in_op) {
        const uint32_t before = vm->defers;
        uint32_t yields = 0;
        const us_err_t err = us_vm_drain_step(vm, &yields);
        if (err != US_OK || !vm->draining || vm->defers != before) {
            if (err == US_OK && yields > 0u) {
                us_vm_wait_set(vm, US_VM_WAIT_UNTIL, grid_yields(vm, vm->now_us, yields), 0);
            }
            return err;
        }
        vm->in_op = true;
        vm->phase = 0;
        vm->op_start_us = vm->now_us;
    }
    const us_op_handler_t f = h->op[US_OP_PRELOAD];
    US_ASSERT(f != NULL); // play registers a handler for every op that is not the VM's own
    const us_err_t err = f(h->ctx, &vm->op);
    if (err != US_OK || vm->wait.kind != (uint8_t)US_VM_WAIT_NONE) {
        return err;
    }
    vm->in_op = false;
    vm->defers--;
    if (h->done != NULL) {
        h->done(h->ctx, vm->op_unit, vm->op_pc, &vm->op, vm->op_start_us, vm->now_us);
    }
    return US_OK;
}

// One op: decoded and started at the virtual time (or entered again after its wait), run, and ended when it does
// not wait; the code's end returns like RET (a returning level's deferrals first, `drain`).
static us_err_t step(us_vm_t *vm, const us_vm_handlers_t *h) {
    if (vm->draining) {
        return drain(vm, h);
    }
    if (!vm->in_op) {
        if (!vm->rows_done) { // the seen flags read before the op: a flag that differs holds a frame yield each
            vm->rows_done = true;
            uint32_t yields = 0;
            const us_err_t err = us_vm_seen_read(vm, vm->cur.pc, &yields);
            if (err != US_OK || yields > 0u) {
                if (err == US_OK) {
                    us_vm_wait_set(vm, US_VM_WAIT_UNTIL, grid_yields(vm, vm->now_us, yields), 0);
                }
                return err;
            }
        }
        if (vm->cur.pc >= vm->code_words) {
            us_vm_leave(vm);
            return US_OK;
        }
        us_err_t err = us_ops_decode(vm->code, vm->code_words, vm->cur.pc, &vm->op, &vm->next_pc);
        if (err != US_OK) {
            return err;
        }
        vm->in_op = true;
        vm->phase = 0;
        vm->op_start_us = vm->now_us;
        vm->op_unit = vm->cur.unit;
        vm->op_pc = vm->cur.pc;
    }
    us_err_t err = dispatch(vm, h);
    if (err != US_OK || vm->wait.kind != (uint8_t)US_VM_WAIT_NONE) {
        return err;
    }
    vm->in_op = false;
    if (h->done != NULL) {
        h->done(h->ctx, vm->op_unit, vm->op_pc, &vm->op, vm->op_start_us, vm->now_us);
    }
    if (!vm->ended) {
        vm->cur.pc = vm->next_pc;
        vm->rows_done = false;
    }
    return US_OK;
}

// Whether the step has spent its real-time budget (checked every BUDGET_EVERY ops).
static bool over_budget(const us_vm_handlers_t *h, uint32_t t0, uint32_t budget_us, uint32_t ops) {
    if (h->clock_us == NULL || ops == 0u || ops % BUDGET_EVERY != 0u) {
        return false;
    }
    return h->clock_us(h->ctx) - t0 >= budget_us;
}

us_err_t us_vm_run(us_vm_t *vm, const us_vm_handlers_t *h, uint32_t op_cap, uint32_t budget_us) {
    const uint64_t next = grid_time(vm, vm->vblank + 1u);
    const uint32_t t0 = h->clock_us != NULL ? h->clock_us(h->ctx) : 0u;
    uint32_t ops = 0;
    while (!vm->ended) {
        if (vm->wait.kind != (uint8_t)US_VM_WAIT_NONE && !wait_end(vm, h, next)) {
            return US_OK;
        }
        if (!vm->entered) { // the session's first unit, entered like a CALL's
            us_err_t err = us_vm_enter(vm, vm->root, US_VM_ENTER_ROOT);
            if (err != US_OK) {
                return err;
            }
            vm->entered = vm->wait.kind == (uint8_t)US_VM_WAIT_NONE;
            continue;
        }
        if (vm->rs.on) { // a load's call stack, its levels entered as their blocks arrive
            us_err_t err = us_vm_restore_step(vm);
            if (err != US_OK || !vm->rs.on) {
                return err; // restored: the step ends there, so play restores its own state before the op runs
            }
            continue;
        }
        if (ops >= op_cap || over_budget(h, t0, budget_us, ops)) {
            return US_OK; // INV-TIME-4: the step yields
        }
        ops++;
        us_err_t err = step(vm, h);
        if (err != US_OK) {
            return err;
        }
    }
    return US_OK;
}
