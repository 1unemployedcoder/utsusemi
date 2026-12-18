# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Pass 4 (`ir.replay`, `ir.timeline`) over a lowered and laid-out game, run by `utsusemi lower --align --traces`:
what the whole-game replay reached and settled (each site that waited for it, the window styles), every unit on
the clock in auto mode with the planning pacing (the displayed text's bytes, the delay per byte of the player's
default auto setting, which the reference's auto traces confirm), the assets in use per class (their most at
once, per unit), and the skip traces' pacing (R-29).
Writes `timeline.json` (counts, no game text) outside the repository; a site still waiting, an op the replay does
not reach (the lowering emits no dead converter-made op, ruling W3-R13), or a unit or message met in two window
styles fails (a site still waiting fails pass 1 itself)."""

from __future__ import annotations

import itertools
from bisect import bisect_left
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from .. import common
from ..common import JsonObject, JsonValue

if TYPE_CHECKING:
    from ..bgi.lower import Game
    from ..bgi.resolve import Resolver
    from ..bgi.traceinputs import RainDues, Resumes, SeqAnchors, ShakeTicks
    from ..ir import model as ir
    from ..ir.blocks import Blocks
    from ..ir.clock import Glyphs
    from ..ir.layout import UnitLayout
    from ..ir.mixer import Mixer
    from ..ir.placement import Placements
    from ..ir.plan import Plan
    from ..ir.replay import Menu, Reach
    from ..ir.route import Route
    from ..ir.scale import Stored
    from ..ir.target import TargetFacts
    from ..ir.timeline import Chooser, Pacing, Step, Timeline
    from ..ir.xfade import Loader
    from .cost import Frames

    # the stored scales (with the hard-light assets), the routes, render's costliest frames' display lists per unit,
    # pass 9's unit-block plan
    Tables = tuple[dict[str, Stored], dict[str, Route] | None, Frames, Blocks]
    from .xfade import Foreseen

CLASSES = ("pictures", "bgm", "ambience", "group8", "se", "voice", "text")


class Flagged(Protocol):
    """A glyph record as the layout and the back end hold it: its flags (formats.toml [text.glyph])."""

    @property
    def flags(self) -> int: ...


class Paged(Protocol):
    """A laid-out page as the layout and the back end hold it: its id and its glyph records."""

    @property
    def id(self) -> str: ...

    @property
    def glyphs(self) -> Sequence[Flagged]: ...


def replay_facts(game: Game) -> tuple[JsonObject, list[str]]:
    """The replay's facts and its failures (W3-R1 d, W3-R2; converter.md section 3 pass 4)."""
    reach = game.reach
    assert reach is not None
    units = {n: lw.unit for n, lw in game.units.items()}
    unreached = list(reach.unreached(units))
    source = [(n, o) for n, _, o in unreached if o.src is not None]
    unsettled = game.unsettled()
    two_entry = sorted(n for n, s in reach.entry_styles.items() if len(s) > 1)
    two_msg = sorted(k for k, s in reach.msg_styles.items() if len(s) > 1)
    decided: Counter[str] = Counter(p.what for lw in game.units.values() for p in lw.awaiting)
    doc: JsonObject = {
        "roots": len(game.roots),
        "system_saves": reach.saves,
        "unit_walks": reach.walks,
        "units_entered": len(reach.entry_styles),
        "unreached_source_ops": len(source),
        "unreached_converter_ops": dict(Counter(o.name for _, _, o in unreached if o.src is None)),
        "awaiting_after_replay": dict(sorted(decided.items())),
        "unsettled": [_site(n, p.src, p.what) for n, p in unsettled],
        "units_in_two_styles": len(two_entry),
        "msgs_in_two_styles": len(two_msg),
        "msgs": len(reach.msg_styles),
    }
    calls_doc, calls_bad = call_facts(units, reach)
    doc["calls"] = calls_doc
    bad = [f"timeline: unit {hashed(n)} site {o.src:#x}: {o.name} no path reaches" for n, o in source]
    bad += [
        f"timeline: unit {hashed(n)} body item {k}: a converter-made {o.name} no path reaches"
        for n, k, o in unreached
        if o.src is None
    ]
    bad += [f"timeline: unit {hashed(n)} is entered in two window styles" for n in two_entry]
    bad += [f"timeline: unit {hashed(u)} site {src:#x}: a message met in two window styles" for u, src in two_msg]
    return doc, bad + calls_bad


