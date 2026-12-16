// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The vm module's internal interface between its files: the clock and the run loop (vm.c) and the call stack of
// units with the script arena (vm_unit.c). Not a public header: only vm's own files include it.

#ifndef US_VM_INT_H
#define US_VM_INT_H

#include "vm/vm.h"

// The slot's states (us_vm_slot_t.state): empty; wanted by a CALL or the session's start whose block no
// load reads yet (a residency stall); a load reading into it; its block read.
enum { US_VM_SLOT_NONE = 0, US_VM_SLOT_WANTED = 1, US_VM_SLOT_LOADING = 2, US_VM_SLOT_READY = 3 };

// The free space between the arena's two ends, [*lo, *hi): past the ends' blocks, the blocks read ahead above them
// and, with `slot`, the slot's block being read or read (vm_unit.c).
void us_vm_free_span(const us_vm_t *vm, bool slot, uint32_t *lo, uint32_t *hi);

// Whether the running level's blocks go to the arena's start: its block is at the end, or no unit runs (a session's
// start, a restore) (vm_unit.c).
bool us_vm_far_start(const us_vm_t *vm);

// The states of a block read ahead (us_vm_prefetch_t.state): being read; read; dropped while being read, its cancel
// not posted yet; its cancel posted.
enum { US_VM_PF_LOADING = 1, US_VM_PF_READY = 2, US_VM_PF_CANCEL = 3, US_VM_PF_CANCELLING = 4 };

// The entry of the block of unit `unit` the level of serial `owner` holds, read or being read, or -1 (vm_ahead.c).
int32_t us_vm_pf_find(const us_vm_t *vm, uint32_t owner, uint32_t unit);

// Whether a block of `room` bytes at arena offset `at` would meet a block read ahead whose read is out.
bool us_vm_pf_overlap(const us_vm_t *vm, uint32_t at, uint32_t room);

// Removes entry `i` of the blocks read ahead (the order of the others kept).
void us_vm_pf_remove(us_vm_t *vm, uint32_t i);

// Drops entry `i`: a read block goes, one being read keeps its space until its cancel lands; whether it was removed
// (the entries after it moved down).
bool us_vm_pf_drop(us_vm_t *vm, uint32_t i);

// Takes entry `k` for its CALL: the blocks its level read after it are dropped, those read before it stay under the
// callee's block; the entry goes.
void us_vm_pf_take(us_vm_t *vm, uint32_t k);

// Hands the blocks the level of serial `caller` read for unit `unit` (PRELOAD_FOR) to the level of serial `callee` it
// has just entered at the arena's end (`end`) or start: those on the callee's far end become its own, any other goes.
void us_vm_pf_hand_over(us_vm_t *vm, uint32_t caller, uint32_t unit, uint32_t callee, bool end);

// Whether a dropped block's read is still landing (its space taken until its cancel lands).
bool us_vm_pf_landing(const us_vm_t *vm);

// Drops the blocks the level of serial `owner` reads ahead (0: of every level gone from the call stack).
void us_vm_pf_drop_owned(us_vm_t *vm, uint32_t owner);

// Sets the current op's wait (one at a time, asserted) from the virtual time.
void us_vm_wait_set(us_vm_t *vm, us_vm_wait_kind_t kind, uint64_t until_us, uint32_t count);

// us_vm_enter's mode for a session's first unit: no caller.
#define US_VM_ENTER_ROOT (-1)

// Enters unit `unit`'s block (where its level read it ahead, else from the slot) and runs it from its first op: a
// CALL's with its `mode` (spec/bytecode.toml enums call_mode: push pushes the return point next_pc; tail replaces the
// running frame and defers its continuation; terminal clears the stack and defers its continuation), a session's root's
// with US_VM_ENTER_ROOT; when its block is not there the VM waits for it (US_VM_WAIT_BLOCK). Errors: US_E_VM_UNIT,
// US_E_VM_STACK (a push beyond limits.call_depth, deferrals beyond limits.deferred), US_E_VM_BAD_HEADER (a block whose
// sections do not fit its bytes), US_E_VM_BAD_OP (a tail or terminal call whose continuation holds another op).
US_MUST_CHECK us_err_t us_vm_enter(us_vm_t *vm, uint32_t unit, int32_t mode);

