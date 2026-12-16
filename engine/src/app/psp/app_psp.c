// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The runtime EBOOT's entry (architecture.md section 8): the C runtime calls `main` on the main thread, whose priority,
// stack and heap sys/psp/module_info.c gives; the package lies beside the EBOOT. Only the PSP build links it (the host
// build's programs are the tests, each with its own main), and a test EBOOT gives its own entry instead.

#include <stddef.h>

#include "app/app.h"

static us_app_env_t s;

int main(int argc, char *argv[]) {
    us_app_paths(argc > 0 ? argv[0] : NULL, &s);
    us_app_run(&s);
}
