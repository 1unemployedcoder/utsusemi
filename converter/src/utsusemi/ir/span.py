# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: rulings W4-R18 item 3 and W4-R19 (the per-frame span), render.md section 10 (a layer's draw
# scale), script.md section 5 (the session clock).
"""Pass 9's motions on a session's clock (ruling W4-R19, the per-frame span; `ir.residency` follows them): what the
clock follows a motion by (`Clock`: each track's keyframe times, the curves' eased factors), a layer's running motion
(`Piece`: its draw scales from one span to another between two times, eased by its curve or through a track's keyframes)
and what of it is still ahead at a time (the least progress a vblank late, of a linear and a reciprocal lerp the one
nearer its start: `toward`), so a layer pins only the variants its motion still passes. Motions run in real time: what
one has passed on the minimum-reading clock it has passed in every slower reading (W4-R18 item 3)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction

from ..common import ConverterError
from .clock import VBLANK_US, Factor

Span = tuple[Fraction, Fraction]  # the least and the largest draw scale (the larger axis) a layer passes
F_ONE = 1 << 16  # a curve's eased factor's 1.0 (`ir.clock.Factor`)


@dataclass(frozen=True)
class Clock:
    """What a session's clock follows a motion by: each track's keyframe times (ms) and loop keyframe (None: none),
    and the curves' eased factors (`ir.clock.Factor`; None: every curve's progress unknown)."""

    track_times: Mapping[str, tuple[tuple[int, ...], int | None]]
    factor: Factor | None = None


@dataclass(frozen=True)
class Piece:
    """A layer's running motion on a session's clock (ruling W4-R19, the per-frame span): its draw scales (the least
    and the largest, `Span`) move from `a` to `b` between `t0` and `t1` (us; `ir.residency.ENDLESS`: only a wait ends
    it), eased by the curve `curve` over `ms` (None: its progress unknown, all of it ahead until its end), or through a
    track's keyframes `keys` (each its time from `t0`, us, and draw scales), looping from keyframe `loop` (None:
    none)."""

    t0: int
    t1: int
    a: Span
    b: Span
    curve: str | None = None
    ms: int = 0
    keys: tuple[tuple[int, Span], ...] = ()
    loop: int | None = None

    def ahead(self, now: int, factor: Factor | None) -> Span:
        """The draw scales the motion still passes from `now` on (see the module text)."""
        if self.keys:
            el = now - self.t0 - VBLANK_US  # a motion starts within a vblank of its op: the least progress
            j = next((k for k, (t, _) in enumerate(self.keys) if t > el), len(self.keys))
            first = max(0, j - 1) if self.loop is None else min(max(0, j - 1), self.loop)
            spans = [s for _, s in self.keys[first:]]
            return (min(s[0] for s in spans), max(s[1] for s in spans))
        if self.curve is not None and factor is not None and self.ms > 0:
            el = max(0, now - self.t0 - VBLANK_US) // 1000
            try:
                raw = factor(self.curve, min(el, self.ms), self.ms)
            except ConverterError:  # a curve the front end has no shape for: its progress unknown
                return (min(self.a[0], self.b[0]), max(self.a[1], self.b[1]))
            f = Fraction(min(max(raw, 0), F_ONE), F_ONE)
            lo, hi = toward(self.a[0], self.b[0], f), toward(self.a[1], self.b[1], f)
            return (min(lo, self.b[0]), max(hi, self.b[1]))
        return (min(self.a[0], self.b[0]), max(self.a[1], self.b[1]))


def toward(a: Fraction, b: Fraction, f: Fraction) -> Fraction:
    """A scale `f` of the way from `a` to `b`: of a linear lerp and a lerp of the reciprocal (a layer's scale,
    `XFORM`), the one nearer `a` (the least progress either gives)."""
    if a == b or f <= 0:
        return a
    lin = a + (b - a) * f
    rec = 1 / (1 / a + (1 / b - 1 / a) * f)
    return lin if abs(lin - a) <= abs(rec - a) else rec
