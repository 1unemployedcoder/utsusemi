// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/vm/vm.c
// lint-what: state in the struct s, a const table, a file-scope static assertion

_Static_assert(sizeof(int) >= 2, "a step fits an int");

static struct {
    int counter;
} s;
static const int k_steps[2] = {1, 2};

int us_vm_step(void) {
    s.counter += k_steps[0];
    return s.counter;
}
