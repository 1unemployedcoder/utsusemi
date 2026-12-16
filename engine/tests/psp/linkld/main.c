// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: psplinkusb (BSD-3-Clause, tools/versions.toml [psplinkusb]): `ld` loads a PRX and starts it with argv
// (psplink/util.c load_start_module: sceKernelLoadModule, then sceKernelStartModule with the arguments as consecutive
// strings, the PRX's path first); the PSPSDK headers (BSD). Written from those facts; no code copied.
// PSPLink's `ld` in the emulator (ruling LR-257): the smoke of a link run's end (engine/tests/psp/perf/smoke.sh).
// Started as an EBOOT, it loads program.prx from its own folder and starts it as `ld` would under PSPLink, argv the
// PRX's path and the folder (the frame-counter build's package folder: a link run), then waits for the module to leave
// the system's list, as PSPLink's shell finds a program that unloaded itself gone (tools/psp.py); linkld.txt beside it
// says what happened (`load`, `start`: the firmware's results; `gone`: 1 when the module left within the wait, 0 when
// it stayed, parked or hung; `polls`), then it exits.

#include <stdio.h>
#include <string.h>

#include <pspkernel.h>
#include <psploadexec.h>
#include <pspmodulemgr.h>

PSP_MODULE_INFO("linkld", PSP_MODULE_USER, 1, 0);
PSP_MAIN_THREAD_ATTR(THREAD_ATTR_USER);
PSP_HEAP_SIZE_KB(64);

enum { PATH_BYTES = 256, POLL_US = 100000, POLLS = 6000 }; // at most ten minutes: the smoke's emulator stops first

static char s_dir[PATH_BYTES];
static char s_prx[PATH_BYTES];
static char s_out[PATH_BYTES];
static char s_args[2 * PATH_BYTES];

// The folder of `argv0`, its last '/' kept, into s_dir; false when it does not fit.
static int folder(const char *argv0) {
    const size_t n = strlen(argv0);
    if (n >= sizeof s_dir) {
        return 0;
    }
    memcpy(s_dir, argv0, n + 1u);
    char *slash = strrchr(s_dir, '/');
    if (slash == NULL) {
        return 0;
    }
    slash[1] = '\0';
    return 1;
}

// Whether module `uid` is still in the system's list.
static int loaded(SceUID uid) {
    SceKernelModuleInfo info;
    memset(&info, 0, sizeof info);
    info.size = sizeof info;
    return sceKernelQueryModuleInfo(uid, &info) >= 0;
}

int main(int argc, char *argv[]) {
    if (argc < 1 || !folder(argv[0])) {
        sceKernelExitGame();
        return 0;
    }
    (void)snprintf(s_prx, sizeof s_prx, "%sprogram.prx", s_dir);
    (void)snprintf(s_out, sizeof s_out, "%slinkld.txt", s_dir);
    const SceUID uid = sceKernelLoadModule(s_prx, 0, NULL);
    int started = -1;
    if (uid >= 0) {
        const size_t a = strlen(s_prx) + 1u;
        const size_t b = strlen(s_dir) + 1u;
        memcpy(s_args, s_prx, a);
        memcpy(s_args + a, s_dir, b);
        int status = 0;
        started = sceKernelStartModule(uid, (SceSize)(a + b), s_args, &status, NULL);
    }
    int polls = 0;
    int gone = 0;
    for (; started >= 0 && polls < POLLS && !gone; polls++) {
        (void)sceKernelDelayThread(POLL_US);
        gone = !loaded(uid);
    }
    FILE *f = fopen(s_out, "w");
    if (f != NULL) {
        (void)fprintf(f, "load=0x%08X\nstart=0x%08X\ngone=%d\npolls=%d\n", (unsigned)uid, (unsigned)started, gone,
                      polls);
        (void)fclose(f);
    }
    sceKernelExitGame();
    return 0;
}
