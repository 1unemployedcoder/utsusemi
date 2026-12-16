// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/vm/vm.c
// lint-what: includes a header gen does not declare public (the error codes live in base)

#include "gen/us_errors.h"

int us_vm_step(void) {
    return 0;
}
