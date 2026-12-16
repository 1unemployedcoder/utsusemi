// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The whole game's test EBOOT (tools/wholegame.py `ppsspp`: every session the converter's pass 9 runs, each in
// PPSSPPHeadless, its trace and capture CRCs against the host run's): the slice's driver (engine/tests/us_test_slice.h)
// with a session's plan beside the EBOOT (whole-plan.txt: its root, the state it is entered with, the answers, the
// frames at most), the runtime in test mode as the trace oracle, booted as a first boot (the timeline's start, as the
// host run boots on an empty card), every engine module, app's boot, threads and frame loop as in the product; but no
// display list reaches the GE (ge_off.c), so the emulator's software renderer, which took nine tenths of its time on
// such a run, draws nothing: what a session does on the PSP's CPU, its firmware calls and threads is all run, and its
// pixels are the slice EBOOT's to check (T-PIX). The trace and the results (trace.txt, slice.txt) go beside it.

#include "app/app.h"
#include "ge_off.h"
#include "sys/sys.h"
#include "us_test_slice.h"

int main(int argc, char *argv[]) {
    us_app_env_t env = {0};
    us_app_paths(argc > 0 ? argv[0] : NULL, &env);
    char plan[SLICE_PATH];
    (void)snprintf(plan, sizeof plan, "%swhole-plan.txt", env.root);
    us_err_t err = sl_start(plan, env.root, true) ? US_OK : US_E_IO_OPEN;
    s_sl.ge = ge_off_switch;
    sl_env(&env);
    env.first_boot = true;
    err = err == US_OK ? us_app_boot(&env) : err;
    err = err == US_OK ? us_app_threads() : err;
    while (err == US_OK && !s_sl.done && us_app_frame() == US_APP_CONTINUE) {
    }
    sl_finish(err);
    us_diag_wdog_disarm();
    us_sys_exit();
}
