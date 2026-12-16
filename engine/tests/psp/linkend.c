// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: psplinkusb (BSD-3-Clause, tools/versions.toml [psplinkusb]): its loader ends itself with
// sceKernelSelfStopUnloadModule (bootstrap/main.c), its `kill` ends a module's threads before unloading it
// (psplink/shell.c kill_cmd; a thread is the module's when its entry lies in it, util.c psplinkReferThreadsByModule),
// `ld` starts a module with sceKernelLoadModule and sceKernelStartModule (util.c load_start_module), and its exit hook
// resets PSPLink (psplink/main.c exit_reset, psplinkReset: every user thread suspended, then sceKernelLoadExecVSHMs2);
// PSPSDK's crt0_prx (BSD) runs _fini and __libcglue_deinit before its own sceKernelSelfStopUnloadModule. Written from
// those facts; no code copied.
// The end of a link run (linkend.h), the Check 3 program's (engine/hwtest/unload.c, ruling LR-178) made the one both
// programs PSPLink starts end by (ruling LR-257).

#include "linkend.h"

#include <stdio.h>

#include <pspge.h>
#include <pspgu.h>
#include <pspmodulemgr.h>
#include <pspthreadman.h>

#include "io/io.h"
#include "mpeg/mpeg.h"
#include "snd/snd.h"
#include "sys/sys.h"

// libc's end, as PSPSDK's crt0_prx _exit runs it before it unloads its module (libcglue: the heap, the locks)
extern void _fini(void);
extern void __libcglue_deinit(void);

#define THREADS_MAX 128 // the thread ids looked through: the system's (about twenty) and the program's

static uint32_t s_boot_free; // the user partition's largest free block before boot took anything

void le_boot(void) {
    s_boot_free = us_sys_mem_max_free();
}

// The threads of this module but the caller's: the check of us_sys_term's sweep from outside sys.
static uint32_t threads_left(void) {
    const int mine = sceKernelGetModuleIdByAddress((const void *)(uintptr_t)&threads_left);
    SceUID ids[THREADS_MAX];
    int n = 0;
    if (mine < 0 || sceKernelGetThreadmanIdList(SCE_KERNEL_TMID_Thread, ids, THREADS_MAX, &n) < 0) {
        return UINT32_MAX; // unknown: counted as left
    }
    const SceUID self = sceKernelGetThreadId();
    uint32_t left = 0;
    for (int i = 0; i < n && i < THREADS_MAX; i++) {
        SceKernelThreadInfo info = {.size = sizeof info};
        if (ids[i] != self && sceKernelReferThreadStatus(ids[i], &info) >= 0 &&
            sceKernelGetModuleIdByAddress((const void *)(uintptr_t)info.entry) == mine) {
            left++;
        }
    }
    return left;
}

le_end_t le_give_back(bool snd_up, const le_seeds_t *seeds) {
    le_end_t e = {.mem_boot = s_boot_free};
    (void)sceGeDrawSync(0); // no list left running
    sceGuTerm();            // pspgu's GE callbacks, this module's code, taken off
    e.mpeg = us_mpeg_term();
    e.snd = snd_up ? us_snd_term() : US_OK;
    e.files_open = us_io_stats().descriptors;
    if (seeds != NULL && seeds->before_term != NULL) {
        seeds->before_term();
    }
    e.term = us_sys_term();
    if (seeds != NULL && seeds->after_term != NULL) {
        seeds->after_term();
    }
    e.threads_left = threads_left();
    e.mem_end = us_sys_mem_max_free();
    return e;
}

void le_leave(le_way_t way, const char *line, bool emulated) {
    if (line != NULL) {
        (void)printf("%s\n", line);
        (void)fflush(stdout);
    }
    if (way == LE_EXIT || emulated) {
        us_sys_exit();
    }
    if (way == LE_PARK) {
        for (;;) {
            us_sys_sleep_us(1000000u);
        }
    }
    _fini();
    __libcglue_deinit(); // no libc after this
    us_sys_unload_self();
}
