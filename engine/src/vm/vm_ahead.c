// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The unit blocks read ahead (script.md section 2, ADR-0085; ruling LR-102's remedy): a PRELOAD reads a callee's block
// onto the end of the script arena the running unit's block is not at, above that end's blocks and above the blocks
// the level read before (us_vm_prefetch_t, in the order read: a stack per level); a CALL enters its block where it
// lies (vm_unit.c us_vm_enter), dropping the level's blocks read after it; a return drops what the level holds, and a
// level gone (a tail or terminal call replaced or cleared it) drops its blocks; a dropped block whose read is out keeps
// its space until play's cancel of it lands.

#include "base/us_assert.h"
#include "vm/vm_int.h"

// The entry of the block of unit `unit` the level of serial `owner` holds, or -1.
int32_t us_vm_pf_find(const us_vm_t *vm, uint32_t owner, uint32_t unit) {
    for (uint32_t i = vm->pf_count; i-- > 0u;) {
        const us_vm_prefetch_t *e = &vm->pf[i];
        if (e->owner == owner && e->unit == unit && e->next == US_VM_NONE &&
            (e->state == US_VM_PF_LOADING || e->state == US_VM_PF_READY)) {
            return (int32_t)i;
        }
    }
    return -1;
}

// Whether a block of `room` bytes at `at` would meet a block whose read is out.
bool us_vm_pf_overlap(const us_vm_t *vm, uint32_t at, uint32_t room) {
    for (uint32_t i = 0; i < vm->pf_count; i++) {
        const us_vm_prefetch_t *e = &vm->pf[i];
        if (e->state != US_VM_PF_READY && e->at < at + room && at < e->at + e->room) {
            return true;
        }
    }
    return false;
}

// Removes entry `i` (the order of the others kept).
void us_vm_pf_remove(us_vm_t *vm, uint32_t i) {
    for (uint32_t k = i + 1u; k < vm->pf_count; k++) {
        vm->pf[k - 1u] = vm->pf[k];
    }
    vm->pf_count--;
}

// Drops entry `i`: a read block goes, one being read keeps its space until its cancel lands. Returns whether it was
// removed (the entries after it moved down).
bool us_vm_pf_drop(us_vm_t *vm, uint32_t i) {
    us_vm_prefetch_t *e = &vm->pf[i];
    e->owner = 0;
    if (e->state == US_VM_PF_READY) {
        us_vm_pf_remove(vm, i);
        return true;
    }
    if (e->state == US_VM_PF_LOADING) {
        e->state = US_VM_PF_CANCEL;
    }
    return false;
}

// Takes entry `k` for its CALL: the blocks its level read after it are dropped, those read before it stay (under the
// callee's block), and the entry goes (the block is the callee's frame's now).
void us_vm_pf_take(us_vm_t *vm, uint32_t k) {
    const uint32_t owner = vm->pf[k].owner;
    for (uint32_t i = vm->pf_count; i-- > k + 1u;) {
        if (vm->pf[i].owner == owner && vm->pf[i].next == US_VM_NONE) { // one read for a callee lies on the other end
            (void)us_vm_pf_drop(vm, i);
        }
    }
    us_vm_pf_remove(vm, k);
}

// Whether a dropped block's read is still landing.
bool us_vm_pf_landing(const us_vm_t *vm) {
    for (uint32_t i = 0; i < vm->pf_count; i++) {
        if (vm->pf[i].state == US_VM_PF_CANCEL || vm->pf[i].state == US_VM_PF_CANCELLING) {
            return true;
        }
    }
    return false;
}

// Whether serial `serial` is a level on the call stack.
static bool live(const us_vm_t *vm, uint32_t serial) {
    if (vm->code != NULL && vm->cur.serial == serial) {
        return true;
    }
    for (uint32_t d = 0; d < vm->depth; d++) {
        if (vm->stack[d].serial == serial) {
            return true;
        }
    }
    return false;
}

// Drops the blocks of the level of serial `owner` (0: of every level gone from the call stack).
void us_vm_pf_drop_owned(us_vm_t *vm, uint32_t owner) {
    for (uint32_t i = 0; i < vm->pf_count;) {
        const uint32_t o = vm->pf[i].owner;
        const bool drop = o != 0u && (owner != 0u ? o == owner : !live(vm, o));
        i += drop && us_vm_pf_drop(vm, i) ? 0u : 1u;
    }
}

void us_vm_prefetch_reset(us_vm_t *vm) {
    for (uint32_t i = 0; i < vm->pf_count;) {
        i += us_vm_pf_drop(vm, i) ? 0u : 1u;
    }
}

// Whether the level of serial `owner` holds unit `unit`'s block for the level of unit `next` (US_VM_NONE: its own),
// read or being read.
static bool held(const us_vm_t *vm, uint32_t owner, uint32_t unit, uint32_t next) {
    for (uint32_t i = 0; i < vm->pf_count; i++) {
        const us_vm_prefetch_t *e = &vm->pf[i];
        if (e->owner == owner && e->unit == unit && e->next == next &&
            (e->state == US_VM_PF_LOADING || e->state == US_VM_PF_READY)) {
            return true;
        }
    }
    return false;
}

