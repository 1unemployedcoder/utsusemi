// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/loader/loader.c
// lint-what: file IO from the loader

int us_loader_step(void) {
    return us_io_read(0, 0, 0);
}
