// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/vm/vm.c
// lint-what: file IO from vm

int us_vm_load(void) {
    return us_io_read(0, 0, 0);
}