def call_facts(units: Mapping[str, ir.Unit], reach: Reach) -> tuple[JsonObject, list[str]]:
    """The calls' modes (ADR-0018: push, tail, terminal; `ir.calls`) and the deepest call stack over every path the
    replay walks, which fails above `limits.call_depth` (ruling LR-64; the deferrals and the arena are the back end's,
    which knows the code and the blocks)."""
    from ..gen import ops as g
    from ..ir import calls

    modes = calls.modes(units.values())
    count = Counter(g.CallMode(m).name.lower() for m in modes.values())
    doc: JsonObject = {k: count.get(k, 0) for k in ("push", "tail", "terminal")}
    if reach.calls is None:
        return doc, []
    m = calls.measure(reach.calls, modes)
    doc["deepest"] = m.deepest
    bad = [f"timeline: {x}" for x in calls.limits(calls.Measure(m.deepest, 0, 0, m.unbounded))]
    return doc, bad


def hashed(name: str) -> str:
    return f"{common.fnv1a64(name.encode()):016x}"


def _site(name: str, src: int, what: str) -> JsonValue:
    return {"file_hash": hashed(name), "src": f"{src:#x}", "what": what}


def track_lengths(game: Game) -> dict[str, int | None]:
    """Each track asset's length in ms (its last keyframe), None for a looping one (style bit 0)."""
    from ..bgi import motion

    out: dict[str, int | None] = {}
    for lw in game.units.values():
        for k, t in lw.tracks.items():
            out[k] = None if t.style & motion.LOOP else (t.keyframes[-1].time_ms if t.keyframes else 0)
    return out


FLIPBOOK = "flipbook"  # the derived key's kind of an animated sprite's patterns (`bgi.lower_objects._flipbook`)


def flipbook_intervals(game: Game) -> dict[str, int]:
    """Each flipbook asset's interval between its patterns in ms, from its derived key (`<kind>:<count>,<interval>:
    <source>`, formats.toml `[key.asset]`; ruling W3-R34)."""
    from ..ir import model as ir

    out: dict[str, int] = {}
    for lw in game.units.values():
        for o in unit_ops(lw.unit):
            a = o["asset"] if o.name == "OBJ_SET" else None
            if isinstance(a, ir.AssetRef) and a.identity.startswith(FLIPBOOK + ":"):
                out[a.identity] = int(a.identity.split(":")[1].split(",")[1])
    return out


def sequence_rates(game: Game, resolver: Resolver) -> dict[str, int]:
    """Each BG_SEQ's frame sequence's rate in frames per second by its asset identity (the derived `frames` key of its
    BF_Movie source, whose header gives the rate, the inventory's `fps`; ruling W3-R59)."""
    from ..bgi import resolve
    from ..ir import model as ir

    rates = resolve.rates(resolver)
    out: dict[str, int] = {}
    for lw in game.units.values():
        for o in unit_ops(lw.unit):
            a = o["asset"] if o.name == "BG_SEQ" else None
            if isinstance(a, ir.AssetRef) and (src := a.identity.split(":", 2)[-1]) in rates:
                out[a.identity] = rates[src]
    return out


def planning_pacing(game: Game, resolver: Resolver, layouts: Mapping[str, UnitLayout] | None = None) -> Pacing:
    """The planning pacing: the sounds' and movies' lengths, the player's default auto setting and typing speed (the
    original's own defaults, spec), the header's speed and auto tables, the tracks' lengths, the flipbooks'
    intervals, given the `layouts` the typing nodes of each page (`page_nodes`) and the curves'
    eased factors (`bgi.curves.factor`)."""
    from ..bgi import curves, resolve
    from ..bgi.profiles.subahibi import procedures
    from ..gen import params
    from ..ir import timeline as tl

    return tl.Pacing(
        resolve.lengths(resolver),
        procedures.auto_ms_per_byte(params.RUNTIME_PLAY_PARAMS_AUTO_WAIT_DEFAULT),
        track_lengths(game),
        speeds=procedures.speed_table(),
        text_speed=params.RUNTIME_PLAY_PARAMS_TEXT_SPEED_DEFAULT,
        auto_table={w: procedures.auto_ms_per_byte(w) for w in range(procedures.AUTO_WAIT_SETTINGS)},
        flipbooks=flipbook_intervals(game),
        sequences=sequence_rates(game, resolver),
        nodes=page_nodes(layouts) if layouts is not None else None,
        factor=curves.factor,
    )


