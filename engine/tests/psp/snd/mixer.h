// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The snd smoke's audio part (mixer.c beside this file): the mixer over the synthetic package in `dir`.

#ifndef MIXER_H
#define MIXER_H

#include <stdio.h>

// Runs the audio checks, writing audio.<check>=pass|fail lines to `out`; the failures.
int audio_smoke(FILE *out, const char *dir);

#endif // MIXER_H
