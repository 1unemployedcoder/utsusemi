# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Pass 8's diffusion and hard light over a lowered game (`utsusemi lower --traces`, in `cli.timeline` after the masks
and the cross-fades, on the units the runtime runs): what each diffusion step shows on every path of the whole-game
replay with its variants (`ir.prerender.Watch`, the strengths of each site's steps from the lowering), whether
option A fits each site (`ir.prerender.fit`: every unit holding a diffusion whose strength steps, and every unit that
runs one, run as its own session at the minimum reading time from each state the replay enters it with, with
choosers that together take every option of every choice; a variant's bytes its blocks in the pool through the
target's tile geometry; a stepping site no session runs fails), the layers that move under an option-A diffusion,
the hard-light set-ups and what they must not take part in, the narrow-path blur sites. Each unit whose option-A
diffusion shows pictures gets its variant table (`ir.Unit.variants`), checked against the replay as the IR holds it;
the `DIFFUSE` ops of the option-B sites get their `warp` flag (`ir.prerender.warped`, ruling W4-R19) and every
hard-light `OBJ_SET` names its picture's hard-light asset (`ir.prerender.hard_lit`, ruling LR-2).
Writes `prerender.json` outside the repository (per unit table entry: the step, its strength, the picture's and the
variant's key hashes; the option-B sites and per hard-light set-up its pictures' and their assets' key hashes, the
narrow blur sites, by unit file hash and offset) and returns the layouts with the tables, the facts for timeline.json,
the failures and the option-B sites. The variants' pixels are rendered by the operator (`ir.prerender.variant`) where
the pictures are encoded (`psp.derived`, as the baked masks' are)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from .. import common
from ..common import JsonObject, JsonValue

if TYPE_CHECKING:
    from ..bgi.lower import Game
    from ..ir import model as ir
    from ..ir.layout import UnitLayout
    from ..ir.prerender import Event
    from ..ir.replay import Frozen
    from ..ir.target import TargetFacts
    from ..ir.timeline import Pacing, Timeline

PRERENDER_FORMAT = "utsusemi-prerender/1"


def run(
    game: Game, layouts: Mapping[str, UnitLayout], out: Path, clocked: tuple[Pacing, TargetFacts]
) -> tuple[dict[str, UnitLayout], JsonObject, list[str], frozenset[tuple[str, int]]]:
    """Pass 8's diffusion and hard light (see the module text; `clocked` the minimum-reading pacing and the target):
    the layouts with the units' variant tables, the facts, the failures and the diffusion sites that take option B
    (unit, source offset)."""
    from ..gen import formats as gf
    from ..ir import prerender, replay
    from ..ir import timeline as tl
    from .timeline import seen_reads

    units = {n: ul.unit for n, ul in layouts.items()}
    tracks = {
        k: (t.props, tuple((x.x, x.y, x.scale, x.angle) for x in t.keyframes))
        for lw in game.units.values()
        for k, t in lw.tracks.items()
    }
    watch = prerender.Watch({n: u.body for n, u in units.items()}, tracks)
    replay.explore(units, game.roots, game.menus, watch)
    strengths = {n: lw.diffusions for n, lw in game.units.items() if lw.diffusions}
    least, target = clocked
    stepping = {d.unit for d, k in watch.shown if any(x == d and j != k for x, j in watch.shown)}
    clock = tl.Timeline(units, least, game.menus, seen=seen_reads(game, layouts))
    blocks = target.tiles().blocks(*prerender.CANVAS_SIZE)
    entries = game.reach.entries if game.reach is not None else {}
    fitted = prerender.fit(watch, _events(units, clock, _callers(units, stepping), entries), blocks * gf.META_BLOCK)
    watch.warp = fitted.warp
    narrow = prerender.blurs(units)
    bad = prerender.failures(watch, units, strengths)
    bad += [
        f"prerender: the diffusion of unit {units[d.unit].file_hash:016x} site {d.src:#x} steps its strength and no "
        "session at the minimum reading time runs it: whether option A fits there is not measured (render.md "
        "section 8.1)"
        for d in fitted.unmet
    ]
    tables, bad2 = prerender.tables(watch, units, strengths)
    with_tables = prerender.warped({n: replace(u, variants=tables.get(n, ())) for n, u in units.items()}, fitted.warp)
    with_tables = prerender.hard_lit(with_tables)
    bad += bad2 + prerender.missing(watch, with_tables, strengths)  # the tables checked as the IR holds them
    doc = prerender.facts(watch, with_tables, strengths, narrow, fitted, blocks)
    rows: list[JsonValue] = [
        [_h(n), v.step, strengths[n][v.step], _h(v.asset.identity), _h(v.variant.identity)]
        for n, t in sorted(tables.items())
        for v in t
    ]
    hard: list[JsonValue] = [
        [_h(s.unit), f"{s.src:#x}", [[_h(p), _h(prerender.hard_light_key(p))] for p in sorted(pics)]]
        for s, pics in sorted(watch.hard.items())
    ]
    blurs: list[JsonValue] = [[_h(u), f"{src:#x}", level] for u, src, level in narrow]
    warp: list[JsonValue] = [[_h(d.unit), f"{d.src:#x}"] for d in sorted(fitted.warp)]
    with (out / "prerender.json").open("w", encoding="utf-8") as f:
        common.json_dump(
            {
                "format": PRERENDER_FORMAT,
                "facts": doc,
                "variants": rows,
                "warp": warp,
                "hard_light": hard,
                "narrow_blurs": blurs,
            },
            f,
        )
    new = {n: replace(ul, unit=with_tables[n]) if ul.unit is not with_tables[n] else ul for n, ul in layouts.items()}
    return new, doc, bad, frozenset((d.unit, d.src) for d in fitted.warp)


def _callers(units: Mapping[str, ir.Unit], targets: set[str]) -> list[str]:
    """The units from which one of `targets` is run (themselves included, and every unit that calls one, directly or
    through others): a path to a diffusion may depend on the state its caller brings."""
    from ..ir import model as ir

    callees = {
        n: {o["unit"].name for o in u.ops() if o.name == "CALL" and isinstance(o["unit"], ir.UnitRef)}
        for n, u in units.items()
    }
    out = set(targets)
    while grown := {n for n, cs in callees.items() if n not in out and cs & out}:
        out |= grown
    return sorted(out)


def _events(
    units: Mapping[str, ir.Unit],
    clock: Timeline,
    names: Sequence[str],
    entries: Mapping[str, frozenset[Frozen]],
) -> list[list[Event]]:
    """The diffusion events (`ir.prerender.Event`) of every session of each unit of `names` (those that hold or run a
    stepping diffusion), run as its own session at the minimum reading time from each state the whole-game replay
    enters it with (`entries`, `ir.replay.Reach.entries`: a flag or a caller's state may decide which path reaches a
    site) with choosers that together take every option of every choice (`ir.timeline.Covering`)."""
    from ..ir import model as ir
    from ..ir import prerender
    from ..ir import timeline as tl

    out: list[list[Event]] = []
    cover = tl.Covering()
    for name, state in (
        (n, x) for n in tl.callees_first({n: units[n] for n in names}) for x in sorted(entries.get(n) or {()}, key=repr)
    ):
        for chooser in cover.choosers():
            events: list[Event] = []
            last: tuple[str, int] | None = None
            for st in clock.run(name, chooser, saved={x: v for x, v in state if v is not None}):
                if (st.unit, st.index) == last:
                    continue
                last = (st.unit, st.index)
                it = units[st.unit].body[st.index]
                o = it.commit if isinstance(it, ir.Batch) else it
                if not isinstance(o, ir.Op):
                    continue
                if o.name == "DIFFUSE" and isinstance(step := o["step"], int):
                    events.append((st.us, prerender.Site(st.unit, -1 if o.src is None else o.src), step))
                elif o.name == "DIFFUSE_OFF" or (
                    o.name in prerender.TRANSITIONS and isinstance(below := o["clear_below"], int) and below
                ):
                    events.append((st.us, None, 0))
            out.append(events)
    return out


def _h(text: str) -> str:
    return f"{common.fnv1a64(text.encode('ascii')):016x}"
