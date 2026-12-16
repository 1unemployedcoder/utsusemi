// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The call stack of units and the script arena (script.md section 2, ADR-0085, ADR-0018): the blocks of the units
// on the stack lie at the arena's two ends, each on the unit block's section alignment, each end a stack of its own
// (blocks [0, lo) at the start, [hi, size) at the end). A PRELOAD of a callee's block reads it on the end the running
// unit's block is not at (its far end), above the blocks that end holds and above those the level read ahead before
// (us_vm_prefetch_t, in the order read): a level's blocks read ahead are a stack of their own. A CALL enters its
// callee's block where it was read, dropping the level's blocks read after it (above it); those read before it stay
// under it, its end's bound moved past them, until the callee returns; a return drops what the level still holds, and
// a block whose level is gone (a tail or terminal call replaced or cleared it) is dropped. A dropped block whose read
// is out keeps its space until play's cancel of it lands. A CALL whose block no PRELOAD read waits for a stall's read
// into the slot at its far end (as the session's root and a restored level do). A push CALL keeps the caller's block
// and RET gives the callee's space back (each end LIFO, as the levels are); a tail CALL gives the caller's block back
// from its end as the callee's enters the other, so a chain of tail calls alternates ends; a terminal CALL clears the
// call stack and leaves the cleared levels' blocks where they are, below the ends' bounds, until the session ends. A
// tail or terminal CALL records what its continuation would run (its seen reads and releases, us_vm_defer_t) and the
// level's return runs it first. A unit block is formats.toml [unit.block]: its header, then its code, its sites and the
// text and tables of other modules, each section aligned.

#include <stddef.h>

#include "base/us_assert.h"
#include "vm/vm_int.h"

// The section alignment of a unit block, the arena's granule of blocks.
#define ALIGN US_FORMATS_UNIT_BLOCK_SECTION_ALIGN_BYTES

// `v` rounded up to the section alignment (`v` below 4 GiB less the alignment: a block's length).
static uint32_t align_up(uint32_t v) {
    return (v + (ALIGN - 1u)) & ~(ALIGN - 1u);
}

// The directory's entry of unit `unit` (below unit_count).
static void unit_entry(const us_vm_t *vm, uint32_t unit, us_script_unit_t *out) {
    us_script_unit_read(vm->units + (size_t)unit * sizeof(us_script_unit_t), out);
}

// The bytes of the block at arena offset `at`.
static const uint8_t *block_at(const us_vm_t *vm, uint32_t at) {
    return (const uint8_t *)vm->arena.ptr + at;
}

// The first of `count` records of `size` bytes at `table`, sorted by the u32 they start with, whose u32 is above
// `pc` (`count` when none is).
static uint32_t first_after(const uint8_t *table, uint32_t count, size_t size, uint32_t pc) {
    uint32_t lo = 0;
    uint32_t hi = count;
    while (lo < hi) {
        const uint32_t mid = lo + (hi - lo) / 2u;
        if (us_le32(table + (size_t)mid * size) <= pc) {
            lo = mid + 1u;
        } else {
            hi = mid;
        }
    }
    return lo;
}

// Where a block's sections the VM reads start: its site table and its seen rows ([unit.block] order).
typedef struct layout_t {
    us_unit_block_t h;
    uint32_t sites;
    uint32_t seen;
} layout_t;

// The layout of the block at arena offset `at`, or US_E_VM_BAD_HEADER when its header, code, sites and seen rows do
// not fit its `bytes` (the directory's block_bytes).
static us_err_t block_layout(const us_vm_t *vm, uint32_t at, uint32_t bytes, layout_t *l) {
    if (bytes < sizeof(us_unit_block_t)) {
        return US_E_VM_BAD_HEADER;
    }
    us_unit_block_read(block_at(vm, at), &l->h);
    const uint64_t a = ALIGN - 1u;
    const uint64_t code_end = (uint64_t)align_up(sizeof(us_unit_block_t)) + (uint64_t)l->h.code_words * 4u;
    const uint64_t site_at = (code_end + a) & ~a;
    const uint64_t site_end = site_at + (uint64_t)l->h.site_count * sizeof(us_unit_site_t);
    const uint64_t seen_at = (site_end + a) & ~a;
    const uint64_t seen_end = seen_at + (uint64_t)l->h.seen * sizeof(us_unit_seen_t);
    if (code_end > bytes || (l->h.site_count > 0u && site_end > bytes) || (l->h.seen > 0u && seen_end > bytes)) {
        return US_E_VM_BAD_HEADER;
    }
    l->sites = (uint32_t)site_at;
    l->seen = (uint32_t)seen_at;
    return US_OK;
}

