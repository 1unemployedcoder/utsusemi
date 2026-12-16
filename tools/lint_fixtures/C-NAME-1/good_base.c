// SPDX-License-Identifier: MIT
// Copyright (c) 2026 The Utsusemi Authors
// lint-path: engine/src/base/us_errors.c
// lint-what: a function base's exempt header us_errors.h declares keeps its name (base's exemption)
// Own work.
#include "base/us_errors.h"

const char *us_err_name(us_err_t err) {
    return err == US_OK ? "US_OK" : "US_E_UNKNOWN";
}
