# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/formats.toml `[meta]` tiles and `[asset.picture]`, render.md section 10 (formats, tiles
# with gutters, the opaque-tile mask, variant chains), ADR-0005, ADR-0057; the GE's texture swizzle (16-byte by 8-row
# blocks, PSPSDK samples) and texel orders (8888 as R, G, B, A bytes; 4-bit texels low nibble first) are public facts.
"""Pass 11, textures: pictures at their stored scale as the PSP's picture assets (docs/design/subsystems/converter.md
section 4; render.md section 10; ADR-0005, ADR-0020, ADR-0057; INV-CONV-4).

`place` resamples a picture's frames (straight RGBA, or a grey mask) to a stored scale on its origin-anchored lattice
(`psp.resample`); `encode` makes the asset of one stored picture:
- the alpha crop: the bounding box of the pixels with alpha above zero over all frames (`crop_x`, `crop_y` its offset in
  the lattice frame, `full_w`, `full_h` the frame; a mask is stored whole);
- the format: a mask is I8 (its values; the runtime's ramp is the palette); a picture is T8 when its frames hold at most
  `asset.picture.t8_palette_colours` premultiplied colours at the stored scale, exactly (the palette sorted by colour,
  then checked by decoding it back: INV-CONV-4), else premultiplied 8888 (never DXT, ADR-0005); a picture a pass draws
  with no palette is 8888 whatever its colours (`indexed` false, as the plan says: `ir.plan.Picture.direct`, rulings
  LR-74, LR-87);
- tiles: one per 64 KiB block, `block_px` square with a `gutter_px` border around a `payload_px` payload; texel (bx, by)
  of tile (tx, ty) is the picture's pixel (tx * payload + bx - 1, ty * payload + by - 1) clamped to the picture, so a
  gutter repeats the neighbouring tile's edge or the picture's own (bilinear sampling never sees a seam); each tile is
  swizzled (16-byte by 8-row blocks, row-major); tiles follow row-major, frame after frame;
- the opaque-tile mask: one bit per tile (frame-major, row-major, least significant bit first), set when every payload
  pixel inside the picture has alpha 255;
- the frame in source pixels (`src_w`, `src_h`: every level of a chain alike, the size its ops place it by) and the
  point its lattice is anchored at (`anchor_x`, `anchor_y`, px: the runtime places the stored pixels from it, whatever
  origin a draw gives the picture; render.md section 10, ruling LR-84);
- the layout of the asset: the 48-byte header, the palette (T8: 256 colours as u32), the opaque-tile mask, then the
  tiles from the next sector boundary (`meta.sector`: a tile is read straight into its block).
A variant chain's levels are separate assets the pack gives consecutive ids (`pack`, ruling LR-83). `decode` reads an
asset back to its frames (the tests and the pack's re-read). Multi-frame pictures: a flipbook's patterns, a frame
sequence's frames (`frame_ms`, `seq_fps`, `seq_style` are the caller's), a hard-light picture's two terms
(`psp.derived`)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise

import numpy as np
import numpy.typing as npt

from ..common import ConverterError
from ..gen import formats as gf
from . import resample as rs

Bytes = npt.NDArray[np.uint8]

FORMAT_8888, FORMAT_T8, FORMAT_T4, FORMAT_I8 = 0, 1, 2, 3  # formats.toml [asset.picture] format
COLOURS = gf.ASSET_PICTURE_T8_PALETTE_COLOURS
HEADER = gf.AssetPicture.FORMAT.size
PALETTE_BYTES = COLOURS * 4
BLOCK = gf.META_BLOCK
SECTOR = gf.META_SECTOR
SWIZZLE_W, SWIZZLE_H = 16, 8  # bytes by rows of one swizzle block
# per format: (bytes per texel, tile side, payload side); 8-bit formats take the T8 tile
TILES = {
    FORMAT_8888: (4, gf.META_TILE_8888_BLOCK_PX, gf.META_TILE_8888_PAYLOAD_PX),
    FORMAT_T8: (1, gf.META_TILE_T8_BLOCK_PX, gf.META_TILE_T8_PAYLOAD_PX),
    FORMAT_I8: (1, gf.META_TILE_T8_BLOCK_PX, gf.META_TILE_T8_PAYLOAD_PX),
}
U8_MAX = 255


class TextureError(ConverterError):
    """A picture the asset cannot hold (too many tiles, frames of different sizes) or a T8 that does not decode back to
    its source (INV-CONV-4)."""


# ---- placing a picture on its lattice --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Placed:
    """A picture's frames at a stored scale on its lattice: premultiplied RGBA (h, w, 4) or a mask's values (h, w, 1),
    uint8; where the first column and row lie in the lattice frame, the frame's size, the 16.16 scale, the source
    frame's size (source pixels) and the point the lattice is anchored at (px)."""

    frames: tuple[Bytes, ...]
    first: tuple[int, int]
    full: tuple[int, int]
    scale16: int
    mask: bool = False
    source: tuple[int, int] = (0, 0)
    anchor: tuple[int, int] = (0, 0)


