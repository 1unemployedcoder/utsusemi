// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Behaviour: call orders and parameters from pspautotests and PPSSPP, as facts; P-3 audit pending (provenance.md)
// Test media next to the EBOOT (media/, written by tools/gen_media.py): whole-file loads
// into 64-byte aligned memory and the parameter file.
#ifndef BENCH_MEDIA_H
#define BENCH_MEDIA_H

#include <stddef.h>
#include <stdint.h>

#include "avmath.h"

typedef struct {
    uint8_t *data; // 64-byte aligned, NUL-terminated (size + 1 bytes allocated)
    size_t size;
} Blob;

// Path of a media file: <EBOOT dir>media/<name>.
void media_path(char *out, size_t n, const char *name);
// Loads a whole media file. 0 on success, else the negative sceIo error (or -1 for memory).
int media_load(const char *name, Blob *b);
void media_free(Blob *b);
// Loads media/params.txt into a static Params once; records media.params_rc and the
// format line. Returns NULL (and records why) if the file is missing or malformed.
const Params *media_params(void);
// Loads the media file named by params key `key` (e.g. "loop.file"); records
// <prefix>.load_rc on failure. 0 on success.
int media_load_param(const Params *p, const char *key, Blob *b);

#endif
