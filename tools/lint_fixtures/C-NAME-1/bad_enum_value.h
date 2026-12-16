// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/vm/vm.h
// lint-what: an enumerator without the module prefix whose value names a prefixed macro

#ifndef US_VM_H
#define US_VM_H

#include "gen/us_formats.h"

// The ids.
typedef enum us_vm_id_t {
    US_VM_ID_A = 0,
    VM_ID_B = US_FORMATS_TEXT_UI_DIGITS,
} us_vm_id_t;

#endif
