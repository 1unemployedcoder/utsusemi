# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Format facts: OpenBGI format documentation.
"""BF_Movie frame sequences (`*.bm`), docs/dev/formats/bfmovie.md in OpenBGI.

Header: `BF_Movie_______\\0`, then u32 type, width, height, bpp, pixel mode,
fps, frame count. The streamed types 0x10000 / 0x10001 carry the
whole-frame interval at 0x2C, the two quantisation tables at 0x40 and the
frame offsets at 0xC0; each frame is a frame of the CompressedBG v2 DCT
codec decoded over the previous one, on a BGRA buffer whose sides are rounded
up to 8 (`buffers`). Type 0 (a Huffman/run/delta codec) does not occur in the
copies examined and is refused with that reason.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from ..common import ConverterError
from . import _native

BFM_MAGIC = b"BF_Movie_______\0"


class BfMovieError(ConverterError):
    pass


@dataclass(frozen=True)
class BfMovieHeader:
    type: int
    width: int
    height: int
    bpp: int
    pixel_mode: int
    fps: int
    frames: int
    keyframe_interval: int
    offsets: tuple[int, ...]

    @property
    def streamed(self) -> bool:
        return self.type in (0x10000, 0x10001)


def is_bfmovie(data: bytes) -> bool:
    return data.startswith(BFM_MAGIC)


def parse(data: bytes) -> BfMovieHeader:
    if len(data) < 0x40 or not is_bfmovie(data):
        raise BfMovieError("not a BF_Movie")
    typ, w, h, bpp, mode, fps, count = struct.unpack_from("<7I", data, 0x10)
    if typ not in (0, 0x10000, 0x10001):
        raise BfMovieError(f"unknown BF_Movie type {typ:#x}")
    if typ == 0:
        raise BfMovieError("BF_Movie type 0 (Huffman/delta codec) is not implemented: none seen in the copies")
    if not w or not h or w > 0x4000 or h > 0x4000 or bpp not in (24, 32):
        raise BfMovieError(f"BF_Movie geometry {w}x{h}x{bpp}")
    table = 0xC0
    if len(data) < table + 4 * count:
        raise BfMovieError("frame table runs past the end")
    offsets = list(struct.unpack_from(f"<{count}I", data, table))
    bounds = [*offsets, len(data)]
    for i in range(count):
        if not (table + 4 * count <= bounds[i] <= bounds[i + 1] <= len(data)):
            raise BfMovieError(f"frame {i} offset {bounds[i]:#x} out of order or outside the file")
    interval = struct.unpack_from("<I", data, 0x2C)[0]
    return BfMovieHeader(typ, w, h, bpp, mode, fps, count, interval, tuple(offsets))


class FrameDecoder(Protocol):
    """What decodes a streamed frame over the buffer: the extension `_native`, or another build of it that
    tools/decode_id.py compares with it."""

    ALPHA_NONE: int
    ALPHA_PLAIN: int
    ALPHA_MODE: int

    def dct_frame(self, stream: bytes, quant: bytes, w: int, h: int, alpha: int, buf: bytearray, /) -> None: ...


def padded(h: BfMovieHeader) -> tuple[int, int]:
    """The buffer's width and height: the movie's, each rounded up to a multiple of 8 (whole DCT blocks)."""
    return (h.width + 7) & ~7, (h.height + 7) & ~7


def buffers(data: bytes, dec: FrameDecoder = _native) -> Iterator[bytes]:
    """The whole padded BGRA buffer after every frame, in order: each frame decoded over the buffer the
    frames before it left (the alpha form by the bit depth and the type)."""
    h = parse(data)
    pad_w, pad_h = padded(h)
    buf = bytearray(pad_w * pad_h * 4)
    quant = data[0x40:0xC0]
    if h.bpp != 32:
        alpha = dec.ALPHA_NONE
    elif h.type == 0x10001:
        alpha = dec.ALPHA_MODE
    else:
        alpha = dec.ALPHA_PLAIN
    bounds = [*h.offsets, len(data)]
    for i in range(h.frames):
        try:
            dec.dct_frame(data[bounds[i] : bounds[i + 1]], quant, h.width, h.height, alpha, buf)
        except ValueError as exc:
            raise BfMovieError(f"frame {i}: {exc}") from exc
        yield bytes(buf)


def frames(data: bytes) -> Iterator[np.ndarray]:
    """Every frame as (height, width, 4) RGBA, in order."""
    h = parse(data)
    pad_w, pad_h = padded(h)
    for raw in buffers(data):
        px = np.frombuffer(raw, dtype=np.uint8).reshape(pad_h, pad_w, 4)[: h.height, : h.width]
        rgba = np.empty_like(px)
        rgba[..., 0] = px[..., 2]
        rgba[..., 1] = px[..., 1]
        rgba[..., 2] = px[..., 0]
        rgba[..., 3] = px[..., 3] if h.bpp == 32 else 255
        yield rgba
