// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/vm/vm.h
// lint-what: US_MUST_CHECK on the prototype

#ifndef US_VM_H
#define US_VM_H

// Loads the script header.
US_MUST_CHECK us_err_t us_vm_load(void);

#endif
