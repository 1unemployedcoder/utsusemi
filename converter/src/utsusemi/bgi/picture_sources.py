# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The source of every picture the two copies hold under one name with different decoded pixels
(ADR-0088, docs/design/subsystems/converter.md section 2): each difference is classified by computation
alone - nobody views a picture, and no picture, crop or difference image is written anywhere.

The classes (`classify`, from the measures of one pair of equal size):
- `identical`: the pixels differ only by the re-encoding of a lossy picture (no CELL x CELL cell holds MIN_CHANGED
  pixels that differ by more than CHANGED); the JP picture.
- `mosaic`: the JP picture is a mosaic where the EN one differs, and the EN picture shows no mosaic signal:
  inside the changed region the JP picture is constant on the cells of an axis-aligned grid of square
  cells (the grid found from the periods of the JP picture's steps between flat areas; at least
  MOSAIC_CELLS cells flat, changed, with a step to a flat neighbour, and at least STEP_SHARE of the
  neighbouring flat cells differing, as a mosaic's cells sample different points of the picture while
  flat-colour art is equal next door); the EN picture (the owner's decision of 2026-11-29, "English
  without mosaic"). A JP mosaic where the EN picture shows a mosaic signal too (strong or weak) is
  `unclassified` (review `mosaic_en_signal`).
- `text`: no mosaic signal on either side, and the changed pixels lie on strokes: at least TEXT_FROM of them
  within STROKE_REACH pixels of a strong edge of the JP or the EN picture (glyphs, their outlines and their
  anti-aliasing), as captions, date cards, title cards and UI art change between the copies; the EN picture.
- `other`: a mosaic the EN picture has (review `en_mosaic`), or less than OTHER_BELOW of the changed pixels
  on strokes (a recolouring, a redrawn part; review `other`).
- `unclassified`: a weak mosaic signal (review `en_mosaic` on the EN side, else `undecided`), or a share of
  stroke pixels between OTHER_BELOW and TEXT_FROM (review `undecided`).

The decision per picture (`decide`, ADR-0088's revisit, critic M2-M4 of wave 1) adds three rules:
- stability: the class is taken only if it is the same with every threshold of `Thresholds` (RANGES) moved, one
  at a time, to either end of its range - a measuring threshold by measuring the pair again, a deciding one on
  the measures; a change makes the picture `unclassified` (review `unstable`, with the thresholds that changed
  it);
- sizes: an event or special CG whose sizes differ is listed for review (`size_cg`); any other picture whose
  sizes differ is measured on the overlap of the two pictures aligned at the top-left corner and centred,
  and its class is taken only if both give the same one (else review `size_disagrees`);
- CGs: a `text` difference in an event or special CG is listed for review (`cg_text`): no measure here
  tells an edit of line art from text, and content edits in CGs are what the owner's policy guards.
A picture listed for review keeps the JP picture until the owner decides (profile.picture_source); so does one
whose EN picture of other dimensions does not fit a placement the timeline shows (`placed`, review `placement`:
pass 4's placement check, utsusemi.ir.placement). One of other dimensions that the port's own interface lays out
(`awaiting_layout`, review `placement_recheck`) is settled by that layout (`laid_out`). The owner's decisions (the
picture-review page, utsusemi.bgi.picture_choices) go over all of it (`chosen`).

Every measure is an integer, or a ratio of integers compared exactly (fractions.Fraction): no floating
point reaches a decision (subsystems/converter.md section 5, an explicit rounding rule: none is needed).
Every threshold is a named constant here, and each has a range in the stability rule; the synthetic tests
(tests/test_picture_sources.py) prove each class and the confusions that matter: a text change is never a mosaic,
a mosaic never text, an EN-side mosaic never `mosaic`, what is ambiguous stays unclassified, and no threshold is
left out of the stability rule.
"""

from __future__ import annotations

import os
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path

import numpy as np
import numpy.typing as npt

from ..common import ConverterError, JsonObject, JsonValue, lifetime, name_hash
from . import assets, picture
from .arc import Archive
from .layers import unwrap
from .profile import ProfileKey
from .profile_schema import (
    CG_CATEGORIES,
    IDENT,
    PICTURE_COLUMNS,
    PICTURE_DECIDED,
    PICTURE_REVIEW,
    PICTURE_SOURCE,
    PICTURES_FORMAT,
    picture_source,
)
from .resolve import PICTURE

SOURCE = PICTURE_SOURCE  # class -> the copy whose picture is used (the profile's schema holds the vocabulary)
CLASSES = tuple(SOURCE)
REVIEW = PICTURE_REVIEW  # why a picture is listed for review
OWNER, INTERFACE = PICTURE_DECIDED  # who decided a source over the class's

CHANGED = 48  # a pixel differs when a premultiplied channel or alpha differs by more (codec noise stays below)
CELL = 8  # the cell of the changed-region map
MIN_CHANGED = 4  # a cell is changed when it holds at least this many differing pixels
EDGE = 48  # an edge: neighbouring pixels whose premultiplied RGB differ by more (summed over channels)
# the mosaic cell sizes searched (pixels); smaller periods are the lossy codec's 8 x 8 transform blocks
GRID_MIN, GRID_MAX = 10, 64
# a cell boundary: neighbouring pixels differing by more than STEP_EDGE (summed over RGB) while each differs
# from its other neighbour on that axis by at most CALM (a step between two flat areas, not a texture's edge)
STEP_EDGE, CALM = 24, 15
FLAT = Fraction(6)  # a flat cell: the mean absolute deviation of its interior from its mean colour, at most this
STEP = 12  # a step between two flat neighbouring cells: their mean colours differ by more (summed over RGB)
MOSAIC_CELLS = 8  # a mosaic: at least this many mosaic cells (flat, a step to a flat neighbour, changed)
MOSAIC_WEAK = 3  # fewer than MOSAIC_CELLS but at least this many: too few to decide (a weak signal)
# a mosaic: of the neighbouring pairs of flat cells in the changed region, at least this share are steps
# (a mosaic samples a different point of the picture in every cell; flat-colour art is equal next door)
STEP_SHARE = Fraction(7, 10)
STEP_WEAK = Fraction(3, 10)  # a share of steps below STEP_SHARE but at least this: a weak signal
STROKE_REACH = 6  # a changed pixel lies on a stroke when a strong edge is within this many pixels
TEXT_FROM = Fraction(9, 10)  # text: at least this share of the changed pixels lies on strokes
OTHER_BELOW = Fraction(3, 5)  # other: less than this share lies on strokes

# the stability rule (ruling 19 (a) of wave 1; W3-C7): every threshold moved to either end of its range, one at a
# time. The first five ranges are those the acceptor-critic of wave 1 measured the classes' sensitivity over
# (STEP_WEAK 0.2-0.4, TEXT_FROM 0.85-0.95, MOSAIC_CELLS 6-10, STROKE_REACH 3-10, STEP_SHARE 0.7 -> 0.8 with its
# other end set symmetric, which the shares' rule below now gives). The others follow one rule, set before their
# sensitivity was measured (a sweep of each over the copies, docs/design/subsystems/converter.md section 2): a
# difference of values or a deviation (CHANGED, EDGE, STEP_EDGE, CALM, FLAT, STEP), the largest grid size and the
# changed-region map's cell (CELL) by a quarter of its value either way, a count of pixels (MIN_CHANGED) likewise,
# a share (OTHER_BELOW) by a tenth, as STEP_WEAK's and STEP_SHARE's ranges move, a count of cells (MOSAIC_WEAK) by
# one; the smallest grid size by one down, to just above the codec's 8 x 8 blocks, and a quarter up. A comparison
# of integers takes the whole part of a fractional end (CALM).
RANGES: tuple[tuple[str, tuple[int | Fraction, ...]], ...] = (
    ("changed", (36, 60)),
    ("cell", (6, 10)),
    ("min_changed", (3, 5)),
    ("edge", (36, 60)),
    ("step_edge", (18, 30)),
    ("calm", (11, 18)),
    ("flat", (Fraction(9, 2), Fraction(15, 2))),
    ("step", (9, 15)),
    ("grid_min", (9, 12)),
    ("grid_max", (48, 80)),
    ("mosaic_cells", (6, 10)),
    ("mosaic_weak", (2, 4)),
    ("step_share", (Fraction(3, 5), Fraction(4, 5))),
    ("step_weak", (Fraction(1, 5), Fraction(2, 5))),
    ("text_from", (Fraction(17, 20), Fraction(19, 20))),
    ("other_below", (Fraction(1, 2), Fraction(7, 10))),
    ("stroke_reach", (3, 10)),
)


def _text(v: int | Fraction) -> str:
    """A threshold's value as a flip names it (`step_share=0.6`)."""
    return str(v) if isinstance(v, int) else format(float(v), "g")


@dataclass(frozen=True)
class Measuring:
    """The thresholds the measures depend on (`Thresholds.measuring`)."""

    changed: int
    cell: int
    min_changed: int
    edge: int
    step_edge: int
    calm: int
    flat: Fraction
    step: int
    grid_min: int
    grid_max: int


@dataclass(frozen=True)
class Thresholds:
    """Every threshold of the classification the stability rule moves: the measuring ones (`measuring`: a pair is
    measured again under each of their perturbations) and the deciding ones (applied to the measures)."""

    changed: int = CHANGED
    cell: int = CELL
    min_changed: int = MIN_CHANGED
    edge: int = EDGE
    step_edge: int = STEP_EDGE
    calm: int = CALM
    flat: Fraction = FLAT
    step: int = STEP
    grid_min: int = GRID_MIN
    grid_max: int = GRID_MAX
    mosaic_cells: int = MOSAIC_CELLS
    mosaic_weak: int = MOSAIC_WEAK
    step_share: Fraction = STEP_SHARE
    step_weak: Fraction = STEP_WEAK
    text_from: Fraction = TEXT_FROM
    other_below: Fraction = OTHER_BELOW
    stroke_reach: int = STROKE_REACH

    @property
    def measuring(self) -> Measuring:
        """The thresholds the measures depend on (the rest decide from them)."""
        return Measuring(
            self.changed,
            self.cell,
            self.min_changed,
            self.edge,
            self.step_edge,
            self.calm,
            self.flat,
            self.step,
            self.grid_min,
            self.grid_max,
        )


NOMINAL = Thresholds()
PERTURBATIONS: tuple[tuple[str, Thresholds], ...] = tuple(
    (f"{name}={_text(v)}", Thresholds(**(vars(NOMINAL) | {name: v}))) for name, ends in RANGES for v in ends
)
REACHES = tuple(sorted({STROKE_REACH, *(t.stroke_reach for _, t in PERTURBATIONS)}))
# each set of measuring thresholds the stability rule needs, the nominal first
MEASURINGS = tuple(dict.fromkeys(t.measuring for t in (NOMINAL, *(t for _, t in PERTURBATIONS))))

Image = npt.NDArray[np.uint8]  # (height, width, 4) RGBA
Plane = npt.NDArray[np.int32]
Mask = npt.NDArray[np.bool_]
Sums = npt.NDArray[np.int64]


class PictureSourceError(ConverterError):
    """A picture that is not an RGBA array, or two pictures of other sizes measured as one pair."""


@dataclass(frozen=True)
class Grid:
    """The best square grid of a side's edges in the changed region: cell size, offsets, score (the smaller
    of the two axes' shares of edges on one residue, less chance), and its mosaic cells: inside the changed
    region, flat on this side, with a step to a flat neighbouring cell, and changed (or not flat on the
    other side)."""

    size: int
    x0: int
    y0: int
    score: Fraction
    cells: int
    covered: int  # changed pixels inside the mosaic cells
    steps: int  # neighbouring pairs of flat cells inside the changed region with a step between them
    pairs: int  # neighbouring pairs of flat cells inside the changed region

    @property
    def step_share(self) -> Fraction:
        return Fraction(self.steps, self.pairs) if self.pairs else Fraction(0)


@dataclass(frozen=True)
class Measures:
    """What the classification of one pair of equal size rests on (integers only)."""

    changed_pixels: int
    changed_cells: int
    on_strokes: tuple[tuple[int, int], ...]  # (reach, changed pixels within it of a strong edge of either side)
    jp_grid: Grid | None
    en_grid: Grid | None

    def on(self, reach: int) -> int:
        return dict(self.on_strokes)[reach]


def _premultiplied(img: Image) -> Plane:
    if img.ndim != 3 or img.shape[2] != 4 or img.dtype != np.uint8:
        raise PictureSourceError(f"not an RGBA picture: shape {img.shape}, {img.dtype}")
    rgba = img.astype(np.int32)
    return np.concatenate([rgba[..., :3] * rgba[..., 3:4] // 255, rgba[..., 3:4]], axis=2)


def _grow(mask: Mask, r: int) -> Mask:
    """`mask` dilated by a (2r+1) x (2r+1) square (a separable maximum)."""
    rows = mask.copy()
    for k in range(1, r + 1):
        rows[k:] |= mask[:-k]
        rows[:-k] |= mask[k:]
    out = rows.copy()
    for k in range(1, r + 1):
        out[:, k:] |= rows[:, :-k]
        out[:, :-k] |= rows[:, k:]
    return out


def _edges(p: Plane, edge: int) -> tuple[Mask, Mask]:
    """(horizontal, vertical) edges: pixel (y, x) and its right / lower neighbour differ by more than `edge`
    (EDGE)."""
    rgb = p[..., :3]
    h = np.zeros(p.shape[:2], dtype=bool)
    v = np.zeros(p.shape[:2], dtype=bool)
    h[:, :-1] = np.abs(rgb[:, 1:] - rgb[:, :-1]).sum(axis=2) > edge
    v[:-1] = np.abs(rgb[1:] - rgb[:-1]).sum(axis=2) > edge
    return h, v


def _cell_edges(p: Plane, step_edge: int, calm_max: int) -> tuple[Mask, Mask]:
    """(horizontal, vertical) cell boundaries: pixel (y, x) and its right / lower neighbour differ by more than
    `step_edge` while the pixels on either side of the pair are calm, at most `calm_max` (STEP_EDGE, CALM)."""
    rgb = p[..., :3]
    out = []
    for axis in (1, 0):
        d = np.abs(np.diff(rgb, axis=axis)).sum(axis=2)  # d[i]: pixel i+1 against pixel i along the axis
        big = d > step_edge
        calm = d <= calm_max
        before = np.zeros_like(calm)
        after = np.zeros_like(calm)
        if axis == 1:
            before[:, 1:], after[:, :-1] = calm[:, :-1], calm[:, 1:]
            e = np.zeros(p.shape[:2], dtype=bool)
            e[:, :-1] = big & before & after
        else:
            before[1:], after[:-1] = calm[:-1], calm[1:]
            e = np.zeros(p.shape[:2], dtype=bool)
            e[:-1] = big & before & after
        out.append(e)
    return out[0], out[1]


def _changed_cells(changed: Mask, cell: int = CELL, min_changed: int = MIN_CHANGED) -> Mask:
    """The changed-region map at pixel resolution: every pixel of a `cell` x `cell` cell (CELL) that holds at least
    `min_changed` (MIN_CHANGED) differing pixels."""
    h, w = changed.shape
    hh, ww = -(-h // cell) * cell, -(-w // cell) * cell
    pad = np.zeros((hh, ww), dtype=bool)
    pad[:h, :w] = changed
    counts = pad.reshape(hh // cell, cell, ww // cell, cell).sum(axis=(1, 3))
    cells = np.repeat(np.repeat(counts >= min_changed, cell, axis=0), cell, axis=1)
    return cells[:h, :w]


def _period(xs: npt.NDArray[np.intp], ys: npt.NDArray[np.intp], t: Measuring) -> tuple[int, int, int, Fraction]:
    """(size, x residue, y residue, score) of the best square grid of edge positions: for each cell size of the
    grid range the smaller of the two axes' largest residue shares, less chance (1/size); the first size of the
    best score."""
    best = (0, 0, 0, Fraction(0))
    for size in range(t.grid_min, t.grid_max + 1):
        cx, cy = np.bincount(xs % size, minlength=size), np.bincount(ys % size, minlength=size)
        score = min(Fraction(int(cx.max()), len(xs)), Fraction(int(cy.max()), len(ys))) - Fraction(1, size)
        if score > best[3]:
            best = (size, int(cx.argmax()), int(cy.argmax()), score)
    return best


def _blocks(arr: npt.NDArray[np.generic], size: int, x0: int, y0: int) -> npt.NDArray[np.generic]:
    """The whole grid cells of `arr` as (rows, columns, size, size, ...)."""
    ny, nx = (arr.shape[0] - y0) // size, (arr.shape[1] - x0) // size
    a = arr[y0 : y0 + ny * size, x0 : x0 + nx * size]
    return a.reshape(ny, size, nx, size, *a.shape[2:]).swapaxes(1, 2)


def _cell_means(p: Plane, size: int, x0: int, y0: int, flat: Fraction = FLAT) -> tuple[Mask, Sums]:
    """Per grid cell: whether its interior (n pixels) is flat, and the sums of the interior's channels (its
    mean colour times n). Flat: the mean absolute deviation of the interior's channel values from their
    channel's mean, at most `flat` (FLAT) - in integers, sum |n x - S| x den <= num x 3 n^2 for flat = num / den,
    so no rounding decides it."""
    b = _blocks(p[..., :3], size, x0, y0)[:, :, 1 : size - 1, 1 : size - 1].astype(np.int64)
    n = (size - 2) ** 2
    sums: Sums = np.asarray(b.sum(axis=(2, 3)), dtype=np.int64)
    dev = np.abs(b * n - sums[:, :, None, None, :]).sum(axis=(2, 3, 4))
    return np.asarray(dev * flat.denominator <= flat.numerator * 3 * n * n), sums


def _stepped(flat: Mask, sums: Sums, n: int, step: int) -> tuple[Mask, int, int]:
    """(flat cells with a step to a flat 4-neighbour, the steps, the neighbouring pairs of flat cells); a step:
    mean colours differing by more than `step` (STEP; summed over RGB: in integers, the sums by more than
    step x n)."""
    out = np.zeros_like(flat)
    hp, vp = flat[:, 1:] & flat[:, :-1], flat[1:] & flat[:-1]
    h = hp & (np.abs(sums[:, 1:] - sums[:, :-1]).sum(axis=2) > step * n)
    v = vp & (np.abs(sums[1:] - sums[:-1]).sum(axis=2) > step * n)
    out[:, 1:] |= h
    out[:, :-1] |= h
    out[1:] |= v
    out[:-1] |= v
    return out, int(h.sum() + v.sum()), int(hp.sum() + vp.sum())


def _grid_at(
    side: Plane, other: Plane, region: Mask, changed: Mask, edges: tuple[Mask, Mask], t: Measuring
) -> Grid | None:
    """The square grid of the periods of `edges` (horizontal, vertical) inside `region` and its mosaic cells;
    None without enough edges to measure."""
    xs = np.nonzero(edges[0] & region)[1]
    ys = np.nonzero(edges[1] & region)[0]
    if len(xs) < 4 * t.grid_min or len(ys) < 4 * t.grid_min:
        return None
    size, rx, ry, score = _period(xs, ys, t)
    if size == 0:
        return None
    x0, y0 = (rx + 1) % size, (ry + 1) % size  # an edge after pixel x: a cell starts at x + 1
    if (side.shape[0] - y0) // size == 0 or (side.shape[1] - x0) // size == 0:
        return Grid(size, x0, y0, score, 0, 0, 0, 0)
    inside = _blocks(region, size, x0, y0).all(axis=(2, 3))
    hit: npt.NDArray[np.int64] = np.asarray(_blocks(changed, size, x0, y0).sum(axis=(2, 3)), dtype=np.int64)
    flat, sums = _cell_means(side, size, x0, y0, t.flat)
    other_flat, _ = _cell_means(other, size, x0, y0, t.flat)
    stepped, steps, pairs = _stepped(flat & inside, sums, (size - 2) ** 2, t.step)
    mosaic = inside & stepped & (~other_flat | (hit > 0))
    return Grid(size, x0, y0, score, int(mosaic.sum()), int(hit[mosaic].sum()), steps, pairs)


def _grid(side: Plane, other: Plane, region: Mask, changed: Mask, edges: Edges, t: Measuring) -> Grid | None:
    """The grid of `side` that explains the most mosaic cells inside `region` (see Grid), proposed by the
    periods of its cell boundaries (steps between flat areas) and of all its strong edges (a lossy codec
    blurs some boundaries; `edges` gives both, per side); None without enough edges to measure either."""
    found = [
        g for e in (edges.cells(side, t), edges.strong(side, t)) if (g := _grid_at(side, other, region, changed, e, t))
    ]
    return max(found, key=lambda g: (g.cells, g.step_share), default=None)


class Edges:
    """The edges of one pair's two planes, computed once per threshold that defines them (an accumulator)."""

    def __init__(self) -> None:
        self._strong: dict[tuple[int, int], tuple[Mask, Mask]] = {}
        self._cells: dict[tuple[int, int, int], tuple[Mask, Mask]] = {}

    def strong(self, p: Plane, t: Measuring) -> tuple[Mask, Mask]:
        k = (id(p), t.edge)
        if k not in self._strong:
            self._strong[k] = _edges(p, t.edge)
        return self._strong[k]

    def cells(self, p: Plane, t: Measuring) -> tuple[Mask, Mask]:
        k = (id(p), t.step_edge, t.calm)
        if k not in self._cells:
            self._cells[k] = _cell_edges(p, t.step_edge, t.calm)
        return self._cells[k]


def measure(jp: Image, en: Image, t: Thresholds = NOMINAL) -> Measures:
    """The measures of one pair of decoded pictures of one size (RGBA, as utsusemi.bgi.picture decodes them) under
    the measuring thresholds of `t`."""
    return measure_all(jp, en, (t.measuring,))[t.measuring]


def measure_all(jp: Image, en: Image, measurings: Sequence[Measuring] = MEASURINGS) -> dict[Measuring, Measures]:
    """The measures of one pair under each set of measuring thresholds (`Thresholds.measuring`), the work they
    share done once."""
    if jp.shape != en.shape:
        raise PictureSourceError(f"pictures of other sizes measured as one pair: {jp.shape} and {en.shape}")
    a, b = _premultiplied(jp), _premultiplied(en)
    diff = np.abs(a - b).max(axis=2)
    edges = Edges()
    out = {}
    for t in measurings:
        changed = diff > t.changed
        region = _changed_cells(changed, t.cell, t.min_changed)
        n_cells = int(region.sum()) // (t.cell * t.cell)
        if not region.any():
            out[t] = Measures(int(changed.sum()), 0, tuple((r, 0) for r in REACHES), None, None)
            continue
        changed &= region
        (ha, va), (hb, vb) = edges.strong(a, t), edges.strong(b, t)
        strong = ha | va | hb | vb
        on = tuple((r, int((changed & _grow(strong, r)).sum())) for r in REACHES)
        grow = _grow(region, t.cell)
        out[t] = Measures(
            int(changed.sum()), n_cells, on, _grid(a, b, grow, changed, edges, t), _grid(b, a, grow, changed, edges, t)
        )
    return out


def overlaps(jp: Image, en: Image) -> tuple[tuple[Image, Image], tuple[Image, Image]]:
    """The overlap of two pictures of other sizes, aligned at the top-left corner and centred (on each axis
    the larger picture cut to the smaller's extent, from its start or around its centre)."""
    h, w = min(jp.shape[0], en.shape[0]), min(jp.shape[1], en.shape[1])

    def centred(img: Image) -> Image:
        y, x = (img.shape[0] - h) // 2, (img.shape[1] - w) // 2
        return img[y : y + h, x : x + w]

    return (jp[:h, :w], en[:h, :w]), (centred(jp), centred(en))


def _mosaic(g: Grid | None, t: Thresholds) -> str:
    """'yes', 'weak' or 'no': whether a side's grid shows a mosaic in the changed region."""
    if g is None or g.cells < t.mosaic_weak or g.step_share < t.step_weak:
        return "no"
    return "yes" if g.cells >= t.mosaic_cells and g.step_share >= t.step_share else "weak"


def base_class(m: Measures, t: Thresholds = NOMINAL) -> tuple[str, str | None]:
    """The class of a pair of equal size from its measures, and the review reason it carries (the module
    text), before the decision's rules."""
    if m.changed_cells == 0:
        return "identical", None
    jp, en = _mosaic(m.jp_grid, t), _mosaic(m.en_grid, t)
    if jp == "yes":
        return ("mosaic", None) if en == "no" else ("unclassified", "mosaic_en_signal")
    if en == "yes":
        return "other", "en_mosaic"  # the EN picture carries a mosaic the JP one has not
    if en == "weak":
        return "unclassified", "en_mosaic"
    if jp == "weak":
        return "unclassified", "undecided"
    share = Fraction(m.on(t.stroke_reach), m.changed_pixels) if m.changed_pixels else Fraction(1)
    if share >= t.text_from:
        return "text", None
    return ("other", "other") if share < t.other_below else ("unclassified", "undecided")


def classify(m: Measures, t: Thresholds = NOMINAL) -> str:
    """The class of a pair of equal size from its measures (the module text)."""
    return base_class(m, t)[0]


@dataclass(frozen=True)
class Decision:
    """A picture's class, the reason it is listed for review (None: not listed) and, when the stability rule
    listed it, the moved thresholds that changed its class (`<threshold>=<value>: <class>`)."""

    cls: str
    review: str | None
    flips: tuple[str, ...] = ()

    @property
    def source(self) -> str:
        return picture_source(self.cls, self.review)


def _agreed(measures: Sequence[Measures], t: Thresholds) -> tuple[str, str | None] | None:
    """The class (and reason) all measures give under `t` (the first one's reason); None when they differ."""
    found = [base_class(m, t) for m in measures]
    return found[0] if len({c for c, _ in found}) == 1 else None


def decide(
    measures: Sequence[Measures],
    category: str,
    measured: Mapping[Measuring, Sequence[Measures]] | None = None,
) -> Decision:
    """The decision for one picture (the module text): `measures` is one pair of equal size, or the two
    alignments of the overlap of pictures whose sizes differ, or nothing (an event or special CG whose
    sizes differ); `measured` the same measures under each other set of measuring thresholds a perturbation
    moves (`Thresholds.measuring`; without it the measures stand for every set, as for measures built directly)."""
    if not measures:
        return Decision("unclassified", "size_cg")
    nominal = _agreed(measures, NOMINAL)
    if nominal is None:
        return Decision("unclassified", "size_disagrees")
    flips = []
    for label, moved in PERTURBATIONS:
        got = _agreed(measures if measured is None else measured[moved.measuring], moved)
        if got is None or got[0] != nominal[0]:
            flips.append(f"{label}: {got[0] if got else 'the alignments disagree'}")
    if flips:
        return Decision("unclassified", "unstable", tuple(flips))
    cls, reason = nominal
    if cls == "text" and category in CG_CATEGORIES:
        reason = "cg_text"
    return Decision(cls, reason)


def decide_pair(jp: Image, en: Image, category: str) -> Decision:
    """The decision for one pair of decoded pictures of a category (the module text), measured under every set of
    measuring thresholds the stability rule moves."""
    if jp.shape == en.shape:
        pairs = [(jp, en)]
    elif category in CG_CATEGORIES:
        return decide([], category)
    else:
        pairs = list(overlaps(jp, en))
    found = [measure_all(j, e) for j, e in pairs]
    measured = {key: [f[key] for f in found] for key in MEASURINGS}
    return decide(measured[NOMINAL.measuring], category, measured)


# ---- the copies -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Source:
    """The classified source of one picture both copies hold under one name with other decoded pixels:
    its lookup group, its label (the copy's ASCII name, or `x-` and its keyed hash), category, decision,
    whether the two pictures differ in size, and who decided its copy over the decision (one of PICTURE_DECIDED) with
    that copy (None: nobody)."""

    group: str
    name: str
    category: str
    decision: Decision
    resized: bool = False
    settled: tuple[str, str] | None = None

    @property
    def label(self) -> tuple[str, str]:
        """The hashes of its lookup group and its label, as pictures.json and placements.json name it (ruling LR-77)."""
        return name_hash(self.group), name_hash(self.name)

    @property
    def cls(self) -> str:
        return self.decision.cls

    @property
    def review(self) -> str | None:
        return self.decision.review

    @property
    def decided(self) -> str | None:
        return self.settled[0] if self.settled else None

    @property
    def source(self) -> str:
        return self.settled[1] if self.settled else self.decision.source


def _decode(game: Path, entry: assets.Located) -> Image:
    with Archive(game / entry.archive) as a:
        data, _, _ = unwrap(a.read(a.entries[entry.index]))
    return picture.decode(data).rgba


def _decided(job: tuple[Path, Path, assets.Located, assets.Located, str]) -> tuple[Decision, bool]:
    """One pair's decision and whether its pictures differ in size, in a worker process (`classify_copies`)."""
    jp_game, en_game, j, e, category = job
    jp, en = _decode(jp_game, j), _decode(en_game, e)
    return decide_pair(jp, en, category), jp.shape != en.shape


def classify_copies(
    jp_game: Path, en_game: Path, pairs: Sequence[tuple[assets.Located, assets.Located, str]], key: ProfileKey
) -> tuple[Source, ...]:
    """The source of every pair (JP entry, EN entry, category) of loaded pictures of one name and lookup group
    whose decoded pixels differ, in the order given; decoded and measured in memory only, in worker processes (the
    measures are mostly interpreted code: threads would share one interpreter), the results in input order."""
    jobs = [(jp_game, en_game, j, e, category) for j, e, category in pairs]
    with lifetime.pool(max(1, min(len(jobs), os.cpu_count() or 8))) as ex:
        decisions = list(ex.map(_decided, jobs))
    return tuple(
        Source(j.group, j.name if IDENT.match(j.name) else "x-" + key.text_hash(j.name), category, d, resized)
        for (j, _, category), (d, resized) in zip(pairs, decisions, strict=True)
    )


def awaiting_layout(sources: Sequence[Source]) -> tuple[Source, ...]:
    """The sources with the pictures whose fit the placement check cannot measure yet listed for review
    (`placement_recheck`, the JP picture meanwhile): a picture whose decision takes the EN picture, of other
    dimensions than the JP picture, outside the scenario commands' picture group (`resolve.PICTURE`): the system
    programs load it, so the port's own interface lays it out, and that layout settles it (`laid_out`) - an automatic
    re-check, not one for the owner's eye."""
    return tuple(
        replace(s, decision=Decision(s.cls, "placement_recheck"))
        if s.review is None and s.source == "en" and s.resized and s.group.lower() != PICTURE.lower()
        else s
        for s in sources
    )


def laid_out(sources: Sequence[Source], drawn: Mapping[str, AbstractSet[str]], archive: str) -> tuple[Source, ...]:
    """The sources with the pictures awaiting the interface's layout (`placement_recheck`) settled by it: `drawn` gives
    the copies whose picture the port's interface draws, by the hash of the picture's name in the system archive (name
    hash `archive`; `bgi.interface.drawn_names`). The layout cuts and places a picture by the rectangles of the copy it
    draws, so that copy's picture fits by construction and the other copy's, of other dimensions, is never drawn there;
    a picture it draws nowhere has no placement to misfit and keeps the JP picture. Left listed: one drawn from both
    copies, one of another archive, and one the table names by a keyed label (its name's hash is not known here)."""

    def settle(s: Source) -> Source:
        if s.review != "placement_recheck" or name_hash(s.group) != archive or s.name.startswith("x-"):
            return s
        copies = drawn.get(name_hash(s.name), frozenset({"jp"}))
        return replace(s, settled=(INTERFACE, next(iter(copies)))) if len(copies) == 1 else s

    return tuple(settle(s) for s in sources)


def chosen(sources: Sequence[Source], choices: Mapping[tuple[str, str], str]) -> tuple[tuple[Source, ...], int]:
    """The sources with the owner's choices (a copy by the hashes of the lookup group and label:
    `bgi.picture_choices.read`) over the classifier's decisions, and how many choices name no source."""
    out = tuple(replace(s, settled=(OWNER, choices[s.label])) if s.label in choices else s for s in sources)
    return out, len(set(choices) - {s.label for s in sources})


def decided_counts(sources: Sequence[Source]) -> JsonObject:
    """How many sources each decider settled, by copy."""
    return {
        who: {copy: sum(1 for s in sources if s.settled == (who, copy)) for copy in ("jp", "en")}
        for who in PICTURE_DECIDED
    }


def placed(sources: Sequence[Source], misfits: set[tuple[str, str]]) -> tuple[tuple[Source, ...], int]:
    """The sources with the placement check's misfits (`utsusemi lower`, docs/design/subsystems/converter.md
    section 3: the pictures, by the hashes of their lookup group and label, whose EN picture of other dimensions does
    not fit a
    placement the timeline shows): each listed for review (`placement`, the JP picture until the owner decides)
    where its decision takes the EN picture; and how many misfits name no such picture."""
    out, hit = [], set()
    for s in sources:
        if s.label in misfits and s.review is None and s.source == "en":
            out.append(replace(s, decision=Decision(s.cls, "placement")))
            hit.add(s.label)
        else:
            out.append(s)
    return tuple(out), len(misfits - hit)


def text_regions(jp: Image, en: Image) -> tuple[tuple[int, int, int, int], ...]:
    """Where the EN picture's text differs from the JP picture's (decision D3 of wave 4: a frame's text regions, for
    a picture whose chosen source is the EN one by a `text` decision): the changed-region map (CHANGED, CELL,
    MIN_CHANGED, as `measure` makes it) cut into its 8-connected groups of cells, each as its box (x, y, width,
    height) in the EN picture's pixels, sorted. Pictures of other sizes are compared on their overlap at the top-left
    corner, where the EN picture keeps the JP picture's coordinates."""
    h, w = min(jp.shape[0], en.shape[0]), min(jp.shape[1], en.shape[1])
    diff = np.abs(_premultiplied(jp[:h, :w]) - _premultiplied(en[:h, :w])).max(axis=2)
    changed = diff > CHANGED
    hh, ww = -(-h // CELL), -(-w // CELL)
    pad = np.zeros((hh * CELL, ww * CELL), dtype=bool)
    pad[:h, :w] = changed
    cells = pad.reshape(hh, CELL, ww, CELL).sum(axis=(1, 3)) >= MIN_CHANGED
    seen = np.zeros_like(cells)
    out = []
    for y0, x0 in zip(*np.nonzero(cells), strict=True):
        if seen[y0, x0]:
            continue
        seen[y0, x0] = True
        todo, ys, xs = [(int(y0), int(x0))], [], []
        while todo:
            y, x = todo.pop()
            ys.append(y)
            xs.append(x)
            for ny in range(max(y - 1, 0), min(y + 2, hh)):
                for nx in range(max(x - 1, 0), min(x + 2, ww)):
                    if cells[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        todo.append((ny, nx))
        left, top = min(xs) * CELL, min(ys) * CELL
        out.append((left, top, min((max(xs) + 1) * CELL, w) - left, min((max(ys) + 1) * CELL, h) - top))
    return tuple(sorted(out))


def document(sources: Sequence[Source]) -> JsonObject:
    """profiles/subahibi/pictures.json: the class, source and review reason of every picture that differs
    between the copies, and who decided the source over them, by the hashes of its lookup group and label
    (utsusemi.common.name_hash, ruling LR-77); a picture it does not name is the same in both copies, or in one copy
    only."""
    rows: list[JsonValue] = [[*s.label, s.category, s.cls, s.source, s.review, s.decided] for s in sources]
    classes: JsonObject = {c: SOURCE[c] for c in CLASSES}
    return {
        "format": PICTURES_FORMAT,
        "classes": classes,
        "reviews": list[JsonValue](REVIEW),
        "deciders": list[JsonValue](PICTURE_DECIDED),
        "columns": list[JsonValue](PICTURE_COLUMNS),
        "rows": rows,
    }


def review_markdown(sources: Sequence[Source]) -> str:
    """The counts per class and per review reason, and the pictures listed for review with their reason and
    the thresholds that changed an unstable one (outside the repository: `utsusemi align --out`, with the
    copies' entry names)."""
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    reasons: dict[str, Counter[str]] = defaultdict(Counter)
    for s in sources:
        counts[s.category][s.cls] += 1
        reasons[s.category][s.review or "-"] += 1
    md = [
        "# Picture sources (ADR-0088)",
        "",
        "Generated by `utsusemi align` (do not edit): every picture both copies hold under one name with other "
        "decoded pixels, classified by computation only; the table per picture is profiles/subahibi/pictures.json. "
        "A picture listed for review keeps the JP picture until it is decided (the owner on the picture-review page, "
        "the port's interface for the pictures it lays out).",
        "",
        "| category | " + " | ".join(CLASSES) + " |",
        "|---|" + "---|" * len(CLASSES),
    ]
    md += [f"| {cat} | " + " | ".join(str(c[k]) for k in CLASSES) + " |" for cat, c in sorted(counts.items())]
    md += ["", "| category | " + " | ".join(REVIEW) + " |", "|---|" + "---|" * len(REVIEW)]
    md += [f"| {cat} | " + " | ".join(str(c[k]) for k in REVIEW) + " |" for cat, c in sorted(reasons.items())]
    md += [
        "",
        "## For review",
        "",
        "| group | name | category | class | reason | thresholds | decided |",
        "|---|---|---|---|---|---|---|",
    ]
    md += [
        f"| {s.group} | {s.name} | {s.category} | {s.cls} | {s.review} | {'; '.join(s.decision.flips)} | "
        f"{' '.join(s.settled) if s.settled else '-'} |"
        for s in sources
        if s.review is not None
    ]
    return "\n".join(md) + "\n"
