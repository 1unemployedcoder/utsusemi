# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Curve tables as data (ADR-0019, render.md section 2): a curve is 257 u16 samples of a shape
f: [0, 1] -> [0, 1] at u = i/256 (spec/formats.toml `key.curve.samples`), each sample the shape's value
rounded to the nearest 1/65535, interpolated linearly between samples - the way the runtime evaluates a
tween through it. A table carries its identity (the source of its shape, named by the front end that
knows it); its key, which saves store, is the FNV-1a 64 of the identity (`[key.curve]`). Which shapes
exist is the front end's knowledge; this module only samples and evaluates."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from ..common import ConverterError, fnv1a64
from ..gen.formats import KEY_CURVE_SAMPLES

SAMPLE_MAX = 0xFFFF  # a u16 sample: 0 = 0.0, SAMPLE_MAX = 1.0
SEGMENTS = KEY_CURVE_SAMPLES - 1


class CurveError(ConverterError):
    """A curve table that is not a table of the format (sample count, sample range)."""


@dataclass(frozen=True)
class CurveTable:
    """One curve: its identity and its samples."""

    identity: str
    samples: tuple[int, ...]

    def __post_init__(self) -> None:
        if len(self.samples) != KEY_CURVE_SAMPLES:
            raise CurveError(f"curve {self.identity}: {len(self.samples)} samples, the format has {KEY_CURVE_SAMPLES}")
        bad = [s for s in self.samples if not 0 <= s <= SAMPLE_MAX]
        if bad:
            raise CurveError(f"curve {self.identity}: samples outside 0..{SAMPLE_MAX}: {bad[:3]}")

    @property
    def key(self) -> int:
        return fnv1a64(self.identity.encode("ascii"))

    def at(self, u: float) -> float:
        """The table's value at u in [0, 1] (clamped), interpolated linearly between samples."""
        x = min(max(u, 0.0), 1.0) * SEGMENTS
        i = min(int(x), SEGMENTS - 1)
        a, b = self.samples[i], self.samples[i + 1]
        return (a + (b - a) * (x - i)) / SAMPLE_MAX


def sample(identity: str, shape: Callable[[float], float]) -> CurveTable:
    """The table of a shape: f(i/256) rounded to the nearest 1/65535 (halves up), i = 0 .. 256."""
    return CurveTable(identity, tuple(math.floor(shape(i / SEGMENTS) * SAMPLE_MAX + 0.5) for i in range(SEGMENTS + 1)))
