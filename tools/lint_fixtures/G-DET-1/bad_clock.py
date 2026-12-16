# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
# lint-path: tools/fixture_clock.py
# lint-what: the wall clock in an output

import time


def stamp() -> float:
    return time.time()
