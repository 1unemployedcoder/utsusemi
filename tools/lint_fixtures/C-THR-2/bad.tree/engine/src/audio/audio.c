// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.

#include "base/us_compiler.h"

int us_app_tick(int x);
struct state {
    int frame; // owner: main
};
static struct state s;

int us_audio_thread(int x);
int us_audio_thread(int x) {
    s.frame = x;
    return us_app_tick(x);
}
