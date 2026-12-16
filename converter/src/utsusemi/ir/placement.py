# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: spec/bytecode.toml (the object ops' operands, the never-set object of OBJ_REMOVE's doc),
# render.md sections 1-2 (canvas, scale, origin, the commit protocol).
"""Pass 4's placement check (`timeline`; docs/design/subsystems/converter.md section 3): every placement the
timeline shows of a picture whose chosen source has other dimensions than the picture the scenario was laid out
for, and whether the chosen picture fits there.

A placement is an object's anchor (`x`, `y` in px), scale (16.16, of the picture at canvas scale), angle and
origin (px of the picture at canvas scale), as its ops set them: `OBJ_SET`, the properties an `OBJ_TWEEN` selects,
a track's keyframes, the origin an `OBJ_XFADE` gives the picture it brings; a staged op's when its batch applies
(render.md section 3.1); an object never set sits at the canvas origin at scale one, unrotated, its origin at the
picture's top-left corner (`OBJ_REMOVE`'s doc). The runtime draws whichever picture the package holds at the op's
operands, so the two pictures share the anchor, the origin point and the scale and differ only in their extent.

The chosen picture fits at a placement when its part on the canvas equals the laid-out picture's part on the
canvas, each edge within `converter.ir.params.tween_tolerance_subpx` (the extent tolerance of the motion check,
ADR-0019): it leaves the canvas only where the laid-out picture leaves it, and there it covers exactly the
laid-out picture's footprint (no spill over the scene beside it, no gap the laid-out picture covered). A motion
between two placements (a tween eases every property with one curve whose table stays in [0, 1]; a track's
segment is linear) moves every edge as one affine function of the progress, so it fits when it fits at both ends
and at each progress where an edge of either picture meets a canvas border, the only points where the clipped
difference changes slope. Not compared, so listed as misfits: a rotated placement (its clipped footprint needs
the rotation's trigonometry), a scrolling object (its wrap period is the picture's width), a picture drawn
through a converter-made asset (a flipbook's frames, a baked mask: `Sizes` None).

What moves both pictures alike is not a placement: a shake's or sway's offsets about it, a layer transform of the
scene (`XFORM`), the camera."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from fractions import Fraction

from ..common import ConverterError
from ..gen import ops as g
from ..gen import params
from ..gen import vram as gv
from . import model as ir

ONE = 1 << 16  # the scale operand's 1.0 (16.16)
# px of the picture at canvas scale per source pixel (subpixels x canvas scale)
PX_NUM, PX_DEN = g.CANVAS["subpixels"] * g.CANVAS["scale_num"], g.CANVAS["scale_den"]
CANVAS = (g.CANVAS["width"] * g.CANVAS["subpixels"], g.CANVAS["height"] * g.CANVAS["subpixels"])  # px
# the centred band: the first of the canvas's rows the screen shows of a picture over the copy's whole screen at the
# game's scale (the menus' backgrounds, ruling LR-261; the choices' places, ui.md section 3), canvas px
BAND = (g.CANVAS["height"] - gv.SCREEN[1]) // 2
TOLERANCE = params.CONVERTER_IR_PARAMS_TWEEN_TOLERANCE_SUBPX
X, Y, SCALE, ANGLE = (int(g.TweenProps.X), int(g.TweenProps.Y), int(g.TweenProps.SCALE), int(g.TweenProps.ANGLE))
OPS = frozenset({"OBJ_SET", "OBJ_XFADE", "OBJ_TWEEN", "OBJ_TRACK", "OBJ_SCROLL", "OBJ_REMOVE"})
REASONS = ("canvas", "rotated", "scroll", "derived")  # why a placement does not fit (the module text)


class PlacementError(ConverterError):
    """A placement record that is not one: a picture size that is not positive."""


@dataclass(frozen=True)
class Place:
    """An object's placement: anchor (px), scale (16.16), angle (the bytecode's `angle`), origin (px)."""

    x: int
    y: int
    scale: int
    angle: int
    origin_x: int
    origin_y: int


NEVER_SET = Place(0, 0, ONE, 0, 0, 0)


@dataclass(frozen=True)
class Sizes:
    """One picture's two sizes in source pixels: the picture the scenario was laid out for and the chosen one."""

    laid_out: tuple[int, int]
    chosen: tuple[int, int]

    def __post_init__(self) -> None:
        if min(*self.laid_out, *self.chosen) <= 0:
            raise PlacementError(f"a picture size that is not positive: {self.laid_out}, {self.chosen}")


