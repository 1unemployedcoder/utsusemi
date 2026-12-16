// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The VM's parts of the saves (spec/formats.toml [save.game] position, [save.system] flags; ADR-0050, ADR-0017;
// script.md sections 3-5): a position is the resume op's site key, the call stack's return points as the site keys of
// their CALLs, the session's variables, rng and clock as of the resume op's start, with play's mode word and flags
// beside them; a load looks each key's file and revision up in the script directory before anything is applied
// (INV-SYS-8), and its restore enters the stack's blocks bottom-up as the loader reads them, finding each level's site
// in its block (vm_unit.c). Nothing here is a per-build id: units, words and blocks are found again from the keys.

#include "base/us_assert.h"
#include "vm/vm_int.h"

// The bits of a position's flags byte this build knows (bit 0 step_presented, formats.toml [save.game] position).
#define POSITION_FLAGS 0x01u

uint32_t us_vm_site_kind(uint32_t code) {
    switch (code) {
    case US_OP_MSG:
        return US_VM_SITE_MSG;
    case US_OP_CHOICE:
        return US_VM_SITE_CHOICE;
    case US_OP_MENU:
        return US_VM_SITE_MENU;
    case US_OP_WAIT:
        return US_VM_SITE_WAIT;
    case US_OP_WAIT_CLICK:
        return US_VM_SITE_WAIT_CLICK;
    case US_OP_SAVE_INFO:
        return US_VM_SITE_SAVE_INFO;
    default:
        return 0;
    }
}

void us_vm_seen_attach(us_vm_t *vm, uint32_t *words, uint32_t bits) {
    vm->seen = words;
    vm->seen_bits = words != NULL ? bits : 0u;
}

bool us_vm_seen_last(const us_vm_t *vm) {
    return vm->seen_last;
}

bool us_vm_system_changed(us_vm_t *vm) {
    const bool changed = vm->system_changed;
    vm->system_changed = false;
    return changed;
}

bool us_vm_restoring(const us_vm_t *vm) {
    return vm->rs.on;
}

// ---- site keys in a record --------------------------------------------------------------------------------------

static void put_key(us_serial_t *w, const us_key_site_t *k) {
    us_serial_put_u64(w, k->file);
    us_serial_put_bytes(w, k->revision, 8u);
    us_serial_put_u32(w, k->src);
    us_serial_put_u8(w, k->kind);
    us_serial_put_bytes(w, (const uint8_t[3]){0, 0, 0}, 3u);
}

// A key read back; false when its padding is not zero.
static bool get_key(us_serial_t *r, us_key_site_t *k) {
    *k = (us_key_site_t){.file = us_serial_get_u64(r)};
    us_serial_get_bytes(r, k->revision, 8u);
    k->src = us_serial_get_u32(r);
    k->kind = us_serial_get_u8(r);
    uint8_t pad[3];
    us_serial_get_bytes(r, pad, 3u);
    return pad[0] == 0u && pad[1] == 0u && pad[2] == 0u;
}

// ---- the position -------------------------------------------------------------------------------------------------

us_err_t us_vm_position_write(const us_vm_t *vm, us_serial_t *w, uint32_t modes, uint8_t flags) {
    const uint32_t kind = us_vm_site_kind((uint32_t)vm->op.code);
    US_ASSERT(vm->in_op && vm->phase == 0u && kind != 0u && kind != US_VM_SITE_SAVE_INFO);
    us_key_site_t key;
    if (!us_vm_site_key(vm, kind, &key)) {
        return US_E_SAVE_FAILED; // no site at the op: the package keys none there
    }
    put_key(w, &key);
    us_serial_put_u8(w, (uint8_t)vm->depth);
    for (uint32_t level = 0; level < vm->depth; level++) {
        if (!us_vm_return_site(vm, level, &key)) {
            return US_E_SAVE_FAILED; // a CALL without a site: its return point has no key
        }
        put_key(w, &key);
    }
    for (uint32_t i = 0; i < US_LIMIT_LFLAG / 32u; i++) {
        us_serial_put_u32(w, vm->lflag[i]);
    }
    for (uint32_t i = 0; i < US_LIMIT_LWORK; i++) {
        us_serial_put_i32(w, vm->lwork[i]);
    }
    us_serial_put_u32(w, vm->rng);
    us_serial_put_u32(w, modes);
    us_serial_put_u64(w, vm->op_start_us);
    us_serial_put_u8(w, flags);
    return us_serial_status(w);
}

// Reads the stack's keys of a position (its resume key read already) into the restore's levels, each key's file
// looked up at its revision.
static us_err_t read_levels(const us_vm_t *vm, us_serial_t *r, const us_key_site_t *resume, us_vm_restore_t *rs) {
    const uint32_t depth = us_serial_get_u8(r);
    if (depth > US_LIMIT_CALL_DEPTH) {
        return US_E_SAVE_CORRUPT;
    }
    us_err_t err = US_OK;
    for (uint32_t level = 0; level <= depth; level++) {
        us_key_site_t key = *resume;
        if (level < depth && !get_key(r, &key)) {
            return US_E_SAVE_CORRUPT;
        }
        const bool kind_ok = level < depth ? key.kind == US_VM_SITE_RETURN
                                           : key.kind >= US_VM_SITE_MSG && key.kind <= US_VM_SITE_WAIT_CLICK;
        if (!kind_ok) {
            return US_E_SAVE_CORRUPT;
        }
        if (!us_vm_unit_of_file(vm, &key, &rs->unit[level]) && err == US_OK) {
            err = US_E_SAVE_REVISION; // the bytes are read on: a short record is corrupt before it is another revision
        }
        rs->src[level] = key.src;
    }
    rs->levels = depth + 1u;
    return err;
}

