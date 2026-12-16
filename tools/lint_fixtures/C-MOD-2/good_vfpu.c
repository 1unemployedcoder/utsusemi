// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/base/psp/vfpu.c
// lint-what: the VFPU exemption of architecture.md section 2

#include <pspvfpu.h>

int us_base_vfpu_ready(void) {
    return 1;
}
