// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// io's private seam between the logic both platforms share (io.c) and the platform itself: every function
// here is implemented twice, by io/psp/io_psp.c on the firmware and by io/host/io_host.c on macOS. Results
// are the firmware's raw codes (negative: an error); io.c turns them into us_err_t and keeps the last
// failing one. Not a public header: only io includes it.

#ifndef US_IO_PORT_H
#define US_IO_PORT_H

#include "io/io.h"

// Opens `path` for reading: a descriptor, or a negative code.
US_THREADS(main, loader)
int32_t us_io_port_open(const char *path);

// Closes descriptor `fd`; its result code.
US_THREADS(main, loader)
int32_t us_io_port_close(int32_t fd);

// Reads `bytes` at byte `offset` of `fd` into `dst`: the bytes read (fewer at the file's end), or a
// negative code.
US_THREADS(main, loader)
int32_t us_io_port_read(int32_t fd, uint32_t offset, void *dst, uint32_t bytes);

// The medium's presence: 1 present, 0 absent, or a negative code when the firmware cannot tell.
US_THREADS(main, loader)
int32_t us_io_port_medium(void);

// Appends `bytes` at `src` to `path`, creating it: the bytes written, or a negative code.
US_THREADS(any)
int32_t us_io_port_append(const char *path, const void *src, uint32_t bytes);

#endif // US_IO_PORT_H