us_err_t us_vm_position_levels(const us_vm_t *vm, us_serial_t *r, us_vm_restore_t *rs) {
    us_key_site_t resume;
    *rs = (us_vm_restore_t){.on = false};
    return get_key(r, &resume) ? read_levels(vm, r, &resume, rs) : US_E_SAVE_CORRUPT;
}

// The session restored at the position's resume op's start: the levels to enter, the clock, the scratch cleared.
static void restore_begin(us_vm_t *vm, const us_vm_restore_t *rs, uint64_t session_us) {
    vm->rs = *rs;
    vm->rs.next = 0;
    vm->rs.on = true;
    for (uint32_t i = 0; i < US_LIMIT_REGS; i++) {
        vm->reg[i] = 0;
    }
    for (uint32_t i = 0; i < US_VM_SYS_VALUES; i++) {
        vm->sys[i] = 0;
    }
    vm->depth = 0;
    vm->defers = 0; // a save keeps no deferral (ADR-0018): a tail-called level returns without its callers' reads
    vm->draining = false;
    vm->cur = (us_vm_frame_t){.unit = rs->unit[0], .pc = 0, .block = 0, .defer = 0};
    vm->code = NULL;
    vm->code_words = 0;
    vm->root = rs->unit[0];
    vm->entered = true;
    vm->ended = false;
    vm->in_op = false;
    vm->drawn_any = false;
    vm->drawn_us = 0;
    vm->phase = 0;
    vm->now_us = session_us;
    vm->vblank = (uint64_t)us_vm_grid_frame(vm->grid, (int64_t)session_us);
    vm->wait = (us_vm_wait_t){.kind = (uint8_t)US_VM_WAIT_NONE};
    vm->lo = 0;
    vm->hi = vm->arena.bytes;
    us_vm_prefetch_reset(vm);                   // the running session's blocks read ahead
    if (vm->slot.state != US_VM_SLOT_LOADING) { // a load in flight keeps the slot until it is read
        vm->slot.state = US_VM_SLOT_NONE;
    }
    vm->seen_now = UINT32_MAX;
    vm->seen_last = false;
}

us_err_t us_vm_position_read(us_vm_t *vm, us_serial_t *r, bool apply, uint32_t *modes, uint8_t *flags) {
    us_key_site_t resume;
    us_vm_restore_t rs = {.on = false};
    if (!get_key(r, &resume)) {
        return US_E_SAVE_CORRUPT;
    }
    const us_err_t levels = read_levels(vm, r, &resume, &rs);
    if (levels == US_E_SAVE_CORRUPT || (apply && levels != US_OK)) {
        return levels; // nothing is applied from a position that does not resolve
    }
    for (uint32_t i = 0; i < US_LIMIT_LFLAG / 32u; i++) {
        const uint32_t v = us_serial_get_u32(r);
        vm->lflag[i] = apply ? v : vm->lflag[i];
    }
    for (uint32_t i = 0; i < US_LIMIT_LWORK; i++) {
        const int32_t v = us_serial_get_i32(r);
        vm->lwork[i] = apply ? v : vm->lwork[i];
    }
    const uint32_t rng = us_serial_get_u32(r);
    *modes = us_serial_get_u32(r);
    const uint64_t session_us = us_serial_get_u64(r);
    *flags = us_serial_get_u8(r);
    if (us_serial_status(r) != US_OK || rng == 0u || (*flags & ~POSITION_FLAGS) != 0u) {
        return US_E_SAVE_CORRUPT; // xorshift32 has no zero state
    }
    if (levels != US_OK || !apply) {
        return levels;
    }
    vm->rng = rng;
    rs.ready = us_vm_prepare_take(vm, &rs); // the levels a load's prepare left in the arena
    restore_begin(vm, &rs, session_us);
    return US_OK;
}

// ---- the system save's flags ----------------------------------------------------------------------------------------

us_err_t us_vm_flags_write(const us_vm_t *vm, us_serial_t *w) {
    for (uint32_t i = 0; i < US_LIMIT_GFLAG / 32u; i++) {
        us_serial_put_u32(w, vm->gflag[i]);
    }
    for (uint32_t i = 0; i < US_LIMIT_GWORK; i++) {
        us_serial_put_i32(w, vm->gwork[i]);
    }
    return us_serial_status(w);
}

us_err_t us_vm_flags_read(us_vm_t *vm, us_serial_t *r, bool apply) {
    for (uint32_t i = 0; i < US_LIMIT_GFLAG / 32u; i++) {
        const uint32_t v = us_serial_get_u32(r);
        vm->gflag[i] = apply ? v : vm->gflag[i];
    }
    for (uint32_t i = 0; i < US_LIMIT_GWORK; i++) {
        const int32_t v = us_serial_get_i32(r);
        vm->gwork[i] = apply ? v : vm->gwork[i];
    }
    return us_serial_status(r);
}
