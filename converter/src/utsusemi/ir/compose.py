# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: render.md sections 1-2 (canvas, the background's transform, an object's placement, sort keys),
# section 10 (premultiplied alpha).
"""The frame-review page's compositor (decision D5 of wave 4): a shot's key frame at canvas scale, enough to frame it.
The background at its transform, then the objects by sort key at their placements and opacities, composited in
premultiplied alpha over black; each picture sampled at the nearest source pixel. Omitted, as the page says: effects
(filters, blur, magnify, diffusion, particles, rain, shakes), transitions, masks and hard light, rotation, a frame
sequence's frames, the window and the text. Pictures come from a loader the command gives (decoded RGBA by source
key, the picture the port shows); none is written anywhere."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from ..gen import ops as g
from .placement import PX_DEN, PX_NUM, Place

SUB = g.CANVAS["subpixels"]
W, H = g.CANVAS["width"], g.CANVAS["height"]
ONE = 1 << 16
FULL = 256

Rgba = npt.NDArray[np.uint8]
Loader = Callable[[str], Rgba | None]
Xform = tuple[int | None, int | None, int, int]


@dataclass(frozen=True)
class Layer:
    """A picture to draw: its source key, its placement (None: the background, at `xform`), opacity and sort key."""

    picture: str
    place: Place | None
    xform: Xform
    opacity: int = FULL
    key: int = 0


def _sample(img: Rgba, xs: npt.NDArray[np.float64], ys: npt.NDArray[np.float64]) -> tuple[Rgba, npt.NDArray[np.bool_]]:
    """The picture's pixels at source coordinates (nearest), and where they fall inside it."""
    xi, yi = np.floor(xs).astype(np.int64), np.floor(ys).astype(np.int64)
    inside = (xi >= 0) & (yi >= 0) & (xi < img.shape[1]) & (yi < img.shape[0])
    return img[np.clip(yi, 0, img.shape[0] - 1), np.clip(xi, 0, img.shape[1] - 1)], inside


def _layer_coords(layer: Layer, img: Rgba, scene: Xform) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]]:
    """Every canvas pixel's centre mapped back to the picture's source pixels (no rotation)."""
    cy, cx = np.mgrid[0:H, 0:W].astype(np.float64)
    px, py = (cx + 0.5) * SUB, (cy + 0.5) * SUB  # px
    mid_x, mid_y = W * SUB / 2, H * SUB / 2
    sx_s, sy_s = scene[2] / ONE, scene[3] / ONE  # the scene transform's inverse
    px = (scene[0] if scene[0] is not None else mid_x) + (px - mid_x) / sx_s
    py = (scene[1] if scene[1] is not None else mid_y) + (py - mid_y) / sy_s
    per = PX_NUM / PX_DEN  # px per source pixel at canvas scale
    if layer.place is None:  # the background: its point (x, y) at the canvas centre, scaled about it
        x0 = layer.xform[0] if layer.xform[0] is not None else img.shape[1] * per / 2
        y0 = layer.xform[1] if layer.xform[1] is not None else img.shape[0] * per / 2
        return (x0 + (px - mid_x) / (layer.xform[2] / ONE)) / per, (y0 + (py - mid_y) / (layer.xform[3] / ONE)) / per
    p, k = layer.place, layer.place.scale / ONE
    return (px - p.x + p.origin_x * k) / k / per, (py - p.y + p.origin_y * k) / k / per


def compose(layers: Sequence[Layer], scene: Xform, load: Loader) -> Rgba:
    """The key frame, RGBA at canvas scale (opaque: over black), from the background up by sort key."""
    out = np.zeros((H, W, 3), dtype=np.float64)
    order = sorted(layers, key=lambda la: (la.place is not None, la.key))
    for la in order:
        img = load(la.picture)
        if img is None or (la.place is not None and la.place.scale == 0):
            continue
        xs, ys = _layer_coords(la, img, scene)
        px, inside = _sample(img, xs, ys)
        a = px[..., 3:4].astype(np.float64) / 255 * (min(la.opacity, FULL) / FULL) * inside[..., None]
        out = px[..., :3].astype(np.float64) * a + out * (1 - a)
    rgba = np.empty((H, W, 4), dtype=np.uint8)
    rgba[..., :3] = np.clip(np.rint(out), 0, 255).astype(np.uint8)
    rgba[..., 3] = 255
    return rgba
