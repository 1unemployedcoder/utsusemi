# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The game's skip-mode pacing as the package carries it (the script header's `skip_frames_per_page`, script.md
sections 5 and 7): the frames a page shows in skip mode before the next one, the gap most waiting messages of the
reference's skip traces keep (`bgi.tracecheck.skip_pacing` over the JP copy's traces; measured on the owner's Mac,
2026-12-17, over every skip trace of DATA_OUT/jp: the mode of the gaps after a waiting message). A player's conversion
(`utsusemi make-psp`) has no reference traces, so the package takes this value; `utsusemi convert --traces` measures the
traces again and fails when they keep another (a new trace set, or another reference build, re-measures it here)."""

SKIP_FRAMES_PER_PAGE = 1
