// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/pad/pad.c
// lint-what: a firmware call of a family no module owns, in a layer-1 module

int us_pad_volume(void) {
    return sceImposeGetParam(0);
}
