// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.

#include "base/us_compiler.h"

// a name the PSPSDK defines both as an import stub (an import variant of the library) and as code
// (libpspgu.a): which one a link takes depends on its library order, so it is no stub and needs a budget
void sceGuStart(int cid, void *list);

int us_audio_mix(int i);
int us_audio_mix(int i) {
    volatile char b[256];
    b[i] = 1;
    return b[0];
}

int us_audio_thread(int x);
int us_audio_thread(int x) {
    sceGuStart(0, 0);
    return us_audio_mix(x);
}
