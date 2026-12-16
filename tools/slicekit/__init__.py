# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The slice's checks on the real package (tools/slice.py): the package's directory (`package`), the converter's
timeline of the opening's session and the pixel oracle's dump times (`expect`), the host run against it (`hostrun`),
the PPSSPP run's results (`smoke`) and the pixel comparison (`tpix`); and the host runtime over every session of the
whole game against the timeline (tools/wholegame.py, `whole`). Nothing here holds or prints game data: units and sites
by the FNV-1a 64 of their file names, counts and times only."""
