// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.

#include "base/us_compiler.h"

int us_audio_sum(int n);
int us_audio_sum(int n) {
    int v[n];
    for (int i = 0; i < n; i++) {
        v[i] = i;
    }
    return v[n - 1];
}

int us_audio_walk(int n);
int us_audio_walk(int n) {
    volatile int x = n;
    if (n > 0) {
        (void)us_audio_walk(n - 1);
    }
    return x;
}

int us_audio_big(int i);
int us_audio_big(int i) {
    volatile char b[4096];
    b[i] = 1;
    return b[0];
}

int us_audio_thread(int x);
int us_audio_thread(int x) {
    return us_audio_sum(x) + us_audio_walk(x) + us_audio_big(x);
}
