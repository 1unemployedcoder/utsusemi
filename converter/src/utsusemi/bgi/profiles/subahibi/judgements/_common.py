# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""What every part of the judgements uses: the citation root, the Stage 0 facts the PSP notes rest on,
the effect gate's timing note, and the table each part fills (in its own order)."""

from typing import Any

# Stage 0 facts the PSP notes rest on (PLAN.md, the Stage 0 table; bench/results/2026-11-28/)
S0_RULE = "mask transition through the 16-bit alias: exact, 0.81 ms at 333 MHz (Stage 0)"
S0_XFADE = (
    "snapshot + cross-fade of the full scene: p99 8.6 ms at 333 MHz with bg + 3 sprites + window + mask (Stage 0)"
)
S0_FILT = "colour filters: tiled in-place depal 1.8 ms, 3-pass 3.7 ms, negative 0.46 ms exact (Stage 0)"
S0_TEX = "swizzled 8888 from RAM 1.5 ms per full layer; texture width <= 512 px (tiles)"
S0_AUD = (
    "music on our own decoder + mixer (5-8 % CPU, clean loop seam); SE/voice through SAS ADPCM (32 voices) (Stage 0)"
)
S0_VID = "H.264 480x272 through our PSMF muxer: decoded 4.2 ms/frame, A/V in sync on the PSP (Stage 0)"

DUR = (
    "duration filtered by b566d4fa0f3a2c1c's effect gate (b566d4fa0f3a2c1c:204 sub_06ea): 0 when skipping, or when "
    "the player can act and neither the scene forces effects (0x124) nor the config enables them"
)


class Table:
    """The commands of one part, in the order they are judged."""

    def __init__(self) -> None:
        self.c: dict[str, dict[str, Any]] = {}

    def cmd(self, tok: str, **kw: Any) -> None:
        self.c[tok] = kw
