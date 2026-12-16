# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: analysis note A-5 section 3.3 (a mask scales the sprite's alpha, rounded down), render.md
# sections 1-2 (canvas, the background's and the scene's transforms, an object's placement; hard light's two terms),
# 5 (pictures without alpha masked as opaque), 8.1 (diffused variants), 10, spec/bytecode.toml (`OBJ_SET`, `XFORM`),
# spec/formats.toml `[key.asset]`, rulings W4-R13, W4-R14, W4-R16.
"""The pixels of the pictures the converter derives (docs/design/subsystems/converter.md section 4, `texture`;
formats.toml `[key.asset]`), each from its sources' decoded pixels and the parameters its key names:
- `bake_mask` (`bake-mask:<x>,<y>:<picture>,<mask>`): a still sprite under its mask (A-5; render.md section 5), in the
  picture's own frame (the lowering places the bake with the picture's size and origin, ruling W4-R13): each picture
  pixel's alpha becomes floor(alpha * m / 256), m the mask's value at the source-frame pixel the picture pixel's centre
  lands on at its placement (`OBJ_SET`'s anchor, scale, angle, origin), zero outside the mask; colour unchanged. A
  picture without alpha decodes opaque, so it is masked as opaque (the owner's decision, render.md section 5).
- `hard_light` (render.md section 2, ruling W4-R14): the two terms of a hard-light picture at its stored scale, one
  asset of two frames: from premultiplied colour P and alpha A, the multiply term max(0, A - 2P) and the screen term
  max(0, 2P - A) per channel (alpha A in both; exact in 8 bits).
- `layer_frame` and `diffused` (`diffuse:<seed>,<strength>,<where>:<picture>`, render.md section 8.1): the layer alone
  on a transparent source frame at where it lies (`Layer`: the background at its transform, an object at its
  placement, under the scene transform; `ir.compose`'s geometry, resampled by `psp.resample` with each frame pixel's
  centre inside the picture), then `ir.prerender.variant`. A variant is drawn fixed to the canvas: it is stored at
  canvas scale anchored at the canvas's top-left (its transforms are in its pixels).
- `flipbook_frames` (`flipbook:<n>,<interval>:<picture>`): the picture cut into n equal patterns side by side.
A rotated layer under a diffusion is refused (`DerivedError`): no site has one, and its footprint needs a rotation the
separable resampler does not make."""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction

import numpy as np
import numpy.typing as npt

from ..common import ConverterError
from ..gen import ops as g
from ..ir import prerender
from . import resample as rs

Bytes = npt.NDArray[np.uint8]
SOURCE_W, SOURCE_H = g.CANVAS["source_width"], g.CANVAS["source_height"]
CANVAS_W, CANVAS_H = g.CANVAS["width"], g.CANVAS["height"]
SUB = g.CANVAS["subpixels"]
PER = rs.PX_PER_SOURCE  # px per source pixel
ONE = 1 << 16
DEGREE = 100  # the angle type's units per degree (spec/bytecode.toml [types] angle)
MASK_RANGE = 256  # A-5 section 3.3: alpha * m / 256


class DerivedError(ConverterError):
    """A derived picture whose parameters the converter cannot render (a rotated layer under a diffusion, a key that
    does not parse, a pattern count that does not divide the picture)."""


@dataclass(frozen=True)
class Place:
    """An object's placement (`OBJ_SET`'s operands): anchor (px), scale (16.16), angle (1/100 degree, clockwise),
    origin (px of the picture at canvas scale)."""

    x: int
    y: int
    scale: int
    angle: int
    origin_x: int
    origin_y: int


# ---- masks -----------------------------------------------------------------------------------------------------------


