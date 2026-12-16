// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/render/bind.c
// lint-what: sceGuTexImage outside gpu

void us_render_bind(const void *p) {
    sceGuTexImage(0, 128, 128, 128, p);
}
