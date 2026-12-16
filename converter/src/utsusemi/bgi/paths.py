# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Behaviour: analysis notes A-11 (keyframed motion), A-8 (time base, quantised pipeline) and A-1 (projection),
# observed, no code.
"""BGI's keyframed motion (0x30e) as a looping track (analysis note A-11, ruling W3-R11).

The game plays the elements of the array in order, forever (sequence style 1, every site): an element with a
duration runs the engine's path tween from the object's current fixed position through its points (two points:
the linear two-point path of A-8 section 3.5; three or more: a natural cubic spline over unit-spaced knots at the
eased factor, truncated to 16.16), its level linearly to the element's transparency and its angle from the
previous element's angle to its own on its rotation curve (A-11 section 3.3); the next element starts one frame
interval after the tween ends (the wait's end). An element without a duration sets the last point and the level
at once. The first pass starts from the object's state before the command, every later pass from the last
element's end, so the track holds the first pass and then one steady period, and loops back to the period's
first keyframe (`formats.toml [asset.track]` style bit 0 and `loop`). Sampled at every vblank instant like
`motion.sampled`, decimated within half `converter.ir.params.tween_tolerance_subpx` of position and extent (the
angle by the picture's corners), one level unit of opacity."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from ..gen import ops as g
from . import curves, motion

HOLD_MS = motion.VBLANK_MS  # A-11 section 3.3: the next element starts one frame interval after a tween's end
FULL = 256  # the top of the level range: opacity = FULL - transparency


@dataclass(frozen=True)
class Element:
    """One element of the array: its points (16.16 source pixels), angle (whole degrees), transparency, move and
    rotation curves and duration (ms)."""

    points: tuple[motion.Point, ...]
    angle: int
    level: int
    move_curve: int
    rot_curve: int
    duration: int


@dataclass(frozen=True)
class State:
    """The object's fixed position (16.16), angle (16.16 degrees) and transparency."""

    pos: motion.Point
    angle: int
    level: int


@dataclass(frozen=True)
class Sample:
    """The object at one instant in canvas terms: anchor and scale (`motion.Placement`), angle (the bytecode's
    `angle`, unrounded), opacity."""

    at: motion.Placement
    angle: float
    opacity: float


def spline(ys: Sequence[int], x: float) -> int:
    """A-11 section 3.3: the natural cubic spline through `ys` at the knots 0 .. n - 1, at `x`, truncated toward
    zero (c_0 = c_(n-1) = 0; the tridiagonal system by forward elimination and back substitution, in double)."""
    n = len(ys)
    c = [0.0] * n
    m = n - 2
    if m > 0:
        rhs = [3.0 * (ys[i - 1] - 2 * ys[i] + ys[i + 1]) for i in range(1, n - 1)]
        cp, dp = [0.0] * m, [0.0] * m
        cp[0], dp[0] = 1.0 / 4.0, rhs[0] / 4.0
        for i in range(1, m):
            den = 4.0 - cp[i - 1]
            cp[i], dp[i] = 1.0 / den, (rhs[i] - dp[i - 1]) / den
        sol = [0.0] * m
        sol[-1] = dp[-1]
        for i in range(m - 2, -1, -1):
            sol[i] = dp[i] - cp[i] * sol[i + 1]
        c[1 : n - 1] = sol
    i = min(max(math.floor(x), 0), n - 2)
    tau = x - i
    d = (c[i + 1] - c[i]) / 3.0
    b = ys[i + 1] - ys[i] - c[i] - d
    return math.trunc(ys[i] + b * tau + c[i] * tau**2 + d * tau**3)


def _path(pts: Sequence[motion.Point], f: int) -> motion.Point:
    """A-11 section 3.3: the path at the eased factor f (1/65536 units); the last point at f >= 65536."""
    if f >= curves.F_ONE:
        return pts[-1]
    if len(pts) == 2:
        a, b = pts
        return motion.Point(*(curves.path_value(u, v, f) for u, v in ((a.x, b.x), (a.y, b.y), (a.z, b.z))))
    x = (len(pts) - 1) * f / curves.F_ONE
    return motion.Point(*(spline([getattr(p, ax) for p in pts], x) for ax in ("x", "y", "z")))


def _at(start: State, prev_angle: int, el: Element, cur: float) -> State:
    """The element's tween `cur` ms after it starts, from `start` (A-8 sections 3.2, 3.5; A-11 section 3.3)."""
    u = math.floor(min(cur, el.duration) * (1 << curves.U_BITS) / el.duration)
    f = curves.eased(el.move_curve, u) if cur > 0 else 0
    pos = _path((start.pos, *el.points), f)
    level = curves.integer_value(start.level, el.level, curves.eased(0, u))
    a0, a1 = prev_angle << 16, el.angle << 16
    angle = a0 + (curves.eased(el.rot_curve, u) * (a1 - a0)) // curves.F_ONE if cur > 0 else a0
    if cur >= el.duration:
        pos, level, angle = el.points[-1], el.level, a1
    return State(pos, angle, level)


