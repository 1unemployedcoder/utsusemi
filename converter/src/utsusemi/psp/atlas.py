# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: text.md sections 1, 3 and 4 (atlases of exactly the used glyphs, T4, a soft shadow in a second
# glyph set), spec/formats.toml `[text.glyph]` and `[asset.picture]` format 2, ADR-0047, ADR-0048; FreeType's
# documented interface (the pinned freetype-py wheel); the GE's 4-bit texel order (low nibble first) is a public fact.
"""Pass 11, glyph atlases (docs/design/subsystems/converter.md section 4, `atlas`; text.md section 4; ADR-0047,
ADR-0048).

The glyph set is exactly the glyphs the package's pages use (`used`: (face, pixel size, code point) of every glyph
record the layout made, name plates included), no full CJK atlas. Each is rendered by FreeType from the pinned face
(`psp.target.verified_fonts`: refused unless its SHA-256 is its pin) with `psp.target.LOAD_FLAGS`, the flags the layout
measured with, in FreeType's light anti-aliased mode; its drawn box must equal the ink box the layout checked
(`psp.target`'s `glyph_box`), else the build fails: the layout and the atlas cannot disagree (INV-CONV-3's premise).
Coverage is stored in `text.glyph.atlas_alpha_levels` levels (4 bits, rounded half up); the runtime's palette maps a
level to the window style's colour.

The second glyph set is each glyph's soft shadow (text.md section 4): its coverage blurred by the binomial 3 x 3 kernel
and drawn `converter.psp.params.glyph_shadow_px` pixels right of and below it. The softness is provisional, as the
faces and sizes are, until the owner's choice of the window's look at the Stage 3 slice.

Pages: T4 textures of `PAGE_W` x `PAGE_H` texels, one 64 KiB block each (`meta.block`), swizzled as the GE reads them;
glyph and shadow bitmaps are packed onto shelves (tallest first, then by glyph) with a one-texel gap, so no glyph's
sampling footprint meets another's. The glyph table, sorted by (face, pixel size, code point), gives each glyph its id
(`text.glyph.glyph`, u16) and the rectangles of its bitmap and its shadow: page, texel position, size, and the offset
of the bitmap's top-left corner from the pen on the baseline (pixels, y down)."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

import freetype  # type: ignore[import-untyped]
import numpy as np
import numpy.typing as npt

from ..common import ConverterError
from ..gen import formats as gf
from ..gen import params
from ..ir.target import Face, Size
from . import target as tg
from . import texture as tx

LEVELS = gf.TEXT_GLYPH_ATLAS_ALPHA_LEVELS
SHADOW = params.CONVERTER_PSP_PARAMS_GLYPH_SHADOW_PX
PAGE_W, PAGE_H = gf.META_PAGE_T4_WIDTH_PX, gf.META_PAGE_T4_HEIGHT_PX  # 4 bits per texel: one block
GAP = 1  # texels between two bitmaps on a page
SUBPX = params.RUNTIME_TEXT_PARAMS_ADVANCE_SUBPIXELS
U16 = (1 << 16) - 1
Bytes = npt.NDArray[np.uint8]


class AtlasError(ConverterError):
    """A glyph the atlas cannot hold: too large for a page, a face without it, a drawn box that is not the layout's,
    more glyphs than a glyph id counts."""


@dataclass(frozen=True, order=True)
class GlyphKey:
    """A glyph of the package: the face, its pixel size and the code point."""

    face: Face
    px: int
    cp: int


@dataclass(frozen=True)
class Rect:
    """A bitmap on a page: the page, its texel position and size, and the offset of its top-left corner from the pen
    on the baseline (pixels, y down)."""

    page: int
    x: int
    y: int
    w: int
    h: int
    dx: int
    dy: int


@dataclass(frozen=True)
class Entry:
    """A glyph table entry: the glyph, its bitmap and its shadow's."""

    key: GlyphKey
    glyph: Rect
    shadow: Rect


