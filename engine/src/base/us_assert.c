// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The fatal path of US_ASSERT and of every stop that cannot return an error (us_assert.h): the hook the
// application registers, called once, then a trap.

#include "base/us_assert.h"

#include <stddef.h>

static struct {
    us_panic_hook_t panic_hook; // owner: main
    // Set by the first panic of any thread: a panic inside the hook, or a second thread's panic while the
    // first runs its hook, traps at once instead of entering the hook again. Written by whichever thread
    // panics, so it carries no owner; two threads failing within the same instant may both enter the hook.
    uint32_t panicking;
} s;

void us_panic_set_hook(us_panic_hook_t hook) {
    US_STORE_REL(&s.panic_hook, hook);
}

void us_panic(us_err_t err, const char *file, uint32_t line) {
    us_panic_hook_t hook = US_LOAD_ACQ(&s.panic_hook);
    if (hook != NULL && US_LOAD_ACQ(&s.panicking) == 0u) {
        US_STORE_REL(&s.panicking, 1u);
        const us_panic_t panic = {err, file != NULL ? file : "?", line};
        hook(&panic);
    }
    US_TRAP();
}