def place(
    frames: Sequence[Bytes],
    scale: Fraction,
    origin_px: tuple[int, int] = (0, 0),
    *,
    mask: bool = False,
    region: tuple[int, int, int, int] | None = None,
    premultiplied: bool = False,
) -> Placed:
    """Frames (straight RGBA (h, w, 4) uint8; a mask's grey (h, w); already premultiplied RGBA with `premultiplied`)
    resampled to `scale` on the lattice anchored at `origin_px` (px of the picture at canvas scale), keeping the stored
    pixels whose centre lies in the picture or in `region` (x, y, w, h; source pixels)."""
    if not frames:
        raise TextureError("a picture without a frame")
    h, w = frames[0].shape[:2]
    if any(f.shape[:2] != (h, w) for f in frames):
        raise TextureError("the frames of one picture differ in size")
    lx = rs.lattice(w, origin_px[0], scale, None if region is None else (region[0], region[2]))
    ly = rs.lattice(h, origin_px[1], scale, None if region is None else (region[1], region[3]))
    out = []
    for f in frames:
        if mask:
            if not (f.ndim == 2 or (f.ndim == 3 and f.shape[2] == 1)):
                raise TextureError(f"a mask that is not one grey channel: shape {f.shape}")
            src = f.astype(np.float64).reshape(h, w, 1)
            out.append(rs.quantised_grey(rs.resample(src, ly.axis, lx.axis)))
        else:
            src = f.astype(np.float64) if premultiplied else rs.premultiplied(f)
            out.append(rs.quantised(rs.resample(src, ly.axis, lx.axis)))
    return Placed(tuple(out), (lx.first, ly.first), (lx.frame, ly.frame), rs.scale16(scale), mask, (w, h), origin_px)


# ---- tiles -----------------------------------------------------------------------------------------------------------


