// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/gpu/gpu.c
// lint-what: an audio-firmware call (sceMp3*, snd's family) in gpu, another layer-1 module

int us_gpu_beep(void) {
    return sceMp3InitResource();
}
