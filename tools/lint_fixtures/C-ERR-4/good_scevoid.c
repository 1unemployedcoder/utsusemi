// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/mpeg/psp/mpeg_psp.c
// lint-what: a SceVoid function (psptypes.h: typedef void SceVoid) has no result to keep

void us_mpeg_port_finish(void) {
    sceMpegFinish();
}