def swizzle(texels: Bytes) -> bytes:
    """A texture's bytes (rows, row bytes) in the GE's swizzled order: 16-byte by 8-row blocks, row-major, each block's
    rows contiguous. Rows a multiple of 8, row bytes of 16."""
    rows, width = texels.shape
    if rows % SWIZZLE_H or width % SWIZZLE_W:
        raise TextureError(f"a texture of {rows} rows by {width} bytes does not swizzle")
    return texels.reshape(rows // SWIZZLE_H, SWIZZLE_H, width // SWIZZLE_W, SWIZZLE_W).transpose(0, 2, 1, 3).tobytes()


def unswizzle(data: bytes, rows: int, width: int) -> Bytes:
    """`swizzle`'s inverse: (rows, width) bytes."""
    blocks = np.frombuffer(data, np.uint8).reshape(rows // SWIZZLE_H, width // SWIZZLE_W, SWIZZLE_H, SWIZZLE_W)
    return np.ascontiguousarray(blocks.transpose(0, 2, 1, 3).reshape(rows, width))


def _tile(plane: Bytes, tx: int, ty: int, side: int, payload: int) -> Bytes:
    """Tile (tx, ty) of a picture (h, w, bytes per texel): its block with the gutter, indices clamped."""
    h, w = plane.shape[:2]
    xs = np.clip(tx * payload + np.arange(side) - 1, 0, w - 1)
    ys = np.clip(ty * payload + np.arange(side) - 1, 0, h - 1)
    return plane[ys[:, None], xs[None, :]]


def _opaque(alpha: Bytes, tx: int, ty: int, payload: int) -> bool:
    return bool(np.all(alpha[ty * payload : (ty + 1) * payload, tx * payload : (tx + 1) * payload] == U8_MAX))


# ---- the asset -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Picture:
    """One picture asset (one variant): its header and the bytes after the header."""

    header: gf.AssetPicture
    body: bytes

    def blob(self) -> bytes:
        """The asset's bytes."""
        return self.header.pack() + self.body

    @property
    def size(self) -> int:
        return HEADER + len(self.body)

    @property
    def tiles(self) -> int:
        return self.header.tiles_x * self.header.tiles_y * self.header.frames


def _crop(placed: Placed) -> tuple[int, int, int, int]:
    """(x0, y0, x1, y1) of the frames' pixels with alpha above zero (the whole of a mask; empty: all zero)."""
    h, w = placed.frames[0].shape[:2]
    if placed.mask:
        return 0, 0, w, h
    any_alpha = np.zeros((h, w), dtype=bool)
    for f in placed.frames:
        any_alpha |= f[..., 3] > 0
    ys, xs = np.nonzero(any_alpha)
    if not len(xs):
        return 0, 0, 0, 0
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _palette(frames: Sequence[Bytes]) -> Bytes | None:
    """The sorted premultiplied colours (n, 4) of the frames when at most COLOURS, else None."""
    words = np.unique(np.concatenate([f.reshape(-1, 4).view("<u4").ravel() for f in frames]))
    if len(words) > COLOURS:
        return None
    return words.astype("<u4").view(np.uint8).reshape(-1, 4)


def _indices(frame: Bytes, palette: Bytes) -> Bytes:
    words = palette.view("<u4").ravel()
    idx = np.searchsorted(words, frame.reshape(-1, 4).view("<u4").ravel())
    return idx.astype(np.uint8).reshape(frame.shape[:2])


def encode(placed: Placed, *, frame_ms: int = 0, seq_fps: int = 0, seq_style: int = 0, indexed: bool = True) -> Picture:
    """The picture asset of a placed picture (see the module text; `indexed` false: never T8)."""
    x0, y0, x1, y1 = _crop(placed)
    w, h = x1 - x0, y1 - y0
    frames = [np.ascontiguousarray(f[y0:y1, x0:x1]) for f in placed.frames]
    palette = None if placed.mask or not w or not indexed else _palette(frames)
    fmt = FORMAT_I8 if placed.mask else FORMAT_T8 if palette is not None else FORMAT_8888
    bpp, side, payload = TILES[fmt]
    tx, ty = (math.ceil(w / payload), math.ceil(h / payload)) if w else (0, 0)
    if tx > U8_MAX or ty > U8_MAX or len(frames) > U8_MAX:
        raise TextureError(f"a picture of {w} x {h} stored pixels in {len(frames)} frames does not fit the header's u8")
    planes: list[Bytes] = []
    for f in frames:
        if fmt == FORMAT_T8:
            assert palette is not None
            idx = _indices(f, palette)
            table = np.zeros((COLOURS, 4), np.uint8)  # the palette as the runtime reads it
            table[: len(palette)] = palette
            if not np.array_equal(table[idx], f):  # INV-CONV-4: the T8 decodes to exactly its 8888 source
                raise TextureError("a T8 picture does not decode back to its 8888 source")
            planes.append(idx[..., None])
        else:
            planes.append(f)
    tiles = bytearray()
    bits = bytearray(-(-tx * ty * len(frames) // 8))
    n = 0
    for plane, f in zip(planes, frames, strict=True):
        alpha = f[..., 3] if not placed.mask else None
        for j in range(ty):
            for i in range(tx):
                block = _tile(plane, i, j, side, payload).reshape(side, side * bpp)
                tiles += swizzle(np.ascontiguousarray(block))
                if alpha is not None and _opaque(alpha, i, j, payload):
                    bits[n >> 3] |= 1 << (n & 7)
                n += 1
    pal = palette.tobytes() + bytes(PALETTE_BYTES - palette.nbytes) if palette is not None else b""
    mask_at = HEADER + len(pal)
    tile_at = -(-(mask_at + len(bits)) // SECTOR) * SECTOR if tiles else mask_at + len(bits)
    header = gf.AssetPicture(
        w=w,
        h=h,
        stored_scale=placed.scale16,
        crop_x=placed.first[0] + x0,
        crop_y=placed.first[1] + y0,
        full_w=placed.full[0],
        full_h=placed.full[1],
        format=fmt,
        tiles_x=tx,
        tiles_y=ty,
        frames=len(frames),
        frame_ms=frame_ms,
        seq_style=seq_style,
        seq_fps=seq_fps,
        palette_offset=HEADER if pal else 0,
        tile_offset=tile_at,
        opaque_mask_offset=mask_at,
        src_w=placed.source[0],
        src_h=placed.source[1],
        anchor_x=placed.anchor[0],
        anchor_y=placed.anchor[1],
    )
    header.pack()  # the struct's own range checks (i16 crop, u16 sizes)
    body = pal + bytes(bits) + bytes(tile_at - mask_at - len(bits)) + bytes(tiles)
    return Picture(header, body)


def chain(
    frames: Sequence[Bytes],
    scales: Sequence[Fraction],
    origin_px: tuple[int, int] = (0, 0),
    *,
    mask: bool = False,
    frame_ms: int = 0,
    seq_fps: int = 0,
    seq_style: int = 0,
) -> list[Picture]:
    """A picture's variant chain (`ir.scale.Stored.chain`, largest first), each variant resampled from the source on
    its own lattice anchored at the same origin (the pack gives the levels consecutive ids)."""
    if not scales or any(b * 2 != a for a, b in pairwise(scales)):
        raise TextureError(f"a variant chain that is not halvings, largest first: {[str(s) for s in scales]}")
    return [
        encode(place(frames, s, origin_px, mask=mask), frame_ms=frame_ms, seq_fps=seq_fps, seq_style=seq_style)
        for s in scales
    ]


# ---- reading an asset back -------------------------------------------------------------------------------------------


def decode(blob: bytes) -> tuple[gf.AssetPicture, list[Bytes]]:
    """A picture asset's header and frames at the stored scale: premultiplied RGBA (h, w, 4) (8888 and T8, through
    the palette) or a mask's values (h, w, 1), each frame read from its tiles' payloads."""
    hd = gf.AssetPicture.unpack(blob)
    if hd.format not in TILES:
        raise TextureError(f"format {hd.format} is not a tiled picture")
    bpp, side, payload = TILES[hd.format]
    palette = None
    if hd.format == FORMAT_T8:
        palette = np.frombuffer(blob, np.uint8, PALETTE_BYTES, hd.palette_offset).reshape(COLOURS, 4)
    frames = []
    n = 0
    for _ in range(hd.frames):
        plane = np.zeros((hd.tiles_y * payload, hd.tiles_x * payload, bpp), np.uint8)
        for j in range(hd.tiles_y):
            for i in range(hd.tiles_x):
                at = hd.tile_offset + n * BLOCK
                block = unswizzle(blob[at : at + BLOCK], side, side * bpp).reshape(side, side, bpp)
                plane[j * payload : (j + 1) * payload, i * payload : (i + 1) * payload] = block[1:-1, 1:-1]
                n += 1
        plane = plane[: hd.h, : hd.w]
        frames.append(palette[plane[..., 0]] if palette is not None else plane)
    return hd, frames


def opaque_bits(blob: bytes) -> list[bool]:
    """The opaque-tile mask of a picture asset, one flag per tile."""
    hd = gf.AssetPicture.unpack(blob)
    n = hd.tiles_x * hd.tiles_y * hd.frames
    raw = blob[hd.opaque_mask_offset : hd.opaque_mask_offset + -(-n // 8)]
    return [bool(raw[i >> 3] >> (i & 7) & 1) for i in range(n)]
