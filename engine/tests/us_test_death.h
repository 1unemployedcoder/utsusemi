// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Death tests for the host test programs (C-TEST-1): a US_ASSERT or a us_panic stops the program, so the
// code that should stop runs in a child process. The child's panic hook reports each call through a pipe
// and returns, as a hook must not; the trap us_panic then reaches is caught and reported too, and the
// child ends itself with SIGKILL (no crash report). The parent reads what happened. The child runs at most
// US_TEST_CHILD_SECONDS (us_test.h): one that runs past it is ended and fails the test.

#ifndef US_TEST_DEATH_H
#define US_TEST_DEATH_H

#include <signal.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/wait.h>
#include <unistd.h>

#include "base/us_assert.h"
#include "us_test.h"

// What a child did: how often the panic hook ran, the first call's panic, whether it then trapped, and
// whether the code returned without stopping.
typedef struct us_test_death_t {
    int hook_calls;
    us_err_t err;
    uint32_t line;
    char file[64];
    bool trapped;
    bool returned;
} us_test_death_t;

typedef struct us_test_death_rec_t {
    int32_t err;
    uint32_t line;
    char file[64];
} us_test_death_rec_t;

static int s_death_fd = -1;
static bool s_death_nested;

static void us_test_death_hook(const us_panic_t *p) {
    us_test_death_rec_t rec = {.err = (int32_t)p->err, .line = p->line, .file = {0}};
    for (size_t i = 0; i + 1 < sizeof rec.file && p->file[i] != '\0'; i++) {
        rec.file[i] = p->file[i];
    }
    (void)write(s_death_fd, "P", 1);
    (void)write(s_death_fd, &rec, sizeof rec);
    if (s_death_nested) {
        us_panic(US_E_WATCHDOG, "nested", 1u); // a panic inside the hook must trap, not re-enter it
    }
}

static void us_test_death_trap(int sig) {
    (void)sig;
    (void)write(s_death_fd, "T", 1);
    (void)kill(getpid(), SIGKILL);
}

// Runs fn() in a child with the reporting hook (`hook` false: no hook registered; `nested`: the hook panics
// again) and returns what happened.
static us_test_death_t us_test_death(void (*fn)(void), bool hook, bool nested) {
    us_test_death_t d = {0};
    int fds[2];
    if (pipe(fds) != 0) {
        return d;
    }
    const pid_t pid = fork();
    if (pid == 0) {
        us_test_child_bound(US_TEST_CHILD_SECONDS);
        (void)close(fds[0]);
        s_death_fd = fds[1];
        s_death_nested = nested;
        struct sigaction sa = {0};
        sa.sa_handler = us_test_death_trap;
        (void)sigaction(SIGTRAP, &sa, NULL);
        (void)sigaction(SIGILL, &sa, NULL);
        us_panic_set_hook(hook ? us_test_death_hook : NULL);
        fn();
        (void)write(fds[1], "R", 1);
        (void)kill(getpid(), SIGKILL);
    }
    (void)close(fds[1]);
    char tag = 0;
    while (pid > 0 && read(fds[0], &tag, 1) == 1) {
        if (tag == 'P') {
            us_test_death_rec_t rec;
            if (read(fds[0], &rec, sizeof rec) != (ssize_t)sizeof rec) {
                break;
            }
            if (d.hook_calls++ == 0) {
                d.err = (us_err_t)rec.err;
                d.line = rec.line;
                for (size_t i = 0; i < sizeof d.file; i++) {
                    d.file[i] = rec.file[i];
                }
            }
        } else if (tag == 'T') {
            d.trapped = true;
        } else if (tag == 'R') {
            d.returned = true;
        }
    }
    (void)close(fds[0]);
    int status = 0;
    if (pid > 0) {
        (void)waitpid(pid, &status, 0);
    }
    if (us_test_child_timed_out(status, "death test")) {
        us_test_fail(__FILE__, __LINE__, "the death test's child ran past its bound");
    }
    return d;
}

#endif // US_TEST_DEATH_H
