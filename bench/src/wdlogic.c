// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
#include "wdlogic.h"

void wd_init(WdState *w, uint32_t now, uint32_t timeout_us, uint32_t gap_us) {
    w->last_feed = now;
    w->last_tick = now;
    w->timeout_us = timeout_us;
    w->gap_us = gap_us;
    w->max_stall_us = 0;
    w->max_stall_stage = 0;
    w->suspend_gaps = 0;
    w->fired = 0;
}

void wd_feed(WdState *w, uint32_t now) {
    w->last_feed = now;
}

int wd_tick(WdState *w, uint32_t now, int stage) {
    if ((uint32_t)(now - w->last_tick) > w->gap_us) {
        // The watchdog has the highest priority of the program and sleeps a fraction of
        // gap_us between ticks; not running for gap_us means the PSP was suspended (the
        // owner's sleep test) or interrupts were off. Time asleep is not a stall.
        w->last_feed = now;
        w->suspend_gaps++;
    }
    w->last_tick = now;
    // A feed stamped after `now` was read (another thread ran in between) is no stall.
    const int32_t d = (int32_t)(now - w->last_feed);
    const uint32_t stall = d > 0 ? (uint32_t)d : 0;
    if (stall > w->max_stall_us) {
        w->max_stall_us = stall;
        w->max_stall_stage = stage;
    }
    if (!w->fired && stall > w->timeout_us) {
        w->fired = 1;
        return 1;
    }
    return 0;
}
