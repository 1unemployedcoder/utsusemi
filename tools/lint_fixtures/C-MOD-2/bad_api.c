// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/vm/wait.c
// lint-what: a gpu firmware call (sceDisplay*) in vm

int us_vm_wait(void) {
    return sceDisplayWaitVblankStart();
}
