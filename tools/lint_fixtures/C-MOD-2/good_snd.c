// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/snd/snd.c
// lint-what: snd includes and calls every family it owns

#include <pspatrac3.h>
#include <pspaudio.h>
#include <pspaudiocodec.h>
#include <pspmp3.h>
#include <pspsascore.h>
#include <psptypes.h>

int us_snd_init(void) {
    int rc = sceMp3InitResource();
    rc |= sceAtracReinit(0, 0);
    rc |= sceAudiocodecCheckNeedMem(0, 0);
    rc |= sceAudioSRCChReserve(0, 0, 0);
    rc |= __sceSasInit(0, 0, 0, 0, 0);
    return rc;
}
