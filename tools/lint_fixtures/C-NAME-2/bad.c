// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/vm/vm.c
// lint-what: file-scope state that is not the struct s

static int counter;

int us_vm_step(void) {
    return ++counter;
}
