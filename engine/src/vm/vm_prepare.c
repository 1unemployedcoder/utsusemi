// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// A load's prepare (system.md section 1, ruling LR-35; script.md section 8): before any section of a game record is
// applied, the call stack its position names is read into the script arena over the running session's blocks, whose
// frames, variables and clock stay as they are, so that every key of the record can be looked up in the blocks the
// restored session will run (INV-SYS-8). A record that fails is refused and the running session's blocks are read
// back where they were, so it runs on as if no load had been tried; one that passes leaves its blocks for the restore,
// which enters them without reading them again (us_vm_restore_step). The VM names each block and where it goes; play
// reads it through the loader, one at a time, with the clocks held. A loaded backlog's entries are found again later,
// when the backlog view opens, in blocks read into the free space between the arena's ends (play_backlog.c); the
// lookups in the arena they need are here too.

#include "base/us_assert.h"
#include "vm/vm_int.h"

// Adds unit `unit`'s block at arena offset `at` to the prepare's reads.
static void add(us_vm_prepare_t *pr, uint32_t unit, uint32_t at) {
    US_ASSERT(pr->count < US_LIMIT_CALL_DEPTH + 2u);
    pr->unit[pr->count] = unit;
    pr->at[pr->count] = at;
    pr->count++;
}

us_err_t us_vm_prepare(us_vm_t *vm, us_serial_t *r) {
    us_vm_prepare_t *pr = &vm->pr;
    US_ASSERT(pr->state == US_VM_PREP_NONE || pr->state == US_VM_PREP_HELD);
    us_vm_restore_t rs;
    const us_err_t err = us_vm_position_levels(vm, r, &rs);
    if (err != US_OK) {
        return err;
    }
    us_vm_prepare_t next = {.rs = rs, .slot = vm->slot, .state = US_VM_PREP_READING};
    uint32_t at = 0;
    for (uint32_t level = 0; level < rs.levels; level++) {
        const uint32_t bytes = us_vm_block_bytes(vm, rs.unit[level]);
        const uint32_t room = us_vm_align(bytes);
        if (bytes < sizeof(us_unit_block_t) || room < bytes || room > vm->arena.bytes - at) {
            return US_E_SAVE_REVISION; // a stack this package's script arena cannot hold: another build's
        }
        add(&next, rs.unit[level], at);
        at += room;
    }
    // the loader writes into the slot, or into a block read ahead, until it lands
    next.wait = vm->slot.state == US_VM_SLOT_LOADING || us_vm_prefetch_busy(vm) ? 1u : 0u;
    if (vm->slot.state == US_VM_SLOT_WANTED) {
        vm->slot.state = US_VM_SLOT_NONE; // wanted again if the record is refused; until then no read of it goes out
    }
    *pr = next;
    return US_OK;
}

bool us_vm_prepare_next(us_vm_t *vm, uint32_t *unit, us_dma_buf_t *dst) {
    us_vm_prepare_t *pr = &vm->pr;
    if (pr->wait != 0u && vm->slot.state != US_VM_SLOT_LOADING && !us_vm_prefetch_busy(vm)) {
        pr->wait = 0; // the running session's loads have landed: they are read back with the session's blocks
        pr->slot = vm->slot;
    }
    const bool reads = pr->state == US_VM_PREP_READING || pr->state == US_VM_PREP_BACK;
    if (!reads || pr->wait != 0u || pr->landed == pr->count) {
        return false;
    }
    *unit = pr->unit[pr->landed];
    const uint32_t at = pr->at[pr->landed];
    *dst = (us_dma_buf_t){.ptr = (uint8_t *)vm->arena.ptr + at, .bytes = us_vm_align(us_vm_block_bytes(vm, *unit))};
    return true;
}

// Each level's site in the record's blocks just read: its op's, a return point's CALL (whose callee, or a unit the
// callee tail-called, runs the next level: ADR-0018).
static us_err_t sites(const us_vm_t *vm) {
    const us_vm_prepare_t *pr = &vm->pr;
    for (uint32_t level = 0; level < pr->rs.levels; level++) {
        const uint32_t bytes = us_vm_block_bytes(vm, pr->unit[level]);
        uint32_t pc = 0;
        uint32_t next = 0;
        us_op_t op;
        if (!us_vm_site_word(vm, pr->at[level], bytes, pr->rs.src[level], &pc)) {
            return US_E_SAVE_REVISION; // a site this build's unit lacks
        }
        const bool last = level + 1u == pr->rs.levels;
        if (!last && (!us_vm_op_at(vm, pr->at[level], bytes, pc, &op, &next) || op.code != US_OP_CALL)) {
            return US_E_SAVE_REVISION; // a return point that is no CALL
        }
    }
    return US_OK;
}

void us_vm_prepare_landed(us_vm_t *vm) {
    us_vm_prepare_t *pr = &vm->pr;
    US_ASSERT((pr->state == US_VM_PREP_READING || pr->state == US_VM_PREP_BACK) && pr->landed < pr->count);
    pr->landed++;
    if (pr->landed < pr->count) {
        return;
    }
    if (pr->state == US_VM_PREP_READING) {
        pr->err = sites(vm);
        pr->state = US_VM_PREP_HELD;
        return;
    }
    vm->slot = pr->slot; // the session as it was: its slot's block read back, or wanted again
    pr->state = US_VM_PREP_NONE;
}

us_vm_prep_state_t us_vm_prepare_state(const us_vm_t *vm) {
    return (us_vm_prep_state_t)vm->pr.state;
}

us_err_t us_vm_prepared(const us_vm_t *vm) {
    US_ASSERT(vm->pr.state == US_VM_PREP_HELD);
    return vm->pr.err;
}

