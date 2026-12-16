// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The script machine (docs/design/subsystems/script.md sections 1-5; ADR-0002, ADR-0045, ADR-0018, ADR-0085): it
// runs the units' bytecode through the generated validating decoder with its control flow, its variables and its
// call stack of units (push, tail and terminal calls, a tail or terminal caller's continuation deferred to its level's
// return), keeps the unit blocks of that stack in the script arena (a stack at each end, the blocks read ahead
// between), and keeps the virtual clock: integer microseconds on a vblank grid, every op at a virtual start, a waiting
// op's end the next op's start, the step at vblank k running the ops whose start falls before vblank k + 1. Its waits
// are the clock's forms of script.md section 5: a wait until a virtual time, frame yields, hand-off yields under the
// presents rule, a yield loop on a condition, and a wait play ends (the player's input, a residency stall). Every op
// but the control ops goes to the handler table play fills (spec/modules.toml [meta.callbacks] vm_handlers); a
// handler that waits is entered again when its wait ends, so an op's procedure is a sequence of waits. Pure: no
// platform, no clock of its own; play runs one step per frame (phase 3) and moves the vblank.

#ifndef US_VM_H
#define US_VM_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"
#include "base/us_serial.h"
#include "gen/us_budget.h"
#include "gen/us_formats.h"
#include "gen/us_ops.h"
#include "mem/mem.h"

// The PSP's vblank in whole microseconds (spec/modules.toml runtime.gpu.params.vblank_ms), rounded to the nearest
// (counted in half microseconds first): the runtime's grid, and the converter's planning run's.
#define US_VM_VBLANK_US (((uint32_t)(US_BUDGET_GPU_VBLANK_MS * 2000.0f) + 1u) / 2u)

// The system values a `sys` operand reads (spec/bytecode.toml enums sys_val: skipping, auto).
#define US_VM_SYS_VALUES ((uint32_t)US_SYS_VAL_AUTO + 1u)

// A vblank grid: vblank k at ceil(k x num / den) microseconds. The runtime runs on the PSP's ({US_VM_VBLANK_US, 1});
// the trace oracle's host run on the reference's frame of 1000 / 60 ms ({50000, 3}; testing.md T-TRACE).
typedef struct us_vm_grid_t {
    uint32_t num; // microseconds per `den` vblanks, not zero
    uint32_t den; // not zero
} us_vm_grid_t;

// The op kind classes of a site key (formats.toml [key.site] kind), and the class of a return point: the op after
// the CALL whose site it names (a save's call stack, formats.toml [save.game] position).
enum {
    US_VM_SITE_MSG = 1,
    US_VM_SITE_CHOICE = 2,
    US_VM_SITE_MENU = 3,
    US_VM_SITE_WAIT = 4,
    US_VM_SITE_WAIT_CLICK = 5,
    US_VM_SITE_SAVE_INFO = 6,
    US_VM_SITE_RETURN = 7,
};

// A position a load restores (us_vm_position_read): the call stack's units from the root up, each level's site
// offset (a return point's CALL, the resume op's), the session's clock. The VM enters the levels' blocks bottom-up
// as the loader reads them (a residency stall) and resolves each offset in its block's site table.
typedef struct us_vm_restore_t {
    uint32_t unit[US_LIMIT_CALL_DEPTH + 1u];
    uint32_t src[US_LIMIT_CALL_DEPTH + 1u];
    uint32_t levels; // the stack's depth plus the resume op's level
    uint32_t next;   // the next level to enter
    uint32_t ready;  // the levels a load's prepare left resident in the arena (entered without a read)
    bool on;
    uint8_t pad[3];
} us_vm_restore_t;

// The forms of a wait (script.md section 5, "The VM clock").
typedef enum us_vm_wait_kind_t {
    US_VM_WAIT_NONE = 0,    // the op does not wait
    US_VM_WAIT_UNTIL = 1,   // ends at `until_us`: a timed wait, frame yields, a yield loop, a condition at its time
    US_VM_WAIT_HANDOFF = 2, // `count` hand-off yields left, the next one's pass at `until_us`
    US_VM_WAIT_EVENT = 3,   // until play ends it (us_vm_wake): the player's input, a condition of no known time
    US_VM_WAIT_BLOCK = 4,   // a unit block that is not resident (`count`: the unit): a residency stall
} us_vm_wait_kind_t;

// What the current op waits on.
typedef struct us_vm_wait_t {
    uint64_t start_us; // the virtual time the wait began
    uint64_t until_us; // UNTIL: its end; HANDOFF: the next pass; EVENT: its end once woken
    uint32_t count;    // HANDOFF: the yields left; BLOCK: the unit
    uint8_t kind;      // us_vm_wait_kind_t
    uint8_t woken;     // EVENT: play has ended it
    uint8_t pad[2];
} us_vm_wait_t;

