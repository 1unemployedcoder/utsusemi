# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Behaviour: analysis notes A-1 (projection, pixel snap, depth in motion) and A-8 (time base, quantised
# pipeline), observed, no code.
"""BGI's projected objects in canvas units, and the check that decides how a motion is lowered (decision D3 of
wave 3, ADR-0019, render.md section 2).

Projection (A-1 sections 3.2-3.4): a depth z (16.16 source pixels) gives the factor S (16.16) in exact integer
arithmetic with the projection distance d; the object's anchor is the vanishing point C (the centre of the
source screen) plus its fixed position F times S (floored; position scaling off: plus F); a bust-shot's x and
y are first rounded to whole source pixels, half up, every time they are set. The picture is drawn at scale S
about its origin. In canvas units (render.md section 1): positions in `px` (the source times
`canvas.scale_num / canvas.scale_den`, in `canvas.subpixels` steps, rounded half up), the scale operand is S
itself (the picture at canvas scale is the source picture times the canvas scale), the origin in `px` of the
picture at canvas scale.

The reference motion (A-8 sections 3.2, 3.5): at the k-th vblank after a tween starts (the runtime's instants,
`converter.ir.params.vblank_ms`), the progress, the eased factor and each axis of the two-point path follow the
quantised pipeline (`curves`), and the position is projected from the path point. The runtime's `OBJ_TWEEN`
lerps each canvas property through the curve table (render.md section 2). A motion is lowered to a plain tween
only when that lerp stays within `converter.ir.params.tween_tolerance_subpx` of the reference at every vblank
of the tween, for the anchor and for every edge of the picture's extent; otherwise the reference becomes a
track of linear keyframes (`formats.toml [asset.track]`, see `sampled`).
"""

from __future__ import annotations

import hashlib
import math
import struct
from dataclasses import dataclass

from ..common import ConverterError
from ..gen import ops as g
from ..gen import params
from ..ir.model import AssetRef
from . import curves

D = params.CONVERTER_IR_PARAMS_PROJECTION_DISTANCE
TOLERANCE = params.CONVERTER_IR_PARAMS_TWEEN_TOLERANCE_SUBPX
VBLANK_MS = params.CONVERTER_IR_PARAMS_VBLANK_MS
ONE = 1 << 16  # 16.16 fixed point
CX, CY = g.CANVAS["source_width"] // 2, g.CANVAS["source_height"] // 2  # A-1 section 3.4: the vanishing point
_PX_NUM = g.CANVAS["subpixels"] * g.CANVAS["scale_num"]  # px per source pixel = _PX_NUM / _PX_DEN
_PX_DEN = g.CANVAS["scale_den"]
PX_PER_SOURCE = _PX_NUM / _PX_DEN  # px per source pixel
BUST_Y = 479  # A-1 section 3.4: a bust-shot's fixed y is 479 + its y operand (its bottom row on the screen's)


class MotionError(ConverterError):
    """A motion the lowering cannot express (a track whose start is not known, a curve without a shape)."""


def factor(z16: int) -> int:
    """A-1 section 3.2: the perspective factor S (16.16) of a depth Z (16.16 source pixels)."""
    if z16 == 0 or D == 0:
        return ONE
    if z16 > 0:
        return (D << 32) // ((D << 16) + z16)
    return ((D << 16) - z16) // D


def px16(v16: int) -> int:
    """A 16.16 source coordinate in canvas `px`, rounded half up."""
    return (v16 * _PX_NUM + (_PX_DEN << 15)) // (_PX_DEN << 16)


def px(v: int) -> int:
    """Whole source pixels in canvas `px` (exact for the canvas scale 3/8 at 16 subpixels)."""
    return px16(v << 16)


@dataclass(frozen=True)
class Body:
    """What is projected: the picture's size and its origin inside it (source pixels), whether the position
    is scaled by the factor, and whether x and y snap to whole source pixels."""

    w: int
    h: int
    ox: int
    oy: int
    scaled: bool
    snap: bool


@dataclass(frozen=True)
class Point:
    """A fixed position (16.16 source pixels per axis)."""

    x: int
    y: int
    z: int


