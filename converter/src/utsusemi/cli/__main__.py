# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""`python -m utsusemi.cli`: the command line, as the `utsusemi` script runs it (the patcher's child process)."""

import sys

from . import main

sys.exit(main())