// The record of file `file` (below file_count) of the directory.
static void file_entry(const us_vm_t *vm, uint32_t file, us_script_file_t *out) {
    us_script_file_read(vm->files + (size_t)file * sizeof(us_script_file_t), out);
}

// Makes the frame `cur` the running unit: its code section and its seen rows from its block (entered, so its layout
// was checked), its file's first seen bit.
static void load_code(us_vm_t *vm) {
    us_script_unit_t u;
    unit_entry(vm, vm->cur.unit, &u);
    layout_t l;
    const us_err_t err = block_layout(vm, vm->cur.block, u.block_bytes, &l);
    US_ASSERT(err == US_OK);
    const uint32_t *words = vm->arena.ptr;
    vm->code = words + (vm->cur.block + align_up(sizeof(us_unit_block_t))) / 4u;
    vm->code_words = l.h.code_words;
    vm->seen_rows = block_at(vm, vm->cur.block) + l.seen;
    vm->seen_count = l.h.seen;
    vm->seen_first = 0;
    if (u.file < vm->file_count) {
        us_script_file_t f;
        file_entry(vm, u.file, &f);
        vm->seen_first = f.seen_first;
    }
    vm->rows_done = false;
}

// Whether the block at arena offset `at` lies at the arena's end (else at its start).
static bool at_end(const us_vm_t *vm, uint32_t at) {
    return at >= vm->hi;
}

// A dropped block whose read is still landing takes its space too (vm_int.h).
void us_vm_free_span(const us_vm_t *vm, bool slot, uint32_t *lo, uint32_t *hi) {
    *lo = vm->lo;
    *hi = vm->hi;
    for (uint32_t i = 0; i < vm->pf_count; i++) {
        const us_vm_prefetch_t *e = &vm->pf[i];
        if (e->end == 0u && e->at >= vm->lo && e->at + e->room > *lo) {
            *lo = e->at + e->room;
        } else if (e->end != 0u && e->at + e->room <= vm->hi && e->at < *hi) {
            *hi = e->at;
        }
    }
    const us_vm_slot_t *s = &vm->slot;
    if (slot && (s->state == US_VM_SLOT_LOADING || s->state == US_VM_SLOT_READY)) {
        const uint32_t room = align_up(us_vm_block_bytes(vm, s->unit));
        if (s->end == 0u && s->at + room > *lo) {
            *lo = s->at + room;
        } else if (s->end != 0u && s->at < *hi) {
            *hi = s->at;
        }
    }
    *hi = *hi < *lo ? *lo : *hi;
}

// No unit runs while a session starts or a restore goes on: their levels go to the start bottom-up (vm_int.h).
bool us_vm_far_start(const us_vm_t *vm) {
    return vm->rs.on || vm->code == NULL || at_end(vm, vm->cur.block);
}

// Where the slot goes for a block of `room` bytes (aligned): at the end the running unit's block is not at (a tail
// call gives that one back as the callee enters), above the blocks the level read ahead there. UINT32_MAX when the
// free space cannot hold it.
static uint32_t slot_at(const us_vm_t *vm, uint32_t room) {
    uint32_t lo = 0;
    uint32_t hi = 0;
    us_vm_free_span(vm, false, &lo, &hi);
    if (room > hi - lo) {
        return UINT32_MAX;
    }
    return us_vm_far_start(vm) ? lo : hi - room;
}

// Whether the slot holds unit `unit`'s block, read, where the slot goes (a block the free space cannot hold is
// never there).
static bool slot_ready(const us_vm_t *vm, uint32_t unit) {
    const uint32_t at = slot_at(vm, align_up(us_vm_block_bytes(vm, unit)));
    return vm->slot.state == US_VM_SLOT_READY && vm->slot.unit == unit && at != UINT32_MAX && vm->slot.at == at;
}

// Takes the block of `room` bytes at `at` onto the arena's end (`end`) or start: the end's bound moves past it, over
// the blocks read ahead under it.
static void block_push(us_vm_t *vm, uint32_t at, uint32_t room, bool end) {
    if (end) {
        vm->hi = at;
    } else {
        vm->lo = at + room;
    }
}