def point(x: int, y: int, z: int) -> Point:
    return Point(x << 16, y << 16, z << 16)


@dataclass(frozen=True)
class Placement:
    """An object's anchor in canvas `px` and its scale (16.16, relative to the picture at canvas scale)."""

    x: float
    y: float
    scale: float


def place(p: Point, body: Body) -> Placement:
    """A-1 sections 3.2-3.4: the anchor and the drawn scale of an object at a fixed position."""
    fx, fy = p.x, p.y
    if body.snap:
        fx = ((fx + (ONE >> 1)) >> 16) << 16
        fy = ((fy + (ONE >> 1)) >> 16) << 16
    s = factor(p.z)
    if body.scaled:
        ax, ay = (CX << 16) + (fx * s >> 16), (CY << 16) + (fy * s >> 16)
    else:
        ax, ay = (CX << 16) + fx, (CY << 16) + fy
    return Placement(px16(ax), px16(ay), s)


def extent(pl: Placement, body: Body) -> tuple[float, float, float, float]:
    """The picture's box (left, top, right, bottom) in `px`: its size scaled about its origin at the anchor."""
    k = pl.scale / ONE * _PX_NUM / _PX_DEN
    return (pl.x - body.ox * k, pl.y - body.oy * k, pl.x + (body.w - body.ox) * k, pl.y + (body.h - body.oy) * k)


def instants(total_ms: int) -> list[float]:
    """The vblank instants of a tween of `total_ms` (A-8 section 3.2): 0, then every vblank up to and including
    the first whose engine clock (whole milliseconds) reaches the end."""
    out, k = [0.0], 1
    while True:
        t = k * VBLANK_MS
        out.append(t)
        if math.floor(t) >= total_ms:
            return out
        k += 1


def reference(
    a: Point, b: Point, curve: int, total_ms: int, body: Body, times: list[float] | None = None
) -> list[Placement]:
    """A-8 section 3.5 at every vblank instant (or at `times`): the two-point path from a to b on `curve`,
    projected. The progress is taken at the runtime's instant itself (U = floor(min(t, T) * 2^24 / T)): the
    reference's own frame clock (whole milliseconds, polled once a frame) differs from it by less than a frame,
    which is T-TRACE's tolerance (A-8 section 3.2); the check compares the shapes at the same instants."""
    out = []
    for t in instants(total_ms) if times is None else times:
        u = math.floor(min(t, total_ms) * (1 << curves.U_BITS) / max(total_ms, 1))
        f = curves.eased(curve, u) if t > 0 else 0
        p = Point(*(curves.path_value(u_, v, f) for u_, v in ((a.x, b.x), (a.y, b.y), (a.z, b.z))))
        out.append(place(p, body))
    return out


def tween_fits(ref: list[Placement], curve: int, total_ms: int, body: Body) -> bool:
    """Whether the runtime's OBJ_TWEEN from the first to the last placement on `curve` (table lerp of x, y and
    scale) stays within the tolerance of `ref` at every instant, for the anchor and the extent's edges."""
    tab = curves.table(curve)
    p0, p1 = ref[0], ref[-1]
    for t, r in zip(instants(total_ms), ref, strict=True):
        f = tab.at(min(t / total_ms, 1.0)) if total_ms > 0 else 1.0
        rt = Placement(p0.x + (p1.x - p0.x) * f, p0.y + (p1.y - p0.y) * f, p0.scale + (p1.scale - p0.scale) * f)
        if abs(rt.x - r.x) > TOLERANCE or abs(rt.y - r.y) > TOLERANCE:
            return False
        if any(abs(u - v) > TOLERANCE for u, v in zip(extent(rt, body), extent(r, body), strict=True)):
            return False
    return True


@dataclass(frozen=True)
class Keyframe:
    """One keyframe of a track (formats.toml `[asset.track]` item): time, x, y (px), scale, opacity, angle
    (the bytecode's `angle`), curve."""

    time_ms: int
    x: int
    y: int
    scale: int
    opacity: int
    curve: int
    angle: int = 0


LOOP = 1  # formats.toml `[asset.track]` style bit 0: after the last keyframe the track continues at `loop`


