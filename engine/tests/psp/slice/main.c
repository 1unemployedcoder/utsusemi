// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The slice's test EBOOT (testing.md T-SMOKE and T-PIX on the converter's real package; tools/slice.py stages it with
// the package): the runtime EBOOT in test mode, every engine module and app's boot, threads and frame loop as in the
// product, this entry in place of app/psp/app_psp.c with the slice driver's hooks (engine/tests/us_test_slice.h): the
// plan beside the EBOOT (slice-plan.txt), the trace, the dumped frames with the pixels the GE drew and the results
// (slice.txt) written beside it; app's frame recorder runs over the whole session, its counters and last frames in
// flash.log beside it at the end (render.md section 11: no stale and no raced frame where the display behaves as
// documented).

#include "app/app.h"
#include "sys/sys.h"
#include "us_test_slice.h"

static us_app_rec_t s_rec;
static char s_flash[US_APP_REC_FRAMES * 128u + 512u];

// The recorder's counters and last frames into flash.log beside the EBOOT.
static void write_flash(const char *root) {
    const uint32_t len = us_app_rec_take(&s_rec, true, s_flash, sizeof s_flash);
    char path[SLICE_PATH];
    (void)snprintf(path, sizeof path, "%sflash.log", root);
    FILE *f = fopen(path, "w");
    if (f != NULL) {
        (void)fwrite(s_flash, 1, len, f);
        (void)fclose(f);
    }
}

int main(int argc, char *argv[]) {
    us_app_env_t env = {0};
    us_app_paths(argc > 0 ? argv[0] : NULL, &env);
    char plan[SLICE_PATH];
    (void)snprintf(plan, sizeof plan, "%sslice-plan.txt", env.root);
    us_err_t err = sl_start(plan, env.root, true) ? US_OK : US_E_IO_OPEN;
    sl_env(&env);
    env.rec = &s_rec;
    err = err == US_OK ? us_app_boot(&env) : err;
    err = err == US_OK ? us_app_threads() : err;
    while (err == US_OK && !s_sl.done && us_app_frame() == US_APP_CONTINUE) {
    }
    write_flash(env.root);
    sl_finish(err);
    us_diag_wdog_disarm();
    us_sys_exit();
}
