// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/vm/vm.c
// lint-what: memory from the module arena

void *us_vm_alloc(unsigned n) {
    return us_mem_arena_take(n);
}