@dataclass(frozen=True)
class Track:
    """A track asset: the properties it drives (`tween_props`), its style, keyframes and loop keyframe."""

    props: int
    style: int
    keyframes: tuple[Keyframe, ...]
    loop: int = 0

    @property
    def identity(self) -> str:
        """The derived asset's identity (formats.toml `[key.asset]`): kind `track`, its parameters (props,
        style, count, loop keyframe and a digest of the keyframes), no source asset."""
        words = b"".join(struct.pack("<IiiIIiI", *_kf(k)) for k in self.keyframes)
        digest = hashlib.sha256(words).hexdigest()[:16]
        loop = f",loop {self.loop}" if self.style & LOOP else ""
        return f"track:{self.props},{self.style},{len(self.keyframes)}{loop},{digest}:"

    @property
    def ref(self) -> AssetRef:
        return AssetRef(self.identity)


def _kf(k: Keyframe) -> tuple[int, int, int, int, int, int, int]:
    return (k.time_ms, k.x, k.y, k.scale, k.opacity, k.angle, k.curve)


def sampled(a: Point, b: Point, curve: int, total_ms: int, body: Body) -> Track:
    """The reference as linear keyframes of x, y and scale at whole milliseconds (the track's time unit): two
    candidates per vblank before the move's end, the milliseconds around it, holding the reference's value at the
    vblank, and the last keyframe at the move's exact end with its end value (ruling W3-R38: the track, and a wait on
    it, ends where the original's tween does on any grid; the reference shows that value from its first vblank that
    reaches the end); a candidate is dropped where the line between the kept keyframes around it stays within half
    the tolerance of the reference at every vblank instant (anchor and extent), so the track is within the tolerance
    at every vblank and a long, slow motion is not thousands of keyframes."""
    props = int(g.TweenProps.X | g.TweenProps.Y | g.TweenProps.SCALE)
    ts = instants(total_ms)
    want = reference(a, b, curve, total_ms, body, ts)
    # two candidates per vblank, the whole milliseconds around it, both holding the value at the vblank: the
    # runtime's interpolation at the vblank instant itself is then exact; the end at the move's own time
    inner = [(math.floor(t), k) for k, t in enumerate(ts[:-1])] + [(math.ceil(t), k) for k, t in enumerate(ts[:-1])]
    pairs = sorted({(ms, k) for ms, k in inner if ms < total_ms} | {(total_ms, len(ts) - 1)})
    times = [t for t, _ in pairs]
    vals = [want[k] for _, k in pairs]
    half = TOLERANCE / 2

    def at(i: int, j: int, t: float) -> Placement:
        f = (t - times[i]) / (times[j] - times[i]) if times[j] > times[i] else 0.0
        p, q = vals[i], vals[j]
        return Placement(p.x + (q.x - p.x) * f, p.y + (q.y - p.y) * f, p.scale + (q.scale - p.scale) * f)

    def fits(i: int, j: int) -> bool:
        for t, r in zip(ts, want, strict=True):
            if times[i] <= t <= times[j]:
                p = at(i, j, t)
                if abs(p.x - r.x) > half or abs(p.y - r.y) > half:
                    return False
                if any(abs(u - v) > half for u, v in zip(extent(p, body), extent(r, body), strict=True)):
                    return False
        return True

    keep, i, n = [0], 0, len(times)
    while i < n - 1:
        step = 1
        while i + step * 2 < n and fits(i, i + step * 2):
            step *= 2
        lo, hi = i + step, min(n - 1, i + step * 2)
        while lo < hi:  # the farthest j in (lo, hi] whose segment fits
            mid = (lo + hi + 1) // 2
            if fits(i, mid):
                lo = mid
            else:
                hi = mid - 1
        keep.append(lo)
        i = lo
    kfs = tuple(Keyframe(times[k], round(vals[k].x), round(vals[k].y), round(vals[k].scale), 0, 0) for k in keep)
    return Track(props, 0, kfs)


def angle(degrees: int) -> int:
    """An angle operand of the game (whole degrees) as the bytecode's `angle` (degrees x 100)."""
    return degrees * g.ANGLE_PER_DEGREE


# ---- background layers (analysis note A-10, decision D3 (c)) --------------------------------------------------

