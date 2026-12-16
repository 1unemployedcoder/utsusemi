// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Invariant checks kept in release builds and the fatal path they end in (docs/design/style.md C-ERR-3,
// ADR-0053): US_ASSERT stops the program through us_panic, which hands the stop to the panic hook the
// application registers at boot (the error screen, the crash record, the exit), and traps if the hook
// returns or none is registered. base knows no platform, so the hook is how a stop reaches one.

#ifndef US_ASSERT_H
#define US_ASSERT_H

#include <stdint.h>

#include "base/us_compiler.h"
#include "base/us_errors.h"

// One fatal stop: the error, and the source file's base name and line where it was detected (for an
// assertion the file and line of the US_ASSERT; the file name is the crash record's file id).
typedef struct us_panic_t {
    us_err_t err;     // a fatal error of spec/errors.toml, US_E_ASSERT for a failed US_ASSERT
    const char *file; // the source file's base name (US_FILE_NAME), never NULL
    uint32_t line;    // the line in that file
} us_panic_t;

// The platform's fatal path, registered by the application: shows the error screen and writes the crash
// record as the stopping thread allows, then exits. It must not return; if it does, us_panic traps.
typedef void (*us_panic_hook_t)(const us_panic_t *panic);

// Registers the hook every later us_panic calls (NULL removes it: a panic then traps at once). Called by
// the application at boot before it starts the other threads; the store is published to them.
US_THREADS(main)
void us_panic_set_hook(us_panic_hook_t hook);

// Stops the program: calls the registered hook once with (err, file, line) and traps when the hook
// returns, when none is registered, or when a panic happens inside the hook. Never returns. Any thread.
US_THREADS(any)
US_NORETURN void us_panic(us_err_t err, const char *file, uint32_t line);

// Checks an invariant `cond` (an expression without side effects, C-ERR-3) in every build: when it is
// false the program stops with US_E_ASSERT and this file's name and line. Any thread.
#define US_ASSERT(cond) (US_LIKELY(cond) ? (void)0 : us_panic(US_E_ASSERT, US_FILE_NAME, (uint32_t)__LINE__))

#endif // US_ASSERT_H
