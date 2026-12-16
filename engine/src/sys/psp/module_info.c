// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// The runtime EBOOT's module information and its main thread (architecture.md section 2: the only macro-generated
// globals allowed, C-NAME-2): the main thread us_main's priority and stack of spec/modules.toml [meta.threads], user
// mode, and newlib's own heap of meta.libc_heap_bytes (the engine never calls malloc, ADR-0039). Linked by the
// runtime's EBOOTs only (tools/psp.mk US_PSP_RUNTIME); a module smoke names its own.

#include <pspkernel.h>

#include "gen/us_budget.h"

PSP_MODULE_INFO("Utsusemi", PSP_MODULE_USER, 1, 0);
PSP_MAIN_THREAD_ATTR(THREAD_ATTR_USER);
PSP_MAIN_THREAD_PRIORITY(US_BUDGET_THREAD_US_MAIN_PRIORITY);
PSP_MAIN_THREAD_STACK_SIZE_KB(US_BUDGET_THREAD_US_MAIN_STACK_BYTES / 1024u);
PSP_HEAP_SIZE_KB(US_BUDGET_LIBC_HEAP_BYTES / 1024u);