def page_nodes(layouts: Mapping[str, UnitLayout]) -> dict[str, tuple[int, ...]]:
    """Per page id of the layouts, the typing nodes before each glyph index as sums (`nodes_of`)."""
    return nodes_of(page for ul in layouts.values() for page in ul.pages)


def nodes_of(pages: Iterable[Paged]) -> dict[str, tuple[int, ...]]:
    """Per page id, the typing nodes before each glyph index as sums (`Pacing.nodes`): each glyph record but a ruby
    one (formats.toml [text.glyph] flags bit 0: it types with its base glyph, no reveal delay; ruling LR-17), and the
    spaces typed before it (flags bits 1-7; the original types every space inside a line, ruling W3-R48)."""
    from ..ir import linebreak

    out: dict[str, tuple[int, ...]] = {}
    for page in pages:
        counts = [
            (not gl.flags & linebreak.FLAG_RUBY) + (gl.flags >> linebreak.SPACES_SHIFT & linebreak.SPACES_MAX)
            for gl in page.glyphs
        ]
        out[page.id] = tuple(itertools.accumulate(counts, initial=0))
    return out


def run(
    game: Game,
    layouts: Mapping[str, UnitLayout],
    resolvers: tuple[Resolver, Resolver],
    data_jp: Path,
    out: Path,
    copy: Path,
    target: TargetFacts,
    inputs: tuple[Path, Loader, Path | None],
) -> tuple[JsonObject, list[str], Plan]:
    """Pass 4 (see the module text), with pass 5 (`cli.framing`: the shots and their cameras) run on the replay's paths
    first, so the clock and its oracle checks run on the units with their cameras, then pass 8's masks (`cli.masks`:
    the moving masked sprites composed, `OBJ_MASK`) and cross-fade classes (`cli.xfade`: the pairs and their partner
    groups), pass 6 (`cli.scale`: the stored scales, one lattice per partner group) on those units, pass 8's pair
    tables at the stored scales and its diffusion variants and hard-light set-ups (`cli.prerender`), pass 9 and pass
    10 (`passes_5_10`), and pass 7 (`cli.route`: the routes, the mixer on the planning run and on a skip-mode run)
    on the clock, the staged batch on every path (`batch_check`) and the package plan (`cli.plan`, ruling LR-7 item
    1): the document, the failures and the plan; the placement check's misfits to `out/placements.json`
    (`placements`), the shots to `out/shots.json`, the masked sprites to `out/masks.json`, the pair tables to
    `out/xfade.json`, the variants to `out/prerender.json`, the stored scales to `out/scale.json`, the routes to
    `out/route.json`; `resolvers` the JP and the EN copy's, `copy` the JP copy's folder (the seen flags the
    reference's traces start with, `bgi.database`), `inputs` the channel measurements of the copy's sounds
    (`cli.route`), the decoded pictures the port shows by source key (`cli.xfade`) and a hardware run's GE times by
    site (`cli.cost`, ruling LR-193; None: none)."""
    from ..bgi import database, tracecheck
    from ..bgi.profiles.subahibi import pacing as skip_profile
    from ..bgi.profiles.subahibi import procedures
    from ..gen import params
    from ..ir.mixer import Mixer
    from ..ir.threads import SAVED
    from . import plan, route, traces

    resolver = resolvers[0]
    doc, bad = replay_facts(game)
    channels, pictures, times = inputs
    layouts, passes, bad5, (stored, routes, lists, blocks) = passes_5_10(
        game, layouts, resolvers, out, target, (channels, pictures), measured=times
    )
    doc.update(passes)
    bad += bad5
    # the planning pacing: the player's default auto setting (the original's own default, spec), cross-checked
    # with the delay per byte the reference's auto traces show
    k = procedures.auto_ms_per_byte(params.RUNTIME_PLAY_PARAMS_AUTO_WAIT_DEFAULT)
    traced, rests, measured = tracecheck.delay_per_byte(tracecheck.trace_files(data_jp, "auto"))
    if traced != k:
        bad.append(f"timeline: the auto traces' delay per byte {traced} ms is not the default setting's {k} ms")
    pacing = planning_pacing(game, resolver, layouts)
    units = {n: ul.unit for n, ul in layouts.items()}
    normal = Mixer(routes, pacing.lengths) if routes is not None else None
    planned = planning_run(units, pacing, game.menus, seen_reads(game, layouts), None, normal)
    clock, most, (steps, handoffs, longest), differ = planned
    bad += [
        f"timeline: unit {hashed(n)} executes other ops on the PSP's vblank than on the oracle's grid" for n in differ
    ]
    doc["clock"] = {
        "pacing": "planning: the displayed text's auto bytes; typing does not hold the advance (as in the auto traces)",
        "auto_wait_default": params.RUNTIME_PLAY_PARAMS_AUTO_WAIT_DEFAULT,
        "delay_per_byte_ms": str(k),
        "traces_delay_per_byte_ms": str(traced),
        "delay_explains_msgs": rests,
        "delay_measured_msgs": measured,
        "units_run": len(layouts),
        "steps": steps,
        "longest_unit": {"file_hash": hashed(longest[1]), "ms": longest[0] // 1000},
        "most_at_once": dict(most),
        "endless_waits": len(clock.endless_waits),
        "unknown_lengths": len(clock.unknown_lengths),
        "seen_handoffs": handoffs,  # the scenario loop's hand-offs where a seen flag read differs (W3-R31)
        # the display-rate adaptation (W3-R22) on the whole game: the units whose run on the oracle's grid executes
        # other ops than on the PSP's vblank (ruling W3-R43 m1)
        "display_rate_units_differ": len(differ),
        # per state of the original's own threads, the resumable ops that start with it, which a save taken in their
        # wait carries (formats.toml save `scene` and `position`, rulings W3-R43 M2, W3-R47; `threads.SAVED`), and the
        # ones whose step presents at their start, the save's step-present bit (ruling W3-R55 M6)
        "resumable_state": {k: clock.resumable[k] for k in SAVED},
    }
    # the seen flags the reference's traces start with: the copy's database's (W3-R31)
    start = database.seen_at_start(copy, {n: (f.size, f.units) for n, f in game.flows.items()})
    doc["seen_at_start"] = len(start)
    skip = tracecheck.skip_pacing(tracecheck.trace_files(data_jp, "skip"))
    frames = skip["skip_frames_per_page"]
    if frames is None:  # no skip trace: the skip check has nothing to compare, the plan takes the profile's pacing
        bad.append(f"skip pacing: {data_jp} holds no skip trace (the timeline's skip check runs on the reference's)")
        frames = skip_profile.SKIP_FRAMES_PER_PAGE
    assert isinstance(frames, int)
    run_doc, bad2 = traces.skip_check(game, layouts, pacing, data_jp, frames, start)
    doc["skip"] = {**skip, "run": run_doc}
    bad += bad2
    if routes is not None and normal is not None:
        skipped = Mixer(routes, pacing.lengths, skip=True)
        route.skip_run(units, pacing, game.menus, seen_reads(game, layouts), frames, skipped)
        doc["route"], bad2 = route.finish(out, routes, normal, skipped)
        bad += bad2
    doc["trace"], bad2 = traces.trace_check(game, layouts, pacing, data_jp, start)
    bad += bad2
    package_plan, bad2 = plan.build(game, layouts, resolver, (stored, routes or {}, lists, blocks), frames)
    doc["plan"] = plan.facts(package_plan)
    return doc, bad + bad2, package_plan


def passes_5_10(
    game: Game,
    layouts: Mapping[str, UnitLayout],
    resolvers: tuple[Resolver, Resolver],
    out: Path,
    target: TargetFacts,
    inputs: tuple[Path, Loader],
    measured: Path | None = None,
) -> tuple[dict[str, UnitLayout], JsonObject, list[str], Tables]:
    """Passes 5-10 on the replay's paths, as `lower` and `convert` run them: pass 5 (`cli.framing`: the shots and
    their cameras), pass 8's masks (`cli.masks`: the moving masked sprites composed, `OBJ_MASK`) and cross-fade classes
    (`cli.xfade`: the pairs and their partner groups), then `memory_passes` (passes 6, 8's tables, 7's routes, 9 with
    its feedback round, 10), then the staged batch on every path (`batch_check`), the choices' option pictures placed by
    ui's rule (`cli.placement.choice_places`: their places moved together into the screen, a choice that does not fit
    it failing) and pass 4's placement check on its planning run (`placement_check`, here so that the package run makes
    every check the acceptance run makes of it: ruling LR-309): the layouts as the runtime runs them, the passes' facts,
    the failures, the stored scales (with the hard-light assets), the routes and render's costliest frames' display
    lists (`cli.cost`) and pass 9's unit-block plan (`ir.blocks`); `inputs` the copy's channel measurements and the
    decoded pictures the port shows by source key; `measured` a hardware run's GE times by site (pass 10, ruling
    LR-193); the placement check's misfits to `out/placements.json`."""
    from ..bgi.profiles.subahibi import interface
    from . import framing, masks, xfade
    from .placement import choice_places

    resolver = resolvers[0]
    channels, pictures = inputs
    doc: JsonObject = {}
    layouts, doc["framing"], bad = framing.run(game, layouts, resolver, target, out)
    layouts, doc["masks"], bad2 = masks.run(game, layouts, resolver, out)
    foreseen, bad3 = xfade.gather(game, layouts, pictures)
    got, memory, bad4, tables = memory_passes(game, layouts, resolvers, out, (target, foreseen, channels), measured)
    doc.update(memory)
    doc["batch"], bad5 = batch_check(game, got)
    got, doc["choices"], bad6 = choice_places(got, resolvers, interface.CROPPED_CHOICES[game.copy])
    doc["placements"], bad7 = placement_check(game, got, resolvers, out)
    return got, doc, bad + bad2 + bad3 + bad4 + bad5 + bad6 + bad7, tables


def memory_passes(
    game: Game,
    layouts: Mapping[str, UnitLayout],
    resolvers: tuple[Resolver, Resolver],
    out: Path,
    inputs: tuple[TargetFacts, Foreseen, Path],
    measured: Path | None = None,
) -> tuple[dict[str, UnitLayout], JsonObject, list[str], Tables]:
    """Pass 6 (`cli.scale`), pass 8's pair tables at the stored scales, its diffusion variants and hard-light set-ups
    (`cli.xfade`, `cli.prerender`), pass 7's routes and pass 9 (`cli.preload`), with pass 9's one feedback round to
    pass 6 (ruling W4-R19): the pictures pinned or preloading where INV-MEM-3 fails get a crop chain and the passes
    run once more on the layouts they started from; a second round that names pictures the first did not fails (the
    crop chain did not settle); then pass 10 (`cli.cost`) on the last round's units. The layouts with the passes'
    tables and ops, their facts (`scale`, `xfade`, `prerender`, `preload` with the feedback's counts, `cost`), the
    failures (the last round's and pass 10's), the stored scales (with the hard-light assets at their pictures'
    scales, ruling LR-2), the routes, render's costliest frames' display lists per unit (`cli.cost`) and the last
    round's unit-block plan (`ir.blocks`); `inputs` the target, pass 8's foreseen pairs and the copy's channel
    measurements."""
    from ..ir.prerender import hard_light_stored
    from . import cost, preload, prerender, route, scale, xfade

    target, foreseen, channels = inputs
    resolver = resolvers[0]
    sizing = preload.sizing(game, resolvers, target)
    planning = planning_pacing(game, resolver, layouts)  # passes 8 and 9 change no page
    least = preload.min_reading(planning, resolver)
    crop: frozenset[str] = frozenset()
    for rnd in (1, 2):
        doc: JsonObject = {}
        doc["scale"], bad, stored, drawn, plain = scale.run(game, layouts, out, foreseen.groups, sizing, crop)
        got, doc["xfade"], bad8 = xfade.finish(layouts, foreseen, (stored, drawn), out, target)
        bad += bad8
        got, doc["prerender"], bad8, warp = prerender.run(game, got, out, (least, target))
        bad += bad8
        lit = {n: ul.unit for n, ul in got.items()}  # a hard-light asset at its picture's scales (ruling LR-2)
        stored, plain = hard_light_stored(stored, lit), hard_light_stored(plain, lit)
        routes, bad7 = route.prepare(lit, resolver, channels)
        bad += bad7
        got, doc["preload"], bad9, crowded, blocks = preload.run(
            game, got, resolvers, (stored, plain, routes or {}, warp), out, (target, planning, least)
        )
        bad += bad9
        more = crowded - crop
        if rnd == 2 or not more:
            break
        crop |= more
    if rnd == 2 and more:
        bad.append(
            f"preload: the crop chain did not settle: INV-MEM-3 fails after the feedback round where {len(more)} "
            f"pictures pass 6 gave no crop chain are pinned (ruling W4-R19)"
        )
    if isinstance(doc["preload"], dict):
        doc["preload"]["feedback"] = {"rounds": rnd, "pictures": len(crop), "unsettled": len(more)}
    tables = (stored, warp, foreseen.alphas, foreseen.klasses)
    got, doc["cost"], bad10, lists = cost.run(game, got, resolvers, tables, out, target, least, measured)
    if isinstance(doc["cost"], dict):
        doc["cost"]["moved_to_x_order"] = xfade.moved_order(got, foreseen.klasses)
    return got, doc, bad + bad10, (stored, routes, lists, blocks)


def batch_check(game: Game, layouts: Mapping[str, UnitLayout]) -> tuple[JsonObject, list[str]]:
    """The staged batch on every path of the whole-game replay over the units as the runtime runs them (`ir.batch`,
    ruling LR-11): the most ops one holds, the runtime's limit, and an op that would join a full batch fails."""
    from ..ir import batch, replay

    units = {n: ul.unit for n, ul in layouts.items()}
    seen = batch.Batches({n: u.body for n, u in units.items()})
    replay.explore(units, game.roots, game.menus, seen)
    doc: JsonObject = {"limit": batch.LIMIT, "most": seen.most, "over": len(seen.over)}
    return doc, [
        f"batch: unit {hashed(u)} site {src:#x}: a staged op joins a batch that holds {batch.LIMIT} already, the "
        "runtime's table (spec/bytecode.toml [limits] staged_batch)"
        for u, src in sorted(seen.over)
    ]


def placement_check(
    game: Game, layouts: Mapping[str, UnitLayout], resolvers: tuple[Resolver, Resolver], out: Path
) -> tuple[JsonObject, list[str]]:
    """Pass 4's placement check (`cli.placement`) over the layouts as the runtime runs them, on a planning run of its
    own (`planning_run`, as `run` makes it for its other checks): its facts and failures, its misfits to
    `out/placements.json`."""
    from .placement import Placed

    check = Placed.of(game, layouts, *resolvers)
    units = {n: ul.unit for n, ul in layouts.items()}
    pacing = planning_pacing(game, resolvers[0], layouts)
    planning_run(units, pacing, game.menus, seen_reads(game, layouts), check.observer)
    return check.facts(out)


def planning_run(
    units: Mapping[str, ir.Unit],
    pacing: Pacing,
    menus: Mapping[str, Menu],
    seen: Mapping[str, Mapping[int, tuple[int, ...]]],
    observer: Placements | None = None,
    mixer: Mixer | None = None,
) -> tuple[Timeline, dict[str, int], tuple[int, int, tuple[int, str]], list[str]]:
    """The planning run: every unit on the clock in auto mode on the PSP's vblank with the planning pacing, the
    seen-flag reads `seen`, the placement check's `observer` and pass 7's `mixer` (`cli.route`) — its timeline, the
    most assets in use at once per class, its steps, its seen-flag hand-offs and its longest unit (us, name) — and,
    per unit, the same run on the oracle's grid, which must execute the identical ops (the display-rate adaptation,
    ruling W3-R22, on the whole game: ruling W3-R43 m1): the units whose two runs differ."""
    from ..gen import tests as gt
    from ..ir import timeline as tl
    from . import route

    clock = tl.Timeline(units, pacing, menus, placements=observer, seen=seen)
    grid = tl.Grid(Fraction(1_000_000, gt.CHECK_T_TRACE_REFERENCE_FPS))
    oracle = tl.Timeline(units, pacing, menus, grid=grid, seen=seen)
    most: dict[str, int] = dict.fromkeys(CLASSES, 0)
    steps = handoffs = 0
    longest = (0, "")
    differ: list[str] = []
    for name in sorted(units):
        last = 0
        clock.seen_handoffs = 0
        ops: list[tuple[str, int, str]] = []
        if mixer is not None:
            mixer.session()
        for st in clock.run(name, tl.cycling()):
            if mixer is not None:
                route.feed(mixer, units, st)
            steps += 1
            last = st.us_end
            ops.append((st.unit, st.index, st.op))
            for c in CLASSES:
                most[c] = max(most[c], len(getattr(st.assets, c)))
        longest = max(longest, (last, name))
        handoffs += clock.seen_handoffs
        if [(st.unit, st.index, st.op) for st in oracle.run(name, tl.cycling())] != ops:
            differ.append(name)
    if mixer is not None:
        mixer.close()
    return clock, most, (steps, handoffs, longest), differ


def unit_ops(u: ir.Unit) -> list[ir.Op]:
    from ..ir import model as ir

    return [
        o for it in u.body for o in (it.ops() if isinstance(it, ir.Batch) else [it] if isinstance(it, ir.Op) else [])
    ]


def waiting(o: ir.Op) -> bool:
    from ..gen import ops as g

    flags = o["flags"]
    return isinstance(flags, int) and bool(flags & g.MsgFlags.WAIT)


PLAYER_WAITS = ("CHOICE", "MENU", "WAIT_CLICK")  # the player's time: an interval they open is not the program's
STEPS_PER_EVENT = 40  # the steps of a scene's session run per traced command (ops per command stay far below it)


def jp_bytes(game: Game) -> dict[tuple[str, int], int]:
    """Each message's byte count as the original counts it for auto mode (its Japanese text in CP932: the oracle's
    pacing, script.md section 6), without a trailing continuation mark `&`, which the message procedure removes
    before it counts (a99abe5292620a89:332-339), and with the control byte it prefixes to a message that
    joins a backlog line opened by a bracket (`textsrc.line_firsts`, ruling W3-R15 (6)); a text CP932 cannot encode
    is left out."""
    from ..bgi import textsrc

    out: dict[tuple[str, int], int] = {}
    for name, lw in game.units.items():
        texts = {t.src: t.text for t in lw.texts if t.kind == "msg"}
        firsts = textsrc.line_firsts(lw.unit, lw.folded, texts)
        for src, text in texts.items():
            try:
                n = len(text.removesuffix("&").encode("cp932"))
            except UnicodeEncodeError:
                continue
            first = firsts.get(src)
            out[(name, src)] = n + (first is not None and texts.get(first, "").startswith(textsrc.INDENT_OPENERS))
    return out


def jp_glyphs(game: Game) -> dict[tuple[str, int], Glyphs]:
    """Each message's glyph nodes as the original types them (`ir.clock.Glyphs`, analysis note A-15 section 2.1): its
    Japanese text's characters, half- and full-width alike, without a trailing continuation mark `&` and without
    control codes such as line breaks, and the readings of the ruby dictionary's words in it: a 0x14b adds a word and
    its reading to the dictionary, and a waiting message that ends its line clears it at its end (the auto traces:
    every such message and no other, A-15 section 4), so a message reads the words added since the last such message
    before it in its unit (ruling W3-R46)."""
    from ..gen import ops as g

    out: dict[tuple[str, int], Glyphs] = {}
    for name, lw in game.units.items():
        texts = {t.src: t.text for t in lw.texts if t.kind == "msg"}
        clears = sorted(
            o.src or 0
            for o in unit_ops(lw.unit)
            if o.name == "MSG"
            and isinstance(f := o["flags"], int)
            and f & g.MsgFlags.WAIT
            and f & g.MsgFlags.LINE_END
            and not texts.get(o.src or 0, "").endswith("&")
        )
        words = sorted(
            (f.src, _typed(f.args[0]), _typed(f.args[1]))
            for f in lw.folded
            if f.token == 0x14B and len(f.args) > 1 and isinstance(f.args[0], str) and isinstance(f.args[1], str)
        )
        for src, text in texts.items():
            k = bisect_left(clears, src)
            since = clears[k - 1] if k else -1
            given = [(b, r) for at, b, r in words if since < at < src]
            out[(name, src)] = _nodes(_typed(text.removesuffix("&")), given)
    return out


def _typed(text: str) -> str:
    """The characters of a text the typing primitive makes glyphs of (no control codes)."""
    return "".join(ch for ch in text if ch >= " ")


def _nodes(text: str, words: list[tuple[str, str]]) -> Glyphs:
    """A text's glyph nodes with the readings of the dictionary's `words` (base, reading) where they occur, left to
    right, the first word added winning at a position."""
    from ..ir.clock import Glyphs

    rubies, k = [], 0
    while k < len(text):
        hit = next(((b, r) for b, r in words if b and r and text.startswith(b, k)), None)
        if hit is None:
            k += 1
            continue
        rubies.append((k, len(hit[0]), len(hit[1])))
        k += len(hit[0])
    return Glyphs(len(text), tuple(rubies))


def jp_pacing(game: Game, layouts: Mapping[str, UnitLayout], pacing: Pacing) -> Pacing:
    """The oracle's pacing (JP pacing, a host switch): the planning pacing with the original's message bytes, glyphs,
    page breaks and line ends (not the English pages' spaces)."""
    return replace(
        pacing,
        msg_bytes=jp_bytes(game),
        msg_glyphs=jp_glyphs(game),
        page_breaks=jp_page_breaks(game, layouts),
        line_ends=jp_line_ends(game),
        nodes=None,
    )


def jp_line_ends(game: Game) -> frozenset[tuple[str, int]]:
    """The messages that end their line in the original: the command's line-end argument, dropped by the message
    handler when the Japanese text ends in the continuation mark `&` (census a99abe5292620a89:332-339; its
    backlog push and an ADV page's clear hang on it, :246-268, :296; ruling W3-R32)."""
    from ..gen import ops as g

    out: set[tuple[str, int]] = set()
    for name, lw in game.units.items():
        texts = {t.src: t.text for t in lw.texts if t.kind == "msg"}
        for o in unit_ops(lw.unit):
            flags = o["flags"] if o.name == "MSG" else 0
            if isinstance(flags, int) and flags & g.MsgFlags.LINE_END and not texts.get(o.src or 0, "").endswith("&"):
                out.add((name, o.src or 0))
    return frozenset(out)


def jp_page_breaks(game: Game, layouts: Mapping[str, UnitLayout]) -> frozenset[tuple[str, int]]:
    """The original's page breaks (0x141, folded) by unit and site: each runs where its seen flag is read
    (`seen_reads`; the oracle's page breaks act where the script reaches them, census
    a99abe5292620a89:373-393)."""
    return frozenset(
        (name, f.src) for name, lw in game.units.items() if name in layouts for f in lw.folded if f.token == 0x141
    )


def seen_reads(game: Game, layouts: Mapping[str, UnitLayout]) -> dict[str, dict[int, tuple[int, ...]]]:
    """Per unit and laid-out body index, the sites of the original commands and command-less statements whose seen
    flags are read before that item (`Lowered.seen`, carried over by the layout: the timeline's seen state, ruling
    W3-R31)."""
    out: dict[str, dict[int, tuple[int, ...]]] = {}
    for name, lw in game.units.items():
        if name not in layouts:
            continue
        index = layouts[name].index
        at: dict[int, list[int]] = {}
        for src, k in lw.seen:
            at.setdefault(index[k], []).append(src)
        out[name] = {k: tuple(v) for k, v in at.items()}
    return out


def session(
    game: Game,
    layouts: Mapping[str, UnitLayout],
    pacing: Pacing,
    grid: object,
    scene: str,
    state: tuple[object, frozenset[tuple[str, int]], int, Mapping[tuple[int, int], int]],
    n: int,
    given: tuple[RainDues | None, ShakeTicks | None, int, Resumes | None, SeqAnchors | None] = (
        None,
        None,
        0,
        None,
        None,
    ),
) -> list[Step]:
    """A traced scene's session on `grid` with the trace's choices, seen flags, skip mode's frames per page (0: auto
    mode) and the variables its scene was entered with (`state`; `bgi.traceinputs.state`, ruling W3-R60: the game's
    branches read them) and, for the oracle, the trace's inputs (`given`): the reference's rain redraws (ruling W3-R40),
    its shakes' ticks (ruling W3-R45), its clock's origin (us: where the reference's engine clock stood at the session's
    start, ruling W3-R52), the frames its player's waits end at (the reference's resumes, ruling W3-R53) and its frame
    sequences, against which it checks its own (rulings W3-R59, W3-R62); the trace
    ends where its run stopped, so the session runs on past it only as far as the matching of its `n` commands can
    look."""
    from ..ir import timeline as tl

    choices, seen, skip, variables = state
    assert isinstance(grid, tl.Grid) and isinstance(choices, list)
    units = {name: ul.unit for name, ul in layouts.items()}
    paced = replace(pacing, rain_dues=given[0], shake_ticks=given[1], resumes=given[3], seq_anchors=given[4])
    clock = tl.Timeline(units, paced, game.menus, game.met_shown, grid, skip, seen=seen_reads(game, layouts))
    steps = clock.run(scene, trace_chooser(choices), saved=variables, seen=seen, origin=given[2])
    return list(itertools.islice(steps, STEPS_PER_EVENT * n + STEPS_PER_EVENT))


def trace_chooser(choices: list[dict[str, object]]) -> Chooser:
    """A chooser that gives each choice site the options a trace chose there, in order (the trace's summary), then
    the planning chooser's."""
    from ..ir import timeline as tl

    chosen: dict[tuple[str, int], list[int]] = {}
    for c in choices:
        chosen.setdefault((str(c["file"]).lower(), int(str(c["off"]), 16)), []).append(int(str(c["chosen"])))
    after = tl.cycling()

    def choose(unit: str, o: ir.Op, offered: list[int]) -> int:
        got = chosen.get((unit, o.src or 0))
        return got.pop(0) if got else after(unit, o, offered)

    return choose


def write(out: Path, doc: JsonObject) -> None:
    with (out / "timeline.json").open("w", encoding="utf-8") as f:
        common.json_dump(doc, f)
