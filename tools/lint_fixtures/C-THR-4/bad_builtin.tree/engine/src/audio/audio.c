// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.

#include "base/us_compiler.h"

typedef struct us_audio_rec_t {
    unsigned w[64];
} us_audio_rec_t;

int us_audio_thread(us_audio_rec_t *rec, int x);
int us_audio_thread(us_audio_rec_t *rec, int x) {
    *rec = (us_audio_rec_t){{0}};
    return x;
}
