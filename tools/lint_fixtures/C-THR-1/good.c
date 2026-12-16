// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/app/app.c
// lint-what: app starts the threads

void us_app_boot(void) {
    (void)us_sys_thread_start(0);
}
