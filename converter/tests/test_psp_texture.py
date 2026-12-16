# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (every picture is built here from numbers).
"""The texture encoder (utsusemi.psp.texture, psp.resample): the GE swizzle, tiles with gutters, the opaque-tile mask,
lossless T8 (INV-CONV-4), the origin-anchored lattice that puts both pictures of a pair on one grid, the resampler's
reach and premultiplied gamma-space kernel, variant chains, and the anchor of each picture."""

from __future__ import annotations

import random
from fractions import Fraction

import numpy as np
import pytest

from utsusemi.gen import formats as gf
from utsusemi.gen import params
from utsusemi.psp import resample as rs
from utsusemi.psp import texture as tx

RNG = random.Random(20261203)


def _random(shape: tuple[int, ...]) -> np.ndarray:
    """Seeded random bytes of a shape (synthetic pixels)."""
    return np.frombuffer(RNG.randbytes(int(np.prod(shape))), np.uint8).reshape(shape).copy()


def _rgba(h: int, w: int, alpha: int | None = 255) -> np.ndarray:
    px = _random((h, w, 4))
    if alpha is not None:
        px[..., 3] = alpha
    return px


def _swizzle_by_loops(texels: np.ndarray) -> bytes:
    """The PSPSDK sample's swizzle, byte by byte: block (i / 16, j / 8), row-major blocks of 16 bytes x 8 rows."""
    rows, width = texels.shape
    out = bytearray(rows * width)
    for j in range(rows):
        for i in range(width):
            block = (j // 8) * (width // 16) + i // 16
            out[block * 128 + (j % 8) * 16 + i % 16] = texels[j, i]
    return bytes(out)


def test_swizzle_is_the_ge_block_order_and_unswizzle_inverts_it() -> None:
    texels = _random((16, 64))
    assert tx.swizzle(texels) == _swizzle_by_loops(texels)
    assert np.array_equal(tx.unswizzle(tx.swizzle(texels), 16, 64), texels)
    with pytest.raises(tx.TextureError):
        tx.swizzle(np.zeros((12, 64), np.uint8))


def _raw_tile(blob: bytes, n: int, fmt: int) -> np.ndarray:
    hd = gf.AssetPicture.unpack(blob)
    bpp, side, _ = tx.TILES[fmt]
    at = hd.tile_offset + n * tx.BLOCK
    return tx.unswizzle(blob[at : at + tx.BLOCK], side, side * bpp).reshape(side, side, bpp)


def test_8888_tiles_hold_the_picture_with_gutters_repeating_neighbours_and_edges() -> None:
    pic = _rgba(300, 400)
    placed = tx.place([pic], rs.NATIVE)
    asset = tx.encode(placed)
    blob = asset.blob()
    hd, frames = tx.decode(blob)
    assert (hd.format, hd.tiles_x, hd.tiles_y, hd.w, hd.h) == (tx.FORMAT_8888, 4, 3, 400, 300)
    assert hd.tile_offset % gf.META_SECTOR == 0 and len(blob) == hd.tile_offset + 12 * gf.META_BLOCK
    stored = placed.frames[0]
    assert np.array_equal(frames[0], stored)
    p = gf.META_TILE_8888_PAYLOAD_PX
    t01 = _raw_tile(blob, 1, tx.FORMAT_8888)  # tile (1, 0)
    assert np.array_equal(t01[1:-1, 0], stored[0:p, p - 1])  # left gutter = the neighbour's last payload column
    assert np.array_equal(t01[0, 1:-1], stored[0, p : 2 * p])  # top gutter at the picture's top = its own edge row
    t00 = _raw_tile(blob, 0, tx.FORMAT_8888)
    assert np.array_equal(t00[1:-1, 0], stored[0:p, 0])  # the picture's left edge repeated
    last = _raw_tile(blob, 11, tx.FORMAT_8888)  # tile (3, 2): partly outside, clamped to the picture's last pixel
    assert np.array_equal(last[-1, -1], stored[-1, -1])


def test_opaque_tiles_are_marked_only_when_every_payload_pixel_is_opaque() -> None:
    pic = _rgba(260, 260)
    pic[200, 200, 3] = 254  # tile (1, 1) of the 126-pixel payload grid
    blob = tx.encode(tx.place([pic], rs.NATIVE)).blob()
    bits = tx.opaque_bits(blob)
    assert len(bits) == 9 and not bits[4] and all(b for i, b in enumerate(bits) if i != 4)


def _colours(n: int) -> np.ndarray:
    """A picture holding exactly n premultiplied colours (opaque, distinct)."""
    pic = np.zeros((32, n, 4), np.uint8)
    pic[..., 0] = np.arange(n) % 256
    pic[..., 1] = np.arange(n) // 256
    pic[..., 3] = 255
    return pic


def test_t8_only_when_lossless_and_it_decodes_to_its_8888_source() -> None:
    # INV-CONV-4: a T8 picture decodes to exactly its 8888 source; 257 colours stay 8888
    for n, want in ((256, tx.FORMAT_T8), (257, tx.FORMAT_8888)):
        placed = tx.place([_colours(n)], rs.NATIVE)
        blob = tx.encode(placed).blob()
        hd, frames = tx.decode(blob)
        assert hd.format == want
        assert np.array_equal(frames[0], placed.frames[0])
    assert gf.AssetPicture.unpack(tx.encode(tx.place([_colours(256)], rs.NATIVE)).blob()).palette_offset == tx.HEADER


def test_a_t8_that_does_not_decode_back_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    # INV-CONV-4 seeded: a wrong index map must fail the decode-back check, not ship
    good = tx._indices
    monkeypatch.setattr(tx, "_indices", lambda f, p: (good(f, p) + 1).astype(np.uint8))
    with pytest.raises(tx.TextureError, match="decode back"):
        tx.encode(tx.place([_colours(40)], rs.NATIVE))


def test_masks_are_i8_whole_with_t8_tiles() -> None:
    grey = _random((300, 520))
    placed = tx.place([grey], rs.NATIVE, mask=True)
    hd, frames = tx.decode(tx.encode(placed).blob())
    assert (hd.format, hd.tiles_x, hd.tiles_y, hd.w, hd.h) == (tx.FORMAT_I8, 3, 2, 520, 300)
    assert np.array_equal(frames[0][..., 0], grey)
    with pytest.raises(tx.TextureError, match="one grey channel"):
        tx.place([_rgba(8, 8)], rs.NATIVE, mask=True)


def test_the_alpha_crop_and_the_frame() -> None:
    pic = np.zeros((100, 300, 4), np.uint8)
    pic[20:80, 50:250] = (200, 100, 50, 255)
    hd = tx.encode(tx.place([pic], rs.NATIVE)).header
    assert (hd.crop_x, hd.crop_y, hd.w, hd.h, hd.full_w, hd.full_h) == (50, 20, 200, 60, 300, 100)
    empty = tx.encode(tx.place([np.zeros((10, 10, 4), np.uint8)], rs.NATIVE)).header
    assert (empty.w, empty.h, empty.tiles_x, empty.tiles_y) == (0, 0, 0, 0)


# ---- the resampler ---------------------------------------------------------------------------------------------------


def test_native_with_an_origin_on_the_source_grid_is_a_copy() -> None:
    pic = _rgba(50, 70, None)
    placed = tx.place([pic], rs.NATIVE, (6 * 13, 6 * 7))  # origin (13, 7) source pixels
    assert placed.first == (0, 0) and placed.full == (70, 50)
    assert np.array_equal(placed.frames[0], rs.quantised(rs.premultiplied(pic)))


def test_the_kernel_reaches_at_most_the_lobes() -> None:
    lobes = params.CONVERTER_PSP_PARAMS_RESAMPLE_LOBES  # the spec value, not the module's copy
    for scale, origin in ((Fraction(1), 0), (Fraction(1, 2), 30), (Fraction(4, 3), 7), (rs.NATIVE, 3)):
        lat = rs.lattice(700, origin, scale)
        idx, w = rs._taps(lat.axis, 700)
        centre = float(lat.axis.start) + (np.arange(lat.axis.count) + 0.5) * float(lat.axis.step)
        far = np.abs(idx + 0.5 - centre[:, None]) / max(float(lat.axis.step), 1.0)  # in stored pixels
        assert np.all(far[w != 0] < lobes)
        assert np.allclose(w.sum(axis=1), 1.0)


def test_a_source_pixel_reaches_at_most_the_lobes() -> None:
    base = np.zeros((64, 512, 4), np.uint8)
    hit = base.copy()
    hit[30, 200] = (255, 255, 255, 255)
    a = tx.place([base], Fraction(1)).frames[0].astype(int)
    b = tx.place([hit], Fraction(1)).frames[0].astype(int)
    xs = np.nonzero(np.any(a != b, axis=(0, 2)))[0]
    centre = int(200.5 * 3 / 8)  # the stored column holding the source pixel's centre
    lobes = params.CONVERTER_PSP_PARAMS_RESAMPLE_LOBES  # the spec value, not the module's copy
    assert len(xs) and xs.min() >= centre - lobes and xs.max() <= centre + lobes


def test_an_opaque_picture_stays_opaque_to_its_border() -> None:
    placed = tx.place([_rgba(960, 1280)], Fraction(1))
    assert placed.frames[0].shape == (360, 480, 4) and np.all(placed.frames[0][..., 3] == 255)


def test_premultiplied_and_in_gamma_space() -> None:
    # transparent pixels carry garbage colour: premultiplied resampling ignores it (no fringe)
    pic = _rgba(64, 64, None)
    pic[..., 3] = 0
    pic[:, 32:] = (40, 80, 120, 255)
    out = tx.place([pic], Fraction(1, 2)).frames[0]
    assert np.all(out[..., :3] <= out[..., 3:])
    edge = out[:, : 32 * 3 // 16]  # the columns left of the edge's reach hold no colour
    assert np.all(edge[:, :2] == 0)
    # gamma space: a fine black and white grating averages to mid grey in the stored values
    grating = np.zeros((64, 64, 4), np.uint8)
    grating[:, ::2] = (255, 255, 255, 255)
    grating[:, 1::2] = (0, 0, 0, 255)
    mid = tx.place([grating], Fraction(3, 8)).frames[0][8:-8, 4:-4, 0].astype(int)  # 8x downscale (a quarter of canvas)
    assert np.all(np.abs(mid - 128) <= 2)


# ---- the origin-anchored grid ----------------------------------------------------------------------------------------


def _alpha_about_origin(placed: tx.Placed, origin_px: tuple[int, int]) -> dict[tuple[int, int], int]:
    """Every stored alpha keyed by its lattice column and row about the origin (frame index - c)."""
    cx = rs.frame_start(origin_px[0], placed.scale16)
    cy = rs.frame_start(origin_px[1], placed.scale16)
    a = placed.frames[0][..., 3]
    out = {}
    for y, x in zip(*np.nonzero(a), strict=True):
        out[(int(x) + placed.first[0] - cx, int(y) + placed.first[1] - cy)] = int(a[y, x])
    return out


def test_both_pictures_of_a_pair_lie_on_one_grid_whatever_their_frames() -> None:
    shape = np.zeros((90, 70, 4), np.uint8)
    shape[10:80, 15:60] = (90, 30, 200, 255)
    shape[30:50, 20:40, 3] = 120
    d = 5  # the second picture: 5 source pixels more on the left, its origin moved with it
    wide = np.zeros((90, 75, 4), np.uint8)
    wide[:, d:] = shape
    o_shape, o_wide = (6 * 35, 6 * 80), (6 * (35 + d), 6 * 80)
    a = _alpha_about_origin(tx.place([shape], Fraction(1), o_shape), o_shape)
    b = _alpha_about_origin(tx.place([wide], Fraction(1), o_wide), o_wide)
    assert a == b
    # seeded: anchored at their top-left corners instead, the two grids do not meet (5 * 3/8 is not whole)
    c = _alpha_about_origin(tx.place([shape], Fraction(1)), (0, 0))
    e = _alpha_about_origin(tx.place([wide], Fraction(1)), (0, 0))
    shifted = {(x - round(d * 3 / 8), y): v for (x, y), v in e.items()}
    assert shifted != c


def test_the_frame_start_is_the_runtime_formula_and_never_past_the_picture() -> None:
    for s in (Fraction(1), Fraction(4, 3), rs.NATIVE, rs.NATIVE / 4, Fraction(37, 29)):
        s16 = rs.scale16(s)
        for o in range(-300, 300, 7):
            lat = rs.lattice(1000, o, s)
            assert lat.first >= -1
            assert rs.frame_start(o, s16) == -((-o * s16) // (16 * 65536))


def test_a_crop_region_keeps_its_columns_on_the_whole_pictures_grid() -> None:
    pic = _rgba(200, 300)
    whole = tx.place([pic], Fraction(2), (6 * 100, 6 * 50))
    part = tx.place([pic], Fraction(2), (6 * 100, 6 * 50), region=(120, 40, 90, 60))
    x0, y0 = part.first[0] - whole.first[0], part.first[1] - whole.first[1]
    h, w = part.frames[0].shape[:2]
    assert part.full == whole.full and np.array_equal(part.frames[0], whole.frames[0][y0 : y0 + h, x0 : x0 + w])


# ---- chains and anchors ----------------------------------------------------------------------------------------------


def test_a_chain_halves_from_the_source() -> None:
    pic = _rgba(400, 600)
    assets = tx.chain([pic], (Fraction(2), Fraction(1), Fraction(1, 2)), (6 * 300, 6 * 400))
    assert [a.header.stored_scale for a in assets] == [2 << 16, 1 << 16, 1 << 15]
    assert [a.header.w for a in assets] == [450, 225, 112]  # 112.5 columns: the centres inside the picture
    # every level says the source frame and the anchor alike (ruling LR-83: play's facts from any level; LR-84)
    heads = [gf.AssetPicture.unpack(a.blob()) for a in assets]
    assert {(h.src_w, h.src_h, h.anchor_x, h.anchor_y) for h in heads} == {(600, 400, 6 * 300, 6 * 400)}
    with pytest.raises(tx.TextureError, match="halvings"):
        tx.chain([pic], (Fraction(2), Fraction(3, 4)))