// A unit on the call stack: its index in the script pack, the word of its next op (for a return point the op after
// the CALL), its block's offset in the script arena, the deferrals pending below its level (the level's own lie
// above) and the serial of its entry (whose blocks read ahead are its own: us_vm_prefetch_t). Runtime only, never
// saved (a save keeps site keys).
typedef struct us_vm_frame_t {
    uint32_t unit;
    uint32_t pc;
    uint32_t block;
    uint32_t defer;
    uint32_t serial;
} us_vm_frame_t;

// What a tail or terminal CALL's continuation would have run, recorded at the call and run at its level's return
// (ADR-0018, spec/bytecode.toml CALL): a seen read (the registry bit of a row of a word the continuation passes) or a
// release (`PRELOAD asset, deadline, release`), with the unit and word it stands at (the trace's and the breadcrumbs').
// The continuation's JUMPs and its RET or END run as nothing: the level's return and the stack say what they did.
typedef struct us_vm_defer_t {
    uint32_t unit;
    uint32_t pc;
    uint32_t bit;      // a read: its seen bit; US_VM_DEFER_RELEASE for a release
    uint32_t asset;    // a release: PRELOAD's asset
    uint32_t deadline; // a release: PRELOAD's deadline
} us_vm_defer_t;

// The `bit` of a deferral that is a release.
#define US_VM_DEFER_RELEASE UINT32_MAX

// The slot between the stack's two ends a stall's read, the session's root or a restored level uses (ADR-0085): the
// unit whose block it holds or is wanted for, where it starts in the arena and its state (vm.c's slot states).
typedef struct us_vm_slot_t {
    uint32_t unit;
    uint32_t at;
    uint8_t state;
    uint8_t end; // 1: at the arena's end
    uint8_t pad[2];
} us_vm_slot_t;

// A block a PRELOAD read ahead (script.md section 2, ruling LR-102's remedy): the unit, where it lies in the arena and
// its bytes there, the serial of the level that read it (0: dropped, its read still landing), its read's id (play's
// loader tag) and its state (vm_int.h's prefetch states), on the arena's end (`end`: 1) or start. A level's blocks
// lie on the end its own block is not at, above that end's blocks, in the order read; a CALL enters one where it lies.
// A block read for the level a CALL will enter (PRELOAD_FOR, `next`) lies on the end the reader's block is at, which is
// that callee's far end; the reader's CALL of that unit hands it over.
typedef struct us_vm_prefetch_t {
    uint32_t unit;
    uint32_t at;
    uint32_t room;
    uint32_t owner;
    uint32_t
        next; // PRELOAD_FOR: the unit whose level it is read for (its CALL hands it over); US_VM_NONE: the level's own
    uint16_t id;
    uint8_t state;
    uint8_t end;
} us_vm_prefetch_t;

// No unit (us_vm_prefetch_t.next).
#define US_VM_NONE UINT32_MAX

// The states of a load's prepare (us_vm_prepare): none; the record's call stack being read into the arena; read and
// its sites looked up, held for the restore or the refusal; the running session's blocks being read back.
typedef enum us_vm_prep_state_t {
    US_VM_PREP_NONE = 0,
    US_VM_PREP_READING = 1,
    US_VM_PREP_HELD = 2,
    US_VM_PREP_BACK = 3,
} us_vm_prep_state_t;

// A load's prepare (vm_prepare.c): the blocks it reads, in order, each a unit and its arena offset (the record's
// levels from offset 0 up; on the way back the running session's, each where it was), and the record's levels.
typedef struct us_vm_prepare_t {
    uint32_t unit[US_LIMIT_CALL_DEPTH + 2u + US_BUDGET_VM_PREFETCH_BLOCKS_MAX];
    uint32_t at[US_LIMIT_CALL_DEPTH + 2u + US_BUDGET_VM_PREFETCH_BLOCKS_MAX];
    uint32_t count;     // blocks to read
    uint32_t landed;    // read so far
    us_vm_restore_t rs; // the record's levels (units and site offsets)
    us_vm_slot_t slot;  // the running session's slot as the prepare found it (restored on the way back)
    us_err_t err;       // HELD: US_OK when every level's site was found, else US_E_SAVE_REVISION
    uint8_t state;      // us_vm_prep_state_t
    uint8_t wait;       // a load into the running session's slot is still in flight: it lands first
    uint8_t pad[2];
} us_vm_prepare_t;