// Leaves the running unit (RET, or its code's end): once its level's deferrals have run (`draining`), back to its
// return point, or with an empty stack the session ends.
void us_vm_leave(us_vm_t *vm);

// One step of a returning level's deferrals (`draining`): a seen read run (its frame yields added to *yields), a
// release made the current op (vm->op, op_unit, op_pc: the caller runs it, then drops it from the table), or, with none
// left, the level's return done. Errors: US_E_VM_BAD_HEADER for a read beyond the registry.
US_MUST_CHECK us_err_t us_vm_drain_step(us_vm_t *vm, uint32_t *yields);

// Reads seen bit `bit` (us_vm_seen_attach's rule for one row), adding its frame yield to *yields. Errors:
// US_E_VM_BAD_HEADER for a bit beyond the registry.
US_MUST_CHECK us_err_t us_vm_seen_bit(us_vm_t *vm, uint64_t bit, uint32_t *yields);

// Whether a wait for unit `unit`'s block goes on: a load reads into the slot, or the slot is wanted for it and no
// load has started. Otherwise the waiting op is entered again and finds the block, or wants it.
bool us_vm_slot_pending(const us_vm_t *vm, uint32_t unit);

// Reads the seen rows of word `pc` of the running unit (us_vm_seen_attach's rule) and returns in *yields the frame
// yields they hold. Errors: US_E_VM_BAD_HEADER for a row whose bit lies beyond the registry.
US_MUST_CHECK us_err_t us_vm_seen_read(us_vm_t *vm, uint32_t pc, uint32_t *yields);

// The site key of source offset `src` of unit `unit` with kind `kind` (its file's name hash and revision).
void us_vm_site_key_of(const us_vm_t *vm, uint32_t unit, uint32_t src, uint32_t kind, us_key_site_t *out);

// The return point of call stack level `level` (below depth) as the site key of its CALL (US_VM_SITE_RETURN); false
// when the CALL ending at it has no site.
bool us_vm_return_site(const us_vm_t *vm, uint32_t level, us_key_site_t *out);

// The unit of the file a site key names, when the directory has that file at that revision.
bool us_vm_unit_of_file(const us_vm_t *vm, const us_key_site_t *key, uint32_t *unit);

// Reads a position's call stack (its resume key first) into `rs`: each level's unit, its file looked up at its
// revision, and its site offset. Errors: US_E_SAVE_CORRUPT for bytes that are not a position's (read first),
// US_E_SAVE_REVISION for a file the directory lacks at that revision.
US_MUST_CHECK us_err_t us_vm_position_levels(const us_vm_t *vm, us_serial_t *r, us_vm_restore_t *rs);

// The directory's block_bytes of unit `unit` (below unit_count).
uint32_t us_vm_block_bytes(const us_vm_t *vm, uint32_t unit);

// `v` rounded up to the unit block's section alignment, the arena's granule of blocks.
uint32_t us_vm_align(uint32_t v);

// The word of the site with source offset `src` in the block at arena offset `at` of `bytes` bytes; false when it has
// none (or its sections do not fit its bytes).
bool us_vm_site_word(const us_vm_t *vm, uint32_t at, uint32_t bytes, uint32_t src, uint32_t *pc);

// The op at word `pc` of the block at arena offset `at` of `bytes` bytes, decoded (*next the word after it); false
// when it does not decode.
bool us_vm_op_at(const us_vm_t *vm, uint32_t at, uint32_t bytes, uint32_t pc, us_op_t *op, uint32_t *next);

// A held prepare of the stack `rs` names (the same units) hands its resident levels to the restore: their count; 0
// when none matches (the restore reads every level). Any prepare ends.
uint32_t us_vm_prepare_take(us_vm_t *vm, const us_vm_restore_t *rs);

// Enters the next level of a position's restore (us_vm_position_read): its block from the slot, or a wait
// for it; the last level resumes at its op. Errors: US_E_SAVE_REVISION for a site the block lacks or a return point
// that is no CALL; us_vm_enter's.
US_MUST_CHECK us_err_t us_vm_restore_step(us_vm_t *vm);

#endif // US_VM_INT_H
