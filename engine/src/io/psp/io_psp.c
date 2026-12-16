// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Format facts: the PSPSDK headers (BSD): pspiofilemgr.h, and pspmscm.h's MScmIsMediumInserted (the Memory
// Stick presence query: a devctl to the stick's host controller, status 1 = inserted); written from them,
// no code copied.
// io on the firmware (io_port.h): open, close, seek and read, the medium's presence, the append.

#include <pspiofilemgr.h>
#include <pspiofilemgr_fcntl.h>

#include "io/io_port.h"

// The Memory Stick host controller and its "is a medium inserted" query (pspmscm.h).
#define MS_DEVICE   "mscmhc0:"
#define MS_INSERTED 0x02025806u
// The permissions of a created file, as the PSP's own utilities create them.
#define CREATE_MODE 0777

int32_t us_io_port_open(const char *path) {
    return sceIoOpen(path, PSP_O_RDONLY, 0);
}

int32_t us_io_port_close(int32_t fd) {
    return sceIoClose(fd);
}

int32_t us_io_port_read(int32_t fd, uint32_t offset, void *dst, uint32_t bytes) {
    const SceOff at = sceIoLseek(fd, (SceOff)offset, PSP_SEEK_SET);
    if (at < 0) {
        return (int32_t)at; // the firmware's code sits in the low word of a negative offset
    }
    if (at != (SceOff)offset) {
        return 0; // a seek past the end: nothing read
    }
    return sceIoRead(fd, dst, (SceSize)bytes);
}

int32_t us_io_port_medium(void) {
    int status = 0;
    const int rc = sceIoDevctl(MS_DEVICE, MS_INSERTED, NULL, 0, &status, (int)sizeof status);
    if (rc < 0) {
        return rc;
    }
    return status == 1 ? 1 : 0;
}

int32_t us_io_port_append(const char *path, const void *src, uint32_t bytes) {
    const SceUID fd = sceIoOpen(path, PSP_O_WRONLY | PSP_O_CREAT | PSP_O_APPEND, CREATE_MODE);
    if (fd < 0) {
        return fd;
    }
    const int n = sceIoWrite(fd, src, (SceSize)bytes);
    const int rc = sceIoClose(fd);
    if (n < 0) {
        return n;
    }
    return rc < 0 ? rc : n;
}
