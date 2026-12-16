# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Format facts: GARbro ImageCBG.cs (MIT); OpenBGI format documentation.
"""Pictures: the raw form and CompressedBG v1 / v2, both to RGBA (numpy).

Raw (docs/dev/formats/pictures.md): u16 width, u16 height, u32 bits per
pixel (8, 24, 32), two extra u32 words (later games put a part picture's
flags and x | y << 16 there), then rows top first, no padding, B G R (A).
CompressedBG decodes to exactly that raw form (the engine's own path).
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass

import numpy as np

from ..common import ConverterError
from . import _native

CBG_MAGIC = b"CompressedBG___\0"
RAW_HEADER = 0x10


class PictureError(ConverterError):
    pass


@dataclass(frozen=True)
class Picture:
    width: int
    height: int
    bpp: int
    extra: tuple[int, int]
    codec: str  # "raw", "cbg1", "cbg2"
    rgba: np.ndarray  # (height, width, 4) uint8

    @property
    def offset(self) -> tuple[int, int] | None:
        """x, y of a part picture when the second extra word is set."""
        e1 = self.extra[1]
        if not e1:
            return None
        x, y = e1 & 0xFFFF, e1 >> 16
        return (x - 0x10000 if x & 0x8000 else x, y - 0x10000 if y & 0x8000 else y)


def raw_header(data: bytes) -> tuple[int, int, int, int, int] | None:
    """(w, h, bpp, extra0, extra1) when `data` is exactly a raw picture, else None."""
    if len(data) < RAW_HEADER:
        return None
    w, h, bpp, e0, e1 = struct.unpack_from("<HHIII", data)
    if bpp not in (8, 24, 32) or w == 0 or h == 0:
        return None
    if len(data) != RAW_HEADER + w * h * (bpp // 8):
        return None
    return w, h, bpp, e0, e1


@dataclass(frozen=True)
class CbgHeader:
    """The CompressedBG header's fields (the version: 0 or 1 for v1, 2 for v2)."""

    width: int
    height: int
    bpp: int
    extra: tuple[int, int]
    version: int
    inter_len: int
    key: int
    enc_len: int


def cbg_header(data: bytes) -> CbgHeader | None:
    if len(data) < 0x30 or not data.startswith(CBG_MAGIC):
        return None
    w, h, bpp, e0, e1, inter, key, enc, _csum, _cxor, ver = struct.unpack_from("<HHIIIIIIBBH", data, 0x10)
    return CbgHeader(w, h, bpp & 0xFFFF, (e0, e1), ver, inter, key, enc)


def raw_to_rgba(raw: bytes) -> np.ndarray:
    hdr = raw_header(raw)
    if hdr is None:
        raise PictureError("not a raw picture")
    w, h, bpp, _, _ = hdr
    px = np.frombuffer(raw, dtype=np.uint8, offset=RAW_HEADER)
    out = np.empty((h, w, 4), dtype=np.uint8)
    if bpp == 8:
        g = px.reshape(h, w)
        out[..., 0] = g
        out[..., 1] = g
        out[..., 2] = g
        out[..., 3] = 255
    elif bpp == 24:
        p = px.reshape(h, w, 3)
        out[..., 0] = p[..., 2]
        out[..., 1] = p[..., 1]
        out[..., 2] = p[..., 0]
        out[..., 3] = 255
    else:
        p = px.reshape(h, w, 4)
        out[..., 0] = p[..., 2]
        out[..., 1] = p[..., 1]
        out[..., 2] = p[..., 0]
        out[..., 3] = p[..., 3]
    return out


def decode_raw_bytes(data: bytes) -> bytes:
    """Any picture payload (raw or CompressedBG) to the raw form."""
    if data.startswith(CBG_MAGIC):
        return _native.cbg_decode(data)
    if raw_header(data) is not None:
        return data
    raise PictureError("neither CompressedBG nor a raw picture")


def decode(data: bytes) -> Picture:
    if data.startswith(CBG_MAGIC):
        info = cbg_header(data)
        raw = _native.cbg_decode(data)
        if info is None:  # cbg_decode refuses a stream this short first
            raise PictureError("CompressedBG header too short")
        codec = f"cbg{info.version or 1}"
    else:
        raw = data
        codec = "raw"
    hdr = raw_header(raw)
    if hdr is None:
        raise PictureError("decoded picture has an inconsistent size")
    w, h, bpp, e0, e1 = hdr
    return Picture(w, h, bpp, (e0, e1), codec, raw_to_rgba(raw))


def png_bytes(rgba: np.ndarray) -> bytes:
    """A minimal RGBA PNG writer (no third-party image library needed)."""
    h, w, _ = rgba.shape
    rows = np.empty((h, w * 4 + 1), dtype=np.uint8)
    rows[:, 0] = 0
    rows[:, 1:] = rgba.reshape(h, w * 4)

    def chunk(tag: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(rows.tobytes(), 6))
        + chunk(b"IEND", b"")
    )
