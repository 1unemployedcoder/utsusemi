// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// lint-path: engine/src/gen/us_ops.c
// lint-what: a function gen's exempt header us_ops.h declares keeps its spec's name (its exemption)
// Own work.
#include "gen/us_ops.h"

const char *us_ops_name(uint32_t code) {
    return code == 0u ? "?" : "?";
}
