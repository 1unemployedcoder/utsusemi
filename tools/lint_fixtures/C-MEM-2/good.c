// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/sys/dma.c
// lint-what: sys owns cache maintenance

void us_sys_dma_to_device(const void *p, unsigned n) {
    sceKernelDcacheWritebackRange(p, n);
}
