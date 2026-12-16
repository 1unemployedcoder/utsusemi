// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// Pure logic of the bench watchdog (runtime.c runs it in a high-priority thread). Times are
// the low 32 bits of the system clock in microseconds: every difference is taken in uint32_t
// arithmetic, so the 71-minute wrap is harmless for intervals shorter than that, and each
// value is written with one 32-bit store (the main thread feeds, the watchdog reads).
// No PSPSDK dependency; unit-tested on the host (tests/av_tests.c).
#ifndef BENCH_WDLOGIC_H
#define BENCH_WDLOGIC_H

#include <stdint.h>

typedef struct {
    volatile uint32_t last_feed; // written by the main thread (wd_feed)
    uint32_t last_tick;          // watchdog thread only
    uint32_t timeout_us;         // no feed for this long -> fire
    uint32_t gap_us;             // the watchdog itself did not run for this long -> the PSP was
                                 // asleep (or nothing ran): restart the stall clock
    uint32_t max_stall_us;       // longest stall observed (telemetry for the timeout margin)
    int max_stall_stage;         // breadcrumb number when that stall was observed
    int suspend_gaps;            // how many gaps were treated as a suspend
    int fired;
} WdState;

void wd_init(WdState *w, uint32_t now, uint32_t timeout_us, uint32_t gap_us);
// Main thread: progress was made.
void wd_feed(WdState *w, uint32_t now);
// Watchdog thread, called periodically (much more often than gap_us). `stage` is the current
// breadcrumb number (recorded with the longest stall). Returns 1 exactly once: when the main
// thread has not fed for timeout_us of awake time.
int wd_tick(WdState *w, uint32_t now, int stage);

#endif
