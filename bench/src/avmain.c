// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// Entry point of the Stage 0 A/V and system EBOOTs (bench/Makefile variants audio, vpsmf,
// vnal, sys, check2): shared result/screen runtime and watchdog, then one suite. Results go
// to results/<variant>_<time>.txt next to the EBOOT; HOME exits at any time.
#include <stdio.h>

#include <pspkernel.h>

#include "bench.h"

PSP_MODULE_INFO("SubahibiAV", PSP_MODULE_USER, 1, 0);
PSP_MAIN_THREAD_ATTR(PSP_THREAD_ATTR_USER | PSP_THREAD_ATTR_VFPU);
PSP_MAIN_THREAD_STACK_SIZE_KB(BENCH_STACK_KB);
PSP_HEAP_SIZE_KB(BENCH_HEAP_KB);

int main(int argc, char *argv[]) {
    res_init();
    exit_install();
    env_setup(argc, argv);
    const int open_rc = res_open_file();
    ui_init();
    ui_status("Results: %s", open_rc == 0 ? g_env.result_path : "(cannot create file)");
    sysinfo_record();
    wd_start();
    res_flush();
#if defined(BENCH_CHECK2)
    check2_suite();
#elif defined(BENCH_AUDIO)
    audio_suite();
#elif defined(BENCH_VIDEO)
    video_suite(1);
#elif defined(BENCH_SYS)
    sys_suite();
#else
#error "avmain.c needs BENCH_CHECK2, BENCH_AUDIO, BENCH_VIDEO or BENCH_SYS"
#endif
    bench_complete();
    return 0;
}