uint32_t us_vm_prepared_levels(const us_vm_t *vm) {
    return vm->pr.state == US_VM_PREP_HELD ? vm->pr.rs.levels : 0u;
}

const uint8_t *us_vm_prepared_block(const us_vm_t *vm, uint32_t level, uint32_t *bytes) {
    *bytes = 0;
    if (level >= us_vm_prepared_levels(vm)) {
        return NULL;
    }
    *bytes = us_vm_block_bytes(vm, vm->pr.unit[level]);
    return (const uint8_t *)vm->arena.ptr + vm->pr.at[level];
}

bool us_vm_prepared_find(const us_vm_t *vm, const us_key_site_t *key, us_op_t *op, bool *on_stack) {
    *on_stack = false;
    uint32_t unit = 0;
    if (!us_vm_unit_of_file(vm, key, &unit)) {
        return false;
    }
    for (uint32_t level = 0; level < us_vm_prepared_levels(vm); level++) {
        const uint32_t bytes = us_vm_block_bytes(vm, unit);
        uint32_t pc = 0;
        uint32_t next = 0;
        if (vm->pr.unit[level] != unit) {
            continue;
        }
        *on_stack = true;
        if (us_vm_site_word(vm, vm->pr.at[level], bytes, key->src, &pc)) {
            return us_vm_op_at(vm, vm->pr.at[level], bytes, pc, op, &next);
        }
    }
    return false;
}

void us_vm_prepare_abandon(us_vm_t *vm) {
    us_vm_prepare_t *pr = &vm->pr;
    US_ASSERT(pr->state == US_VM_PREP_HELD);
    pr->count = 0;
    pr->landed = 0;
    for (uint32_t level = 0; level < vm->depth; level++) {
        add(pr, vm->stack[level].unit, vm->stack[level].block);
    }
    if (vm->code != NULL) {
        add(pr, vm->cur.unit, vm->cur.block);
    }
    if (pr->slot.state == US_VM_SLOT_READY) {
        add(pr, pr->slot.unit, pr->slot.at); // a block a stall read for the next CALL
    }
    for (uint32_t i = 0; i < vm->pf_count; i++) {
        add(pr, vm->pf[i].unit, vm->pf[i].at); // the blocks the levels read ahead, each where it lay
    }
    pr->state = US_VM_PREP_BACK;
    if (pr->count == 0u) {
        vm->slot = pr->slot;
        pr->state = US_VM_PREP_NONE;
    }
}

uint32_t us_vm_prepare_take(us_vm_t *vm, const us_vm_restore_t *rs) {
    us_vm_prepare_t *pr = &vm->pr;
    bool same = pr->state == US_VM_PREP_HELD && pr->err == US_OK && pr->rs.levels == rs->levels;
    for (uint32_t level = 0; same && level < rs->levels; level++) {
        same = pr->rs.unit[level] == rs->unit[level];
    }
    US_ASSERT(pr->state == US_VM_PREP_NONE || pr->state == US_VM_PREP_HELD); // never while its reads go on
    pr->state = US_VM_PREP_NONE;
    return same ? rs->levels : 0u;
}

// ---- a loaded backlog's lookups ------------------------------------------------------------------------------------

bool us_vm_key_unit(const us_vm_t *vm, const us_key_site_t *key, uint32_t *unit) {
    return us_vm_unit_of_file(vm, key, unit);
}

bool us_vm_resident(const us_vm_t *vm, uint32_t unit, uint32_t *at) {
    for (uint32_t level = 0; vm->code != NULL && level <= vm->depth; level++) {
        const us_vm_frame_t *f = level < vm->depth ? &vm->stack[level] : &vm->cur;
        if (f->unit == unit) {
            *at = f->block;
            return true;
        }
    }
    return false;
}

uint32_t us_vm_slot_forget(us_vm_t *vm) {
    US_ASSERT(vm->slot.state != US_VM_SLOT_LOADING);
    if (vm->slot.state != US_VM_SLOT_READY) {
        return UINT32_MAX;
    }
    vm->slot.state = US_VM_SLOT_NONE;
    return vm->slot.unit;
}

bool us_vm_scratch(const us_vm_t *vm, uint32_t unit, us_dma_buf_t *dst, uint32_t *at) {
    const uint32_t room = us_vm_align(us_vm_block_bytes(vm, unit));
    uint32_t lo = 0;
    uint32_t hi = 0;
    us_vm_free_span(vm, true, &lo, &hi); // the free space between the stack's two ends (vm_unit.c)
    if (room > hi - lo) {
        return false;
    }
    *at = lo;
    *dst = (us_dma_buf_t){.ptr = (uint8_t *)vm->arena.ptr + lo, .bytes = room};
    return true;
}

const uint8_t *us_vm_arena_block(const us_vm_t *vm, uint32_t at, uint32_t unit, uint32_t *bytes) {
    *bytes = us_vm_block_bytes(vm, unit);
    return (const uint8_t *)vm->arena.ptr + at;
}

bool us_vm_arena_site(const us_vm_t *vm, uint32_t at, uint32_t unit, uint32_t src, uint32_t *pc, const uint32_t **code,
                      uint32_t *words) {
    const uint32_t bytes = us_vm_block_bytes(vm, unit);
    if (!us_vm_site_word(vm, at, bytes, src, pc)) {
        return false; // also a block whose sections do not fit its bytes
    }
    us_unit_block_t h;
    us_unit_block_read((const uint8_t *)vm->arena.ptr + at, &h);
    *words = h.code_words;
    *code = (const uint32_t *)vm->arena.ptr + (at + us_vm_align((uint32_t)sizeof(us_unit_block_t))) / 4u;
    return true;
}