@dataclass(frozen=True)
class Shown:
    """One placement (or one motion between two) the timeline shows of a watched picture: the picture, the
    placements at its ends, and why it does not fit (None: it fits)."""

    picture: str
    start: Place
    end: Place
    misfit: str | None


Box = tuple[Fraction, Fraction, Fraction, Fraction]


def edges(p: Place, size: tuple[int, int]) -> Box:
    """A picture's box (left, top, right, bottom) in px at a placement: its size at canvas scale times the scale,
    its origin point at the anchor."""
    k = Fraction(p.scale, ONE)
    left, top = p.x - p.origin_x * k, p.y - p.origin_y * k
    return left, top, left + Fraction(size[0] * PX_NUM, PX_DEN) * k, top + Fraction(size[1] * PX_NUM, PX_DEN) * k


def _clip(v: Fraction, k: int) -> Fraction:
    """Edge `k` of a box (left, top, right, bottom) clipped to the canvas."""
    return min(max(v, Fraction(0)), Fraction(CANVAS[k % 2]))


def _lerp(a: Box, b: Box, f: Fraction) -> Box:
    return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f, a[3] + (b[3] - a[3]) * f)


def fits(a: Place, b: Place, sizes: Sizes) -> str | None:
    """Why the chosen picture does not fit on the motion from `a` to `b` (a == b: one placement), None when it
    fits (the module text). A motion keeps the origin (OBJ_XFADE changes it at once: a placement of its own), so
    with the anchor and the scale lerped by one progress every edge is affine in it."""
    if a.angle or b.angle:
        return "rotated"
    if (a.origin_x, a.origin_y) != (b.origin_x, b.origin_y):
        raise PlacementError("a motion that moves the origin")
    boxes = [(edges(a, s), edges(b, s)) for s in (sizes.laid_out, sizes.chosen)]
    points = {Fraction(0), Fraction(1)}
    for ea, eb in boxes:  # where an edge of either picture meets a canvas border
        for k in range(4):
            for border in (0, CANVAS[k % 2]):
                if ea[k] != eb[k] and 0 < (f := (border - ea[k]) / (eb[k] - ea[k])) < 1:
                    points.add(f)
    for f in sorted(points):
        lo, hi = _lerp(*boxes[0], f), _lerp(*boxes[1], f)
        if any(abs(_clip(lo[k], k) - _clip(hi[k], k)) > TOLERANCE for k in range(4)):
            return "canvas"
    return None


