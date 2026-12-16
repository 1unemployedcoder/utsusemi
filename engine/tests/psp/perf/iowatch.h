// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The frame-counter build's watch on main's file and link calls (iowatch.c; engine/tests/us_test_iowatch.h): the
// entry's side.

#ifndef US_PERF_IOWATCH_H
#define US_PERF_IOWATCH_H

#include "us_test_iowatch.h"

// The watch (main writes it: the entry's hooks and the wrappers' notes of main's calls).
extern iw_t g_perf_iw;

// Starts the watch (main, first thing): the calling thread is main, `dir` the channel's folder (kept, not copied).
void iw_watch_start(const char *dir);

#endif // US_PERF_IOWATCH_H