// The machine. The caller allocates it (play's session) and reads it through the functions below; its fields are
// this module's.
typedef struct us_vm_t {
    // the variables (script.md section 4): lflag, lwork and rng go into a game save, gflag and gwork into the
    // system save; the registers are scratch the converter proves dead across every wait (INV-SCR-6)
    uint32_t lflag[US_LIMIT_LFLAG / 32u];
    uint32_t gflag[US_LIMIT_GFLAG / 32u];
    int32_t lwork[US_LIMIT_LWORK];
    int32_t gwork[US_LIMIT_GWORK];
    int32_t reg[US_LIMIT_REGS];
    int32_t sys[US_VM_SYS_VALUES]; // the read-only system values play sets (us_vm_set_sys)
    uint32_t rng;                  // the xorshift32 state of RAND, seeded per session
    // the call stack
    us_vm_frame_t stack[US_LIMIT_CALL_DEPTH]; // the return points
    uint32_t depth;                           // return points on the stack
    us_vm_frame_t cur;                        // the running unit; its pc is the current op's
    us_vm_defer_t defer[US_LIMIT_DEFERRED];   // the deferrals of the levels' tail and terminal calls, innermost last
    uint32_t defers;                          // deferrals pending
    const uint32_t *code;                     // its code section
    uint32_t code_words;
    uint32_t root;  // the session's first unit
    bool entered;   // the root's block has been entered
    bool ended;     // END, or RET with an empty stack
    bool in_op;     // `op` has started and not ended
    bool drawn_any; // something was drawn in this session (drawn_us is valid)
    bool draining;  // the running level returns: its deferrals run first (vm_unit.c)
    uint8_t pad0[3];
    // the op in progress
    us_op_t op;
    uint32_t op_pc;   // its word
    uint32_t op_unit; // its unit
    uint32_t next_pc; // the word after it, or a jump's target
    uint32_t phase;   // the waits it has ended so far (0 at its first entry)
    uint64_t op_start_us;
    // the clock
    us_vm_grid_t grid;
    uint64_t vblank;   // the current step's vblank
    uint64_t now_us;   // the virtual time: the current op's start, or where its last wait ended
    uint64_t drawn_us; // the virtual time of the last draw (us_vm_draw)
    us_vm_wait_t wait;
    // the script directory's unit and file tables and the script arena
    const uint8_t *units; // unit_count script.unit records
    uint32_t unit_count;
    const uint8_t *files; // file_count script.file records (the site keys' file and revision, the seen bits' base)
    uint32_t file_count;
    us_dma_buf_t arena; // the script arena: the stack's blocks at its two ends, the blocks read ahead and the slot
                        // between (vm_unit.c)
    uint32_t lo;        // the end of the blocks at the arena's start, a multiple of the section alignment
    uint32_t hi;        // the start of the blocks at the arena's end, a multiple of the section alignment
    us_vm_slot_t slot;
    us_vm_prefetch_t pf[US_BUDGET_VM_PREFETCH_BLOCKS_MAX]; // the blocks read ahead, in the order read
    uint32_t pf_count;
    uint32_t serials; // the last level's entry serial
    uint16_t pf_ids;  // the last read id given
    uint8_t pad_pf[2];
    // the seen registry (us_vm_seen_attach) and its reads before each op (script.md section 5, ADR-0075)
    uint32_t *seen; // seen_bits bits, play's; NULL: no reads
    uint32_t seen_bits;
    const uint8_t *seen_rows; // the running unit's [unit.seen] rows
    uint32_t seen_count;
    uint32_t seen_first; // its file's first seen bit
    uint32_t seen_now;   // the bit of the command or statement read last, UINT32_MAX for none
    bool seen_last;      // its flag as it was read
    bool rows_done;      // the rows of cur.pc have been read
    bool system_changed; // a gflag, a gwork or a seen bit changed since us_vm_system_changed last said (LR-52)
    uint8_t pad;
    us_vm_restore_t rs; // a position being restored
    us_vm_prepare_t pr; // a load's prepare
} us_vm_t;

// The handler table play fills (spec/modules.toml [meta.callbacks] vm_handlers) and the hooks the clock calls. A
// handler runs one op against `ctx` at the VM's virtual time (us_vm_now); to wait it sets a wait (us_vm_wait_*)
// and returns US_OK, and it is entered again when the wait ends, us_vm_phase telling how many have ended; an op
// ends when its handler returns US_OK without setting one. An error stops the step and is returned by us_vm_run.
typedef struct us_vm_handlers_t {
    // per opcode, the handler of every op that is not the VM's own (JUMP, JUMP_IF, SET, CALC, CALL, RET, END,
    // RAND and CLOCK are); a missing one is a failed US_ASSERT when its op runs
    us_op_handler_t op[256];
    // the session the handlers, `pass` and `done` run against
    void *ctx;
    // One pass of the original's own threads at virtual time `t_us` (a hand-off yield, script.md section 5): play
    // runs the pass and answers whether the step presents; `drawn` tells whether an op drew since the vblank
    // before `t_us`. NULL: the step presents exactly when an op drew.
    bool (*pass)(void *ctx, uint64_t t_us, bool drawn);
    // A monotonic real-time clock in microseconds for the step's time budget (it may wrap); NULL: no budget.
    uint32_t (*clock_us)(void *ctx);
    // Called when an op ends: its unit and word, the op, its virtual start and its end (the next op's start): the
    // host run's trace (testing.md T-HOSTRUN) and the breadcrumbs. NULL: none.
    void (*done)(void *ctx, uint32_t unit, uint32_t pc, const us_op_t *op, uint64_t start_us, uint64_t end_us);
} us_vm_handlers_t;

