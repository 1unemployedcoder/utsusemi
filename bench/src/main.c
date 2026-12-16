// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// Subahibi Stage 0 hardware bench for the PSP-3000.
//
// One EBOOT runs everything in a fixed order and needs no input: memory probe, then for
// each clock (222/222/111 and 333/333/166) the Memory Stick suite and the GE suite
// (B1-B12, checksums for B13). Results go to results/<name>.txt next to the EBOOT as
// key=value lines and are flushed after every item, so an interrupted run still leaves
// everything measured so far. HOME exits at any time; X exits at the end.
//
// Built twice: the full bench (PARAM.SFO MEMSIZE=2, the pspsdk default) and a memory-only
// variant (MEMSIZE=1, -DBENCH_MEMONLY), because ARK-4 maps MEMSIZE=2 to 16 MiB of extra
// RAM and MEMSIZE=1 to the maximum (pspsdk systemctrl_se.h, note 2).
#include <stdio.h>
#include <string.h>

#include <pspiofilemgr.h>
#include <pspkernel.h>

#include "bench.h"
#ifndef BENCH_MEMONLY
#include "ge.h"
#include "gesuite.h"
#endif

PSP_MODULE_INFO("SubahibiBench", PSP_MODULE_USER, 1, 0);
PSP_MAIN_THREAD_ATTR(PSP_THREAD_ATTR_USER | PSP_THREAD_ATTR_VFPU);
PSP_MAIN_THREAD_STACK_SIZE_KB(BENCH_STACK_KB);
// A fixed libc heap: libcglue creates it before main, so a "rest of memory" heap would
// hide the free memory the probe is meant to measure. The bench's buffers need ~7 MiB.
PSP_HEAP_SIZE_KB(BENCH_HEAP_KB);

int main(int argc, char *argv[]) {
    MemEarly me;
    mem_early(&me); // before anything can allocate
    res_init();
    exit_install();
    env_setup(argc, argv);
    const int open_rc = res_open_file();
    ui_init();
    ui_status("Results: %s", open_rc == 0 ? g_env.result_path : "(cannot create file)");
    sysinfo_record();
    mem_record(&me);
    wd_start();
    res_flush();
    ui_status("Memory: app RAM ~%lld KiB (free %d KiB, largest block %d KiB)", mem_app_ram_estimate(&me) / 1024,
              me.total_free_start / 1024, me.max_free_start / 1024);

#ifdef BENCH_MEMONLY
    bench_complete();
#else
    sas_init();
    ge_init();
    ge_prepare();
    res_flush();
    for (int ci = 0; ci < 2; ci++) {
        const Clock *c = &CLOCKS[ci];
        clock_apply(c);
        res_flush();
        ui_status("== %s/%s/%d MHz ==", c->tag, c->tag, c->bus);
        ms_suite(c);
        exit_checkpoint();
        ge_suite(c);
        exit_checkpoint();
    }
    bench_complete();
#endif
    return 0;
}
