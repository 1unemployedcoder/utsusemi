// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/render/upload.c
// lint-what: raw data-cache writeback outside sys

void us_render_upload(const void *p, unsigned n) {
    sceKernelDcacheWritebackRange(p, n);
}
