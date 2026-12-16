// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/gpu/gpu.c
// lint-what: gpu (layer 1) includes PSPSDK and calls its own family

#include <pspgu.h>

int us_gpu_init(void) {
    return sceGuInit();
}
