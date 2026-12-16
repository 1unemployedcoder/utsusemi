// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/io/io.c
// lint-what: the result of sceIoClose is discarded

void us_io_close(int fd) {
    sceIoClose(fd);
}
