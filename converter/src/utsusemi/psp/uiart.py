# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: ui.md section 2 (the interface pieces), spec/formats.toml [ui.layout] and [asset.picture],
# spec/modules.toml runtime.ui.params.art.
"""The interface pieces of the UI pack (ui.md section 2; formats.toml [ui.layout]): the copy's own interface art relaid
for the PSP's screen and encoded as pictures the runtime draws 1:1.

`relay` fits a piece to its rectangle of the screen (`runtime.ui.params.art`): the piece keeps its proportions at the
rectangle's width scale - every column scaled alike, the rows above and below its stretch band at the same scale - and
the stretch band (a run of rows the front end measured as a smooth gradient or as identical rows) takes the height that
is left, so the art's rims, corners and patterns stay as drawn and only the smooth band changes length. Each band is
resampled on its own (the resampler of `psp.resample`: premultiplied Lanczos, the kernel normalised inside the band), so
no band reads across the cut. A piece whose fixed bands alone are taller than its rectangle fails (`UiArtError`).

`encode` makes the picture asset of a relaid piece at native scale (the runtime draws it 1:1 at the layout's place),
8888 always (it is drawn with no palette), and `layout` the [ui.layout] table naming the pieces in the order their
pictures follow it in the ui class (ids 1 to count), each with the colours of the window's text over it. `check_text`
proves a piece holds the text areas drawn over it: every area inside the piece's rectangle (INV-UI-ART, ui.md section
2)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction

import numpy as np
import numpy.typing as npt

from ..common import ConverterError
from ..gen import formats as gf
from ..gen import params
from . import resample as rs
from . import texture

Bytes = npt.NDArray[np.uint8]

PIECES = {"adv_frame": gf.UI_LAYOUT_PIECES_ADV_FRAME, "nvl_frame": gf.UI_LAYOUT_PIECES_NVL_FRAME}
RECTS = {
    "adv_frame": (
        params.RUNTIME_UI_PARAMS_ART_ADV_FRAME_X,
        params.RUNTIME_UI_PARAMS_ART_ADV_FRAME_Y,
        params.RUNTIME_UI_PARAMS_ART_ADV_FRAME_W,
        params.RUNTIME_UI_PARAMS_ART_ADV_FRAME_H,
    ),
    "nvl_frame": (
        params.RUNTIME_UI_PARAMS_ART_NVL_FRAME_X,
        params.RUNTIME_UI_PARAMS_ART_NVL_FRAME_Y,
        params.RUNTIME_UI_PARAMS_ART_NVL_FRAME_W,
        params.RUNTIME_UI_PARAMS_ART_NVL_FRAME_H,
    ),
}
# the text areas each piece lies under: (x, y, w, h) on the screen (runtime.text.params.window)
TEXT_AREAS = {
    "adv_frame": (
        (
            params.RUNTIME_TEXT_PARAMS_WINDOW_ADV_TEXT_X,
            params.RUNTIME_TEXT_PARAMS_WINDOW_ADV_TEXT_Y,
            params.RUNTIME_TEXT_PARAMS_WINDOW_ADV_TEXT_W,
            params.RUNTIME_TEXT_PARAMS_WINDOW_ADV_TEXT_H,
        ),
        (
            params.RUNTIME_TEXT_PARAMS_WINDOW_NAMEPLATE_TEXT_X,
            params.RUNTIME_TEXT_PARAMS_WINDOW_NAMEPLATE_TEXT_Y,
            params.RUNTIME_TEXT_PARAMS_WINDOW_NAMEPLATE_TEXT_W,
            params.RUNTIME_TEXT_PARAMS_WINDOW_NAMEPLATE_TEXT_H,
        ),
    ),
    "nvl_frame": (
        (
            params.RUNTIME_TEXT_PARAMS_WINDOW_NVL_TEXT_X,
            params.RUNTIME_TEXT_PARAMS_WINDOW_NVL_TEXT_Y,
            params.RUNTIME_TEXT_PARAMS_WINDOW_NVL_TEXT_W,
            params.RUNTIME_TEXT_PARAMS_WINDOW_NVL_TEXT_H,
        ),
    ),
}


class UiArtError(ConverterError):
    """A piece that cannot be relaid to its rectangle, a text area outside its piece, or pieces past ui's art room."""


@dataclass(frozen=True)
class Relaid:
    """A relaid piece: premultiplied RGBA (h, w, 4) at its rectangle's size, and where it lies on the screen."""

    role: str
    rgba: Bytes
    x: int
    y: int
    text: tuple[int, int] = (0xFFFFFFFF, 0xFF000000)  # the window's text colours over it (colour, shadow)


def _band(src: rs.Floats, rows: int, cols: int) -> rs.Floats:
    h, w = src.shape[:2]
    return rs.resample(
        src, rs.Axis(rows, Fraction(0), Fraction(h, rows)), rs.Axis(cols, Fraction(0), Fraction(w, cols))
    )