class Placements:
    """The placement check's accumulator over every session a timeline runs (not a record): the watched pictures
    (identity -> their sizes; None: drawn through a converter-made asset, not compared), the tracks' keyframes
    (identity -> (the properties it drives, (x, y, scale, angle) per keyframe)); what it saw (`shown`, distinct)
    and the ops naming a watched picture it met (`met`: unit, source offset, op name)."""

    def __init__(
        self,
        watched: Mapping[str, Sizes | None],
        tracks: Mapping[str, tuple[int, Sequence[tuple[int, int, int, int]]]],
    ) -> None:
        self.watched = watched
        self.tracks = tracks
        self.shown: dict[tuple[str, Place, Place], Shown] = {}
        self.met: set[tuple[str, int | None, str]] = set()

    def op(self, places: ObjectPlaces, unit: str, o: ir.Op) -> None:
        """An object op applies (at once, or when its batch applies)."""
        obj = o["obj"]
        assert isinstance(obj, int), obj
        now, pic = places.place.get(obj, NEVER_SET), places.picture.get(obj)
        n = o.name
        if n in ("OBJ_SET", "OBJ_XFADE"):
            asset = o["asset"]
            if n == "OBJ_XFADE" and pic is None and _flag(o) & g.ObjFlags.ONLY_SHOWN:
                return  # nothing on an object that shows nothing
            if n == "OBJ_SET":
                new = Place(*(_int(o[k]) for k in ("x", "y", "scale", "angle", "origin_x", "origin_y")))
            else:
                new = replace(now, origin_x=_int(o["origin_x"]), origin_y=_int(o["origin_y"]))
            pic = asset.identity if isinstance(asset, ir.AssetRef) else None
            places.place[obj] = new
            if pic is None:
                places.picture.pop(obj, None)
                return
            places.picture[obj] = pic
            if pic in self.watched:
                self.met.add((unit, o.src, n))
                self._see(pic, new, new)
        elif n == "OBJ_TWEEN":
            props = _int(o["props"])
            new = replace(
                now,
                **{k: _int(o[k]) for k, bit in (("x", X), ("y", Y), ("scale", SCALE), ("angle", ANGLE)) if props & bit},
            )
            places.place[obj] = new
            if pic is not None and pic in self.watched:  # a time not above zero sets the end at once
                t = o["time"]
                at_once = t == 0 or (isinstance(t, ir.Val) and t.kind == g.ValKind.IMM and t.payload == 0)
                self._see(pic, new if at_once else now, new)
        elif n == "OBJ_TRACK":
            track = o["track"]
            props, keys = self.tracks.get(track.identity, (0, ())) if isinstance(track, ir.AssetRef) else (0, ())
            for kx, ky, ks, ka in keys:
                got = {"x": kx, "y": ky, "scale": ks, "angle": ka}
                bits = (("x", X), ("y", Y), ("scale", SCALE), ("angle", ANGLE))
                new = replace(now, **{k: got[k] for k, bit in bits if props & bit})
                if pic is not None and pic in self.watched:
                    self._see(pic, now, new)
                now = new
            places.place[obj] = now
        elif n == "OBJ_SCROLL":
            if pic is not None and pic in self.watched and _int(o["speed"]):
                self._see(pic, now, now, "scroll")
        elif n == "OBJ_REMOVE":
            places.picture.pop(obj, None)

    def commit(self, places: ObjectPlaces) -> None:
        """A batch applies: its staged object ops, in order."""
        for _, unit, o in places.staged:
            self.op(places, unit, o)
        places.staged.clear()

    def _see(self, pic: str, a: Place, b: Place, reason: str | None = None) -> None:
        if (pic, a, b) in self.shown and reason is None:
            return
        sizes = self.watched[pic]
        why = reason or ("derived" if sizes is None else fits(a, b, sizes))
        self.shown[(pic, a, b)] = Shown(pic, a, b, why)

    def misfits(self) -> dict[str, list[Shown]]:
        """Per watched picture, the placements it was shown at that do not fit."""
        out: dict[str, list[Shown]] = {}
        for s in self.shown.values():
            if s.misfit is not None:
                out.setdefault(s.picture, []).append(s)
        return out


class ObjectPlaces:
    """One session's objects for the placement check (an accumulator): each object's placement and the picture it
    shows, and the staged object ops waiting for their batch (object, unit, op)."""

    __slots__ = ("picture", "place", "staged")

    def __init__(self) -> None:
        self.place: dict[int, Place] = {}
        self.picture: dict[int, str] = {}
        self.staged: list[tuple[int, str, ir.Op]] = []

    def clear(self, gone: set[int]) -> None:
        """A transition's clear: the objects `gone` are freed (their pictures go, their placements stay) and their
        staged changes other than OBJ_SET are dropped (render.md section 2)."""
        for k in gone:
            self.picture.pop(k, None)
        self.staged = [(k, u, o) for k, u, o in self.staged if k not in gone or o.name == "OBJ_SET"]


def _int(v: ir.Value) -> int:
    if not isinstance(v, int):
        raise PlacementError(f"a placement operand that is not an immediate: {v!r}")
    return v


def _flag(o: ir.Op) -> int:
    v = o["flags"] if "flags" in [x.name for x in o.spec.fixed] else 0
    return v if isinstance(v, int) else 0
