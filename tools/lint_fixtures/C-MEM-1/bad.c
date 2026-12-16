// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/vm/vm.c
// lint-what: malloc in the runtime

void *us_vm_alloc(unsigned n) {
    return malloc(n);
}