// Vblank k's time in microseconds on grid `g`: ceil(k x num / den), for every k (below zero: the vblanks before the
// session's start, which a pass a frame back compares with). The one grid arithmetic of the runtime (play's too).
US_THREADS(any)
int64_t us_vm_grid_time(us_vm_grid_t g, int64_t k);

// The last vblank of grid `g` at or before virtual time `t` (us, any sign): floor(t x den / num).
US_THREADS(any)
int64_t us_vm_grid_frame(us_vm_grid_t g, int64_t t);

// The first vblank of grid `g` at or after virtual time `t`.
US_THREADS(any)
int64_t us_vm_grid_at(us_vm_grid_t g, int64_t t);

// The end of `n` frame yields from `t` on grid `g`: each ends at the next vblank after the time it starts (n = 0: t).
US_THREADS(any)
int64_t us_vm_grid_yields(us_vm_grid_t g, int64_t t, uint32_t n);

// Sets up the machine for the script pack whose directory gives `header`, its unit table `units` (header->units
// script.unit records) and its file table `files` (header->files script.file records), which must outlive the VM,
// on the grid `grid` (num and den not zero, asserted): takes the script arena, header->arena_floor bytes, from
// `arena` as one device buffer (the loader reads unit blocks into it, C-MEM-2) and clears every variable, the
// system-save ones too. No seen registry is attached (us_vm_seen_attach). No session runs until us_vm_start.
// Errors: those of us_mem_arena_take_dma (US_E_MEM_BUDGET, US_E_MEM_SEALED); US_E_VM_BAD_HEADER for an arena floor
// that is zero or not a whole number of section alignments.
US_THREADS(main)
US_MUST_CHECK us_err_t us_vm_init(us_vm_t *vm, us_mem_arena_t *arena, const us_script_header_t *header,
                                  const uint8_t *units, const uint8_t *files, us_vm_grid_t grid);

// Starts a session at unit `unit` (a unit the title enters) at virtual time 0, vblank 0: the call stack and the
// arena empty, the session variables (lflag, lwork, the registers) zero, the system-save ones kept, RAND seeded
// with `seed` (0 is taken as 1: xorshift32 has no zero state). The unit's block is entered from the slot
// when a load put it there, else it is wanted (us_vm_block_wanted) and the first step waits for it like a CALL's.
// Errors: US_E_VM_UNIT for a unit beyond the directory's; US_E_VM_BAD_HEADER for a block in the slot whose sections
// do not fit its bytes.
US_THREADS(main)
US_MUST_CHECK us_err_t us_vm_start(us_vm_t *vm, uint32_t unit, uint32_t seed);

// The VM step of the current vblank (phase 3, script.md section 4): ends the current wait when it ends before the
// next vblank, then runs ops, each at its virtual start, until one waits past the next vblank, the session ends,
// `op_cap` ops have run or `budget_us` of real time is spent (INV-TIME-4: the step yields; its remaining ops run in
// the next step at their own virtual starts). Errors: the decoder's (US_E_VM_BAD_HEADER, US_E_VM_BAD_OP: the
// package is broken, us_vm_pos names the op; US_E_VM_BAD_OP also for a tail or terminal CALL whose continuation its
// mode contradicts), US_E_VM_STACK (a push CALL beyond limits.call_depth, deferrals beyond limits.deferred),
// US_E_VM_UNIT (a CALL of a unit beyond the directory's), US_E_VM_BAD_HEADER (a unit block whose sections do not fit
// its bytes), and any a handler returns; all fatal.
US_THREADS(main)
US_MUST_CHECK us_err_t us_vm_run(us_vm_t *vm, const us_vm_handlers_t *h, uint32_t op_cap, uint32_t budget_us);

// Moves the clock to the next step's vblank: `vblanks` elapsed since this one (phase 7's delta; normally one, none
// while the clocks are held: a residency stall, a dialog, a suspend).
US_THREADS(main)
void us_vm_advance(us_vm_t *vm, uint32_t vblanks);

// The current step's vblank time in microseconds (the time a player's input or a stall's end resumes at).
US_THREADS(main)
uint64_t us_vm_vblank_us(const us_vm_t *vm);

// Whether the session has ended (END, or RET with an empty call stack).
US_THREADS(main)
bool us_vm_ended(const us_vm_t *vm);

// The current op's unit and word (the op that runs, waits or failed), for the error screen and the site lookup.
US_THREADS(main)
void us_vm_pos(const us_vm_t *vm, uint32_t *unit, uint32_t *pc);

// ---- for the handlers ------------------------------------------------------------------------------------------

