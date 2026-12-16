# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: render.md sections 1-2 and 10 (canvas, camera modes, the background's and the scene's transforms,
# an object's placement, stored scale and variant chains), resources.md section 5 (the cropped variant), ADR-0020,
# rulings W4-R16 (S1) and W4-R18 item 2.
"""Pass 6: the geometry of a crop chain (ADR-0020; resources.md section 5; rulings W4-R16 and W4-R18 item 2). A picture
whose variants do not fit beside a frame's working set stores each level of its chain (`ir.scale`) as the region the
frames drawing from that level show (`ir.draws`), a level whose region is the whole picture staying whole; the runtime
draws a frame from the crop of the level its drawn scale selects, which holds what the frame shows (INV-GPU-6's check).

The geometry of a draw (render.md sections 1-2, as the frame-review compositor `ir.compose` maps a canvas pixel back
to a picture's pixels): the camera's window into the canvas (`window`: the screen's size over the camera's scale, at
its y offset; `fit` shows the whole canvas), mapped through the scene transform (the point shown at the canvas centre,
scaled about it) into the layer's picture: an object's placement (anchor, origin, scale; rotation not followed), or the
background's transform (its point shown at the canvas centre, its centre when none is set, scaled about it), in the
picture's own pixels (`shown`); a shake's offset (px, added to the drawn position after the layer's scale) widens it
by that offset over the layer's scale (`widened`). A level's region (`region`) is the union of what its frames show,
widened by `converter.psp.params.resample_lobes` texels at the level's scale (the resampler reaches that far), clipped
to the frame, in whole pixels; its key is `crop:<x>,<y>,<w>,<h>,<halvings>:<key>` (ADR-0090's grammar: `<halvings>`
below the picture's stored scale, as a `half` variant's)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction

from ..common import ConverterError
from ..gen import ops as g
from ..gen import params

SUB = g.CANVAS["subpixels"]  # px per canvas pixel
W, H = g.CANVAS["width"], g.CANVAS["height"]
PER = Fraction(SUB * g.CANVAS["scale_num"], g.CANVAS["scale_den"])  # px per source pixel at canvas scale
SOURCE_OF_CANVAS = Fraction(g.CANVAS["scale_num"], g.CANVAS["scale_den"])
LOBES = params.CONVERTER_PSP_PARAMS_RESAMPLE_LOBES
KIND = "crop"  # the derived key's kind (formats.toml [key.asset])
Box = tuple[Fraction, Fraction, Fraction, Fraction]  # left, top, right, bottom
Point = tuple[int | None, int | None]  # a transform's point shown at the canvas centre (px; None: the centre)


class CropError(ConverterError):
    """A cropped level that cannot be made: a region that is empty or outside its picture."""


@dataclass(frozen=True)
class Layer:
    """Where a layer's picture sits: on an object (its anchor and origin in px, its scale) or the background (`obj`
    False: its transform's point and scales); `frame` the picture's size in source pixels."""

    obj: bool
    x: int | None
    y: int | None
    origin: tuple[int, int]
    scale: tuple[Fraction, Fraction]
    frame: tuple[int, int]


def window(camera_y: int, k: Fraction, screen: tuple[int, int]) -> Box:
    """The camera's window into the canvas (px): the screen's size over the camera's scale `k`, within the canvas, at
    the camera's y offset (horizontally centred: `fit` shows the whole canvas between bars)."""
    w, h = min(Fraction(W * SUB), screen[0] * SUB / k), min(Fraction(H * SUB), screen[1] * SUB / k)
    x0 = (W * SUB - w) / 2
    y0 = min(Fraction(camera_y), H * SUB - h)
    return (x0, y0, x0 + w, y0 + h)


def shown(view: Box, scene: tuple[Point, tuple[Fraction, Fraction]], layer: Layer) -> Box:
    """The part of the layer's picture (source pixels) a canvas box shows: back through the scene transform, then the
    layer's own (each map is affine and increasing on each axis, so the corners map to the corners)."""
    mid = (Fraction(W * SUB, 2), Fraction(H * SUB, 2))
    out: list[Fraction] = []
    for k, edge in enumerate(view):
        a = k % 2
        p0 = scene[0][a]
        v = (mid[a] if p0 is None else Fraction(p0)) + (edge - mid[a]) / scene[1][a]
        s = layer.scale[a]
        if layer.obj:
            anchor = layer.x if a == 0 else layer.y
            u = (v - (anchor or 0) + layer.origin[a] * s) / s
        else:
            c = layer.x if a == 0 else layer.y
            u = (Fraction(layer.frame[a]) * PER / 2 if c is None else Fraction(c)) + (v - mid[a]) / s
        out.append(u / PER)
    return (out[0], out[1], out[2], out[3])


def widened(box: Box, offset: int, scales: tuple[Fraction, Fraction]) -> Box:
    """A layer's shown part with its shake's largest offset (px, on the canvas after the layer's `scales`) both ways."""
    if not offset:
        return box
    dx, dy = offset / (scales[0] * PER), offset / (scales[1] * PER)
    return (box[0] - dx, box[1] - dy, box[2] + dx, box[3] + dy)


def whole(frame: tuple[int, int]) -> Box:
    return (Fraction(0), Fraction(0), Fraction(frame[0]), Fraction(frame[1]))


def hull(a: Box | None, b: Box) -> Box:
    if a is None:
        return b
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def region(boxes: list[Box], frame: tuple[int, int], scale: Fraction) -> tuple[int, int, int, int]:
    """A level's region (x, y, width, height in source pixels): the union of its frames' boxes, widened by the
    resampler's lobes at the level's `scale` (of canvas scale), clipped to the frame."""
    shown_ = [b for b in boxes if not empty(b)]
    if not shown_:
        raise CropError("a cropped level without a frame that shows its picture")
    u = shown_[0]
    for b in shown_[1:]:
        u = hull(u, b)
    margin = math.ceil(LOBES / (SOURCE_OF_CANVAS * scale))  # source pixels per lobe texel at that scale
    x0, y0 = max(0, math.floor(u[0]) - margin), max(0, math.floor(u[1]) - margin)
    x1, y1 = min(frame[0], math.ceil(u[2]) + margin), min(frame[1], math.ceil(u[3]) + margin)
    if x1 <= x0 or y1 <= y0:
        raise CropError("a cropped level whose region lies outside its picture")
    return (x0, y0, x1 - x0, y1 - y0)


def empty(box: Box) -> bool:
    """A box that holds no pixel (a draw that shows nothing of its picture, once clipped to it)."""
    return box[0] >= box[2] or box[1] >= box[3]


def inside(box: Box, reg: tuple[int, int, int, int]) -> bool:
    """Whether a draw's box (source pixels, clipped to its frame) lies inside a crop's region (an empty one does)."""
    x, y, w, h = reg
    return empty(box) or (box[0] >= x and box[1] >= y and box[2] <= x + w and box[3] <= y + h)


def clipped(box: Box, frame: tuple[int, int]) -> Box:
    """A box clipped to the picture's frame (the part outside shows nothing of it)."""
    return (
        max(box[0], Fraction(0)),
        max(box[1], Fraction(0)),
        min(box[2], Fraction(frame[0])),
        min(box[3], Fraction(frame[1])),
    )


def key(picture: str, reg: tuple[int, int, int, int], halvings: int) -> str:
    """The derived key of a picture's cropped level `halvings` halvings below its stored scale."""
    return f"{KIND}:{reg[0]},{reg[1]},{reg[2]},{reg[3]},{halvings}:{picture}"
