// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/vm/vm.c
// lint-what: <assert.h> and assert()

#include <assert.h>

void us_vm_check(int x) {
    assert(x > 0);
}
