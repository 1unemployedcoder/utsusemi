# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Format facts: the PNG specification (chunks, the stored deflate blocks of RFC 1951, Adler-32 of RFC 1950).
"""How the installed game shows on the PSP's XMB: the runtime's EBOOT with the game's title, its icon (ICON0.PNG, 144 x
80) and the background behind it (PIC1.PNG, 480 x 272), both cut from the title picture of the player's own copy (the
owner's request of 2026-12-19). The published program carries neither: `dressed` makes the card's EBOOT on the player's
machine, and only its PARAM.SFO's title and those two parts differ from the program it was given (`psp.pbp.repacked`).

- The background is the title screen's own: the band of the picture at 3/8 the game's title shows (`psp.uimenu`).
- The icon is the smallest window of its 9:5 form that holds the logo whole with a border of LOGO_BORDER of the logo's
  width, centred on the logo and moved inside the picture, scaled by the stored-scale resampler (`psp.resample`).
- Both PNGs are 8-bit RGB without interlace or filter, their one IDAT holding stored (uncompressed) blocks: the form
  and, for the icon, the size of our saves' ICON0, which the PSP has read since Stage 0
  (runtime.save.params.icon0_bytes). So a copy gives the same bytes on every machine: a compressor's output differs
  from one zlib to another."""

from __future__ import annotations

import struct
import zlib
from fractions import Fraction

import numpy as np
import numpy.typing as npt

from ..common import ConverterError
from . import pbp, uimenu
from . import resample as rs

Bytes = npt.NDArray[np.uint8]
Box = tuple[int, int, int, int]  # x0, y0, x1, y1 (past the last), the picture's px

ICON_W, ICON_H = 144, 80
PICTURE_W, PICTURE_H = 1280, 960  # a copy's title picture
LOGO_BORDER = 16  # the border around the logo: its width over this
STORED_MAX = 0xFFFF  # a stored block's bytes at most


class XmbError(ConverterError):
    """A title picture the icon and the background cannot be made from."""


def png(rgb: Bytes) -> bytes:
    """An 8-bit RGB picture as a PNG of stored blocks (see the module text)."""
    h, w, _ = rgb.shape
    raw = np.concatenate([np.zeros((h, 1), np.uint8), rgb.reshape(h, 3 * w)], axis=1).tobytes()
    pieces = [raw[i : i + STORED_MAX] for i in range(0, len(raw), STORED_MAX)]
    blocks = b"".join(
        struct.pack("<BHH", i == len(pieces) - 1, len(p), len(p) ^ 0xFFFF) + p for i, p in enumerate(pieces)
    )
    idat = b"\x78\x01" + blocks + struct.pack(">I", zlib.adler32(raw))
    chunks = ((b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)), (b"IDAT", idat), (b"IEND", b""))
    body = b"".join(struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d)) for t, d in chunks)
    return b"\x89PNG\r\n\x1a\n" + body


def _checked(picture: Bytes) -> Bytes:
    if picture.shape != (PICTURE_H, PICTURE_W, 4):
        raise XmbError(f"the title picture is {picture.shape}, not {PICTURE_W} x {PICTURE_H} RGBA")
    if int(picture[..., 3].min()) != 255:
        raise XmbError("the title picture is not opaque")
    return picture


def window(logo: Box, width: int, height: int) -> tuple[int, int, int, int]:
    """The icon's window of a `width` x `height` picture (x, y, w, h; see the module text); the logo not whole in it is
    an error."""
    x0, y0, x1, y1 = logo
    border = round((x1 - x0) / LOGO_BORDER)
    unit = max(-(-(x1 - x0 + 2 * border) // 9), -(-(y1 - y0 + 2 * border) // 5))  # 9:5 in whole pixels
    w, h = 9 * unit, 5 * unit
    x = min(max((x0 + x1 - w) // 2, 0), width - w)
    y = min(max((y0 + y1 - h) // 2, 0), height - h)
    if x < 0 or y < 0 or x > x0 or y > y0 or x + w < x1 or y + h < y1:
        raise XmbError(f"the title picture's logo {logo} does not fit the icon's window {(x, y, w, h)} whole")
    return x, y, w, h


def icon0(picture: Bytes, logo: Box) -> bytes:
    """ICON0.PNG of the title picture, its logo's box given."""
    x, y, w, h = window(logo, PICTURE_W, PICTURE_H)
    rows = rs.Axis(ICON_H, Fraction(y), Fraction(h, ICON_H))
    cols = rs.Axis(ICON_W, Fraction(x), Fraction(w, ICON_W))
    return png(rs.quantised(rs.resample(rs.premultiplied(_checked(picture)), rows, cols))[..., :3])


def pic1(picture: Bytes, band: int) -> bytes:
    """PIC1.PNG: the title screen's band of the title picture, from its row `band` at 3/8."""
    return png(uimenu._band(_checked(picture), band)[..., :3])


def dressed(program: bytes, title: str, picture: Bytes, logo: Box, band: int) -> bytes:
    """The PBP `program` under `title` with the icon and the background of the title picture."""
    return pbp.repacked(program, title, {"ICON0.PNG": icon0(picture, logo), "PIC1.PNG": pic1(picture, band)})