def bake_mask(picture: Bytes, mask: Bytes, place: Place) -> Bytes:
    """A still masked sprite (see the module text): straight RGBA (h, w, 4) of the picture's frame; `mask` the grey
    mask (source frame, (H, W))."""
    h, w = picture.shape[:2]
    k = place.scale / ONE
    theta = math.radians(place.angle / DEGREE)
    cos, sin = math.cos(theta), math.sin(theta)
    v, u = np.mgrid[0:h, 0:w].astype(np.float64)
    dx, dy = (u + 0.5) * float(PER) - place.origin_x, (v + 0.5) * float(PER) - place.origin_y
    px = place.x + k * (dx * cos - dy * sin)
    py = place.y + k * (dx * sin + dy * cos)
    mx, my = np.floor(px / float(PER)).astype(np.int64), np.floor(py / float(PER)).astype(np.int64)
    inside = (mx >= 0) & (my >= 0) & (mx < mask.shape[1]) & (my < mask.shape[0])
    m = np.where(inside, mask[np.clip(my, 0, mask.shape[0] - 1), np.clip(mx, 0, mask.shape[1] - 1)], 0)
    out = picture.copy()
    out[..., 3] = (picture[..., 3].astype(np.int64) * m // MASK_RANGE).astype(np.uint8)
    return out


def flipbook_frames(picture: Bytes, patterns: int) -> list[Bytes]:
    """The picture's `patterns` equal patterns, left to right (the lowering's pattern width: the width over the count,
    rounded down)."""
    if patterns < 1 or picture.shape[1] < patterns:
        raise DerivedError(f"a flipbook of {patterns} patterns over a picture {picture.shape[1]} pixels wide")
    pw = picture.shape[1] // patterns
    return [np.ascontiguousarray(picture[:, i * pw : (i + 1) * pw]) for i in range(patterns)]


# ---- hard light ------------------------------------------------------------------------------------------------------


def hard_light(stored: Bytes) -> tuple[Bytes, Bytes]:
    """The multiply and screen terms of a premultiplied picture at its stored scale (see the module text)."""
    a = stored[..., 3:4].astype(np.int64)
    p = stored[..., :3].astype(np.int64)
    multiply = np.concatenate([np.maximum(0, a - 2 * p), a], axis=2).astype(np.uint8)
    screen = np.concatenate([np.maximum(0, 2 * p - a), a], axis=2).astype(np.uint8)
    return multiply, screen


# ---- diffused variants -----------------------------------------------------------------------------------------------

Xform = tuple[int, int, int, int]  # `XFORM`'s point shown at the canvas centre (px) and its two scales (16.16)


@dataclass(frozen=True)
class Layer:
    """Where a layer lies on the frame: an object at its placement, or the background (`place` None) at its transform
    (None: its centre at the canvas centre, unscaled); under the scene transform (None: none)."""

    place: Place | None
    bg: Xform | None = None
    scene: Xform | None = None


def layer_of(where: tuple[str, ...]) -> Layer:
    """The layer of a diffused variant's `where` (`ir.prerender.variant_key`): ("obj", x, y, scale, angle, origin x,
    origin y) or ("bg"[, the background's four]), then, under a scene transform, `ir.prerender.SCENE` and the scene's
    four (ruling LR-2: the marker says which transform four values are). Anything else is refused."""
    kind, rest = where[0], where[1:]
    k = rest.index(prerender.SCENE) if prerender.SCENE in rest else len(rest)
    try:
        own, scene = tuple(int(v) for v in rest[:k]), tuple(int(v) for v in rest[k + 1 :])
    except ValueError:
        raise DerivedError(f"a diffused layer's placement {where!r} that names no one layout") from None
    if len(scene) == (4 if k < len(rest) else 0):
        if kind == "obj" and len(own) == 6:
            return Layer(Place(*own), None, _xf(scene))
        if kind == "bg" and len(own) in (0, 4):
            return Layer(None, _xf(own), _xf(scene))
    raise DerivedError(f"a diffused layer's placement {where!r} that names no one layout")


def _xf(vals: tuple[int, ...]) -> Xform | None:
    return (vals[0], vals[1], vals[2], vals[3]) if vals else None


def diffuse_key(identity: str) -> tuple[int, int, Layer, str]:
    """(seed, strength, layer, picture key) of a diffused variant's key."""
    kind, sep, rest = identity.partition(":")
    params, sep2, picture = rest.partition(":")
    parts = params.split(",")
    if kind != prerender.DIFFUSE or not (sep and sep2) or len(parts) != 3:
        raise DerivedError(f"not a diffused variant's key: {identity[:40]!r}")
    return int(parts[0], 16), int(parts[1]), layer_of(tuple(parts[2].split("."))), picture


def _axis_map(layer: Layer, size: int, dim: int) -> tuple[Fraction, Fraction]:
    """(a, b): the picture's source coordinate u = a * X + b of frame source coordinate X along `dim` (0 x, 1 y)."""
    mid = Fraction((CANVAS_W, CANVAS_H)[dim] * SUB, 2)
    # frame X -> canvas px p = PER X; scene: q = point + (p - mid) / s
    qa, qb = PER, Fraction(0)
    if layer.scene is not None:
        s = Fraction(layer.scene[2 + dim], ONE)
        qa, qb = qa / s, layer.scene[dim] - mid / s
    if layer.place is not None:  # u px = (q - anchor) / k + origin
        k = Fraction(layer.place.scale, ONE)
        anchor = (layer.place.x, layer.place.y)[dim]
        origin = (layer.place.origin_x, layer.place.origin_y)[dim]
        ua, ub = qa / k, (qb - anchor) / k + origin
    else:  # u px = point + (q - mid) / s, the point the picture's centre when none is set
        point = Fraction(size) * PER / 2 if layer.bg is None else Fraction(layer.bg[dim])
        s = Fraction(1) if layer.bg is None else Fraction(layer.bg[2 + dim], ONE)
        ua, ub = qa / s, point + (qb - mid) / s
    return ua / PER, ub / PER


def layer_frame(picture: Bytes, layer: Layer) -> Bytes:
    """The layer alone on a transparent source frame, premultiplied RGBA (H, W, 4) uint8 (see the module text)."""
    if layer.place is not None and layer.place.angle % (360 * DEGREE):
        raise DerivedError("a rotated layer under a diffusion")
    if layer.place is not None and layer.place.scale <= 0:
        return np.zeros((SOURCE_H, SOURCE_W, 4), np.uint8)
    h, w = picture.shape[:2]
    axes = []
    for dim, (size, frame) in enumerate(((w, SOURCE_W), (h, SOURCE_H))):
        a, b = _axis_map(layer, size, dim)
        # the frame pixels whose centre maps into [0, size): a > 0 (scales are positive)
        lo = max(0, math.ceil((0 - b) / a - Fraction(1, 2)))
        hi = min(frame, math.ceil((size - b) / a - Fraction(1, 2)))
        axes.append((lo, hi, rs.Axis(max(0, hi - lo), b + lo * a, a)))
    out = np.zeros((SOURCE_H, SOURCE_W, 4), np.uint8)
    (x0, x1, cols), (y0, y1, rows) = axes
    if x1 > x0 and y1 > y0:
        out[y0:y1, x0:x1] = rs.quantised(rs.resample(rs.premultiplied(picture), rows, cols))
    return out


def diffused(picture: Bytes, layer: Layer, seed: int, strength: int) -> Bytes:
    """A diffused variant's pixels: the layer's frame displaced by the map of `seed` and `strength` at full level,
    premultiplied RGBA on the source frame (store it at canvas scale anchored at the canvas's top-left)."""
    return prerender.variant(layer_frame(picture, layer), seed, strength)
