// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.

#include "base/us_compiler.h"

// an external no build measures and no library defines as a stub: its stack is unknown
int us_audio_decode_step(int frame);

int us_audio_mix(int i);
int us_audio_mix(int i) {
    volatile char b[256];
    b[i] = 1;
    return b[0];
}

int us_audio_thread(int x);
int us_audio_thread(int x) {
    return us_audio_mix(x) + us_audio_decode_step(x);
}
