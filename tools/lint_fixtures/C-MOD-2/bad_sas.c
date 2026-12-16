// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/mpeg/mpeg.c
// lint-what: the SAS core (__sceSas*, snd's family as PSPSDK spells it) called from mpeg

int us_mpeg_mix(void) {
    return __sceSasCore(0, 0);
}