// Gives frame `f`'s block back from its end of the arena (it is that end's last).
static void block_pop(us_vm_t *vm, const us_vm_frame_t *f) {
    if (at_end(vm, f->block)) {
        vm->hi = f->block + align_up(us_vm_block_bytes(vm, f->unit));
    } else {
        vm->lo = f->block;
    }
}

// ---- the deferrals of tail and terminal calls -------------------------------------------------------------------

// The rows of word `pc` of the running unit as registry bits, recorded as deferral reads in *rec (from index *n on, at
// most `max`). Errors: US_E_VM_STACK for more than the table holds.
static us_err_t defer_rows(const us_vm_t *vm, uint32_t pc, us_vm_defer_t *rec, uint32_t *n, uint32_t max) {
    const size_t size = sizeof(us_unit_seen_t);
    for (uint32_t k = pc == 0u ? 0u : first_after(vm->seen_rows, vm->seen_count, size, pc - 1u); k < vm->seen_count;
         k++) {
        us_unit_seen_t row;
        us_unit_seen_read(vm->seen_rows + (size_t)k * size, &row);
        if (row.pc != pc) {
            break;
        }
        if (*n >= max) {
            return US_E_VM_STACK;
        }
        rec[(*n)++] = (us_vm_defer_t){.unit = vm->cur.unit, .pc = pc, .bit = vm->seen_first + row.bit};
    }
    return US_OK;
}

// Records the continuation of the running unit's CALL whose next word is `pc` (its mode `mode`, tail or terminal) the
// way the VM would run it: the rows of each word it passes, its JUMPs followed, its releases, up to the RET or the
// code's end (tail) or the END (terminal); the records go onto the deferrals, the last to run first. Errors:
// US_E_VM_BAD_OP for a continuation that holds another op or ends otherwise than its mode says (the converter checks
// every CALL's mode against its code: the package is broken), US_E_VM_STACK for more than limits.deferred.
static us_err_t defer_continuation(us_vm_t *vm, uint32_t pc, uint32_t mode) {
    us_vm_defer_t rec[US_LIMIT_DEFERRED];
    const uint32_t max = US_LIMIT_DEFERRED - vm->defers;
    uint32_t n = 0;
    uint32_t hops = 0;
    for (;;) {
        us_err_t err = defer_rows(vm, pc, rec, &n, max);
        if (err != US_OK) {
            return err;
        }
        if (pc >= vm->code_words) {
            if (mode != US_CALL_MODE_TAIL) {
                return US_E_VM_BAD_OP; // the code's end returns, a terminal call's continuation ends the session
            }
            break;
        }
        us_op_t op;
        uint32_t next = 0;
        err = us_ops_decode(vm->code, vm->code_words, pc, &op, &next);
        if (err != US_OK) {
            return err;
        }
        if (op.code == US_OP_JUMP && hops++ < vm->code_words) {
            pc = (uint32_t)((int64_t)next + op.u.jump.target);
        } else if (op.code == US_OP_PRELOAD && op.u.preload.flags == US_PRELOAD_FLAGS_RELEASE) {
            if (n >= max) {
                return US_E_VM_STACK;
            }
            rec[n++] = (us_vm_defer_t){.unit = vm->cur.unit,
                                       .pc = pc,
                                       .bit = US_VM_DEFER_RELEASE,
                                       .asset = op.u.preload.asset,
                                       .deadline = op.u.preload.deadline};
            pc = next;
        } else if ((op.code == US_OP_RET && mode == US_CALL_MODE_TAIL) ||
                   (op.code == US_OP_END && mode == US_CALL_MODE_TERMINAL)) {
            break;
        } else {
            return US_E_VM_BAD_OP;
        }
    }
    for (uint32_t i = 0; i < n; i++) {
        vm->defer[vm->defers + i] = rec[n - 1u - i]; // the first to run on top
    }
    vm->defers += n;
    return US_OK;
}