SCREEN_W, SCREEN_H = g.CANVAS["source_width"], g.CANVAS["source_height"]


@dataclass(frozen=True)
class Layer:
    """A background layer's transform: the picture point shown at the screen centre (16.16 source pixels) and the
    horizontal and vertical scales (16.16)."""

    cx: int
    cy: int
    sx: int
    sy: int


def pan_layer(x: int, y: int) -> Layer:
    """A-10 section 3.2: the two-position background at integer position (x, y), the picture point at the
    screen's top-left corner, unscaled."""
    return Layer((x + SCREEN_W // 2) << 16, (y + SCREEN_H // 2) << 16, ONE, ONE)


def default_layer(w: int, h: int) -> Layer:
    """A background picture as the game places it by default: centred on the screen, unscaled (its position
    ((w - 1280) >> 1, (h - 960) >> 1), e015f21ba7b8b23e:23-38 sub_012b)."""
    return Layer((((w - SCREEN_W) >> 1) + SCREEN_W // 2) << 16, (((h - SCREEN_H) >> 1) + SCREEN_H // 2) << 16, ONE, ONE)


def layer_reference(a: Layer, b: Layer, kind: str, curve: int, total_ms: int) -> list[Layer]:
    """The reference at every vblank instant: a pan (A-10 section 3.2) moves its integer position with `curve`
    (A-8 section 3.5, integer quantities); a zoom (section 3.3) moves the centre linearly in the progress and
    eases each scale in its reciprocal with `curve` (A-8 section 3.5, layer scale)."""
    out = []
    for t in instants(total_ms):
        u = math.floor(min(t, total_ms) * (1 << curves.U_BITS) / max(total_ms, 1))
        f = curves.eased(curve, u) if t > 0 else 0
        if t >= total_ms:
            out.append(b)
        elif kind == "pan":
            out.append(
                Layer(
                    curves.integer_value(a.cx >> 16, b.cx >> 16, f) << 16,
                    curves.integer_value(a.cy >> 16, b.cy >> 16, f) << 16,
                    a.sx,
                    a.sy,
                )
            )
        else:
            c = (a.cx + ((b.cx - a.cx) * u >> curves.U_BITS), a.cy + ((b.cy - a.cy) * u >> curves.U_BITS))
            out.append(Layer(c[0], c[1], curves.layer_scale(a.sx, b.sx, f), curves.layer_scale(a.sy, b.sy, f)))
    return out


def xform_fits(ref: list[Layer], curve_move: int, curve_scale: int, reciprocal: bool, total_ms: int) -> bool:
    """Whether the runtime's XFORM from the first to the last layer (x and y through `curve_move`, each scale
    through `curve_scale`, as its reciprocal with `reciprocal`) puts every screen corner's picture point within
    the tolerance of the reference's, measured on the screen, at every vblank instant (D3 (c))."""
    tm, ts = curves.table(curve_move), curves.table(curve_scale)
    a, b = ref[0], ref[-1]

    def scale(s0: int, s1: int, f: float) -> float:
        if reciprocal:
            return 1.0 / (1.0 / s0 + (1.0 / s1 - 1.0 / s0) * f)
        return s0 + (s1 - s0) * f

    for t, r in zip(instants(total_ms), ref, strict=True):
        u = min(t / total_ms, 1.0) if total_ms > 0 else 1.0
        fm, fs = tm.at(u), ts.at(u)
        cx, cy = a.cx + (b.cx - a.cx) * fm, a.cy + (b.cy - a.cy) * fm
        sx, sy = scale(a.sx, b.sx, fs), scale(a.sy, b.sy, fs)
        for d, c, s, rc, rs in ((SCREEN_W / 2, cx, sx, r.cx, r.sx), (SCREEN_H / 2, cy, sy, r.cy, r.sy)):
            for edge in (-d, d):  # the picture point under the edge (16.16), its distance on the screen in px
                miss = (c + edge * ONE * ONE / s) - (rc + edge * ONE * ONE / rs)
                if abs(miss / ONE * rs / ONE) * PX_PER_SOURCE > TOLERANCE:
                    return False
    return True