// The virtual time in microseconds: the current op's start, or where its last wait ended.
US_THREADS(main)
uint64_t us_vm_now(const us_vm_t *vm);

// How many waits of the current op have ended (0 at its first entry).
US_THREADS(main)
uint32_t us_vm_phase(const us_vm_t *vm);

// Waits until virtual time `t_us` (a time before now: no time): a timed wait of d from now is now + d; a condition
// wait of a known time (a voice end, the timer) is that time (script.md section 5).
US_THREADS(main)
void us_vm_wait_until(us_vm_t *vm, uint64_t t_us);

// Waits `n` frame yields: each ends at the next vblank after the time it starts, which the clock takes (n = 0: no
// time).
US_THREADS(main)
void us_vm_wait_yields(us_vm_t *vm, uint32_t n);

// Waits `n` hand-off yields: each is one pass of the original's own threads (the handlers' `pass`) and ends at the
// next vblank when the step presents, else at once without moving the clock (script.md section 5, ruling W3-R25).
US_THREADS(main)
void us_vm_wait_handoffs(us_vm_t *vm, uint32_t n);

// Waits in a yield loop on a condition that holds from virtual time `cond_us`: until the first vblank at or after
// it, and at least one yield after now (a window fade's ticks, WAIT_FX polled; script.md section 5).
US_THREADS(main)
void us_vm_wait_poll(us_vm_t *vm, uint64_t cond_us);

// Waits until play ends the wait with us_vm_wake (the player's input; a condition whose time is not known yet).
US_THREADS(main)
void us_vm_wait_event(us_vm_t *vm);

// Ends the current op's wait until a time or its wait for an event (asserted) at virtual time `t_us`, not before
// the wait began: the player's input at the current vblank (us_vm_vblank_us), a click that ends a clickable wait, a
// condition at its time. Called by play between steps.
US_THREADS(main)
void us_vm_wake(us_vm_t *vm, uint64_t t_us);

// Records that the current op drew at the virtual time (its spec `draws`): the presents rule's "something drawn
// since the vblank before".
US_THREADS(main)
void us_vm_draw(us_vm_t *vm);

// The value of a `val` operand word (spec/bytecode.toml types val): an immediate's payload, a flag as 0 or 1, a
// work word, a register, or a system value. The word must be one the decoder accepted (its kind and index are
// asserted).
US_THREADS(main)
int32_t us_vm_value(const us_vm_t *vm, uint32_t val);

// Stores `v` into the variable a `var` operand word names (a flag stores whether `v` is non-zero); the word must be
// one the decoder accepted (asserted).
US_THREADS(main)
void us_vm_store(us_vm_t *vm, uint32_t var, int32_t v);

// Sets the system value `which` (spec/bytecode.toml enums sys_val, asserted) that `sys` operands read: play keeps
// skipping and auto current.
US_THREADS(main)
void us_vm_set_sys(us_vm_t *vm, uint32_t which, int32_t v);

// ---- the script arena ------------------------------------------------------------------------------------------

// The running unit's block (its header first, formats.toml [unit.block]) and its length in *bytes: the pages,
// glyphs, asset keys, pairs and variants `text` and `play` read. NULL (and 0) before the root is entered.
US_THREADS(main)
const uint8_t *us_vm_block(const us_vm_t *vm, uint32_t *bytes);

// The running unit, whose block us_vm_block gives (another unit's block may later lie where this one's did: the
// arena's two ends, ADR-0018).
US_THREADS(main)
uint32_t us_vm_unit(const us_vm_t *vm);

// The code section of call stack level `level` (0 the root's ... us_vm_depth the running unit's), its length in
// *words and in *pc the level's word: the running unit's current op, a caller's return point; NULL (and 0) for a level
// beyond the stack or before the root is entered. play reads the ops before a load's resume op to rebuild the
// window's page (text.md section 6).
US_THREADS(main)
const uint32_t *us_vm_level_code(const us_vm_t *vm, uint32_t level, uint32_t *words, uint32_t *pc);

// The call stack's depth (return points on it: a tail call pushes none, a terminal call clears them).
US_THREADS(main)
uint32_t us_vm_depth(const us_vm_t *vm);

// The block of call stack level `level` (0 the root's ... us_vm_depth the running unit's) and its length in *bytes;
// NULL (and 0) for a level beyond the stack or before the root is entered.
US_THREADS(main)
const uint8_t *us_vm_level_block(const us_vm_t *vm, uint32_t level, uint32_t *bytes);

// The site record (formats.toml [unit.site]) of the current op or the nearest before it in its unit (its pc tells
// which); false when none is at or before it.
US_THREADS(main)
bool us_vm_site(const us_vm_t *vm, us_unit_site_t *site);

// Whether the VM waits for a unit block (a residency stall, script.md section 8: play holds the clocks until the
// loader delivers it).
US_THREADS(main)
bool us_vm_stalled(const us_vm_t *vm);

