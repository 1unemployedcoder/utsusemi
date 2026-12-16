# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Pass 8's cross-fades over a lowered game (`utsusemi lower --traces`, in `cli.timeline`): first, after the masks and
before pass 6, every cross-fading pair on every path of the whole-game replay (`ir.xfade.Pairs`), classified G or C
on the decoded pictures the port shows (`ir.xfade.classify`), and their partner groups, which pass 6 stores at one
scale lattice; then, at those stored scales, each pair's table entry (`ir.xfade.entries`), the pairs' variants at the
scales both pictures are drawn at (`ir.xfade.variants`) and the entries checked against the pixels again
(`ir.xfade.audit`), into its units' pair tables. Writes `xfade.json` outside the repository (per unit its
table by the pictures' key hashes, per site the pairs foreseen on the replay's paths) and returns the facts for
timeline.json and the failures."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING

from .. import common
from ..common import JsonObject

if TYPE_CHECKING:
    from ..bgi.lower import Game
    from ..ir.layout import UnitLayout
    from ..ir.scale import Stored
    from ..ir.target import TargetFacts
    from ..ir.xfade import Alpha, Key, Klass, Loader, Pairs

XFADE_FORMAT = "utsusemi-xfade/1"


@dataclass(frozen=True)
class Foreseen:
    """The pairs the replay foresaw (`watch`), their classes, the partner groups and the pictures' alpha (a cache)."""

    watch: Pairs
    klasses: Mapping[Key, Klass]
    groups: tuple[frozenset[str], ...]
    alphas: Callable[[str], Alpha | None]


def gather(game: Game, layouts: Mapping[str, UnitLayout], load: Loader) -> tuple[Foreseen, list[str]]:
    """The pairs, their classes and partner groups (see the module text), and the failures."""
    from ..ir import replay, xfade

    units = {n: ul.unit for n, ul in layouts.items()}
    watch = xfade.Pairs({n: u.body for n, u in units.items()})
    replay.explore(units, game.roots, game.menus, watch)
    alphas = xfade.Alphas(load)
    klasses, bad = xfade.classify(watch.found, alphas)
    return Foreseen(watch, klasses, xfade.partners(watch.found), alphas), bad


def finish(
    layouts: Mapping[str, UnitLayout],
    got: Foreseen,
    scales: tuple[Mapping[str, Stored], Mapping[str, Mapping[tuple[Fraction, Fraction], object]]],
    out: Path,
    target: TargetFacts,
) -> tuple[dict[str, UnitLayout], JsonObject, list[str]]:
    """The units with their pair tables at the stored scales, the facts and the failures (see the module text);
    `scales` pass 6's stored scales and every picture's draws, `target` the texture encoder's stored crops (each class-C
    box taken in the pair's stored common frame, ruling LR-39)."""
    from ..ir import plan, xfade

    stored, drawn = scales
    paired = {p for key in got.watch.found for p in key}
    anchors, _ = plan.anchors((ul.unit for ul in layouts.values()), paired)
    frames: dict[Key, xfade.Frame | None] = {}

    def frame_of(key: Key) -> xfade.Frame | None:
        if key not in frames:
            origins = min(got.watch.found[key])
            frames[key] = xfade.stored_frame(key, origins, got.alphas, anchors, stored, target)
        return frames[key]

    def offset_of(key: Key) -> xfade.Offset | None:
        lat = xfade.on_lattice(key, min(got.watch.found[key]), anchors, stored)
        return None if lat is None else lat.at

    off = set(xfade.off_lattice(got.watch.found, anchors, stored))  # the listed approximation: class X (ir.xfade)
    made, bad = xfade.entries({k: v for k, v in got.klasses.items() if k not in off}, stored, frame_of, offset_of)
    made |= xfade.approximated(sorted(off), got.klasses)
    bad += xfade.variants(got.watch.found, stored, drawn)
    bad += xfade.audit(got.watch.found, made, got.alphas, (stored, frame_of, offset_of))
    tables = xfade.tables(got.watch.units, made)
    doc = xfade.facts(got.watch, got.klasses, made, got.groups)
    with (out / "xfade.json").open("w", encoding="utf-8") as f:
        common.json_dump({"format": XFADE_FORMAT, "facts": doc, **xfade.table_json(got.watch, made)}, f)
    new = {n: replace(ul, unit=replace(ul.unit, pairs=tables[n])) if tables.get(n) else ul for n, ul in layouts.items()}
    return new, doc, bad


def moved_order(layouts: Mapping[str, UnitLayout], klasses: Mapping[Key, Klass]) -> JsonObject:
    """The pairs pass 10's GE remedy moved to class X (`ir.remedy.moved_to_x`), by the order each takes, and their error
    areas in source pixels drawn old over new and each in its own order (`ir.xfade.uncovered`)."""
    from ..ir import xfade

    moved = {
        (p.old.identity, p.new.identity): p.method for ul in layouts.values() for p in ul.unit.pairs if p.method >= 2
    }
    doc: JsonObject = {
        "old_over_new": sum(1 for m in moved.values() if m == xfade.OLD_OVER),
        "new_over_old": sum(1 for m in moved.values() if m == xfade.NEW_OVER),
    }
    doc["uncovered_px"] = xfade.uncovered(klasses[k] for k in sorted(moved) if k in klasses)
    return doc
