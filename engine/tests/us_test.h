// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The runtime's host test framework (docs/design/style.md C-TEST-1): checks that count failures
// and name the failed condition, no external dependency. A test program returns
// us_test_result() from main: 0 when every check held.

#ifndef US_TEST_H
#define US_TEST_H

#include <signal.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/wait.h>
#include <unistd.h>

static int s_test_failures;

static inline void us_test_fail(const char *file, int line, const char *what) {
    s_test_failures++;
    (void)printf("%s:%d: FAIL %s\n", file, line, what);
}

// Checks a condition; a failure prints the file, the line and the condition's text.
#define US_TEST_CHECK(cond) ((cond) ? (void)0 : us_test_fail(__FILE__, __LINE__, #cond))

// Copies `a` then `b` into the `room` bytes at `out`, cut to fit, terminated. The C library's string and
// memory copies are what clang-tidy's insecure-API check refuses on the host, so tests copy with these.
static inline void us_test_join(char *out, size_t room, const char *a, const char *b) {
    size_t n = 0;
    for (const char *p = a; *p != '\0' && n + 1u < room; p++) {
        out[n++] = *p;
    }
    for (const char *p = b; *p != '\0' && n + 1u < room; p++) {
        out[n++] = *p;
    }
    if (room > 0u) {
        out[n] = '\0';
    }
}

// Sets `bytes` bytes at `p` to `v`.
static inline void us_test_fill(void *p, uint8_t v, size_t bytes) {
    for (size_t i = 0; i < bytes; i++) {
        ((uint8_t *)p)[i] = v;
    }
}

// Copies `bytes` bytes from `src` to `dst`.
static inline void us_test_copy(void *dst, const void *src, size_t bytes) {
    for (size_t i = 0; i < bytes; i++) {
        ((uint8_t *)dst)[i] = ((const uint8_t *)src)[i];
    }
}

// A forked child's bound in seconds. Every fork helper (us_test_app.h `child`, us_test_death.h, audio_fixture.h and
// test_video.c `isolated`) arms it in the child before the test's code runs, so a child that never ends dies of
// SIGALRM: its parent then reads the end of the child's pipe or its status and fails the test, where it would wait
// forever. The gate bounds every test program as a whole too (tools/hosttests.py).
#define US_TEST_CHILD_SECONDS 60u

// Arms the bound in a forked child (`seconds`: US_TEST_CHILD_SECONDS but in the bound's own test). The parent's alarm,
// if any, is not the child's: fork does not inherit it.
static inline void us_test_child_bound(unsigned seconds) {
    (void)alarm(seconds);
}

// Whether a child's wait status says its bound ended it; if so, prints that, naming `name`.
static inline bool us_test_child_timed_out(int status, const char *name) {
    if (!WIFSIGNALED(status) || WTERMSIG(status) != SIGALRM) {
        return false;
    }
    (void)printf("%s: the child ran past its bound and was ended (SIGALRM)\n", name);
    return true;
}

static inline int us_test_result(const char *name) {
    (void)printf("%s: %s\n", name, s_test_failures == 0 ? "all checks passed" : "FAILED");
    return s_test_failures == 0 ? 0 : 1;
}

#endif // US_TEST_H
