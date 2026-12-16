// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The end of a link run (rulings LR-178, LR-257; docs/design/agents.md section 7): a program PSPLink's `ld` started
// gives back everything it holds and unloads itself, so that PSPLink's shell carries on as it was. It never exits:
// PSPLink turns an exit into its reset, which suspends every user thread where it stands and reboots from the card (a
// frame-counter run whose loader was reading the card then left PSPLink silent: ruling LR-256). One mechanism for the
// programs PSPLink starts, the Check 3 program (engine/hwtest/unload.c) and the frame-counter build
// (engine/tests/psp/perf/main.c), linked into both (linkend.c); the way each ends is le_way's, which the host tests
// check (engine/tests/test_hwlink.c).

#ifndef US_LINKEND_H
#define US_LINKEND_H

#include <stdbool.h>
#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"

// How a program ends.
typedef enum le_way_t {
    LE_EXIT = 0,   // to the system menu: a program started from the XMB
    LE_UNLOAD = 1, // its module unloaded: a link run that gave everything back
    LE_PARK = 2,   // asleep, its module kept: a thread of it could still run its code once it is gone (only PSPLink's
                   // reset frees it)
} le_way_t;

// The way a program ends: one started from the XMB (`linked` false) exits; a link run unloads itself once its own
// threads have stopped what they did (`stopped`) and, after sys has given everything back, no thread of its module but
// the caller is left (`left`; UINT32_MAX: the kernel could not tell), and parks otherwise.
static inline le_way_t le_way(bool linked, bool stopped, uint32_t left) {
    if (!linked) {
        return LE_EXIT;
    }
    return stopped && left == 0u ? LE_UNLOAD : LE_PARK;
}

// What le_give_back gave back and found.
typedef struct le_end_t {
    us_err_t mpeg;         // us_mpeg_term's
    us_err_t snd;          // us_snd_term's (US_OK when snd was not up)
    uint32_t files_open;   // io's descriptors once the caller's threads had stopped
    us_err_t term;         // us_sys_term's
    uint32_t threads_left; // the module's threads but the caller's after it (UINT32_MAX: the kernel cannot tell)
    uint32_t mem_boot;     // the user partition's largest free block before boot took anything (le_boot)
    uint32_t mem_end;      // and after the giving back
} le_end_t;

// The Check 3 smoke's seeds (engine/hwtest/smoke.sh), called by le_give_back when set: one before sys gives back (a
// block sys did not give), one after (a thread started after sys's sweep).
typedef struct le_seeds_t {
    void (*before_term)(void);
    void (*after_term)(void);
} le_seeds_t;

// Notes the user partition's largest free block before boot takes anything (le_end_t mem_boot). Main, before anything
// takes memory or starts a thread.
void le_boot(void);

// Gives back what the program holds, once its own threads have stopped what they did (each returned or asleep in a
// wait): the GE drained and pspgu's callbacks into this module taken off, the movie library ended (us_mpeg_term), snd's
// decoders and SRC channel given back when `snd_up` (us_snd_term: the mixer's thread has returned), then sys's threads
// (every one of the module's but the caller), power slot, modules, memory and volatile partition (us_sys_term), the
// seeds' calls before and after it (`seeds` NULL: none); then what is left: the module's threads but the caller, the
// partition's largest free block. Nothing of the program but the caller's stack and the module's own data may be used
// after (no arena, no other thread). Main.
le_end_t le_give_back(bool snd_up, const le_seeds_t *seeds);

// Ends the program the way `way` says, `line` (NULL: none) first on stdout (PSPLink carries it to the Mac, whose
// follower ends on it: tools/pspkit/link.py ENDS): LE_UNLOAD libc's own end and the module's unload
// (us_sys_unload_self: the exit when the kernel refuses), LE_PARK asleep for ever, LE_EXIT the system menu. `emulated`:
// no PSPLink is there to return to (the Check 3 smoke, started as an EBOOT), so an unload or a park ends in the exit
// instead. Never returns. Main.
US_NORETURN void le_leave(le_way_t way, const char *line, bool emulated);

#endif // US_LINKEND_H
