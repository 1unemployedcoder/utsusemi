// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.

#include "base/us_compiler.h"

// a firmware import stub, defined by the PSPSDK only as a stub: 0 bytes without a budget
int sceKernelDelayThread(unsigned int delay);

int us_audio_mix(int i);
int us_audio_mix(int i) {
    volatile char b[256];
    b[i] = 1;
    return b[0];
}

int us_audio_thread(int x);
int us_audio_thread(int x) {
    return us_audio_mix(x) + sceKernelDelayThread(1000);
}
