# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Behaviour: analysis note A-8 (observed, no code).
"""BGI's curve shapes as data (reconciliation.md R-29, ADR-0019): the one family of shapes every curve
operand and every procedure names (A-8 section 3.1: progress, movement, rotation and scaling all index
it; a kind only says which value is interpolated, section 3.4), and the reference's quantised pipeline
(section 3.5), which the tween checks of the lowering compare the runtime's evaluation against.

Only the indices the game uses have a shape here (A-8 section 2.1, 2.2: 0, 1, 2, 4, 5, 14, 15); any
other index is refused at conversion (A-8 section 3.1: the rest are named by no site). A table's
identity is `bgi:curve:<index>` - the family and the index, not the kind (A-8 section 3.1)."""

from __future__ import annotations

import math
from collections.abc import Callable

from ..common import ConverterError
from ..ir.curves import CurveTable, sample
from ..ir.model import CurveRef


class CurveIndexError(ConverterError):
    """A curve number the game's shapes do not cover (a conversion error with its site)."""


# A-8 section 3.1: index -> f(u), u in [0, 1], for the indices the game uses
SHAPES: dict[int, Callable[[float], float]] = {
    0: lambda u: u,
    1: lambda u: (1.0 - math.cos(math.pi * u)) / 2.0,
    2: lambda u: math.sin(math.pi * u / 2.0),
    4: lambda u: u**2,
    5: lambda u: 1.0 - (1.0 - u) ** 2,
    14: lambda u: u**6,
    15: lambda u: 1.0 - (1.0 - u) ** 6,
}
_POWER = {4: 2, 5: 2, 14: 6, 15: 6}  # A-8 section 3.5: the power family, even ease in, odd ease out
U_BITS = 24  # A-8 section 3.5 step 1: the progress U in units of 2^-24
F_ONE = 1 << 16  # the eased factor F in units of 1/65536
_THETA = 2.0 * math.pi / (360.0 * F_ONE)  # an angle of 2^-16 degrees in radians


def identity(index: int) -> str:
    """The curve's source identity (formats.toml `[key.curve]`)."""
    _check(index)
    return f"bgi:curve:{index}"


def curve_ref(index: int) -> CurveRef:
    """The IR's reference to a curve number of the game."""
    return CurveRef(identity(index))


def table(index: int) -> CurveTable:
    """The 257-sample table of a curve number (A-8 section 3.3)."""
    return sample(identity(index), SHAPES[index])


def index_of(ref: CurveRef) -> int:
    """The curve number an IR reference names (a reference this module made)."""
    prefix = "bgi:curve:"
    if not ref.identity.startswith(prefix) or not ref.identity[len(prefix) :].isdigit():
        raise CurveIndexError(f"not a curve of the game: {ref.identity!r}")
    n = int(ref.identity[len(prefix) :])
    _check(n)
    return n


def _check(index: int) -> None:
    if index not in SHAPES:
        raise CurveIndexError(f"curve {index}: no site of the game uses it, so it has no shape (A-8 section 3.1)")


def progress(cur_ms: int, total_ms: int) -> int:
    """A-8 section 3.5 step 1: U = floor(cur * 2^24 / T), cur clamped to [0, T]; T <= 0 counts as 1 ms."""
    t = max(total_ms, 1)
    return (min(max(cur_ms, 0), t) << U_BITS) // t


def eased(index: int, u: int) -> int:
    """A-8 section 3.5 step 2: the eased factor F (1/65536 units) of a progress U (2^-24 units)."""
    _check(index)
    if index == 0:
        return u >> 8
    if index == 1:
        a = (180 * u) >> 8
        return math.trunc((math.cos((180 * F_ONE - a) * _THETA) + 1.0) * 32768.0)
    if index == 2:
        a = (90 * u) >> 8
        return math.trunc(math.sin(a * _THETA) * 65536.0)
    n = _POWER[index]
    full = float(1 << (U_BITS * n))
    if index % 2 == 0:
        return math.trunc(float(u) ** n * 65536.0 / full)
    return math.trunc((1.0 - float((1 << U_BITS) - u) ** n / full) * 65536.0)


def factor(curve: str, c: int, total: int) -> int:
    """The eased factor F (1/65536) of the curve whose identity is `curve` (`identity`) at `c` of `total` ms (A-8
    section 3.5 steps 1-2): the level steps of the running effects' present requests (`ir.presents`, analysis note
    A-16; `ir.clock.Pacing.factor`)."""
    return eased(index_of(CurveRef(curve)), progress(c, total))


def integer_value(a: int, b: int, f: int) -> int:
    """A-8 section 3.5 step 3, integer quantities (levels, integer positions): a + floor((b - a) F / 65536)."""
    return a + ((b - a) * f) // F_ONE


def path_value(a: int, b: int, f: int) -> int:
    """A-8 section 3.5 step 3, a two-point path in 16.16 per axis: a + trunc((b - a) F / 65536), F >= 1 -> b."""
    if f >= F_ONE:
        return b
    return a + math.trunc((b - a) * f / F_ONE)


def layer_scale(s0: int, s1: int, f: int) -> int:
    """A-8 section 3.5 step 3, a layer's scale (16.16) eased in its reciprocal."""
    r0, r1 = 65536.0 / s0, 65536.0 / s1
    return math.trunc(65536.0 / (r0 + (r1 - r0) * f / F_ONE))
