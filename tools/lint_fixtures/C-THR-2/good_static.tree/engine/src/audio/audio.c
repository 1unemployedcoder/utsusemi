// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.

#include "base/us_compiler.h"

US_THREADS(audio)
static int step(int x) {
    return x + 1;
}

int us_audio_thread(int x);
int us_audio_thread(int x) {
    return step(x);
}