// Whether the VM waits for a unit block no load is reading yet (a CALL or the session's start whose block is not
// read ahead nor in the slot: a residency stall), and which (*unit).
US_THREADS(main)
bool us_vm_block_wanted(const us_vm_t *vm, uint32_t *unit);

// Claims the slot for unit `unit`'s block (the block us_vm_block_wanted names, or the backlog's read of one again):
// *dst is where the loader reads the unit's block_bytes, a part of the script arena's device buffer on whole granules,
// at the end the running unit's block is not at, above the blocks the level read ahead there, or {NULL, 0} while
// another load is still reading into the slot or a dropped block's read still lands there or takes the room (claim
// again later), or when
// the slot already holds the unit's block, read, where it goes (nothing to read: ruling LR-97). Errors: US_E_VM_UNIT
// for a unit beyond the directory's; US_E_VM_BAD_HEADER for a directory entry whose block_bytes cannot hold a block
// header; US_E_MEM_BUDGET when the block does not fit between the stack's two ends (the script header's arena floor
// is too small).
US_THREADS(main)
US_MUST_CHECK us_err_t us_vm_block_slot(us_vm_t *vm, uint32_t unit, us_dma_buf_t *dst);

// The loader has read unit `unit`'s block into the slot us_vm_block_slot gave for it (asserted): a CALL of it, the
// session's start or a load's restore enters it.
US_THREADS(main)
void us_vm_block_ready(us_vm_t *vm, uint32_t unit);

// A PRELOAD of unit `unit`'s block by the running level (script.md section 2): *dst is where the loader reads its
// block_bytes, on the end of the arena the running unit's block is not at, above what that end holds and what the
// level read ahead before (a part of the script arena's device buffer on whole granules), *id its read's id (play's
// tag of it); {NULL, 0} when the level holds the block already, read or being read (nothing to read again: ruling
// LR-97), when no level runs, or when a dropped block's read still takes the room (its CALL reads it then). Errors:
// US_E_VM_UNIT for a unit beyond the directory's; US_E_VM_BAD_HEADER for a directory entry whose block_bytes cannot
// hold a block header; US_E_MEM_BUDGET when the block does not fit between the ends (the script header's arena floor)
// or the levels hold US_BUDGET_VM_PREFETCH_BLOCKS_MAX blocks read ahead already.
US_THREADS(main)
US_MUST_CHECK us_err_t us_vm_prefetch(us_vm_t *vm, uint32_t unit, us_dma_buf_t *dst, uint32_t *id);

// A PRELOAD_FOR of unit `unit`'s block for the level the running one enters by its CALL of unit `next`: as
// us_vm_prefetch, but on the end the running unit's block is at, above it (the callee's far end: its CALL of `unit`
// enters the block there once the running level's CALL of `next` has handed it over); {NULL, 0} when the running level
// holds it for `next` already. Errors: us_vm_prefetch's, and US_E_VM_UNIT for a `next` beyond the directory's.
US_THREADS(main)
US_MUST_CHECK us_err_t us_vm_prefetch_for(us_vm_t *vm, uint32_t unit, uint32_t next, us_dma_buf_t *dst, uint32_t *id);

// The loader's reply for read `id` (us_vm_prefetch's): the block is read, or the read ended short (`cancelled`: the
// block is gone; a dropped block's space is free again once its read has ended either way).
US_THREADS(main)
void us_vm_prefetch_landed(us_vm_t *vm, uint32_t id, bool cancelled);

// A block dropped while its read is out (a CALL entered one read before it, its level returned or is gone) whose read
// play has not cancelled yet: its read's id in *id; false when there is none.
US_THREADS(main)
bool us_vm_prefetch_dropped(const us_vm_t *vm, uint32_t *id);

// Play posted the cancel of read `id` (us_vm_prefetch_dropped's): its space stays taken until the reply.
US_THREADS(main)
void us_vm_prefetch_cancelling(us_vm_t *vm, uint32_t id);

// Whether a block read ahead has its read out (a load's prepare and the backlog's lookups wait until none has).
US_THREADS(main)
bool us_vm_prefetch_busy(const us_vm_t *vm);

// Drops every block read ahead (a session's start, a restore): a read one keeps its space until its cancel lands.
US_THREADS(main)
void us_vm_prefetch_reset(us_vm_t *vm);

// Forgets the running level's blocks read ahead that lie between the ends (their space is lent: us_vm_scratch): their
// units, in the order read, into units[] and the unit each was read for into next[] (US_VM_NONE: its own), at most
// `max`; returns how many. Not while a read is out (asserted).
US_THREADS(main)
uint32_t us_vm_prefetch_forget(us_vm_t *vm, uint32_t *units, uint32_t *next, uint32_t max);

// ---- site keys and the seen registry ---------------------------------------------------------------------------

