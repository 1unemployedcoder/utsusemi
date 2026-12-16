# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: render.md sections 9 (pair normalisation: one origin-anchored grid of the common frame) and 10
# (stored scale, variant chains), converter.md section 4 (`texture`: premultiplied Lanczos-3 in gamma space), ADR-0020,
# ruling W4-R11 item 5; the Lanczos kernel is the public-domain textbook one (sinc(x) sinc(x / a), |x| < a).
"""The stored-scale resampler of `psp.texture` (docs/design/subsystems/converter.md section 4; ADR-0020).

A picture is stored at a scale `S` of canvas scale (`ir.scale`): `f = S * canvas.scale_num / canvas.scale_den` stored
pixels per source pixel, `f <= 1` (a stored scale never exceeds native, the source's own pixels). Its stored pixels lie
on a lattice anchored at the origin the picture is drawn with (render.md section 9: both pictures of a cross-fading pair
on one origin-anchored grid of their common frame, so different sizes and crops never misalign): column `k` of the
lattice covers the source interval `[o + k / f, o + (k + 1) / f)`, `o` the origin in source pixels (an object's
`origin_x`, `origin_y` operands; zero for a picture drawn from its top-left corner). The picture keeps the columns whose
centre lies inside it (so it neither grows nor shrinks by more than half a stored pixel), and the frame the runtime
places them in starts at lattice column `-c`, `c = ceil(origin_px * stored_scale / 2^20)` from the op's origin in px
and the header's 16.16 stored scale: integers both sides compute alike (`frame_start`), so stored column `x` of the
frame lies at picture point `o + (x - c) / S` canvas pixels. A picture drawn with another origin than its anchor is
placed within one stored pixel of its exact position.

The kernel is Lanczos with `converter.psp.params.resample_lobes` lobes, stretched by `1 / f` when it minifies, applied
separably (rows, then columns) to premultiplied values in gamma space (no linearisation, ADR-0020), with the weights of
the source pixels inside the picture normalised to one (an opaque picture stays opaque to its border; a source pixel
reaches at most `resample_lobes` stored pixels on each side, the reach `ir.xfade` widens a difference box by). A
column at an exact source pixel (`f = 1`, an origin on the source grid) copies it. Floating point: float64 in a fixed
order of taps, quantised once, half up (converter.md section 5); premultiplied colour is clamped to its alpha."""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction

import numpy as np
import numpy.typing as npt

from ..common import ConverterError
from ..gen import ops as g
from ..gen import params

LOBES = params.CONVERTER_PSP_PARAMS_RESAMPLE_LOBES
SUB = g.CANVAS["subpixels"]
SOURCE_OF_CANVAS = Fraction(g.CANVAS["scale_num"], g.CANVAS["scale_den"])  # canvas scale's share of the source
NATIVE = 1 / SOURCE_OF_CANVAS  # the source's own pixels, of canvas scale
PX_PER_SOURCE = SUB * SOURCE_OF_CANVAS  # px (1/16 canvas pixel) per source pixel
ONE = 1 << 16  # the 16.16 one of `stored_scale`

Floats = npt.NDArray[np.float64]
Bytes = npt.NDArray[np.uint8]


class ResampleError(ConverterError):
    """A stored scale outside (0, native] or a picture without pixels."""


def scale16(scale: Fraction) -> int:
    """The header's `stored_scale` (16.16) of a stored scale: the source's own pixels at native (rounded down, so it
    never claims more than native), rounded up below it (a variant is never smaller than the scale it serves)."""
    if not 0 < scale <= NATIVE:
        raise ResampleError(f"a stored scale {scale} outside (0, native {NATIVE}]")
    v = scale * ONE
    return v.numerator // v.denominator if scale == NATIVE else -(-v.numerator // v.denominator)