@dataclass(frozen=True)
class Atlas:
    """The glyph table (sorted by key: an entry's index is its glyph id) and the pages (swizzled T4, one block each)."""

    entries: tuple[Entry, ...]
    pages: tuple[bytes, ...]

    def glyph_id(self, face: Face, size: Size, cp: int) -> int:
        """The id of a glyph of the set (`text.glyph.glyph`)."""
        key = GlyphKey(face, _px(size), cp)
        i = bisect_left(self.entries, key, key=lambda e: e.key)
        if i == len(self.entries) or self.entries[i].key != key:
            raise AtlasError(f"U+{cp:04X} of {face} at {key.px} px is not in the atlas")
        return i

    def table(self) -> bytes:
        """The glyph table (formats.toml `[font.glyph]`, in glyph id order), the font pack's first asset."""
        return b"".join(
            gf.FontGlyph(
                x=e.glyph.x,
                y=e.glyph.y,
                shadow_x=e.shadow.x,
                shadow_y=e.shadow.y,
                page=e.glyph.page,
                w=e.glyph.w,
                h=e.glyph.h,
                dx=e.glyph.dx,
                dy=e.glyph.dy,
                shadow_page=e.shadow.page,
                shadow_w=e.shadow.w,
                shadow_h=e.shadow.h,
                shadow_dx=e.shadow.dx,
                shadow_dy=e.shadow.dy,
            ).pack()
            for e in self.entries
        )

    def page_asset(self, page: int) -> tx.Picture:
        """A page as a picture asset (formats.toml `[asset.picture]` format 2, T4): one tile of one block."""
        header = gf.AssetPicture(
            w=PAGE_W,
            h=PAGE_H,
            stored_scale=1 << 16,
            crop_x=0,
            crop_y=0,
            full_w=PAGE_W,
            full_h=PAGE_H,
            format=tx.FORMAT_T4,
            tiles_x=1,
            tiles_y=1,
            frames=1,
            frame_ms=0,
            seq_style=0,
            seq_fps=0,
            palette_offset=0,
            tile_offset=gf.META_SECTOR,
            opaque_mask_offset=tx.HEADER,
            src_w=0,  # a glyph page is never placed: no frame, no anchor
            src_h=0,
            anchor_x=0,
            anchor_y=0,
        )
        return tx.Picture(header, bytes(gf.META_SECTOR - tx.HEADER) + self.pages[page])


def _px(size: Size) -> int:
    return size if isinstance(size, int) else tg.SIZE_PX[size]


def used(glyphs: Iterable[tuple[Face, Size, int]]) -> list[GlyphKey]:
    """The glyph set of a package: every (face, size, code point) its glyph records use, once, sorted."""
    return sorted({GlyphKey(face, _px(size), cp) for face, size, cp in glyphs})


# ---- rendering -------------------------------------------------------------------------------------------------------