// Reads unit `unit`'s block ahead for the running level, for the level of unit `next` (US_VM_NONE: its own), on the
// arena's start (`start`) or end, above what lies there.
static us_err_t push(us_vm_t *vm, uint32_t unit, uint32_t next, bool start, us_dma_buf_t *dst, uint32_t *id) {
    *dst = (us_dma_buf_t){.ptr = NULL, .bytes = 0};
    *id = 0;
    if (unit >= vm->unit_count || (next != US_VM_NONE && next >= vm->unit_count)) {
        return US_E_VM_UNIT;
    }
    if (vm->code == NULL || vm->rs.on || held(vm, vm->cur.serial, unit, next)) {
        return US_OK; // no level runs, or it holds the block: nothing to read again (ruling LR-97)
    }
    const uint32_t bytes = us_vm_block_bytes(vm, unit);
    if (bytes < sizeof(us_unit_block_t)) {
        return US_E_VM_BAD_HEADER;
    }
    uint32_t lo = 0;
    uint32_t hi = 0;
    us_vm_free_span(vm, true, &lo, &hi);
    const uint32_t room = us_vm_align(bytes);
    if ((room > hi - lo || vm->pf_count >= US_BUDGET_VM_PREFETCH_BLOCKS_MAX) && us_vm_pf_landing(vm)) {
        return US_OK; // a dropped block's read still takes the room (the floor never prices it): its CALL reads it then
    }
    if (room < bytes || room > hi - lo || vm->pf_count >= US_BUDGET_VM_PREFETCH_BLOCKS_MAX) {
        return US_E_MEM_BUDGET; // the script header's arena floor, or the table the converter checks, is too small
    }
    vm->pf_ids = (uint16_t)(vm->pf_ids + 1u == 0u ? 1u : vm->pf_ids + 1u);
    const us_vm_prefetch_t e = {.unit = unit,
                                .at = start ? lo : hi - room,
                                .room = room,
                                .owner = vm->cur.serial,
                                .next = next,
                                .id = vm->pf_ids,
                                .state = US_VM_PF_LOADING,
                                .end = start ? 0u : 1u};
    vm->pf[vm->pf_count++] = e;
    *dst = (us_dma_buf_t){.ptr = (uint8_t *)vm->arena.ptr + e.at, .bytes = room};
    *id = e.id;
    return US_OK;
}

us_err_t us_vm_prefetch(us_vm_t *vm, uint32_t unit, us_dma_buf_t *dst, uint32_t *id) {
    return push(vm, unit, US_VM_NONE, us_vm_far_start(vm), dst, id); // the level's far end
}

us_err_t us_vm_prefetch_for(us_vm_t *vm, uint32_t unit, uint32_t next, us_dma_buf_t *dst, uint32_t *id) {
    if (next == US_VM_NONE) {
        return US_E_VM_UNIT;
    }
    return push(vm, unit, next, !us_vm_far_start(vm), dst, id); // its own end: the far end of the level it enters
}

// Hands the blocks the level of serial `caller` read for unit `unit` to the level of serial `callee` it has just
// entered at the arena's end (`end`) or start: those on the callee's far end become its own; any other is dropped.
void us_vm_pf_hand_over(us_vm_t *vm, uint32_t caller, uint32_t unit, uint32_t callee, bool end) {
    for (uint32_t i = 0; caller != 0u && i < vm->pf_count;) { // a session's root has no caller (serials start at 1)
        us_vm_prefetch_t *e = &vm->pf[i];
        if (e->owner != caller || e->next != unit) {
            i++;
            continue;
        }
        if ((e->end != 0u) != end) { // the callee's far end
            e->owner = callee;
            e->next = US_VM_NONE;
            i++;
            continue;
        }
        i += us_vm_pf_drop(vm, i) ? 0u : 1u;
    }
}

void us_vm_prefetch_landed(us_vm_t *vm, uint32_t id, bool cancelled) {
    for (uint32_t i = 0; i < vm->pf_count; i++) {
        us_vm_prefetch_t *e = &vm->pf[i];
        if (e->id != id) {
            continue;
        }
        if (e->state == US_VM_PF_LOADING && !cancelled) {
            e->state = US_VM_PF_READY;
        } else {
            us_vm_pf_remove(vm, i); // dropped, or cut short: its space is free again
        }
        return;
    }
}

bool us_vm_prefetch_dropped(const us_vm_t *vm, uint32_t *id) {
    for (uint32_t i = 0; i < vm->pf_count; i++) {
        if (vm->pf[i].state == US_VM_PF_CANCEL) {
            *id = vm->pf[i].id;
            return true;
        }
    }
    return false;
}

void us_vm_prefetch_cancelling(us_vm_t *vm, uint32_t id) {
    for (uint32_t i = 0; i < vm->pf_count; i++) {
        if (vm->pf[i].id == id && vm->pf[i].state == US_VM_PF_CANCEL) {
            vm->pf[i].state = US_VM_PF_CANCELLING;
        }
    }
}

bool us_vm_prefetch_busy(const us_vm_t *vm) {
    for (uint32_t i = 0; i < vm->pf_count; i++) {
        if (vm->pf[i].state != US_VM_PF_READY) {
            return true;
        }
    }
    return false;
}

uint32_t us_vm_prefetch_forget(us_vm_t *vm, uint32_t *units, uint32_t *next, uint32_t max) {
    US_ASSERT(!us_vm_prefetch_busy(vm));
    uint32_t n = 0;
    for (uint32_t i = 0; i < vm->pf_count;) {
        const us_vm_prefetch_t *e = &vm->pf[i];
        const bool free = e->end == 0u ? e->at >= vm->lo : e->at + e->room <= vm->hi; // not under a level's block
        if (free && e->owner == vm->cur.serial && n < max) {
            units[n] = e->unit;
            next[n++] = e->next;
            us_vm_pf_remove(vm, i);
        } else {
            i++;
        }
    }
    return n;
}