@dataclass(frozen=True)
class _Span:
    t0: float
    el: Element
    start: State
    prev_angle: int


def _passes(first: State, elements: Sequence[Element]) -> tuple[list[_Span], float, State]:
    """The spans of two passes (the first from `first`, the second from the first's end), the period and the
    state at a pass boundary."""
    spans: list[_Span] = []
    t, st, prev = 0.0, first, first.angle >> 16
    period = 0.0
    for p in range(2):
        for el in elements:
            if el.duration > 0:
                spans.append(_Span(t, el, st, prev))
                st = _at(st, prev, el, el.duration)
                t += el.duration + HOLD_MS
            else:
                st = State(el.points[-1], st.angle, el.level)
            prev = el.angle
        if p == 0:
            period = t
    return spans, period, st


def _state(spans: Sequence[_Span], t: float, end: State) -> State:
    for s in reversed(spans):
        if t >= s.t0:
            return _at(s.start, s.prev_angle, s.el, t - s.t0)
    return spans[0].start if spans else end


def keyframed(first: State, elements: Sequence[Element], body: motion.Body) -> motion.Track:
    """The looping track of a keyframed motion: the first pass, then one steady period (see the module text)."""
    spans, period, boundary = _passes(first, elements)
    loop_ms, end_ms = round(period), 2 * round(period)
    ts: list[float] = []
    k = 0
    while k * motion.VBLANK_MS < end_ms:
        ts.append(k * motion.VBLANK_MS)
        k += 1

    def sample(st: State) -> Sample:
        return Sample(motion.place(st.pos, body), st.angle * g.ANGLE_PER_DEGREE / 65536, FULL - st.level)

    def shift(t: float) -> float:  # the second pass's instants follow its own start, exactly one period on
        return t if t < loop_ms else t - loop_ms + period

    want = [sample(_state(spans, shift(t), boundary)) for t in ts]
    edge = sample(boundary)
    rotates = any(abs(w.angle - want[0].angle) > 0 for w in want) or edge.angle != want[0].angle
    props = g.TweenProps.X | g.TweenProps.Y | g.TweenProps.SCALE | g.TweenProps.OPACITY
    props |= g.TweenProps.ANGLE if rotates else 0
    one = [(t, w) for t, w in zip(ts, want, strict=True) if t < loop_ms]
    two = [(t, w) for t, w in zip(ts, want, strict=True) if math.floor(t) > loop_ms]
    first_kfs = decimate([*one, (float(loop_ms), edge)], body)
    second_kfs = decimate([(float(loop_ms), edge), *two, (float(end_ms), edge)], body)
    kfs = first_kfs + second_kfs[1:]
    return motion.Track(int(props), motion.LOOP, tuple(kfs), len(first_kfs) - 1)


def decimate(samples: Sequence[tuple[float, Sample]], body: motion.Body) -> list[motion.Keyframe]:
    """Linear keyframes at whole milliseconds (each instant's floor) holding the samples' values, the first and
    last kept; a sample is dropped where the line between the kept keyframes around it stays within half the
    tolerance of every sample between them (anchor, extent, the picture's farthest corner under the angle) and
    within one level unit of opacity."""
    times = [math.floor(t) for t, _ in samples]
    vals = [s for _, s in samples]
    half = motion.TOLERANCE / 2
    radius = math.hypot(max(body.ox, body.w - body.ox), max(body.oy, body.h - body.oy)) * motion.PX_PER_SOURCE

    def fits(i: int, j: int) -> bool:
        p, q = vals[i], vals[j]
        span = times[j] - times[i]
        for m in range(i + 1, j):
            f = (times[m] - times[i]) / span if span > 0 else 0.0
            r = vals[m]
            at = motion.Placement(
                p.at.x + (q.at.x - p.at.x) * f,
                p.at.y + (q.at.y - p.at.y) * f,
                p.at.scale + (q.at.scale - p.at.scale) * f,
            )
            if abs(at.x - r.at.x) > half or abs(at.y - r.at.y) > half:
                return False
            if any(abs(u - v) > half for u, v in zip(motion.extent(at, body), motion.extent(r.at, body), strict=True)):
                return False
            turn = math.radians((p.angle + (q.angle - p.angle) * f - r.angle) / g.ANGLE_PER_DEGREE)
            if abs(turn) * radius * r.at.scale / motion.ONE > half:
                return False
            if abs(p.opacity + (q.opacity - p.opacity) * f - r.opacity) > 1.0:
                return False
        return True

    keep, i, n = [0], 0, len(vals)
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
    return [
        motion.Keyframe(
            times[m],
            round(vals[m].at.x),
            round(vals[m].at.y),
            round(vals[m].at.scale),
            round(vals[m].opacity),
            0,
            round(vals[m].angle),
        )
        for m in keep
    ]
