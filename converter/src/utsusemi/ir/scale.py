# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: render.md section 10 (stored scale and variant chains), section 9 (the partner groups' scale
# lattice), resources.md section 5 (the crop chain), ADR-0020, rulings W4-R7, W4-R11, W4-R16 and W4-R18 item 2.
"""Pass 6, part two: the stored scale of every picture (docs/design/subsystems/converter.md section 3; ADR-0020;
render.md section 10; decision D6 of wave 4), from every draw `ir.draws` gathers.

`stored` gives each picture its stored scale, min(the largest scale drawn, native) - native being the source's own
pixels, `canvas.scale_den / canvas.scale_num` of canvas scale -, moved for a picture of a partner group (render.md
section 9, ruling W4-R11; the groups come from pass 8's cross-fade pairs, `ir.xfade`) onto the group's scale lattice:
the smallest halving of the group's scale (its largest stored scale, capped at native) at or above the picture's own;
and its variant chain (render.md section 10): where the scales drawn span more than
`runtime.render.params.variant_span_max` times (the largest, or a stored scale the lattice raised above it, over the
smallest), halvings S, S/2, ... down to the smallest whose scale is at or above the smallest (ruling W4-R7: a variant
below it is one no draw selects), so a group's variants all lie on its lattice. The runtime draws a draw from the level
`level` selects: the smallest variant whose scale is at least the draw's larger axis, else the stored one (a draw
beyond it).

A picture whose variants do not fit beside a frame's working set (ADR-0020, ruling W4-R18 item 2: one whose variant at
its stored scale alone exceeds the pool, or one pinned where pass 9 finds INV-MEM-3 broken, through one feedback round)
gets a crop chain (`with_crops`): each level of its chain stores only the region the frames drawing from it show
(`ir.draws`, `ir.crop.region`: their union widened by the resampler's lobes at the level's scale), a level whose region
is the whole picture (or that no frame draws from) staying whole; so a continuous zoom draws, frame by frame, from the
crop of the level it selects. `check` proves INV-GPU-6 over every draw: no draw minifies its variant below half on
either axis, a draw magnifies only beyond native, and each level of a crop chain holds what the frames drawing from it
show."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from fractions import Fraction
from typing import TYPE_CHECKING

from ..common import ConverterError, JsonObject, JsonValue, fnv1a64
from ..gen import ops as g
from ..gen import params
from . import crop as cr

if TYPE_CHECKING:
    from .draws import Draws

ONE = 1 << 16  # the `scale` type's 1.0 (16.16)
NATIVE = Fraction(g.CANVAS["scale_den"], g.CANVAS["scale_num"])  # the source's own pixels, of canvas scale
SPAN = params.RUNTIME_RENDER_PARAMS_VARIANT_SPAN_MAX
KINDS = ("object", "background", "zoom_through", "mask")  # where a draw's scale comes from (the facts' largest)
Pair = tuple[Fraction, Fraction]  # an on-screen scale, horizontal and vertical
Region = tuple[int, int, int, int]  # a crop's region in the picture's own pixels: x, y, width, height


class ScaleError(ConverterError):
    """A scene op the scale pass cannot follow (an operand that is not immediate), or a picture without a draw."""


@dataclass(frozen=True, order=True)
class Site:
    """Where a draw comes from: the unit and the source offset of the op (-1: an op no source command made)."""

    unit: str
    src: int


def factor(z: Fraction, d: int) -> Fraction:
    """The projection factor at depth `z` and distance `d` (A-1 section 3.2, real arithmetic)."""
    return (d - z) / d if z < 0 else Fraction(d) / (d + z)


def depth_of(s0: Fraction, d: int) -> Fraction:
    """The depth an object at scale `s0` stands at (`SHAKE`'s doc)."""
    return d * (1 - s0) if s0 >= 1 else d * (1 / s0 - 1)


def level(chain: Sequence[Fraction], hi: Fraction) -> int:
    """The level of a chain (largest first) a draw whose larger axis is `hi` draws from: the smallest variant at least
    `hi`, else the stored one (a draw beyond it)."""
    k = 0
    while k + 1 < len(chain) and chain[k + 1] >= hi:
        k += 1
    return k


# ---- stored scale, variant chains, crop chains, INV-GPU-6 ------------------------------------------------------------


@dataclass(frozen=True)
class Stored:
    """A picture's stored scale (of canvas scale) and its variant chain, largest first (the stored scale alone when it
    has none), with the largest and the smallest scale it is drawn at, and its crop chain: per level the region its
    crop stores (None: the whole picture; empty: no crop chain)."""

    picture: str
    scale: Fraction
    chain: tuple[Fraction, ...]
    largest: Fraction
    smallest: Fraction
    regions: tuple[Region | None, ...] = ()

    def region(self, k: int) -> Region | None:
        """The region level `k` stores (None: the whole picture)."""
        return self.regions[k] if self.regions else None


def chain_of(scale: Fraction, largest: Fraction, smallest: Fraction, span: int = SPAN) -> tuple[Fraction, ...]:
    """The variant chain of a picture stored at `scale` and drawn from `largest` down to `smallest` (see the module
    text)."""
    if smallest <= 0:
        raise ScaleError("a picture drawn at no scale")
    out = [scale]
    if max(scale, largest) > span * smallest:
        while out[-1] / 2 >= smallest:
            out.append(out[-1] / 2)
    return tuple(out)


def selected(table: Stored, hi: Fraction) -> Fraction:
    """The variant the runtime draws a draw whose larger axis is `hi` from (`level`)."""
    return table.chain[level(table.chain, hi)]


def _range(draws: Iterable[Pair]) -> tuple[Fraction, Fraction]:
    """The largest and the smallest scale over the draws' axes."""
    pairs = list(draws)
    return max(max(a, b) for a, b in pairs), min(min(a, b) for a, b in pairs)


def stored(
    seen: Mapping[str, Mapping[Pair, Site]], partners: Iterable[frozenset[str]] = (), span: int = SPAN
) -> dict[str, Stored]:
    """Every drawn picture's stored scale and chain (see the module text); `partners` the partner groups (pass 8's
    cross-fading pairs, `ir.xfade.partners`; disjoint)."""
    base: dict[str, tuple[Fraction, Fraction, Fraction]] = {}  # the stored scale before the lattice, the chain's range
    for p, draws in seen.items():
        if not draws:
            raise ScaleError("a picture without a draw")
        hi, lo = _range(draws)
        base[p] = (min(hi, NATIVE), hi, lo)
    scale_of = {p: v[0] for p, v in base.items()}
    for group in partners:
        drawn = [p for p in group if p in base]
        if drawn:
            top = min(max(base[p][0] for p in drawn), NATIVE)
            for p in drawn:
                scale_of[p] = on_lattice(top, base[p][0])
    return {p: Stored(p, scale_of[p], chain_of(scale_of[p], hi, lo, span), hi, lo) for p, (_, hi, lo) in base.items()}


def on_lattice(top: Fraction, own: Fraction) -> Fraction:
    """The smallest halving of a partner group's scale `top` at or above a picture's own stored scale `own` (its place
    on the group's scale lattice, render.md section 9)."""
    s = top
    while s / 2 >= own:
        s /= 2
    return s


def with_crops(
    table: Mapping[str, Stored], shown: Mapping[str, Mapping[int, cr.Box]], frames: Mapping[str, tuple[int, int]]
) -> dict[str, Stored]:
    """The table with a crop chain for each picture of `frames` (its frame, source pixels): per level the region the
    frames drawing from it show (`shown`, `ir.draws.Draws.regions`), widened by the resampler's lobes at the level's
    scale (`ir.crop.region`); None where that is the whole picture or no frame draws from the level; a picture whose
    every level is whole keeps none."""
    out = dict(table)
    for p, frame in frames.items():
        t = table[p]
        boxes = shown.get(p, {})
        regions = tuple(
            cr.region([boxes[k]], frame, v) if k in boxes and not cr.empty(boxes[k]) else None
            for k, v in enumerate(t.chain)
        )
        regions = tuple(None if r is not None and r == (0, 0, frame[0], frame[1]) else r for r in regions)
        if any(r is not None for r in regions):
            out[p] = replace(t, regions=regions)
    return out


@dataclass(frozen=True)
class Violation:
    """A draw that breaks INV-GPU-6: the picture, the draw's scale pair (a crop chain's level: its scale twice), its
    site and why."""

    picture: str
    scale: Pair
    site: Site
    why: str


def check(
    seen: Mapping[str, Mapping[Pair, Site]],
    table: Mapping[str, Stored],
    shown: Mapping[str, Mapping[int, cr.Box]] | None = None,
    sites: Mapping[str, Mapping[int, Site]] | None = None,
) -> list[Violation]:
    """INV-GPU-6 over every draw (see the module text); `shown` what the frames drawing from each level of a crop
    chain show (`ir.draws.Draws.regions`, with their least sites `sites`), which the level's region must hold."""
    out = []
    for p, draws in sorted(seen.items()):
        st = table.get(p)
        for (sx, sy), site in sorted(draws.items()):
            hi, lo = max(sx, sy), min(sx, sy)
            if st is None:
                out.append(Violation(p, (sx, sy), site, "no stored scale"))
                continue
            v = selected(st, hi)
            if hi > st.chain[0] and st.chain[0] < NATIVE:
                out.append(Violation(p, (sx, sy), site, "magnified below native resolution"))
            elif lo * 2 < v:
                out.append(Violation(p, (sx, sy), site, "minified below half of its variant"))
        if st is None or not st.regions:
            continue
        got = (shown or {}).get(p, {})
        for k, reg in enumerate(st.regions):
            if reg is None:
                continue
            box, where = got.get(k), (sites or {}).get(p, {}).get(k, Site("", -1))
            if box is None or not cr.inside(box, reg):
                out.append(Violation(p, (st.chain[k], st.chain[k]), where, "shows a part outside its level's crop"))
    return out


def _x(v: Fraction) -> JsonValue:
    """A scale for the facts: three decimals (canvas scale)."""
    return round(float(v), 3)


def _hash(identity: str) -> str:
    return f"{fnv1a64(identity.encode('ascii')):016x}"


def facts(draws: Draws, table: Mapping[str, Stored], violations: Sequence[Violation], partners: int) -> JsonObject:
    """The pass's counts for timeline.json (decision D6; R-5, R-30): the pictures and masks drawn, how they are
    stored (below canvas scale, at it, above it, at native), the chains, the crop chains (pictures, cropped levels),
    the range of the scales drawn, the pictures and sites drawn beyond native, the partner groups applied, INV-GPU-6's
    draws checked and violations."""
    pics = [t for p, t in table.items() if p not in draws.masks]
    largest = max((t.largest for t in table.values()), default=Fraction(0))
    sites = {(p, x) for p, xs in draws.beyond.items() for x in xs}
    return {
        "pictures": len(pics),
        "masks": len(draws.masks),
        "stored": {
            "below_canvas": sum(1 for t in pics if t.scale < 1),
            "canvas": sum(1 for t in pics if t.scale == 1),
            "above_canvas": sum(1 for t in pics if 1 < t.scale < NATIVE),
            "native": sum(1 for t in pics if t.scale == NATIVE),
        },
        "with_chain": sum(1 for t in table.values() if len(t.chain) > 1),
        "variants": sum(len(t.chain) - 1 for t in table.values()),
        "variants_no_draw_selects": sum(
            len(set(t.chain) - {selected(t, max(d)) for d in draws.seen[p]}) for p, t in table.items()
        ),
        "longest_chain": max((len(t.chain) for t in table.values()), default=0),
        "cropped": {
            "pictures": sum(1 for t in table.values() if t.regions),
            "variants": sum(1 for t in table.values() for r in t.regions if r is not None),
        },
        "largest_scale": _x(largest),
        "largest_over_native": _x(largest / NATIVE),
        "largest_by_kind": {k: _x(draws.largest[k]) for k in KINDS if k in draws.largest},
        "smallest_scale": _x(min((t.smallest for t in table.values()), default=Fraction(0))),
        "beyond_native": {"pictures": len(draws.beyond), "sites": len(sites)},
        "partner_groups": partners,
        "draws_checked": sum(len(v) for v in draws.seen.values()),
        "inv_gpu_6_violations": len(violations),
    }


def table_json(draws: Draws, table: Mapping[str, Stored]) -> JsonObject:
    """The stored scales by the picture's key hash (scale.json, outside the repository): the scale and chain as 16.16
    (rounded up, native as the source's own pixels), whether it is native, the largest and smallest scales drawn, the
    sites that draw it beyond native (the unit's file hash, the source offset) and its crop chain (per level its region
    in the picture's pixels, null where the level is whole; null: none)."""

    def q(v: Fraction) -> int:
        return -(-v.numerator * ONE // v.denominator)

    out: dict[str, JsonValue] = {}
    for p, t in sorted(table.items(), key=lambda x: _hash(x[0])):
        out[_hash(p)] = {
            "mask": p in draws.masks,
            "scale": q(t.scale) if t.scale < NATIVE else NATIVE.numerator * ONE // NATIVE.denominator,
            "native": t.scale == NATIVE,
            "chain": [q(v) for v in t.chain[1:]],
            "largest": _x(t.largest),
            "smallest": _x(t.smallest),
            "beyond_native": [
                [f"{fnv1a64(x.unit.lower().encode('ascii')):016x}", f"{x.src:#x}"]
                for x in sorted(draws.beyond.get(p, ()))
            ],
            "crop": [list(r) if r is not None else None for r in t.regions] if t.regions else None,
        }
    return out