def _levels(coverage: Bytes) -> Bytes:
    """8-bit coverage in LEVELS levels, half up."""
    return ((coverage.astype(np.int64) * (LEVELS - 1) + 127) // 255).astype(np.uint8)


def _shadow(coverage: Bytes) -> Bytes:
    """The coverage blurred by the binomial 3 x 3 kernel (one texel larger on each side), rounded half up."""
    h, w = coverage.shape
    pad = np.zeros((h + 4, w + 4), np.int64)
    pad[2:-2, 2:-2] = coverage
    rows = pad[:-2] + 2 * pad[1:-1] + pad[2:]
    both = rows[:, :-2] + 2 * rows[:, 1:-1] + rows[:, 2:]
    return np.asarray((both + 8) // 16, np.uint8)


@dataclass(frozen=True)
class _Bitmap:
    key: GlyphKey
    shadow: bool
    levels: Bytes
    dx: int
    dy: int


def _render(face: freetype.Face, target: tg.PspTarget, key: GlyphKey) -> tuple[_Bitmap, _Bitmap]:
    if not target.has_glyph(key.face, key.cp):
        raise AtlasError(f"{key.face} has no glyph for U+{key.cp:04X}")
    face.set_pixel_sizes(0, key.px)
    face.load_char(key.cp, tg.LOAD_FLAGS | freetype.FT_LOAD_RENDER)
    g = face.glyph
    bm = g.bitmap
    rows, width, pitch = int(bm.rows), int(bm.width), int(bm.pitch)
    cov = np.zeros((rows, width), np.uint8)
    if rows and width:
        cov = np.array(bm.buffer, np.uint8).reshape(rows, pitch)[:, :width].copy()
    dx, dy = int(g.bitmap_left), -int(g.bitmap_top)
    box = target.glyph_box(key.face, key.px, key.cp)
    drawn = (dx * SUBPX, dy * SUBPX, (dx + width) * SUBPX, (dy + rows) * SUBPX)
    if (rows and width) and drawn != (box.x0, box.y0, box.x1, box.y1):
        raise AtlasError(f"U+{key.cp:04X} of {key.face} at {key.px} px: drawn box {drawn} is not the layout's {box}")
    glyph = _Bitmap(key, False, _levels(cov), dx, dy)
    if not (rows and width):
        return glyph, _Bitmap(key, True, np.zeros((0, 0), np.uint8), dx, dy)
    return glyph, _Bitmap(key, True, _levels(_shadow(cov)), dx - 1 + SHADOW, dy - 1 + SHADOW)


# ---- packing ---------------------------------------------------------------------------------------------------------


def _pack(bitmaps: list[_Bitmap]) -> tuple[dict[tuple[GlyphKey, bool], Rect], list[Bytes]]:
    """Shelf packing, tallest first (then by glyph, the glyph before its shadow): rectangles and pages of levels."""
    order = sorted(bitmaps, key=lambda b: (-b.levels.shape[0], b.key, b.shadow))
    pages: list[Bytes] = []
    rects: dict[tuple[GlyphKey, bool], Rect] = {}
    x = y = shelf = 0
    for b in order:
        h, w = b.levels.shape
        if not (h and w):
            rects[(b.key, b.shadow)] = Rect(0, 0, 0, 0, 0, b.dx, b.dy)
            continue
        if w > PAGE_W or h > PAGE_H:
            raise AtlasError(f"U+{b.key.cp:04X} of {b.key.face} at {b.key.px} px is larger than a page")
        if not pages:
            pages.append(np.zeros((PAGE_H, PAGE_W), np.uint8))
        if x + w > PAGE_W:
            x, y, shelf = 0, y + shelf + GAP, 0
        if y + h > PAGE_H:
            pages.append(np.zeros((PAGE_H, PAGE_W), np.uint8))
            x = y = shelf = 0
        pages[-1][y : y + h, x : x + w] = b.levels
        rects[(b.key, b.shadow)] = Rect(len(pages) - 1, x, y, w, h, b.dx, b.dy)
        x += w + GAP
        shelf = max(shelf, h)
    return rects, pages


def t4(levels: Bytes) -> bytes:
    """A page of levels (PAGE_H, PAGE_W) as swizzled 4-bit texels, the left texel of a byte in its low nibble."""
    packed = (levels[:, 0::2] | (levels[:, 1::2] << 4)).astype(np.uint8)
    return tx.swizzle(np.ascontiguousarray(packed))


def levels_of(page: bytes) -> Bytes:
    """`t4`'s inverse: the levels of a page (PAGE_H, PAGE_W)."""
    packed = tx.unswizzle(page, PAGE_H, PAGE_W // 2)
    out = np.zeros((PAGE_H, PAGE_W), np.uint8)
    out[:, 0::2], out[:, 1::2] = packed & 0xF, packed >> 4
    return out


def build(keys: Iterable[GlyphKey], fonts: Mapping[Face, Path]) -> Atlas:
    """The atlas of a glyph set over the verified pinned faces (`psp.target.verified_fonts`)."""
    ordered = sorted(set(keys))
    if len(ordered) > U16 + 1:
        raise AtlasError(f"{len(ordered)} glyphs: more than a glyph id counts")
    target = tg.PspTarget(fonts)
    faces = {f: freetype.Face(str(p)) for f, p in sorted(fonts.items())}
    bitmaps: list[_Bitmap] = []
    for key in ordered:
        if key.face not in faces:
            raise AtlasError(f"no {key.face} face was loaded")
        bitmaps += _render(faces[key.face], target, key)
    rects, pages = _pack(bitmaps)
    entries = tuple(Entry(k, rects[(k, False)], rects[(k, True)]) for k in ordered)
    return Atlas(entries, tuple(t4(p) for p in pages))
