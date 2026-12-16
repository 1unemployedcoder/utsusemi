// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/mpeg/mpeg.c
// lint-what: mpeg includes and calls the Media Engine video families it owns

#include <pspmpeg.h>
#include <pspvideocodec.h>

int us_mpeg_init(void) {
    int rc = sceMpegInit();
    rc |= sceVideocodecOpen(0, 0);
    return rc;
}
