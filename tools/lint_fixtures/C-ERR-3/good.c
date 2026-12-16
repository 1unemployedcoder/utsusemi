// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/vm/vm.c
// lint-what: US_ASSERT

#include "base/base.h"

void us_vm_check(int x) {
    US_ASSERT(x > 0);
}