def relay(rgba: Bytes, stretch: tuple[int, int], w: int, h: int) -> Bytes:
    """Straight RGBA (rows, cols, 4) fitted to w x h (see the module text), premultiplied uint8."""
    rows, cols = rgba.shape[:2]
    s0, s1 = stretch
    if not 0 <= s0 < s1 <= rows or w <= 0 or h <= 0:
        raise UiArtError(f"a piece of {cols}x{rows} with band {stretch} to {w}x{h}")
    scale = Fraction(w, cols)
    top, bottom = round(s0 * scale), round((rows - s1) * scale)
    middle = h - top - bottom
    if middle < 1:
        raise UiArtError(f"a piece's fixed rows take {top + bottom} of its {h} rows: no room for its stretch band")
    src = rs.premultiplied(rgba)
    bands = [(src[:s0], top), (src[s0:s1], middle), (src[s1:], bottom)]
    out = np.concatenate([_band(b, n, w) for b, n in bands if n > 0], axis=0)
    return rs.quantised(out)


Source = tuple[Bytes, tuple[int, int], tuple[int, int]]  # a piece: straight RGBA, its stretch band, its text colours


def relaid(pieces: Mapping[str, Source]) -> list[Relaid]:
    """Every piece (straight RGBA, its band and the text colours over it, by role) relaid to its rectangle, in the
    layout's order (by piece number); a role the layout does not know fails."""
    unknown = sorted(set(pieces) - set(PIECES))
    if unknown:
        raise UiArtError(f"pieces the layout does not know: {', '.join(unknown)}")
    out = []
    for role in sorted(pieces, key=PIECES.__getitem__):
        x, y, w, h = RECTS[role]
        rgba, stretch, text = pieces[role]
        out.append(Relaid(role, relay(rgba, stretch, w, h), x, y, text))
    return out


def check_text(r: Relaid) -> None:
    """Every text area drawn over a piece lies inside its rectangle."""
    h, w = r.rgba.shape[:2]
    for ax, ay, aw, ah in TEXT_AREAS[r.role]:
        if ax < r.x or ay < r.y or ax + aw > r.x + w or ay + ah > r.y + h:
            raise UiArtError(
                f"piece {r.role}: text area ({ax}, {ay}, {aw}, {ah}) outside its rectangle ({r.x}, {r.y}, {w}, {h})"
            )


def encode(r: Relaid) -> bytes:
    """The picture asset of a relaid piece: native scale, 8888, its frame the rectangle (texture.place copies it)."""
    placed = texture.place([r.rgba], rs.NATIVE, premultiplied=True)
    return texture.encode(placed, indexed=False).blob()


def layout(rs_: Sequence[Relaid]) -> bytes:
    """The [ui.layout] table of the pieces in their order (piece k's picture is the ui class's asset k + 1)."""
    if len(rs_) > gf.UI_LAYOUT_PIECES_MAX or len({r.role for r in rs_}) != len(rs_):
        raise UiArtError(f"{len(rs_)} pieces, each at most once and at most {gf.UI_LAYOUT_PIECES_MAX}")
    items = b"".join(
        gf.UiLayoutItem(piece=PIECES[r.role], x=r.x, y=r.y, colour=r.text[0], shadow=r.text[1]).pack() for r in rs_
    )
    return gf.UiLayout(count=len(rs_), art=0, gallery=0).pack() + items


def art_bytes(blobs: Sequence[bytes]) -> int:
    """The bytes ui's arena takes for the pieces' pictures: each a DMA buffer of whole granules."""
    granule = params.RUNTIME_MEM_PARAMS_DMA_ALIGN_BYTES
    return sum(-(-len(b) // granule) * granule for b in blobs)


def assets(pieces: Mapping[str, Source]) -> tuple[bytes, list[bytes]]:
    """The layout table and the pieces' picture assets, every text area checked and the pictures within ui's art room
    (runtime.ui.params.art.bytes)."""
    rel = relaid(pieces)
    for r in rel:
        check_text(r)
    blobs = [encode(r) for r in rel]
    need = art_bytes(blobs)
    if need > params.RUNTIME_UI_PARAMS_ART_BYTES:
        raise UiArtError(
            f"the pieces take {need} bytes of ui's arena, its art room holds {params.RUNTIME_UI_PARAMS_ART_BYTES}"
        )
    return layout(rel), blobs


def with_art(layout_: bytes, items: Sequence[bytes], gallery: int = 0) -> bytes:
    """The layout `layout_` (`layout`) with the menus' art items after its pieces' (formats.toml [ui.art]; `uimenu`)
    and the ui class's asset holding the gallery's definition (`gallery`; 0: none)."""
    head = gf.UiLayout.unpack(layout_)
    if len(items) > gf.UI_ART_MAX:
        raise UiArtError(f"{len(items)} art items, the format holds {gf.UI_ART_MAX}")
    size = gf.UiLayout.FORMAT.size
    return gf.UiLayout(count=head.count, art=len(items), gallery=gallery).pack() + layout_[size:] + b"".join(items)
