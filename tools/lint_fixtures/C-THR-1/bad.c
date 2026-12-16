// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/play/play.c
// lint-what: a thread started outside app

void us_play_begin(void) {
    (void)us_sys_thread_start(0);
}