// Whether unit `unit`'s block (`room` bytes in the arena) can be entered now: read ahead by the running level (its
// entry `k`) and read, or read into the slot where it goes; else the read it waits for is out, or wanted in the slot
// at its far end (a stall's).
static bool entry_ready(us_vm_t *vm, uint32_t unit, uint32_t room, int32_t k) {
    if (k >= 0) {
        return vm->pf[k].state == US_VM_PF_READY; // else its read lands first
    }
    if (slot_ready(vm, unit)) {
        return true;
    }
    us_vm_slot_t *s = &vm->slot;
    if (s->state != US_VM_SLOT_LOADING) { // a load in flight keeps the slot until it is read
        *s = (us_vm_slot_t){
            .unit = unit, .at = slot_at(vm, room), .state = US_VM_SLOT_WANTED, .end = us_vm_far_start(vm) ? 0u : 1u};
    }
    return false;
}

bool us_vm_slot_pending(const us_vm_t *vm, uint32_t unit) {
    if (vm->code != NULL && !vm->rs.on) { // a CALL whose block the level is reading ahead waits for it
        const int32_t k = us_vm_pf_find(vm, vm->cur.serial, unit);
        if (k >= 0 && vm->pf[k].state == US_VM_PF_LOADING) {
            return true;
        }
    }
    return vm->slot.state == US_VM_SLOT_LOADING || (vm->slot.state == US_VM_SLOT_WANTED && vm->slot.unit == unit);
}

us_err_t us_vm_enter(us_vm_t *vm, uint32_t unit, int32_t mode) {
    if (unit >= vm->unit_count) {
        return US_E_VM_UNIT;
    }
    if (mode == (int32_t)US_CALL_MODE_PUSH && vm->depth >= US_LIMIT_CALL_DEPTH) {
        return US_E_VM_STACK;
    }
    us_vm_slot_t *s = &vm->slot;
    us_script_unit_t u;
    unit_entry(vm, unit, &u);
    uint32_t room = align_up(u.block_bytes);
    const int32_t k = mode != US_VM_ENTER_ROOT && vm->code != NULL ? us_vm_pf_find(vm, vm->cur.serial, unit) : -1;
    if (!entry_ready(vm, unit, room, k)) {
        us_vm_wait_set(vm, US_VM_WAIT_BLOCK, 0, unit); // a residency stall (play holds the clocks)
        return US_OK;
    }
    const uint32_t at = k >= 0 ? vm->pf[k].at : s->at;
    const bool end = k >= 0 ? vm->pf[k].end != 0u : s->end != 0u;
    room = k >= 0 ? vm->pf[k].room : room;
    layout_t l;
    us_err_t err = block_layout(vm, at, u.block_bytes, &l);
    const bool tail = mode == (int32_t)US_CALL_MODE_TAIL;
    const bool terminal = mode == (int32_t)US_CALL_MODE_TERMINAL;
    if (err == US_OK && (tail || terminal)) {
        if (terminal) {
            vm->defers = 0; // the cleared levels never resume: their deferrals are dropped
        }
        err = defer_continuation(vm, vm->next_pc, (uint32_t)mode);
    }
    if (err != US_OK) {
        return err;
    }
    if (k >= 0) {
        us_vm_pf_take(vm, (uint32_t)k);
    }
    uint32_t defer = vm->defers; // a new level's deferrals start above the ones pending (a root's: none)
    if (mode == (int32_t)US_CALL_MODE_PUSH) {
        vm->stack[vm->depth] = (us_vm_frame_t){.unit = vm->cur.unit,
                                               .pc = vm->next_pc,
                                               .block = vm->cur.block,
                                               .defer = vm->cur.defer,
                                               .serial = vm->cur.serial};
        vm->depth++;
    } else if (tail) {
        block_pop(vm, &vm->cur); // the caller's frame is replaced: its level, and the deferrals below it, stay
        defer = vm->cur.defer;
    } else if (terminal) {
        vm->depth = 0; // the callee runs as the session's root; the cleared blocks stay below the ends' bounds
        defer = 0;
    }
    const uint32_t caller = vm->code != NULL ? vm->cur.serial : 0u;
    block_push(vm, at, room, end);
    vm->serials++;
    vm->cur = (us_vm_frame_t){.unit = unit, .pc = 0, .block = at, .defer = defer, .serial = vm->serials};
    us_vm_pf_hand_over(vm, caller, unit, vm->serials, end); // what the caller read for this level
    vm->next_pc = 0;
    if (k < 0) {
        s->state = US_VM_SLOT_NONE;
    }
    load_code(vm);
    us_vm_pf_drop_owned(vm, 0); // a replaced or cleared level's blocks read ahead: no level of it will enter them
    return US_OK;
}

