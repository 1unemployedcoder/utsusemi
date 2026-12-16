# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Method: the published multi-block LBP boosted cascade (a window's stages of stumps over multi-block local
# binary patterns, each stage's leaf sum against its threshold) and the cascade file's documented XML format; no
# OpenCV code is copied (ruling W4-R4).
"""A multi-block LBP cascade detector (decision D2 of wave 4, ruling W4-R4): the converter's own evaluator of a
boosted cascade file, used for the face hints (`faces`). Integer arithmetic throughout, so a run is deterministic by
construction (docs/design/subsystems/converter.md section 5): leaf values and stage thresholds are read as decimal
fractions and kept in fixed point (`FIXED` bits, rounded half up), images in 8-bit grey, sums in integers.

The file (`parse`): a cascade of `featureType` LBP with a `width` x `height` window and categorical stumps of 256
categories. A feature is a rectangle `x y w h`: the window's 3 x 3 grid of `w` x `h` blocks from `(x, y)`. Its code
is 8 bits, one per outer block, set where that block's pixel sum is at least the centre block's, clockwise from the
top-left block (bit 7) to the left middle one (bit 0). A stump (`internalNodes` `0 -1 <feature> <eight 32-bit
words>`, `leafValues` `<left> <right>`) gives its left leaf when bit `code` of its 256-bit word set is set, else its
right leaf; a window passes a stage when its stumps' leaf sum is at least the stage's threshold, and is a hit when it
passes every stage.

The scan (`detect`): the picture at scales 1, f, f^2, ... (f = `scale`, exact), each scaled picture bilinearly
resampled (`resize`) while the window fits; at a scale the window steps 2 pixels (1 from scale 2 on) over the scaled
picture, the first stage evaluated on every position at once, the rest on the survivors. A hit is the window's box
mapped back to the picture (each coordinate times the scale, rounded half up). Hits are grouped (`group`): two boxes
are similar when every edge differs by at most `eps` of their mean smaller side; a group of more than `neighbours`
boxes gives its mean box, rounded half up; a group's box that lies within a stronger group's box grown by `eps` of its
size is dropped. The boxes come back sorted."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import numpy as np
import numpy.typing as npt

from ..common import ConverterError

FIXED = 24  # fixed-point bits of the leaf values and thresholds
CATEGORIES = 256  # an LBP code's values
SUBSET_WORDS = CATEGORIES // 32
FRAC_BITS = 11  # the resampler's fixed-point weights
EPS = Fraction(1, 5)  # the grouping's similarity share

Gray = npt.NDArray[np.uint8]
Box = tuple[int, int, int, int]  # x, y, width, height in picture pixels


class CascadeError(ConverterError):
    """A cascade file the evaluator does not take, or an image it cannot scan."""


@dataclass(frozen=True)
class Feature:
    """A multi-block LBP feature: the top-left of its 3 x 3 block grid in the window and one block's size."""

    x: int
    y: int
    w: int
    h: int


@dataclass(frozen=True, eq=False)
class Stump:
    """A categorical stump: its feature's index and, per LBP code, its leaf in fixed point (a read-only array of
    CATEGORIES values)."""

    feature: int
    leaves: npt.NDArray[np.int64]


@dataclass(frozen=True)
class Stage:
    threshold: int  # fixed point
    stumps: tuple[Stump, ...]


@dataclass(frozen=True)
class Cascade:
    width: int
    height: int
    features: tuple[Feature, ...]
    stages: tuple[Stage, ...]


