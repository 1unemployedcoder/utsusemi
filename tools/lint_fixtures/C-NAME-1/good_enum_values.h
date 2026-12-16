// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/vm/vm.h
// lint-what: prefixed enumerators whose values name other modules' macros, an expression, an enumerator

#ifndef US_VM_H
#define US_VM_H

#include "gen/us_formats.h"

// The ids.
typedef enum us_vm_id_t {
    US_VM_ID_A = US_FORMATS_TEXT_UI_IDS_NEW_GAME,
    US_VM_ID_B = US_FORMATS_TEXT_UI_DIGITS + 1,
    US_VM_ID_C = (US_FORMATS_TEXT_UI_ERRORS),
    US_VM_ID_D = US_VM_ID_A,
    US_VM_ID_E
} us_vm_id_t;

#endif
