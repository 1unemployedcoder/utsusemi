// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/vm/vm.h
// lint-what: every public declaration documented

#ifndef US_VM_H
#define US_VM_H

// The deepest call stack.
#define US_VM_MAX_DEPTH 8

// Loads the script header.
US_MUST_CHECK us_err_t us_vm_load(void);

#endif
