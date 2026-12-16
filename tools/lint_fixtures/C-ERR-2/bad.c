// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/vm/vm.c
// lint-what: exit() instead of an error code

void us_vm_fail(void) {
    exit(1);
}
