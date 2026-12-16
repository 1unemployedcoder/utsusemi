# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The interface mock-ups' driver (tools/uimock.py; ui.md section 2, PLAN Stage 4: the owner approves each screen from
its mock-up): the copies' interface art by its names' hashes (`art`), the screens relaid for 480 x 272 (`screens`),
uimock.bin and the engine's run in PPSSPPHeadless with the checks of what it drew (`run`). Game data only flows through
it at run time, from the owner's copies into DATA_OUT: nothing here holds any, and nothing it prints names any."""