// The running level's return once its deferrals have run: back to its return point, or the session ends.
static void leave_now(us_vm_t *vm) {
    if (vm->slot.state == US_VM_SLOT_READY) {
        vm->slot.state = US_VM_SLOT_NONE; // read where the returning unit placed it: not where the slot goes now
    }
    us_vm_pf_drop_owned(vm, vm->cur.serial); // what the level read ahead and did not enter
    block_pop(vm, &vm->cur);
    if (vm->depth == 0u) {
        vm->ended = true;
        vm->code = NULL;
        vm->code_words = 0;
        us_vm_prefetch_reset(vm);
        return;
    }
    vm->depth--;
    vm->cur = vm->stack[vm->depth];
    vm->next_pc = vm->cur.pc;
    load_code(vm);
}

void us_vm_leave(us_vm_t *vm) {
    if (vm->defers > vm->cur.defer) {
        vm->draining = true; // its tail calls' deferrals run first (us_vm_drain_step)
        return;
    }
    leave_now(vm);
}

us_err_t us_vm_drain_step(us_vm_t *vm, uint32_t *yields) {
    *yields = 0;
    if (vm->defers == vm->cur.defer) {
        vm->draining = false;
        leave_now(vm);
        return US_OK;
    }
    const us_vm_defer_t *d = &vm->defer[vm->defers - 1u];
    if (d->bit != US_VM_DEFER_RELEASE) {
        vm->defers--;
        return vm->seen != NULL ? us_vm_seen_bit(vm, d->bit, yields) : US_OK;
    }
    vm->op = (us_op_t){.code = US_OP_PRELOAD};
    vm->op.u.preload.asset = d->asset;
    vm->op.u.preload.deadline = d->deadline;
    vm->op.u.preload.flags = US_PRELOAD_FLAGS_RELEASE;
    vm->op_unit = d->unit;
    vm->op_pc = d->pc;
    return US_OK; // the caller runs it as an op and then drops it (vm.c)
}

bool us_vm_stalled(const us_vm_t *vm) {
    return vm->wait.kind == (uint8_t)US_VM_WAIT_BLOCK;
}

bool us_vm_block_wanted(const us_vm_t *vm, uint32_t *unit) {
    if (vm->slot.state != US_VM_SLOT_WANTED) {
        return false;
    }
    *unit = vm->slot.unit;
    return true;
}

us_err_t us_vm_block_slot(us_vm_t *vm, uint32_t unit, us_dma_buf_t *dst) {
    // a slot inside the arena's device buffer stays one: it starts and ends on whole DMA granules (C-MEM-2)
    _Static_assert(ALIGN % US_DMA_ALIGN == 0u, "a unit block section is not a whole number of DMA granules");
    *dst = (us_dma_buf_t){.ptr = NULL, .bytes = 0};
    if (unit >= vm->unit_count) {
        return US_E_VM_UNIT;
    }
    if (vm->slot.state == US_VM_SLOT_LOADING) {
        return US_OK; // a load still reads into the slot: claim it again once it is read
    }
    if (slot_ready(vm, unit)) {
        return US_OK; // the slot holds the block, read, where it goes: nothing to read again (ruling LR-97)
    }
    us_script_unit_t u;
    unit_entry(vm, unit, &u);
    if (u.block_bytes < sizeof(us_unit_block_t)) {
        return US_E_VM_BAD_HEADER;
    }
    const uint32_t room = align_up(u.block_bytes);
    const uint32_t at = room >= u.block_bytes ? slot_at(vm, room) : UINT32_MAX;
    if (at == UINT32_MAX && room >= u.block_bytes && us_vm_pf_landing(vm)) {
        return US_OK; // a dropped block's read still takes the room: claim again once its cancel has landed
    }
    if (at == UINT32_MAX) {
        return US_E_MEM_BUDGET;
    }
    if (us_vm_pf_overlap(vm, at, room)) {
        return US_OK; // a dropped block's read still lands there: claim again once its cancel has landed
    }
    vm->slot =
        (us_vm_slot_t){.unit = unit, .at = at, .state = US_VM_SLOT_LOADING, .end = us_vm_far_start(vm) ? 0u : 1u};
    *dst = (us_dma_buf_t){.ptr = (uint8_t *)vm->arena.ptr + at, .bytes = room};
    return US_OK;
}

