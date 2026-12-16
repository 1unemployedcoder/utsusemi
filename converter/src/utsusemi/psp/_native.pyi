# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Type stub of the C extension `utsusemi.psp._native` (its method table in _native.c, kMethods)."""

from collections.abc import Buffer

def vag_encode(pcm: Buffer, loop_start_block: int, loop: bool, /) -> bytes:
    """Mono int16 samples in native byte order as VAG ADPCM blocks, padded with zeros to whole blocks (`vag.encode`);
    ValueError on an odd byte count, a loop start outside the blocks or a loop history that does not settle."""
