// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The end of a link run (README.md beside this file, rulings LR-178, LR-257): the program PSPLink's `ld` started gives
// back everything it holds and unloads itself through the mechanism every program PSPLink starts ends by
// (engine/tests/psp/linkend.h), so PSPLink's shell carries on as it was and the next link run needs no `reset` (a reset
// beside a parked run whose mixer, loader and reader still ran left PSPLink silent on the night of 2026-12-10). Here:
// the load stopped first (load.c: the mixer halted, the reader stopped, the loader's files closed), each step and check
// recorded (c3.link.*), the smoke's seeds put between them; then the end line on stdout (tools/pspkit/link.py
// UNLOADED) and the unload. A thread that did not stop, or one left after sys's sweep, could still run this module's
// code once it is gone: the program then parks instead (the load already stopped), and says so on stdout (PARKED). The
// emulator, which has no PSPLink, runs every step but the unload and ends the run.

#include <pspsysmem.h>
#include <pspthreadman.h>

#include "diag/diag.h"
#include "hw.h"
#include "hw_int.h"
#include "linkend.h"
#include "sys/sys.h"

#define STOP_WAIT_MS 2000u // each thread's wait to stop (a grain, a chunk's read: tens of milliseconds)
#define LEAK_BYTES   65536u

static bool s_ending; // hw_link_end has begun (a failed assert inside it parks)

void hw_link_boot(void) {
    le_boot();
}

// The smoke's seed of a thread us_sys_term did not end: it sleeps, started after the sweep.
static int stray(SceSize args, void *argp) {
    (void)args;
    (void)argp;
    return sceKernelSleepThread();
}

// Before sys gives back: the record of the attempt written (a hang inside it leaves it), and the smoke's seed of a
// block sys did not give (us_sys_term cannot free it).
static void before_term(void) {
    if (hw_seed("c3.link.leak", 0u) != 0u) {
        (void)sceKernelAllocPartitionMemory(2, "c3leak", PSP_SMEM_Low, LEAK_BYTES, NULL);
    }
    hw_put("c3.link.end", "unloading");
    hw_flush();
}

// After sys's sweep: the smoke's seed of a thread it did not end.
static void after_term(void) {
    if (hw_seed("c3.link.stray", 0u) != 0u) {
        const SceUID th = sceKernelCreateThread("c3stray", stray, 0x30, 0x1000, PSP_THREAD_ATTR_USER, NULL);
        (void)sceKernelStartThread(th, 0, NULL);
    }
}

// Parked (the load stopped, or asked to): the reason recorded, then le_leave's park.
US_NORETURN static void park(const char *why) {
    hw_put("c3.link.end", why);
    hw_flush();
    le_leave(LE_PARK, "check3: link run parked", hw_smoke());
}

void hw_link_end(void) {
    if (s_ending) {
        park("parked: an assert failed while the run ended (c3.panic): tools/psp.sh reset");
    }
    s_ending = true;
    us_diag_wdog_disarm();
    const bool stopped = hw_load_stop(hw_seed("c3.link.stop_wait_ms", STOP_WAIT_MS)); // the smoke's seed: no wait
    if (!stopped) {
        park("parked: a thread did not stop (c3.link.stop.*): tools/psp.sh reset");
    }
    static const le_seeds_t seeds = {.before_term = before_term, .after_term = after_term};
    const le_end_t e = le_give_back(hw_snd_up(), &seeds);
    hw_put("c3.link.ge", "drained, callbacks off");
    hw_put("c3.link.mpeg_term", us_err_name(e.mpeg));
    if (hw_snd_up()) {
        hw_put("c3.link.snd_term", us_err_name(e.snd));
    }
    hw_put_u("c3.link.files_open", e.files_open);
    hw_put("c3.link.term", us_err_name(e.term));
    hw_put_u("c3.link.threads_left", e.threads_left);
    hw_put_u("c3.link.mem_boot", e.mem_boot);
    hw_put_u("c3.link.mem_end", e.mem_end);
    hw_verdict("c3.link.threads_gone", e.threads_left == 0u,
               "a thread of this module is still there after us_sys_term");
    hw_verdict("c3.link.mem_back", e.mem_end == e.mem_boot,
               "the user partition's largest free block is not what it was before boot (a block left taken)");
    if (le_way(true, stopped, e.threads_left) != LE_UNLOAD) {
        park("parked: a thread of this module is left (c3.link.threads_left): tools/psp.sh reset");
    }
    hw_put("c3.link.end", "unloaded");
    hw_flush();
    le_leave(LE_UNLOAD, "check3: link run unloaded", hw_smoke());
}