void us_vm_block_ready(us_vm_t *vm, uint32_t unit) {
    US_ASSERT(vm->slot.state == US_VM_SLOT_LOADING && vm->slot.unit == unit);
    vm->slot.state = US_VM_SLOT_READY;
}

uint32_t us_vm_unit(const us_vm_t *vm) {
    return vm->cur.unit;
}

const uint8_t *us_vm_block(const us_vm_t *vm, uint32_t *bytes) {
    if (vm->code == NULL) {
        *bytes = 0;
        return NULL;
    }
    us_script_unit_t u;
    unit_entry(vm, vm->cur.unit, &u);
    *bytes = u.block_bytes;
    return block_at(vm, vm->cur.block);
}

uint32_t us_vm_align(uint32_t v) {
    return align_up(v);
}

uint32_t us_vm_block_bytes(const us_vm_t *vm, uint32_t unit) {
    us_script_unit_t u;
    unit_entry(vm, unit, &u);
    return u.block_bytes;
}

// The site at or nearest before word `pc` in the block of unit `unit` at arena offset `at` (entered, so checked).
static bool site_before(const us_vm_t *vm, uint32_t unit, uint32_t at, uint32_t pc, us_unit_site_t *site) {
    us_script_unit_t u;
    unit_entry(vm, unit, &u);
    layout_t l;
    if (block_layout(vm, at, u.block_bytes, &l) != US_OK) {
        return false; // entered, so checked: cannot happen
    }
    const uint8_t *table = block_at(vm, at) + l.sites;
    const uint32_t k = first_after(table, l.h.site_count, sizeof(us_unit_site_t), pc);
    if (k == 0u) {
        return false;
    }
    us_unit_site_read(table + (size_t)(k - 1u) * sizeof(us_unit_site_t), site);
    return true;
}

const uint32_t *us_vm_level_code(const us_vm_t *vm, uint32_t level, uint32_t *words, uint32_t *pc) {
    *words = 0;
    *pc = 0;
    if (vm->code == NULL || level > vm->depth) {
        return NULL;
    }
    const us_vm_frame_t *f = level < vm->depth ? &vm->stack[level] : &vm->cur;
    us_unit_block_t h;
    us_unit_block_read(block_at(vm, f->block), &h);
    *words = h.code_words;
    *pc = level < vm->depth ? f->pc : (vm->in_op ? vm->op_pc : vm->cur.pc);
    const uint32_t *all = vm->arena.ptr;
    return all + (f->block + align_up(sizeof(us_unit_block_t))) / 4u;
}

uint32_t us_vm_depth(const us_vm_t *vm) {
    return vm->depth;
}

const uint8_t *us_vm_level_block(const us_vm_t *vm, uint32_t level, uint32_t *bytes) {
    *bytes = 0;
    if (vm->code == NULL || level > vm->depth) {
        return NULL;
    }
    const us_vm_frame_t *f = level < vm->depth ? &vm->stack[level] : &vm->cur;
    us_script_unit_t u;
    unit_entry(vm, f->unit, &u);
    *bytes = u.block_bytes;
    return block_at(vm, f->block);
}

bool us_vm_site(const us_vm_t *vm, us_unit_site_t *site) {
    if (vm->code == NULL) {
        return false;
    }
    return site_before(vm, vm->cur.unit, vm->cur.block, vm->in_op ? vm->op_pc : vm->cur.pc, site);
}

// The site table is sorted by word, so it is searched whole for a source offset.
bool us_vm_site_word(const us_vm_t *vm, uint32_t at, uint32_t bytes, uint32_t src, uint32_t *pc) {
    layout_t l;
    if (block_layout(vm, at, bytes, &l) != US_OK) {
        return false;
    }
    const uint8_t *table = block_at(vm, at) + l.sites;
    for (uint32_t i = 0; i < l.h.site_count; i++) {
        us_unit_site_t site;
        us_unit_site_read(table + (size_t)i * sizeof(us_unit_site_t), &site);
        if (site.src == src) {
            *pc = site.pc;
            return true;
        }
    }
    return false;
}

