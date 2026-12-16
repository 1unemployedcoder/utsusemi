// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// Linked by tools/psp.mk (ADR-0089). libcglue's __libcglue_init calls __libpthreadglue_init; the
// weak default in libcglue starts pthread-embedded (LGPL). This strong definition does nothing,
// so the linker never pulls that member, and newlib is used from the main thread only (C-THR-4).

void __libpthreadglue_init(void);

void __libpthreadglue_init(void) {
}
