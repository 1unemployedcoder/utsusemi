// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.

#include "base/us_compiler.h"

struct state {
    int frame; // owner: audio
};
static struct state s;

int us_audio_thread(int x);
int us_audio_thread(int x) {
    s.frame = x;
    return s.frame;
}