def _fixed(text: str, where: str) -> int:
    try:
        v = Fraction(text.strip())
    except (ValueError, ZeroDivisionError):
        raise CascadeError(f"{where}: {text.strip()[:40]!r} is not a number") from None
    return int((v * (1 << FIXED) * 2 + 1) // 2)


def _int(node: ET.Element | None, tag: str, where: str) -> int:
    text = node.findtext(tag) if node is not None else None
    if text is None or not text.strip().lstrip("-").isdigit():
        raise CascadeError(f"{where}: no integer <{tag}>")
    return int(text)


def _stump(wc: ET.Element, n_features: int, where: str) -> Stump:
    nodes = (wc.findtext("internalNodes") or "").split()
    leaves = (wc.findtext("leafValues") or "").split()
    if len(nodes) != 3 + SUBSET_WORDS or nodes[:2] != ["0", "-1"] or len(leaves) != 2:
        raise CascadeError(f"{where}: not a categorical stump (internalNodes 0 -1 <feature> <8 words>, two leaves)")
    try:
        words = [int(w) & 0xFFFFFFFF for w in nodes[2:]]
    except ValueError:
        raise CascadeError(f"{where}: a stump's feature or category word is not an integer") from None
    feature = words.pop(0)
    if not 0 <= feature < n_features:
        raise CascadeError(f"{where}: feature {feature} does not exist")
    left, right = _fixed(leaves[0], where), _fixed(leaves[1], where)
    table = np.array([left if words[c >> 5] >> (c & 31) & 1 else right for c in range(CATEGORIES)], dtype=np.int64)
    table.flags.writeable = False
    return Stump(feature, table)


def _children(node: ET.Element, tag: str) -> list[ET.Element]:
    found = node.find(tag)
    return list(found) if found is not None else []


def parse(path: Path) -> Cascade:
    """The cascade of an XML file (see the module text); anything else is refused with the reason."""
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as e:
        raise CascadeError(f"{path.name}: not XML ({e})") from None
    c = root.find("cascade")
    if c is None:
        raise CascadeError(f"{path.name}: no <cascade>")
    for tag, want in (("stageType", "BOOST"), ("featureType", "LBP")):
        if (c.findtext(tag) or "").strip() != want:
            raise CascadeError(f"{path.name}: {tag} is not {want}")
    if _int(c.find("featureParams"), "maxCatCount", path.name) != CATEGORIES:
        raise CascadeError(f"{path.name}: the stumps do not have {CATEGORIES} categories")
    width, height = _int(c, "width", path.name), _int(c, "height", path.name)
    features: list[Feature] = []
    for k, f in enumerate(_children(c, "features")):
        r = (f.findtext("rect") or "").split()
        if len(r) != 4 or not all(v.isdigit() for v in r):
            raise CascadeError(f"{path.name}: feature {k} is not a rectangle x y w h")
        x, y, w, h = (int(v) for v in r)
        if w < 1 or h < 1 or x + 3 * w > width or y + 3 * h > height:
            raise CascadeError(f"{path.name}: feature {k} leaves the window")
        features.append(Feature(x, y, w, h))
    stages: list[Stage] = []
    for k, st in enumerate(_children(c, "stages")):
        where = f"{path.name} stage {k}"
        stumps = tuple(_stump(wc, len(features), where) for wc in _children(st, "weakClassifiers"))
        if not stumps:
            raise CascadeError(f"{where}: no stumps")
        stages.append(Stage(_fixed(st.findtext("stageThreshold") or "", where), stumps))
    if not stages:
        raise CascadeError(f"{path.name}: no stages")
    if _int(c, "stageNum", path.name) != len(stages):
        raise CascadeError(f"{path.name}: stageNum is not the number of stages")
    return Cascade(width, height, tuple(features), tuple(stages))


# ---- images ----------------------------------------------------------------------------------------------------


def _axis(n_out: int, n_in: int) -> tuple[npt.NDArray[np.int64], npt.NDArray[np.int64], npt.NDArray[np.int64]]:
    """For each output pixel of an axis: its two source pixels and the second's weight (FRAC_BITS fixed point), the
    output pixel's centre mapped onto the source's centres, clamped to the edge."""
    i = np.arange(n_out, dtype=np.int64)
    one = 1 << FRAC_BITS
    pos = np.maximum(((2 * i + 1) * n_in - n_out) * one // (2 * n_out), 0)  # (centre x n_in / n_out - 1/2) in fixed
    i0 = np.minimum(pos >> FRAC_BITS, n_in - 1)
    frac = np.where(pos >> FRAC_BITS >= n_in - 1, 0, pos & (one - 1)).astype(np.int64)
    return i0, np.minimum(i0 + 1, n_in - 1).astype(np.int64), frac


def resize(img: Gray, width: int, height: int) -> Gray:
    """Bilinear resampling to `width` x `height`, integer weights, rounded half up."""
    x0, x1, fx = _axis(width, img.shape[1])
    y0, y1, fy = _axis(height, img.shape[0])
    one = 1 << FRAC_BITS
    a = img.astype(np.int64)
    rows = a[y0] * (one - fy)[:, None] + a[y1] * fy[:, None]
    out = (rows[:, x0] * (one - fx)[None, :] + rows[:, x1] * fx[None, :]).astype(np.int64)
    rounded: npt.NDArray[np.int64] = (out + (1 << (2 * FRAC_BITS - 1))) >> (2 * FRAC_BITS)
    return rounded.astype(np.uint8)


def integral(img: Gray) -> npt.NDArray[np.uint32]:
    """The integral image modulo 2^32: a block's sum (below 2^32 for any picture under 16 Mpx) comes out exact from
    four wrapping reads."""
    s = np.zeros((img.shape[0] + 1, img.shape[1] + 1), dtype=np.uint32)
    s[1:, 1:] = img.astype(np.uint32).cumsum(0, dtype=np.uint32).cumsum(1, dtype=np.uint32)
    return s


Block = Callable[[int, int], npt.NDArray[np.uint32]]
# the outer blocks (row, column) clockwise from the top-left, bit 7 first
RING = ((0, 0), (0, 1), (0, 2), (1, 2), (2, 2), (2, 1), (2, 0), (1, 0))


def _code(block: Block) -> npt.NDArray[np.intp]:
    centre = block(1, 1)
    code = np.zeros(centre.shape, dtype=np.intp)
    for bit, (r, q) in zip(range(7, -1, -1), RING, strict=True):
        code |= (block(r, q) >= centre).astype(np.intp) << bit
    return code


def _dense(c: Cascade, ii: npt.NDArray[np.uint32], nx: int, ny: int, step: int, stage: Stage) -> npt.NDArray[np.bool_]:
    """One stage on every window position of the grid (ny x nx, `step` apart) by slicing the integral image."""
    total = np.zeros((ny, nx), dtype=np.int64)
    for s in stage.stumps:
        f = c.features[s.feature]
        pts = [
            [
                ii[
                    f.y + f.h * i : f.y + f.h * i + (ny - 1) * step + 1 : step,
                    f.x + f.w * j : f.x + f.w * j + (nx - 1) * step + 1 : step,
                ]
                for j in range(4)
            ]
            for i in range(4)
        ]

        def block(r: int, q: int, p: list[list[npt.NDArray[np.uint32]]] = pts) -> npt.NDArray[np.uint32]:
            return p[r + 1][q + 1] - p[r + 1][q] - p[r][q + 1] + p[r][q]

        total += s.leaves[_code(block)]
    return total >= stage.threshold


def _sparse(c: Cascade, ii: npt.NDArray[np.uint32], base: npt.NDArray[np.int64], stage: Stage) -> npt.NDArray[np.bool_]:
    """One stage on the windows whose top-left corners are at the flat indices `base` of the integral image."""
    flat, stride = ii.ravel(), ii.shape[1]
    total = np.zeros(base.size, dtype=np.int64)
    for s in stage.stumps:
        f = c.features[s.feature]
        off = np.array([(f.y + f.h * i) * stride + f.x + f.w * j for i in range(4) for j in range(4)], dtype=np.int64)
        p = flat[base[:, None] + off[None, :]]

        def block(r: int, q: int, p: npt.NDArray[np.uint32] = p) -> npt.NDArray[np.uint32]:
            return p[:, (r + 1) * 4 + q + 1] - p[:, (r + 1) * 4 + q] - p[:, r * 4 + q + 1] + p[:, r * 4 + q]

        total += s.leaves[_code(block)]
    return total >= stage.threshold


def windows(c: Cascade, img: Gray, step: int = 1) -> list[tuple[int, int]]:
    """The window positions (top-left, in the image's pixels, `step` apart) that pass every stage, row by row."""
    ny, nx = (img.shape[0] - c.height) // step + 1, (img.shape[1] - c.width) // step + 1
    if img.shape[0] < c.height or img.shape[1] < c.width:
        return []
    return _scan(c, img, nx, ny, step)


def _scan(c: Cascade, img: Gray, nx: int, ny: int, step: int) -> list[tuple[int, int]]:
    ii = integral(img)
    first = _dense(c, ii, nx, ny, step, c.stages[0])
    ys, xs = np.nonzero(first)
    ys, xs = ys.astype(np.int64) * step, xs.astype(np.int64) * step
    base = ys * ii.shape[1] + xs
    for stage in c.stages[1:]:
        if base.size == 0:
            break
        keep = _sparse(c, ii, base, stage)
        base, xs, ys = base[keep], xs[keep], ys[keep]
    return list(zip(xs.tolist(), ys.tolist(), strict=True))


def _half_up(v: Fraction) -> int:
    return int((2 * v + 1) // 2)


def detect(c: Cascade, img: Gray, scale: Fraction, neighbours: int, min_size: int) -> tuple[Box, ...]:
    """The grouped hits of the cascade on an 8-bit grey image (see the module text): windows of at least
    `min_size` pixels, scales `scale` apart."""
    if scale <= 1:
        raise CascadeError(f"a scale step of {scale} does not grow the window")
    h, w = img.shape
    hits: list[Box] = []
    f = Fraction(1)
    while True:
        sw, sh = _half_up(w / f), _half_up(h / f)
        if sw < c.width or sh < c.height:
            break
        size = (_half_up(c.width * f), _half_up(c.height * f))
        if min(size) >= min_size:
            scaled = img if f == 1 else resize(img, sw, sh)
            step = 1 if f > 2 else 2
            nx, ny = (sw - c.width) // step + 1, (sh - c.height) // step + 1
            hits += [(_half_up(x * f), _half_up(y * f), size[0], size[1]) for x, y in _scan(c, scaled, nx, ny, step)]
        f *= scale
    return group(hits, neighbours)


def _similar(a: Box, b: Box) -> bool:
    """Every edge within EPS of the two boxes' mean smaller side (twice: the sum of the smaller width and height)."""
    d2 = EPS * (min(a[2], b[2]) + min(a[3], b[3]))  # twice the allowed difference
    edges = (a[0] - b[0], a[1] - b[1], a[0] + a[2] - b[0] - b[2], a[1] + a[3] - b[1] - b[3])
    return all(2 * abs(e) <= d2 for e in edges)


def group(hits: Sequence[Box], neighbours: int) -> tuple[Box, ...]:
    """The hits grouped (see the module text)."""
    parent = list(range(len(hits)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(hits)):
        for j in range(i + 1, len(hits)):
            if _similar(hits[i], hits[j]) and (ri := root(i)) != (rj := root(j)):
                parent[max(ri, rj)] = min(ri, rj)
    members: dict[int, list[Box]] = {}
    for i, b in enumerate(hits):
        members.setdefault(root(i), []).append(b)
    groups = [(_mean(ms), len(ms)) for _, ms in sorted(members.items()) if len(ms) > neighbours]
    out = [
        r
        for i, (r, n) in enumerate(groups)
        if not any(i != j and n2 > max(3, n) and _within(r, r2) for j, (r2, n2) in enumerate(groups))
    ]
    return tuple(sorted(out))


def _mean(boxes: Sequence[Box]) -> Box:
    n = len(boxes)
    x, y, w, h = (_half_up(Fraction(sum(b[t] for b in boxes), n)) for t in range(4))
    return x, y, w, h


def _within(a: Box, b: Box) -> bool:
    """`a` inside `b` grown by EPS of its size on every side."""
    dx, dy = _half_up(b[2] * EPS), _half_up(b[3] * EPS)
    return (
        a[0] >= b[0] - dx and a[1] >= b[1] - dy and a[0] + a[2] <= b[0] + b[2] + dx and a[1] + a[3] <= b[1] + b[3] + dy
    )
