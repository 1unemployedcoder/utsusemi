# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Pass 6 over a lowered game (`utsusemi lower --traces`, in `cli.timeline` after pass 5 and pass 8's masks and
cross-fade classes, on the units with their cameras and masks): every draw of every picture on every path of the
whole-game replay (`ir.draws.Draws`), each picture's stored scale and variant chain with the partner groups of the
cross-fading pairs (`ir.xfade.partners`: one scale lattice per group, render.md section 9), the crop chains (ADR-0020,
ruling W4-R18 item 2: a picture whose variant at its stored scale alone exceeds the pool, and the pictures pass 9's
feedback names; the replay walked again following what each draw of them shows), INV-GPU-6 checked over every draw.
Writes `scale.json` outside the repository (the stored scales by the picture's key hash, the sites drawing beyond
native) and returns the facts for timeline.json, the failures (a draw that breaks INV-GPU-6, with its site), the stored
scales (pass 8's pair tables take their boxes at them) and every picture's draws (pass 8 checks its pairs' variants at
them)."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING

from .. import common
from ..common import JsonObject

if TYPE_CHECKING:
    from ..bgi.lower import Game
    from ..ir.layout import UnitLayout
    from ..ir.scale import Site, Stored

# whether a picture's variant at a scale fits the pool, a picture's frame (source pixels), the screen's size
Sizing = tuple[Callable[[str, Fraction], bool], Callable[[str], tuple[int, int]], tuple[int, int]]

SCALE_FORMAT = "utsusemi-scale/1"


def run(
    game: Game,
    layouts: Mapping[str, UnitLayout],
    out: Path,
    partners: Sequence[frozenset[str]] = (),
    sizing: Sizing | None = None,
    crop: frozenset[str] = frozenset(),
) -> tuple[
    JsonObject, list[str], dict[str, Stored], dict[str, dict[tuple[Fraction, Fraction], Site]], dict[str, Stored]
]:
    """Pass 6 (see the module text): the facts, the failures, the stored scales, the draws and the stored scales the
    draws but those at a zoom-through's turn would give (ruling W4-R7's revisit, pass 9); `sizing` whether a picture's
    variant at a scale fits the pool, each picture's frame (source pixels) and the screen's size (None: no crop chain),
    `crop` the pictures pass 9's feedback gives a crop chain."""
    from ..ir import crop as cr
    from ..ir import draws as dr
    from ..ir import replay, scale

    units = {n: ul.unit for n, ul in layouts.items()}
    tracks = {
        k: (t.props, tuple((x.x, x.y, x.scale, x.angle) for x in t.keyframes))
        for lw in game.units.values()
        for k, t in lw.tracks.items()
    }
    bodies = {n: u.body for n, u in units.items()}
    draws = dr.Draws(bodies, tracks)
    replay.explore(units, game.roots, game.menus, draws)
    table = scale.stored(draws.seen, partners)
    plain = scale.stored(draws.plain, partners)
    shown: dict[str, dict[int, cr.Box]] = {}
    sites: dict[str, dict[int, Site]] = {}
    failed: list[str] = []
    if sizing is not None:
        try:
            chained = sorted(p for p, t in table.items() if p in crop or not sizing[0](p, t.scale))
            if chained:
                frames = {p: sizing[1](p) for p in chained}
                geo = dr.Draws(bodies, tracks, {p: (table[p].chain, frames[p]) for p in chained}, sizing[2])
                replay.explore(units, game.roots, game.menus, geo)
                shown, sites = geo.regions, geo.sites
                table = scale.with_crops(table, shown, frames)
                same = {p: f for p, f in frames.items() if p in plain and plain[p].chain == table[p].chain}
                plain = scale.with_crops(plain, shown, same)
        except (scale.ScaleError, cr.CropError) as e:  # the stored scales without crops, so the later passes run
            failed.append(f"scale: {e}")
    base = scale.stored(draws.seen)  # the same scales without the partner groups
    violations = scale.check(draws.seen, table, shown, sites)
    doc = scale.facts(draws, table, violations, len(partners))
    doc["raised_by_partners"] = sum(1 for p, t in table.items() if t.scale != base[p].scale)
    with (out / "scale.json").open("w", encoding="utf-8") as f:
        common.json_dump({"format": SCALE_FORMAT, "facts": doc, "pictures": scale.table_json(draws, table)}, f)
    bad = failed + [
        f"scale: unit {_unit(v.site.unit)} site {v.site.src:#x}: picture {_pic(v.picture)} drawn at "
        f"{float(v.scale[0]):.3f} x {float(v.scale[1]):.3f} of canvas scale is {v.why} (INV-GPU-6)"
        for v in violations
    ]
    return doc, bad, table, draws.seen, plain


def _unit(name: str) -> str:
    return f"{common.fnv1a64(name.lower().encode('ascii')):016x}"


def _pic(identity: str) -> str:
    return f"{common.fnv1a64(identity.encode('ascii')):016x}"
