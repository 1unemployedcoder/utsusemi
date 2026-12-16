// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// io on macOS (io_port.h; ADR-0063): the Mac's real files by the paths io is given, a medium that the tests
// take out and put back, reads and opens the tests can make fail (io_host.h), a record of the calls, and the
// firmware's limit on descriptors open at once (spec/modules.toml runtime.io.params.firmware_open_files): an
// open or an append past it fails with the firmware's code, as on the PSP.

#include "io/host/io_host.h"

#include <fcntl.h>
#include <unistd.h>

#include "io/io_port.h"

// The code a host call that the Mac refused returns (the PSP's own codes are the firmware's).
#define HOST_FAILED (-1)
// The firmware's result for an open past its limit (resources.md section 1, measured on the PSP).
#define TOO_MANY_FILES ((int32_t)0x80020320u)
// The permissions of a created file.
#define CREATE_MODE 0644

static struct {
    bool absent;
    int32_t medium_code;
    uint32_t fail_reads;
    int32_t fail_code;
    int32_t open_code;
    uint32_t open; // descriptors open now: the reads' and an append's
    us_io_host_calls_t calls;
} s;

// Takes one of the firmware's descriptors: false when all of them are open.
static bool take(void) {
    if (s.open >= US_BUDGET_IO_FIRMWARE_OPEN_FILES) {
        s.calls.refused++;
        return false;
    }
    s.open++;
    s.calls.open_max = s.open > s.calls.open_max ? s.open : s.calls.open_max;
    return true;
}

void us_io_host_reset(void) {
    s.absent = false;
    s.medium_code = 0;
    s.fail_reads = 0;
    s.fail_code = 0;
    s.open_code = 0;
    s.calls = (us_io_host_calls_t){0, 0, 0, 0, 0, s.open, 0};
}

void us_io_host_medium(bool present) {
    s.absent = !present;
}

void us_io_host_medium_fail(int32_t code) {
    s.medium_code = code;
}

void us_io_host_fail_reads(uint32_t count, int32_t code) {
    s.fail_reads = count;
    s.fail_code = code;
}

void us_io_host_fail_opens(int32_t code) {
    s.open_code = code;
}

us_io_host_calls_t us_io_host_calls(void) {
    return s.calls;
}

int32_t us_io_port_open(const char *path) {
    s.calls.opens++;
    if (s.open_code < 0) {
        return s.open_code;
    }
    if (s.absent) {
        return HOST_FAILED;
    }
    if (!take()) {
        return TOO_MANY_FILES;
    }
    const int fd = open(path, O_RDONLY);
    s.open -= fd >= 0 ? 0u : 1u;
    return fd >= 0 ? fd : HOST_FAILED;
}

int32_t us_io_port_close(int32_t fd) {
    s.calls.closes++;
    const bool closed = close(fd) == 0;
    s.open -= closed && s.open > 0u ? 1u : 0u;
    return closed ? 0 : HOST_FAILED;
}

int32_t us_io_port_read(int32_t fd, uint32_t offset, void *dst, uint32_t bytes) {
    s.calls.reads++;
    if (s.absent) {
        return HOST_FAILED;
    }
    if (s.fail_reads > 0u) {
        s.fail_reads--;
        if (s.fail_code < 0) {
            return s.fail_code;
        }
        bytes /= 2u; // a short read
    }
    const ssize_t n = pread(fd, dst, bytes, (off_t)offset);
    return n >= 0 ? (int32_t)n : HOST_FAILED;
}

int32_t us_io_port_medium(void) {
    s.calls.queries++;
    if (s.medium_code < 0) {
        return s.medium_code;
    }
    return s.absent ? 0 : 1;
}

int32_t us_io_port_append(const char *path, const void *src, uint32_t bytes) {
    s.calls.appends++;
    if (s.absent) {
        return HOST_FAILED;
    }
    if (!take()) {
        return TOO_MANY_FILES;
    }
    const int fd = open(path, O_WRONLY | O_CREAT | O_APPEND, CREATE_MODE);
    if (fd < 0) {
        s.open--;
        return HOST_FAILED;
    }
    const ssize_t n = write(fd, src, bytes);
    const int rc = close(fd);
    s.open--;
    return n >= 0 && rc == 0 ? (int32_t)n : HOST_FAILED;
}