// The site kind class of an op (formats.toml [key.site] kind: MSG, CHOICE, MENU, WAIT, WAIT_CLICK, SAVE_INFO), 0 for
// an op that has none.
US_THREADS(main)
uint32_t us_vm_site_kind(uint32_t code);

// The site key of the current op with kind `kind` (formats.toml [key.site]: its file's name hash and revision, the
// source offset of its site); false, and *out zero but its kind, when the unit's site table has no site at its word.
US_THREADS(main)
bool us_vm_site_key(const us_vm_t *vm, uint32_t kind, us_key_site_t *out);

// Attaches the seen registry (script.md section 5, ADR-0075): `bits` bits in `words` (play's, kept across sessions).
// Before it runs the op at a word, however it got there, the VM reads the flags of that word's seen rows in order
// ([unit.seen]; a second read of the one read last is none): the one read before is marked seen, and each flag that
// differs from the flag read before it holds one frame yield before the op starts (the original scenario loop's
// hand-off to its icon panel's thread, ruling W3-R31). A row whose bit lies beyond `bits` is US_E_VM_BAD_HEADER at
// its read. NULL: no reads (the VM's own tests).
US_THREADS(main)
void us_vm_seen_attach(us_vm_t *vm, uint32_t *words, uint32_t bits);

// The flag of the command or statement the VM read last (the current op's original command's when its row was read
// before it): what skip-read reads for a MSG (script.md section 7).
US_THREADS(main)
bool us_vm_seen_last(const us_vm_t *vm);

// ---- saves (formats.toml [save.game] position, [save.system] flags; ADR-0050, ADR-0017) ---------------------------

// Writes the VM's part of a game save's position as of the current op's start (an op with a resumable site kind
// that has not waited yet, asserted): the op's site key; the call stack's depth (u8) and, from the root up, each
// return point as the site key of its CALL with kind US_VM_SITE_RETURN; the lflag words; lwork; rng; play's `modes`
// word; the session clock (the op's virtual start, us); play's `flags` byte (bit 0 step_presented). Errors:
// US_E_SAVE_FAILED when the writer runs out of room or the op or a return point's CALL has no site (the package's
// site table lacks it: no save can be taken there).
US_THREADS(main)
US_MUST_CHECK us_err_t us_vm_position_write(const us_vm_t *vm, us_serial_t *w, uint32_t modes, uint8_t flags);

// Reads a position us_vm_position_write wrote: each site key's file and revision looked up in the script directory
// (US_E_SAVE_REVISION for a file this package lacks or of another revision), its kind and the depth checked
// (US_E_SAVE_CORRUPT), *modes and *flags returned. With `apply` it also restores the session: the variables, rng, the
// session clock at the resume op's start, the registers and system values cleared, and the restore of the call
// stack begun (us_vm_restoring): the next us_vm_run steps enter each level's block bottom-up as the loader reads it
// (a residency stall, us_vm_block_wanted), or at once where a held prepare of the same stack left it, find each
// level's site, and resume at the op (its seen rows counted as read, the flag read last its registry bit); a site the
// block lacks, or a return point that is no CALL, is US_E_SAVE_REVISION from that us_vm_run. Errors:
// US_E_SAVE_CORRUPT for bytes that are not a position.
US_THREADS(main)
US_MUST_CHECK us_err_t us_vm_position_read(us_vm_t *vm, us_serial_t *r, bool apply, uint32_t *modes, uint8_t *flags);

// Whether a position's restore is under way (its levels' blocks not all entered yet).
US_THREADS(main)
bool us_vm_restoring(const us_vm_t *vm);

// Whether the system save's state the VM holds changed since the last call (a gflag or a gwork stored with another
// value, a seen bit marked anew; ruling LR-52), which it then forgets: play tells save, whose autosave schedule learns
// of it (us_save_system_dirty). The VM itself calls no service.
US_THREADS(main)
bool us_vm_system_changed(us_vm_t *vm);

// Whether the directory has the file a site key names at the key's revision (a load's check, ADR-0017).
US_THREADS(main)
bool us_vm_key_known(const us_vm_t *vm, const us_key_site_t *key);

// ---- a load's prepare (system.md section 1, ruling LR-35; vm_prepare.c) --------------------------------------------

// Begins a load's prepare of the position `r` holds (one us_vm_position_read checked): its call stack's blocks are
// to be read into the script arena from its start, over the running session's, whose frames, variables and clock stay
// as they are (no step may run until the prepare has ended: its blocks are not there meanwhile). A load still reading
// into the running session's slot or blocks read ahead lands first; a block the slot wants is wanted again after a
// refusal. Errors: us_vm_position_read's (US_E_SAVE_CORRUPT, US_E_SAVE_REVISION), US_E_SAVE_REVISION for a stack this
// package's script arena cannot hold; nothing has changed then.
US_THREADS(main)
US_MUST_CHECK us_err_t us_vm_prepare(us_vm_t *vm, us_serial_t *r);

