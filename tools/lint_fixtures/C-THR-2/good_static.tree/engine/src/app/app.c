// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.

#include "base/us_compiler.h"

US_THREADS(main) int us_app_tick(int x);
US_THREADS(main) int us_app_tick(int x) {
    return x * 2;
}

static int step(int x) {
    return us_app_tick(x);
}

int us_app_main(int x);
int us_app_main(int x) {
    return step(x);
}
