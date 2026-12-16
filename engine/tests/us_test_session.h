// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// A test build's session started directly, with an entry state (C-TEST-1): app's own start at the session's root (as
// ui's New game starts the header's entry), then the entry state's variables stored (test_play.c's planned host run's
// order: after the start, which zeroes the session's own, before its first step), the system record not marked
// changed by them (they stand for the record a boot loaded, not the player's progress: no system save falls due for
// them). The one start of the frame-counter build's debug channel (us_test_hwlink.h hl_start, between frames) and of
// the slice's driver (us_test_slice.h, from the title's session hook).
// Included by us_test_hwlink.h and us_test_slice.h.

#ifndef US_TEST_SESSION_H
#define US_TEST_SESSION_H

#include <stdbool.h>
#include <stdint.h>

#include "app/app.h"
#include "app/app_int.h"
#include "vm/vm.h"

// Starts app's session at unit `root`, then stores the entry state's `n` variables (var word `words[i]` holds
// `values[i]`) once it plays; a refused root takes app's fatal path and stores nothing. Whether the session plays.
static inline bool ses_start(us_app_t *a, uint32_t root, const uint32_t *words, const int32_t *values, uint32_t n) {
    us_app_session_start(a, root);
    if (a->view.state != US_APP_PLAY) {
        return false;
    }
    const bool changed = a->play.vm.system_changed;
    for (uint32_t i = 0; i < n; i++) {
        us_vm_store(&a->play.vm, words[i], values[i]);
    }
    a->play.vm.system_changed = changed;
    return true;
}

#endif
