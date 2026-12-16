// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// Own work.
// lint-path: engine/src/base/us_compiler.h
// lint-what: base's exempt header names its macros with the project prefix only

#ifndef US_COMPILER_H
#define US_COMPILER_H

// The hot-path hint.
#define US_LIKELY(x) __builtin_expect(!!(x), 1)

#endif // US_COMPILER_H
