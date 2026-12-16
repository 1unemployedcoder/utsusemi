# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Type stub of the C extension `utsusemi.bgi._native` (its method table in _native.c, kMethods)."""

from collections.abc import Buffer

ALPHA_NONE: int
ALPHA_PLAIN: int
ALPHA_MODE: int

def dsc_decode(data: Buffer, /) -> bytes:
    """Undo the DSC FORMAT 1.00 layer; ValueError with the reason on a malformed stream."""

def cbg_decode(data: Buffer, /) -> bytes:
    """CompressedBG v1/v2 to the raw picture (0x10 header + packed rows)."""

def dct_frame(stream: Buffer, quant: Buffer, w: int, h: int, alpha: int, buf: Buffer, /) -> None:
    """A streamed BF_Movie frame decoded over a padded BGRA buffer, in place."""

def ogg_scan(data: Buffer, /) -> tuple[int, int, int, int, int, bytes]:
    """(pages, last granule, BOS pages, EOS pages, serials, first packet) after verifying every Ogg page."""