// The block the prepare reads next: its unit in *unit and where the loader reads its block_bytes in *dst (a part of
// the arena's device buffer on whole granules); false when none is to be read now (all read, or the running
// session's slot load still in flight). One read at a time: us_vm_prepare_landed when it has landed.
US_THREADS(main)
bool us_vm_prepare_next(us_vm_t *vm, uint32_t *unit, us_dma_buf_t *dst);

// The read us_vm_prepare_next named has landed. The record's last one: each level's site is looked up in its block
// (a return point a CALL) and the prepare is held (US_VM_PREP_HELD, us_vm_prepared); the running
// session's last one: the prepare has ended (US_VM_PREP_NONE), the session as it was.
US_THREADS(main)
void us_vm_prepare_landed(us_vm_t *vm);

// The prepare's state.
US_THREADS(main)
us_vm_prep_state_t us_vm_prepare_state(const us_vm_t *vm);

// A held prepare's outcome: US_OK when every level's site was found, US_E_SAVE_REVISION otherwise (a site the
// package's unit lacks, a return point that is no CALL).
US_THREADS(main)
US_MUST_CHECK us_err_t us_vm_prepared(const us_vm_t *vm);

// The levels of a held prepare's stack (the record's depth plus one).
US_THREADS(main)
uint32_t us_vm_prepared_levels(const us_vm_t *vm);

// The block of level `level` (0 the root's) of a held prepare's stack and its length in *bytes; NULL (and 0) beyond it
// or when no prepare is held.
US_THREADS(main)
const uint8_t *us_vm_prepared_block(const us_vm_t *vm, uint32_t level, uint32_t *bytes);

// Finds the op a site key names in a held prepare's stack (the key's file's unit among the stack's levels, then the
// site in that block's site table): decoded into *op; *on_stack tells whether the key's unit is one of the stack's
// levels (false: no block of it is resident, which is no failure).
US_THREADS(main)
bool us_vm_prepared_find(const us_vm_t *vm, const us_key_site_t *key, us_op_t *op, bool *on_stack);

// ---- a loaded backlog's lookups (text.md section 6, ruling LR-35: when the backlog view opens) -------------------

// The unit of the file a site key names at the key's revision; false when the directory has none.
US_THREADS(main)
bool us_vm_key_unit(const us_vm_t *vm, const us_key_site_t *key, uint32_t *unit);

// Where unit `unit`'s block lies on the call stack (a level's, the running unit's included): its arena offset in *at;
// false when no level runs it.
US_THREADS(main)
bool us_vm_resident(const us_vm_t *vm, uint32_t unit, uint32_t *at);

// Forgets the block a stall read into the slot (its space is lent: us_vm_scratch): its unit, UINT32_MAX
// when the slot holds none read (a slot a CALL wants stays wanted). Not while a load reads into it (asserted).
US_THREADS(main)
uint32_t us_vm_slot_forget(us_vm_t *vm);

// The arena between the call stack's two ends for unit `unit`'s block (the free space past the blocks read ahead, the
// slot's space included once us_vm_slot_forget lent it): where the loader reads it (*dst) and its arena offset (*at);
// false when it does not fit (the arena floor).
US_THREADS(main)
bool us_vm_scratch(const us_vm_t *vm, uint32_t unit, us_dma_buf_t *dst, uint32_t *at);

// The block of unit `unit` at arena offset `at` (resident or read there) and its length in *bytes.
US_THREADS(main)
const uint8_t *us_vm_arena_block(const us_vm_t *vm, uint32_t at, uint32_t unit, uint32_t *bytes);

// The word of the site with source offset `src` in unit `unit`'s block at arena offset `at` (*pc) and its code
// (*code, *words); false when its site table has none.
US_THREADS(main)
bool us_vm_arena_site(const us_vm_t *vm, uint32_t at, uint32_t unit, uint32_t src, uint32_t *pc, const uint32_t **code,
                      uint32_t *words);

// Refuses a held prepare: the running session's blocks (each level's, the slot's read block) are to be read back
// where they were (us_vm_prepare_next names them); once they have landed the prepare has ended and the session runs
// on as if no load had been tried. With none (no session entered) it ends at once.
US_THREADS(main)
void us_vm_prepare_abandon(us_vm_t *vm);

// Writes the system save's flags (formats.toml [save.system] flags): the gflag words, then gwork. Errors: the
// writer's (US_E_SAVE_FAILED).
US_THREADS(main)
US_MUST_CHECK us_err_t us_vm_flags_write(const us_vm_t *vm, us_serial_t *w);

// Reads flags us_vm_flags_write wrote, restoring them with `apply`. Errors: the reader's (US_E_SAVE_CORRUPT).
US_THREADS(main)
US_MUST_CHECK us_err_t us_vm_flags_read(us_vm_t *vm, us_serial_t *r, bool apply);

#endif // US_VM_H