bool us_vm_op_at(const us_vm_t *vm, uint32_t at, uint32_t bytes, uint32_t pc, us_op_t *op, uint32_t *next) {
    layout_t l;
    if (block_layout(vm, at, bytes, &l) != US_OK) {
        return false;
    }
    const uint32_t *words = vm->arena.ptr;
    const uint32_t *code = words + (at + align_up(sizeof(us_unit_block_t))) / 4u;
    return us_ops_decode(code, l.h.code_words, pc, op, next) == US_OK;
}

void us_vm_site_key_of(const us_vm_t *vm, uint32_t unit, uint32_t src, uint32_t kind, us_key_site_t *out) {
    *out = (us_key_site_t){.kind = (uint8_t)kind};
    us_script_unit_t u;
    unit_entry(vm, unit, &u);
    if (u.file >= vm->file_count) {
        return;
    }
    us_script_file_t f;
    file_entry(vm, u.file, &f);
    out->file = f.name_hash;
    for (uint32_t i = 0; i < 8u; i++) {
        out->revision[i] = f.revision[i];
    }
    out->src = src;
}

bool us_vm_site_key(const us_vm_t *vm, uint32_t kind, us_key_site_t *out) {
    us_unit_site_t site;
    const uint32_t pc = vm->in_op ? vm->op_pc : vm->cur.pc;
    if (vm->code == NULL || !us_vm_site(vm, &site) || site.pc != pc) {
        *out = (us_key_site_t){.kind = (uint8_t)kind};
        return false;
    }
    us_vm_site_key_of(vm, vm->cur.unit, site.src, kind, out);
    return out->file != 0u || out->src != 0u;
}

bool us_vm_return_site(const us_vm_t *vm, uint32_t level, us_key_site_t *out) {
    const us_vm_frame_t *f = &vm->stack[level];
    us_script_unit_t u;
    unit_entry(vm, f->unit, &u);
    us_unit_site_t site;
    us_op_t op;
    uint32_t next = 0;
    // the CALL is the op that ends at the return point: the nearest site before it, if it is that CALL
    if (f->pc == 0u || !site_before(vm, f->unit, f->block, f->pc - 1u, &site) ||
        !us_vm_op_at(vm, f->block, u.block_bytes, site.pc, &op, &next) || op.code != US_OP_CALL || next != f->pc) {
        return false;
    }
    us_vm_site_key_of(vm, f->unit, site.src, US_VM_SITE_RETURN, out);
    return true;
}

bool us_vm_key_known(const us_vm_t *vm, const us_key_site_t *key) {
    uint32_t unit = 0;
    return us_vm_unit_of_file(vm, key, &unit);
}

bool us_vm_unit_of_file(const us_vm_t *vm, const us_key_site_t *key, uint32_t *unit) {
    uint32_t lo = 0; // the file table is sorted by name hash
    uint32_t hi = vm->file_count;
    while (lo < hi) {
        const uint32_t mid = lo + (hi - lo) / 2u;
        us_script_file_t f;
        file_entry(vm, mid, &f);
        if (f.name_hash < key->file) {
            lo = mid + 1u;
        } else {
            hi = mid;
        }
    }
    if (lo == vm->file_count) {
        return false;
    }
    us_script_file_t f;
    file_entry(vm, lo, &f);
    for (uint32_t i = 0; i < 8u; i++) {
        if (f.revision[i] != key->revision[i]) {
            return false; // another revision of the file: never mapped (ADR-0017)
        }
    }
    *unit = f.unit;
    return f.name_hash == key->file && f.unit < vm->unit_count;
}

// ---- the seen reads (script.md section 5, ADR-0075) --------------------------------------------------------------

static bool seen_bit(const us_vm_t *vm, uint32_t bit) {
    return ((vm->seen[bit / 32u] >> (bit % 32u)) & 1u) != 0u;
}

us_err_t us_vm_seen_bit(us_vm_t *vm, uint64_t bit, uint32_t *yields) {
    if (bit >= vm->seen_bits) {
        return US_E_VM_BAD_HEADER; // a row beyond the registry the script header sizes
    }
    if ((uint32_t)bit == vm->seen_now) {
        return US_OK; // a second read of the one read last is none
    }
    if (vm->seen_now != UINT32_MAX && !seen_bit(vm, vm->seen_now)) { // the one before is marked seen (the
        vm->seen[vm->seen_now / 32u] |= 1u << (vm->seen_now % 32u);  // original marks a command after it runs)
        vm->system_changed = true;                                   // the system save's (LR-52)
    }
    const bool flag = seen_bit(vm, (uint32_t)bit);
    *yields += flag != vm->seen_last ? 1u : 0u;
    vm->seen_last = flag;
    vm->seen_now = (uint32_t)bit;
    return US_OK;
}