def frame_start(origin_px: int, s16: int) -> int:
    """`c`: the frame's first column is lattice column `-c` (see the module text); a signed ceiling."""
    return -((-origin_px * s16) // (SUB * ONE))


@dataclass(frozen=True)
class Axis:
    """One axis of a resampling: output pixel `x` (0 <= x < count) is centred at source coordinate
    `start + (x + 1/2) * step` (source pixels; source pixel j covers [j, j + 1))."""

    count: int
    start: Fraction
    step: Fraction

    def identity(self) -> bool:
        """Whether every output pixel is a source pixel (a copy)."""
        return self.step == 1 and self.start.denominator == 1


@dataclass(frozen=True)
class Lattice:
    """The columns of one axis a picture keeps at a stored scale: `axis` (their centres), the frame column of the first
    (`first`, which may be -1 when the 16.16 scale rounds `c` below the exact anchor) and the frame's size."""

    axis: Axis
    first: int
    frame: int


def lattice(size: int, origin_px: int, scale: Fraction, region: tuple[int, int] | None = None) -> Lattice:
    """The origin-anchored lattice over a picture axis of `size` source pixels at stored scale `scale` (canvas scale),
    the columns whose centre lies in the picture, or in `region` (start, length; source pixels) when given."""
    s16 = scale16(scale)
    step = 1 / (scale * SOURCE_OF_CANVAS)  # source pixels per stored pixel
    o = Fraction(origin_px) / PX_PER_SOURCE
    lo, hi = (0, size) if region is None else (max(0, region[0]), min(size, region[0] + region[1]))

    def first_at_or_after(p: Fraction) -> int:  # the first column whose centre is at or after p
        v = (p - o) / step - Fraction(1, 2)
        return -((-v.numerator) // v.denominator)

    k0, k1 = first_at_or_after(Fraction(lo)), first_at_or_after(Fraction(hi))
    if size <= 0 or k1 <= k0:
        raise ResampleError(f"no stored pixel of an axis of {size} source pixels at scale {scale} (region {region})")
    c = frame_start(origin_px, s16)
    full = first_at_or_after(Fraction(size)) + c
    return Lattice(Axis(k1 - k0, o + k0 * step, step), k0 + c, full)


def lanczos(t: Floats) -> Floats:
    """The kernel: sinc(t) sinc(t / LOBES) inside |t| < LOBES, zero outside."""
    return np.where(np.abs(t) < LOBES, np.sinc(t) * np.sinc(t / LOBES), 0.0)


def _taps(axis: Axis, size: int) -> tuple[npt.NDArray[np.int64], Floats]:
    """The source index and normalised weight of every tap of every output pixel (count, taps)."""
    step = float(axis.step)
    reach = LOBES * max(step, 1.0)  # source pixels the kernel reaches on each side of a centre
    centre = float(axis.start) + (np.arange(axis.count, dtype=np.float64) + 0.5) * step
    first = np.floor(centre - 0.5 - reach).astype(np.int64) + 1
    n = math.floor(2 * reach) + 1
    j = first[:, None] + np.arange(n, dtype=np.int64)[None, :]
    w = lanczos((j + 0.5 - centre[:, None]) / max(step, 1.0))
    w = np.where((j >= 0) & (j < size), w, 0.0)
    total = w.sum(axis=1, keepdims=True)
    if np.any(total <= 0):
        raise ResampleError("a stored pixel with no source pixel under its kernel")
    return np.clip(j, 0, size - 1), w / total


def _axis(src: Floats, axis: Axis, dim: int) -> Floats:
    """`src` resampled along dimension `dim` (0 rows, 1 columns)."""
    size = src.shape[dim]
    if axis.identity():
        s = int(axis.start)
        if s < 0 or s + axis.count > size:
            raise ResampleError("a copied column outside the picture")
        return src[s : s + axis.count] if dim == 0 else src[:, s : s + axis.count]
    idx, w = _taps(axis, size)
    shape = [1] * src.ndim
    shape[dim] = axis.count
    out = np.zeros((*src.shape[:dim], axis.count, *src.shape[dim + 1 :]), dtype=np.float64)
    for t in range(idx.shape[1]):  # a fixed order of taps (determinism)
        out += np.take(src, idx[:, t], axis=dim) * w[:, t].reshape(shape)
    return out


def resample(src: Floats, rows: Axis, cols: Axis) -> Floats:
    """`src` (h, w, channels), float64, resampled to (rows.count, cols.count, channels)."""
    if src.ndim != 3 or src.shape[0] == 0 or src.shape[1] == 0:
        raise ResampleError(f"not a picture: shape {src.shape}")
    # channel by channel: the largest pictures' intermediates stay a quarter of the size
    return np.stack([_axis(_axis(src[..., c], rows, 0), cols, 1) for c in range(src.shape[2])], axis=2)


def premultiplied(rgba: Bytes) -> Floats:
    """Straight RGBA (h, w, 4) uint8 as premultiplied float64 (colour times alpha / 255, exact)."""
    if rgba.ndim != 3 or rgba.shape[2] != 4 or rgba.dtype != np.uint8:
        raise ResampleError(f"not straight RGBA uint8: {rgba.dtype} {rgba.shape}")
    out = rgba.astype(np.float64)
    out[..., :3] *= out[..., 3:4] / 255.0
    return out


def quantised(v: Floats) -> Bytes:
    """Premultiplied float RGBA as uint8, half up: alpha clamped to [0, 255], colour to [0, alpha]."""
    a = np.floor(np.clip(v[..., 3:4], 0.0, 255.0) + 0.5)
    rgb = np.minimum(np.floor(np.clip(v[..., :3], 0.0, 255.0) + 0.5), a)
    return np.concatenate([rgb, a], axis=2).astype(np.uint8)


def quantised_grey(v: Floats) -> Bytes:
    """One channel (a mask's value) as uint8, half up, clamped to [0, 255]."""
    return np.floor(np.clip(v, 0.0, 255.0) + 0.5).astype(np.uint8)
