// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/io/io.c
// lint-what: the result is kept and returned

int us_io_close(int fd) {
    int rc = sceIoClose(fd);
    return rc;
}
