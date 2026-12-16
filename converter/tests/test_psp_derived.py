# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (every picture is built here from numbers).
"""The pixels of the derived pictures (utsusemi.psp.derived): a baked masked sprite (A-5 section 3.3's rule at the
sprite's placement), hard light's two terms (render.md section 2's passes reproduce hard light), a diffused variant's
layer on the source frame (`ir.compose`'s geometry), its key and flipbook patterns."""

from __future__ import annotations

import random
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from utsusemi.ir import prerender
from utsusemi.psp import derived as dv
from utsusemi.psp import resample as rs
from utsusemi.psp import texture as tx

RNG = random.Random(31)


def _random(shape: tuple[int, ...]) -> np.ndarray:
    """Seeded random bytes of a shape (synthetic pixels)."""
    return np.frombuffer(RNG.randbytes(int(np.prod(shape))), np.uint8).reshape(shape).copy()


ONE = 1 << 16
PER = 6  # px per source pixel


def _mask() -> np.ndarray:
    return _random((dv.SOURCE_H, dv.SOURCE_W))


def test_a_baked_mask_scales_alpha_by_the_mask_under_each_pixel_rounded_down() -> None:
    pic = _random((40, 60, 4))
    mask = _mask()
    got = dv.bake_mask(pic, mask, dv.Place(PER * 100, PER * 200, ONE, 0, 0, 0))
    m = mask[200:240, 100:160].astype(int)
    assert np.array_equal(got[..., 3], (pic[..., 3].astype(int) * m // 256).astype(np.uint8))
    assert np.array_equal(got[..., :3], pic[..., :3])  # colour unchanged (straight alpha)
    opaque = pic.copy()
    opaque[..., 3] = 255  # a picture without alpha decodes opaque and is masked as opaque
    assert np.array_equal(
        dv.bake_mask(opaque, mask, dv.Place(PER * 100, PER * 200, ONE, 0, 0, 0))[..., 3], 255 * m // 256
    )


def test_a_baked_mask_follows_the_placement_and_is_empty_off_the_mask() -> None:
    pic = np.full((10, 20, 4), 255, np.uint8)
    mask = _mask()
    # rotated half a turn about its centre: pixel (u, v) lands on anchor - (u - 10 + 1, v - 5 + 1)
    got = dv.bake_mask(pic, mask, dv.Place(PER * 500, PER * 300, ONE, 180 * 100, PER * 10, PER * 5))
    want = mask[295:305, 490:510][::-1, ::-1].astype(int) * 255 // 256
    assert np.array_equal(got[..., 3], want)
    off = dv.bake_mask(pic, mask, dv.Place(-PER * 50, 0, ONE, 0, 0, 0))
    assert np.all(off[..., 3] == 0)


def test_hard_lights_two_passes_reproduce_hard_light() -> None:
    straight = _random((64, 64, 4))
    stored = rs.quantised(rs.premultiplied(straight))
    multiply, screen = dv.hard_light(stored)
    d = _random((64, 64, 3)) / 255
    tm, ts = multiply[..., :3] / 255, screen[..., :3] / 255
    after_a = d * (1 - tm)  # ZERO x src + ONE_MINUS_SRC_COLOR x dst
    after_b = ts * (1 - after_a) + after_a  # ONE_MINUS_DST_COLOR x src + ONE x dst
    c, a = straight[..., :3] / 255, straight[..., 3:4] / 255
    hard = np.where(c < 0.5, 2 * c * d, 1 - 2 * (1 - c) * (1 - d))
    assert np.max(np.abs(after_b - (d + a * (hard - d)))) <= 2 / 255
    assert np.array_equal(multiply[..., 3], stored[..., 3]) and np.array_equal(screen[..., 3], stored[..., 3])
    asset = tx.encode(tx.Placed((multiply, screen), (0, 0), (64, 64), rs.scale16(rs.NATIVE)))
    assert asset.header.frames == 2


def test_a_picture_a_pass_draws_with_no_palette_is_stored_8888_however_few_its_colours(tmp_path: Path) -> None:
    """A picture the plan marks `direct` (a pass draws it with no palette: hard light's two terms, render_draw.c
    draw_layer and fx.c us_fx_hard_light; the lights' picture, render_effect.c) is stored 8888 however few its colours
    (rulings LR-74, LR-87), where the same pixels drawn as a plain picture are T8; a lights' picture (`one_tile`) of
    more than one tile fails (seeded: `direct` not followed; the tile count unchecked)."""
    from utsusemi.ir import plan as pl
    from utsusemi.psp import package as pkg

    key = "src:t/a:0123456789abcdef"
    two = np.zeros((40, 60, 4), np.uint8)
    two[...] = (200, 100, 50, 255)
    two[:20] = (10, 20, 30, 255)  # two colours: a T8 picture, its terms four colours

    wide_key = "src:t/b:0123456789abcdef"
    wide = np.zeros((40, 200, 4), np.uint8)
    wide[...] = (200, 100, 50, 255)  # one colour, wider than one 8888 tile at the native scale

    class Pictures:
        def picture(self, k: str) -> np.ndarray:
            return {key: two, wide_key: wide}[k]

    src = Pictures()
    hk = f"{pkg.HARD_LIGHT}::{key}"
    plain = pl.Asset(key, "obj", "picture", picture=pl.Picture(key, Fraction(1)))
    lights = pl.Asset(key, "fx", "picture", picture=pl.Picture(key, Fraction(1), direct=True, one_tile=True))
    hard = pl.Asset(hk, "obj", "picture", picture=pl.Picture(hk, Fraction(1), direct=True))
    head, _ = tx.decode(pkg.picture_body(plain, src, tmp_path))  # type: ignore[arg-type]
    assert head.format == tx.FORMAT_T8 and head.frames == 1
    head, frames = tx.decode(pkg.picture_body(hard, src, tmp_path))  # type: ignore[arg-type]
    assert head.frames == 2 and len(frames) == 2
    assert head.format == tx.FORMAT_8888, "a hard-light picture stored T8: its draw loads no palette"
    head, _ = tx.decode(pkg.picture_body(lights, src, tmp_path))  # type: ignore[arg-type]
    assert head.format == tx.FORMAT_8888, "the lights' picture stored T8: render's lights draw it with no palette"
    assert (head.tiles_x, head.tiles_y) == (1, 1)
    native = Fraction(8, 3)  # the largest stored scale: the source's own pixels
    big = pl.Asset(wide_key, "fx", "picture", picture=pl.Picture(wide_key, native, direct=True, one_tile=True))
    with pytest.raises(pkg.PackageError, match="lights picture of 2 tiles"):  # 200 px: 2 x 1 tiles of 126
        pkg.picture_body(big, src, tmp_path)  # type: ignore[arg-type]


def test_an_object_layer_lies_on_the_frame_at_its_placement() -> None:
    pic = _random((50, 30, 4))
    layer = dv.Layer(dv.Place(PER * 400, PER * 300, ONE, 0, PER * 10, PER * 20), None, None)
    frame = dv.layer_frame(pic, layer)
    want = rs.quantised(rs.premultiplied(pic))
    assert np.array_equal(frame[280:330, 390:420], want)
    frame[280:330, 390:420] = 0
    assert not frame.any()


def test_a_background_layer_takes_its_transform_and_the_scene_its_own() -> None:
    pic = _random((dv.SOURCE_H, dv.SOURCE_W, 4))
    pic[..., 3] = 255
    plain = dv.layer_frame(pic, dv.Layer(None))  # no transform: its centre at the canvas centre
    assert np.array_equal(plain, rs.quantised(rs.premultiplied(pic)))
    # the point 60 source pixels right of the picture's centre shown at the canvas centre: the picture moves left
    moved = dv.layer_frame(pic, dv.Layer(None, (PER * 700, PER * 480, ONE, ONE)))
    assert np.array_equal(moved[:, : dv.SOURCE_W - 60], plain[:, 60:]) and not moved[:, dv.SOURCE_W - 60 :].any()
    # a scene transform of scale 2 about the canvas centre doubles the layer there: a square of 80 becomes 160
    pic[...] = 255
    pic[440:520, 600:680, :3] = 0
    scene = dv.layer_frame(pic, dv.Layer(None, None, (PER * 640, PER * 480, 2 * ONE, 2 * ONE)))
    assert np.all(scene[405:555, 565:715, :3] == 0) and np.all(scene[390, 640, :3] == 255)
    assert np.all(scene[480, 550, :3] == 255) and np.all(scene[480, 730, :3] == 255)


def test_where_and_keys() -> None:
    assert dv.layer_of(("obj", "1", "2", "65536", "0", "3", "4")).place == dv.Place(1, 2, 65536, 0, 3, 4)
    assert dv.layer_of(("bg",)) == dv.Layer(None)
    xf = ("1", "2", "65536", "65536")
    assert dv.layer_of(("bg", *xf)) == dv.Layer(None, (1, 2, 65536, 65536))  # the background's own transform
    assert dv.layer_of(("bg", "scene", *xf)) == dv.Layer(None, None, (1, 2, 65536, 65536))  # the scene's (LR-2)
    assert dv.layer_of(("obj", "1", "2", "65536", "0", "3", "4", "scene", *xf)).scene == (1, 2, 65536, 65536)
    for bad in (("bg", "1", "2"), ("bg", "scene"), ("obj", "1", "2", "3"), ("bg", "x", "1", "2", "3")):
        with pytest.raises(dv.DerivedError, match="no one layout"):
            dv.layer_of(bad)
    key = prerender.variant_key("src:a/b:0123", ("obj", 6, -12, 65536, 0, 0, 0), 0xABC, 40)
    seed, strength, layer, pic = dv.diffuse_key(key)
    assert (seed, strength, pic) == (0xABC, 40, "src:a/b:0123") and layer.place == dv.Place(6, -12, 65536, 0, 0, 0)
    with pytest.raises(dv.DerivedError):
        dv.layer_frame(np.zeros((4, 4, 4), np.uint8), dv.Layer(dv.Place(0, 0, ONE, 4500, 0, 0)))


def test_a_diffused_variant_is_the_operator_over_the_layer_frame_stored_at_canvas_scale() -> None:
    pic = _random((40, 40, 4))
    layer = dv.Layer(dv.Place(PER * 600, PER * 400, ONE, 0, 0, 0))
    frame = dv.layer_frame(pic, layer)
    assert np.array_equal(dv.diffused(pic, layer, 7, 0), frame)  # strength zero displaces nothing
    got = dv.diffused(pic, layer, 7, 64)
    assert np.array_equal(got, prerender.variant(frame, 7, 64)) and not np.array_equal(got, frame)
    hd = tx.encode(tx.place([got], Fraction(1), premultiplied=True)).header
    assert (hd.full_w, hd.full_h) == (480, 360) and 220 <= hd.crop_x <= 225 and 145 <= hd.crop_y <= 150


def test_flipbook_patterns() -> None:
    pic = _random((8, 31, 4))
    frames = dv.flipbook_frames(pic, 3)
    assert [f.shape for f in frames] == [(8, 10, 4)] * 3 and np.array_equal(frames[2], pic[:, 20:30])
    with pytest.raises(dv.DerivedError):
        dv.flipbook_frames(pic, 40)
