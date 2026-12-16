// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The frame-counter build's watch on main's file and link calls (engine/tests/us_test_iowatch.h; lane PERFIO): every
// firmware file call the build links is wrapped here (the Makefile's `-Wl,--wrap=<call>` for each, which also checks
// after the link that no sceIo call is left unwrapped), the C library's own calls among them (fopen, fwrite, printf
// reach the firmware through these); each wrapper tells the watch of the call when main makes it, then makes it. Any
// thread calls them: only main's calls touch the watch, which main alone writes.

#include "iowatch.h"

#include <pspiofilemgr.h>
#include <pspstdio.h>
#include <pspthreadman.h>

#include "app/app.h"
#include "app/app_int.h"

iw_t g_perf_iw;
static SceUID s_main = -1; // main's thread (none before iw_watch_start: nothing is watched)

void iw_watch_start(const char *dir) {
    g_perf_iw.dir = dir;
    s_main = sceKernelGetThreadId();
}

// Whether the calling thread is main.
static bool on_main(void) {
    return s_main >= 0 && sceKernelGetThreadId() == s_main;
}

// A call of main's noted (a path's, or a descriptor's: `fd`).
static void note(iw_call_t call, const char *path, SceUID fd) {
    if (!on_main()) {
        return;
    }
    const bool playing = us_app_self()->view.state == US_APP_PLAY;
    const char *name = path != NULL              ? NULL
                       : fd == sceKernelStdout() ? "stdout"
                       : fd == sceKernelStderr() ? "stderr"
                                                 : NULL;
    iw_note(&g_perf_iw, true, playing, call, path, name);
}

SceUID __real_sceIoOpen(const char *file, int flags, SceMode mode);
int __real_sceIoClose(SceUID fd);
int __real_sceIoRead(SceUID fd, void *data, SceSize size);
int __real_sceIoWrite(SceUID fd, const void *data, SceSize size);
SceOff __real_sceIoLseek(SceUID fd, SceOff offset, int whence);
int __real_sceIoRemove(const char *file);
int __real_sceIoMkdir(const char *dir, SceMode mode);
int __real_sceIoChdir(const char *path);
int __real_sceIoGetstat(const char *file, SceIoStat *stat);
SceUID __real_sceIoDopen(const char *dirname);
int __real_sceIoDread(SceUID fd, SceIoDirent *dir);
int __real_sceIoDclose(SceUID fd);
int __real_sceIoDevctl(const char *dev, unsigned int cmd, void *indata, int inlen, void *outdata, int outlen);

SceUID __wrap_sceIoOpen(const char *file, int flags, SceMode mode);
int __wrap_sceIoClose(SceUID fd);
int __wrap_sceIoRead(SceUID fd, void *data, SceSize size);
int __wrap_sceIoWrite(SceUID fd, const void *data, SceSize size);
SceOff __wrap_sceIoLseek(SceUID fd, SceOff offset, int whence);
int __wrap_sceIoRemove(const char *file);
int __wrap_sceIoMkdir(const char *dir, SceMode mode);
int __wrap_sceIoChdir(const char *path);
int __wrap_sceIoGetstat(const char *file, SceIoStat *stat);
SceUID __wrap_sceIoDopen(const char *dirname);
int __wrap_sceIoDread(SceUID fd, SceIoDirent *dir);
int __wrap_sceIoDclose(SceUID fd);
int __wrap_sceIoDevctl(const char *dev, unsigned int cmd, void *indata, int inlen, void *outdata, int outlen);

SceUID __wrap_sceIoOpen(const char *file, int flags, SceMode mode) {
    note(IW_OPEN, file, -1);
    return __real_sceIoOpen(file, flags, mode);
}

int __wrap_sceIoClose(SceUID fd) {
    note(IW_CLOSE, NULL, fd);
    return __real_sceIoClose(fd);
}

int __wrap_sceIoRead(SceUID fd, void *data, SceSize size) {
    note(IW_READ, NULL, fd);
    return __real_sceIoRead(fd, data, size);
}

int __wrap_sceIoWrite(SceUID fd, const void *data, SceSize size) {
    note(IW_WRITE, NULL, fd);
    return __real_sceIoWrite(fd, data, size);
}

SceOff __wrap_sceIoLseek(SceUID fd, SceOff offset, int whence) {
    note(IW_LSEEK, NULL, fd);
    return __real_sceIoLseek(fd, offset, whence);
}

int __wrap_sceIoRemove(const char *file) {
    note(IW_REMOVE, file, -1);
    return __real_sceIoRemove(file);
}

int __wrap_sceIoMkdir(const char *dir, SceMode mode) {
    note(IW_MKDIR, dir, -1);
    return __real_sceIoMkdir(dir, mode);
}

int __wrap_sceIoChdir(const char *path) {
    note(IW_CHDIR, path, -1);
    return __real_sceIoChdir(path);
}

int __wrap_sceIoGetstat(const char *file, SceIoStat *stat) {
    note(IW_GETSTAT, file, -1);
    return __real_sceIoGetstat(file, stat);
}

SceUID __wrap_sceIoDopen(const char *dirname) {
    note(IW_DOPEN, dirname, -1);
    return __real_sceIoDopen(dirname);
}

int __wrap_sceIoDread(SceUID fd, SceIoDirent *dir) {
    note(IW_DREAD, NULL, fd);
    return __real_sceIoDread(fd, dir);
}

int __wrap_sceIoDclose(SceUID fd) {
    note(IW_DCLOSE, NULL, fd);
    return __real_sceIoDclose(fd);
}

int __wrap_sceIoDevctl(const char *dev, unsigned int cmd, void *indata, int inlen, void *outdata, int outlen) {
    note(IW_DEVCTL, dev, -1);
    return __real_sceIoDevctl(dev, cmd, indata, inlen, outdata, outlen);
}