us_err_t us_vm_seen_read(us_vm_t *vm, uint32_t pc, uint32_t *yields) {
    *yields = 0;
    if (vm->seen == NULL || vm->code == NULL) {
        return US_OK;
    }
    const size_t size = sizeof(us_unit_seen_t);
    uint32_t k = first_after(vm->seen_rows, vm->seen_count, size, pc - 1u);
    for (k = pc == 0u ? 0u : k; k < vm->seen_count; k++) {
        us_unit_seen_t row;
        us_unit_seen_read(vm->seen_rows + (size_t)k * size, &row);
        if (row.pc != pc) {
            break;
        }
        const us_err_t err = us_vm_seen_bit(vm, (uint64_t)vm->seen_first + row.bit, yields);
        if (err != US_OK) {
            return err;
        }
    }
    return US_OK;
}

// After a restore, the resume op's rows count as read: the flag read last is its last row's registry bit.
static void seen_resumed(us_vm_t *vm) {
    vm->rows_done = true;
    vm->seen_now = UINT32_MAX;
    vm->seen_last = false;
    if (vm->seen == NULL) {
        return;
    }
    const size_t size = sizeof(us_unit_seen_t);
    for (uint32_t k = 0; k < vm->seen_count; k++) {
        us_unit_seen_t row;
        us_unit_seen_read(vm->seen_rows + (size_t)k * size, &row);
        const uint64_t bit = (uint64_t)vm->seen_first + row.bit;
        if (row.pc == vm->cur.pc && bit < vm->seen_bits) {
            vm->seen_now = (uint32_t)bit;
            vm->seen_last = seen_bit(vm, (uint32_t)bit);
        }
    }
}

// ---- a load's restore of the call stack ---------------------------------------------------------------------------

us_err_t us_vm_restore_step(us_vm_t *vm) {
    us_vm_restore_t *rs = &vm->rs;
    const uint32_t unit = rs->unit[rs->next];
    us_vm_slot_t *s = &vm->slot;
    const bool resident = rs->next < rs->ready; // a load's prepare read it where it goes (vm_prepare.c)
    if (!resident && !slot_ready(vm, unit)) {   // its block is read into the slot above the levels entered so far
        if (s->state != US_VM_SLOT_LOADING) {
            *s = (us_vm_slot_t){.unit = unit, .at = vm->lo, .state = US_VM_SLOT_WANTED, .end = 0};
        }
        us_vm_wait_set(vm, US_VM_WAIT_BLOCK, 0, unit);
        return US_OK;
    }
    us_script_unit_t u;
    unit_entry(vm, unit, &u);
    uint32_t pc = 0;
    us_op_t op;
    uint32_t next = 0;
    const bool last = rs->next + 1u == rs->levels;
    // where the prepare read it, or the slot's place (the start, past a dropped block's read still landing there)
    const uint32_t at = resident ? vm->lo : s->at;
    if (!us_vm_site_word(vm, at, u.block_bytes, rs->src[rs->next], &pc)) {
        return US_E_SAVE_REVISION; // a site this build's unit lacks
    }
    // a return point is a CALL; the level above runs its callee or a unit the callee tail-called (ADR-0018)
    if (!last && (!us_vm_op_at(vm, at, u.block_bytes, pc, &op, &next) || op.code != US_OP_CALL)) {
        return US_E_SAVE_REVISION;
    }
    vm->serials++;
    const us_vm_frame_t f = {.unit = unit, .pc = last ? pc : next, .block = at, .defer = 0, .serial = vm->serials};
    vm->lo = at + align_up(u.block_bytes);
    if (!resident) {
        s->state = US_VM_SLOT_NONE;
    }
    rs->next++;
    if (!last) {
        vm->stack[vm->depth++] = f;
        return US_OK;
    }
    rs->on = false;
    vm->cur = f;
    vm->next_pc = f.pc;
    load_code(vm);
    seen_resumed(vm);
    return US_OK;
}
