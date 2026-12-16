# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Pass 9 over a lowered game (`utsusemi lower --traces`, in `cli.timeline` after pass 8 and before the planning run,
so the clock, the mixer, T-TRACE and the skip check run on the units with their `PRELOAD`s): the working set on every
path of the whole-game replay (`ir.residency.Pins`, no clock: a motion's span held until a wait; its largest, and the
sites above the pool that no session of the plan runs, which fail) and the preload plan on the minimum-reading
timeline of every unit (`ir.preload`: sessions whose choosers together take every option of every choice,
`ir.timeline.Covering`, ruling W4-R18 item 5, then the remainder's sessions from the replay's entry states, ruling
W4-R19; what an item pins with what a layer's running motions still pass on that clock, W4-R19's per-frame span; the
placements with each item's call frames, the session's start load, the releases, INV-MEM-3 and INV-IO-1
at every item; the working set on those sessions, the largest and the pool's margin; what the sessions leave
uncovered, counted), the clip `PRELOAD`s left out where the clip region has no room for them on the planning run
(`_room`, ruling W4-R16 S3), the `PRELOAD`s inserted; what an op reads besides pictures and clips is a use the plan
preloads too, so no op stalls on a read (rulings LR-34, LR-45): the header of a stream a voice's or a sound effect's
play reads its length from and a movie's header (play's head slots), the keyframe track of an `OBJ_TRACK` and the
definition of a `MENU` unless play holds it already (its small slots); the uses no load serves counted by what they read
(each a read at its op); play's head and small slots checked at every item (ruling LR-35: the headers pinned, the tracks
and menus pinned and held, `_Smalls`); each session's `CALL`s with their lead-ins and its loader's events, the unit
blocks' plan (`ir.blocks`: placed and priced once the back end gives the blocks' sizes); and pass 6's sizing
(`sizing`: whether a picture's variant fits the pool, for its crop chain). The sizes: each picture's frame from the
inventory of the copy the port shows it from (the profile's hints table), a converter-made picture's through its kind
(a flipbook holds its patterns, a frame sequence its frames, a hard-light asset its two terms, the other kinds their
source picture's frame), at its stored scales (pass 6). The zoom-through
revisit (ruling W4-R7): the pictures stored at native resolution only for a zoom-through's turn, what they cost on the
card and in the working set. Writes `preload.json` outside the repository (hashes and numbers) and returns the layouts
with the inserted ops, the facts for timeline.json, the failures and the pictures pinned or preloading where INV-MEM-3
fails (pass 6's crop chain feedback, ruling W4-R19)."""

from __future__ import annotations

import tomllib
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING

from .. import common
from ..common import JsonObject
from .preload_facts import coverage, facts, rows, violation, working_set
from .preload_facts import name_hash as _h

if TYPE_CHECKING:
    from ..bgi.lower import Game
    from ..bgi.resolve import Entry, Resolver
    from ..ir import model as ir
    from ..ir.blocks import Blocks
    from ..ir.clock import Step
    from ..ir.layout import UnitLayout
    from ..ir.preload import Held, Miss, Placement, Plan, Point
    from ..ir.replay import Var
    from ..ir.residency import Frame, Pins, State
    from ..ir.route import Route
    from ..ir.scale import Stored
    from ..ir.span import Clock
    from ..ir.target import TargetFacts
    from ..ir.timeline import Chooser, Pacing, Timeline
    from .scale import Sizing

PRELOAD_FORMAT = "utsusemi-preload/1"
BYTECODE = common.REPO_ROOT / "spec" / "bytecode.toml"
MODULES = common.REPO_ROOT / "spec" / "modules.toml"
FRAMES = "frames"  # a frame sequence's derived key's kind (`bgi.lower_commands`)
FLIPBOOK = "flipbook"
HARD_LIGHT = "hard-light"  # a hard-light picture's derived key's kind (`ir.prerender.HARD_LIGHT`)


@dataclass(frozen=True)
class Frames:
    """Each picture asset's frame (`ir.residency.Frame`), looked up on demand: a source picture's from the inventory of
    the copy the port shows it from, a converter-made picture's through its kind (see the module text)."""

    jp: Resolver
    en: Resolver
    sources: Mapping[str, str]
    bakes: Mapping[str, tuple[str, str]]

    def _entry(self, key: str) -> Entry | None:
        from ..bgi import hints

        e = self.jp.by_key.get(key)
        if e is not None and self.sources.get(hints.key_hash(key)) == "en":
            other = next((self.en.by_name.get((g.lower(), e.name.lower())) for g in e.groups), None)
            return other or e
        return e

    def get(self, identity: str) -> Frame | None:
        from ..bgi import hints
        from ..bgi.assets import KEY
        from ..ir.residency import Frame

        if KEY.fullmatch(identity):
            e = self._entry(identity)
            return Frame(e.width, e.height) if e is not None and e.width and e.height else None
        if identity in self.bakes:  # a baked masked sprite keeps its picture's frame (ruling W4-R13)
            return self.get(self.bakes[identity][0])
        kind, params, _ = identity.split(":", 2)
        sources = hints.source_keys(identity)
        src = self.get(sources[0]) if sources else None
        if src is None:
            return None
        if kind == FLIPBOOK:
            n = int(params.split(",", 1)[0])
            return Frame(-(-src.width // n), src.height, n)
        if kind == FRAMES:
            e = self.jp.by_key.get(sources[0])
            return Frame(src.width, src.height, max(1, e.frames if e is not None else 1))
        if kind == HARD_LIGHT:  # its two terms (render.md section 2, ruling LR-2)
            return Frame(src.width, src.height, 2 * src.count)
        return src


def frames_of(game: Game, resolvers: tuple[Resolver, Resolver]) -> Frames:
    """Each picture asset's frame (see the module text)."""
    from ..bgi import profile
    from .review import _sources

    bakes = {k: (p.identity, m.identity) for lw in game.units.values() for k, (p, m) in lw.bakes.items()}
    return Frames(resolvers[0], resolvers[1], _sources(profile.PROFILE_DIR), bakes)


def sizing(game: Game, resolvers: tuple[Resolver, Resolver], target: TargetFacts) -> Sizing:
    """Pass 6's sizing of a picture's variants (`cli.scale.run`): whether one at a scale fits the pool (a picture this
    pass cannot size is left to pass 9, which fails on it), a picture's frame and the screen's size."""
    from ..ir import preload, residency

    frames = frames_of(game, resolvers)
    sizes = residency.Sizes(frames, {}, target.tiles())

    def fits(picture: str, scale: Fraction) -> bool:
        try:
            return sizes.blocks(picture, scale) <= preload.POOL
        except residency.ResidencyError:
            return True

    def frame(picture: str) -> tuple[int, int]:
        f = frames.get(picture)
        if f is None:
            raise residency.ResidencyError(f"picture {_h(picture)} has no frame to size")
        return f.width, f.height

    return fits, frame, target.screen()


def min_reading(pacing: Pacing, resolver: Resolver) -> Pacing:
    """The minimum-reading pacing (resources.md section 6): each message clicked through after its typing (no auto
    delay, the voice cut by the click), every other wait honoured."""
    voices = {e.key for e in resolver.by_key.values() if e.category == "voice"}
    return replace(
        pacing,
        delay_per_byte_ms=Fraction(0),
        auto_table={k: Fraction(0) for k in pacing.auto_table},
        lengths={k: v for k, v in pacing.lengths.items() if k not in voices} | dict.fromkeys(voices, Fraction(0)),
    )


def run(
    game: Game,
    layouts: Mapping[str, UnitLayout],
    resolvers: tuple[Resolver, Resolver],
    tables: tuple[Mapping[str, Stored], Mapping[str, Stored], Mapping[str, Route], frozenset[tuple[str, int]]],
    out: Path,
    clocked: tuple[TargetFacts, Pacing, Pacing],
) -> tuple[dict[str, UnitLayout], JsonObject, list[str], frozenset[str], Blocks]:
    """Pass 9 (see the module text); `tables` the stored scales, those without the zoom-through's turn, the sounds'
    routes (a clip's bytes) and the diffusion sites that take option B (pass 8), `clocked` the target, the planning
    pacing (the mixer's: the clip region's room) and the minimum-reading pacing. Also returns the pictures pinned or
    preloading where INV-MEM-3 fails (pass 6's crop chain feedback, ruling W4-R19) and the unit blocks' plan
    (`ir.blocks`: each session's CALLs with their lead-ins and its loader's events, placed once the back end gives the
    blocks' sizes)."""
    from ..ir import blocks, preload, replay, residency
    from .framing import _moved

    units = {n: ul.unit for n, ul in layouts.items()}
    bodies, tracks, variants = scene_tables(game, units)
    frames = frames_of(game, resolvers)
    stored, plain, routes, warp = tables
    target, planning, pacing = clocked
    tiles = target.tiles()
    sizes = [residency.Sizes(frames, stored, tiles), residency.Sizes(frames, plain, tiles)]
    bad: list[str] = []
    try:
        pins = residency.Pins(bodies, tracks, variants, sizes, limit=preload.POOL, warp=warp, uses=set())
        replay.explore(units, game.roots, game.menus, pins)
        clips = {a: r.clip_bytes * r.channels for a, r in routes.items() if r.path == "clip"}
        heads = dict.fromkeys((a for a, r in routes.items() if r.path in ("stream", "movie")), preload.HEAD_BYTES)
        smalls = dict.fromkeys(_smalls(units), preload.SMALL_BYTES)
        timed = residency.Pins(bodies, tracks, variants, sizes[:1], warp=warp, clock=_clock(game, pacing))
        replayed = frozenset(pins.uses or ())
        played = _Played(clips, heads, pacing.tracks, {k: p for k, (p, _) in tracks.items()}, smalls)
        plan, sessions, starts, remainder = _plan(units, (game, layouts), timed, pacing, (played, replayed))
        placed = preload.at_command_starts(plan.placements.values(), units)
        placed, released, no_room = _room(units, (game, layouts), placed, planning, routes)
    except (residency.ResidencyError, preload.PreloadError) as e:
        return dict(layouts), {}, [f"preload: {e}"], frozenset(), blocks.Blocks()
    on_clock = working_set(sessions, units)
    bad += [
        f"preload: unit {_h(u)} site {src:#x}: the working set takes {n} blocks on a path no session at the minimum "
        f"reading time runs, above the pool's {preload.POOL} (INV-MEM-3)"
        for (u, src), n in sorted(pins.over.items())
        if (u, src) not in on_clock.ran
    ]
    at = preload.at_items([*placed, *released])
    checked = preload.Checked()
    slots = dict.fromkeys(heads, preload.HEAD) | dict.fromkeys(smalls, preload.SMALL)
    logs: list[
        tuple[tuple[object, ...], ...]
    ] = []  # each session's loader events, the unit blocks' price (`ir.blocks`)
    for points, start in zip(sessions, starts, strict=True):
        log: list[tuple[object, ...]] = []
        preload.check(points, at, checked, {m.asset: m.blocks for m in start}, slots, log)
        logs.append(tuple(log))
    bad += [
        f"preload: unit {_h(p.unit)} item {p.index}: clip {_h(p.asset)} ({p.nbytes} bytes) finds no room in the clip "
        f"region at its PRELOAD: its plays are short uses (ruling W4-R16 S3)"
        for p in no_room[:50]
    ]
    bad += [violation(v) for v in checked.violations[:50]]
    if len(checked.violations) > 50:
        bad.append(f"preload: {len(checked.violations) - 50} more violations")
    bad += [
        f"preload: unit {_h(m.unit)} item {m.index}: asset {_h(m.asset)} ({m.nbytes} bytes) is short of its deadline "
        f"by {m.short_us // 1000} ms (INV-IO-1)"
        for m in plan.short[:50]
    ]
    rewritten, moved = preload.insert(units, at)
    passes, ends = blocks.passes(sessions, plan.blocks)
    unit_blocks = blocks.Blocks(tuple(plan.blocks), tuple(logs), moved, passes, ends)
    used = sum(1 for u in rewritten.values() for o in u.ops() if o.name == "PRELOAD")
    use_min = {o["name"]: int(o["use_min"]) for o in tomllib.loads(BYTECODE.read_text(encoding="utf-8"))["op"]}
    if used < use_min["PRELOAD"]:  # the pass is its producer (decision D7 of wave 3: checked where it lands)
        bad.append(f"preload: PRELOAD used {used} times, below its use_min")
    kinds = Counter(_kind(p.asset, clips, routes, smalls) for p in placed)
    unserved = Counter(_kind(v.asset, clips, routes, smalls) for v in checked.violations if v.late_us < 0)
    counts = (used, kinds, unserved)
    doc = facts((pins, on_clock), (plan, starts, no_room, released), checked, (stored, plain), sizes, counts)
    doc["coverage"] = {**coverage(pins, plan, sessions), **remainder}
    doc["unit_blocks"] = unit_blocks.walked()
    with (out / "preload.json").open("w", encoding="utf-8") as f:
        common.json_dump({"format": PRELOAD_FORMAT, "facts": doc, "preloads": rows([*placed, *released])}, f)
    crowded = frozenset(x for a in checked.crowded if (x := residency.picture_of(a, stored)) is not None)
    out_layouts = {n: _moved(ul, rewritten[n], moved.get(n)) for n, ul in layouts.items()}
    return out_layouts, doc, bad, crowded, unit_blocks


def scene_tables(
    game: Game, units: Mapping[str, ir.Unit]
) -> tuple[
    dict[str, tuple[ir.Item, ...]],
    dict[str, tuple[int, tuple[tuple[int, int, int, int], ...]]],
    dict[str, dict[tuple[str, int], str]],
]:
    """What the working set's scene model (`ir.residency.Pins`) reads: the units' bodies, each track asset's properties
    and keyframes (x, y, scale, angle), each unit's diffusion variant table ((picture, step) -> variant key)."""
    tracks = {
        k: (t.props, tuple((x.x, x.y, x.scale, x.angle) for x in t.keyframes))
        for lw in game.units.values()
        for k, t in lw.tracks.items()
    }
    variants = {
        n: {(v.asset.identity, v.step): v.variant.identity for v in u.variants} for n, u in units.items() if u.variants
    }
    return {n: u.body for n, u in units.items()}, tracks, variants


def _clock(game: Game, pacing: Pacing) -> Clock:
    """What a session's clock follows a motion by (`ir.span.Clock`): each track's keyframe times and loop keyframe,
    the pacing's curves."""
    from ..bgi import motion
    from ..ir import span

    times = {
        k: (tuple(x.time_ms for x in t.keyframes), t.loop if t.style & motion.LOOP else None)
        for lw in game.units.values()
        for k, t in lw.tracks.items()
    }
    return span.Clock(times, pacing.factor)


ROOM_ROUNDS = 4  # the planning runs that leave out the clip PRELOADs without room, until none is left


def _room(
    units: Mapping[str, ir.Unit],
    lowered: tuple[Game, Mapping[str, UnitLayout]],
    placed: Sequence[Placement],
    planning: Pacing,
    routes: Mapping[str, Route],
) -> tuple[list[Placement], list[Placement], list[Placement]]:
    """The placements with the clip `PRELOAD`s that find no room in the clip region moved to where it has room again
    before their plays, or left out where it has none (ruling W4-R16 S3: placed only where the region has room; ruling
    LR-154: room-aware), the releases, and those left out (their plays are short uses): the units with the placements
    run on the planning clock through the mixer (`room`: a load without room listed, not failed, and the later op of
    its unit where it finds room, `Mixer.room_at`), each round moving or leaving out what it found, until a round finds
    none (the next round's allocations follow from the last one's). A moved `PRELOAD`'s deadline is its own less the
    planning clock's time between the two items, no more than the least reading's (the minimum reading is the faster);
    one left with no time is left out."""

    from ..ir import model, preload
    from ..ir import timeline as tl
    from ..ir.mixer import Mixer
    from . import route
    from .framing import _moved
    from .timeline import seen_reads

    game, layouts = lowered
    keep = list(placed)
    dropped: list[Placement] = []
    for _ in range(ROOM_ROUNDS):
        released = preload.releases(keep, units)
        rewritten, moved = preload.insert(units, preload.at_items([*keep, *released]))
        seen = seen_reads(game, {n: _moved(ul, rewritten[n], moved.get(n)) for n, ul in layouts.items()})
        clock = tl.Timeline(rewritten, planning, game.menus, seen=seen)
        mixer = Mixer(routes, planning.lengths, room=True)
        cover = tl.Covering()  # the plan's sessions (`_plan`)
        for name in tl.callees_first(rewritten):
            for chooser in cover.choosers():
                mixer.session()
                for st in clock.run(name, chooser):
                    route.feed(mixer, rewritten, st)
        mixer.close()

        gone: dict[tuple[str, int, str], tuple[int, int] | None] = {}
        for unit, i in mixer.no_room:
            o = rewritten[unit].body[i]
            assert isinstance(o, model.Op) and isinstance(o["asset"], model.AssetRef)
            a = o["asset"].identity
            room = mixer.room_at.get((unit, i, a))
            gone[(unit, _original(moved, unit, i), a)] = (
                None if room is None else (_original(moved, unit, room[0]), room[1])
            )
        if not gone:
            return keep, released, dropped
        later, left = moved_by_room(keep, gone)
        dropped += left
        keep = preload.at_command_starts(later, units)
    return keep, preload.releases(keep, units), dropped


def _original(moved: Mapping[str, Sequence[int]], unit: str, i: int) -> int:
    """The index in the unit's own body of item `i` of its body with the `PRELOAD`s inserted (`preload.insert`)."""
    from bisect import bisect_right

    return bisect_right(moved[unit], i) - 1 if unit in moved else i


def moved_by_room(
    placed: Sequence[Placement], gone: Mapping[tuple[str, int, str], tuple[int, int] | None]
) -> tuple[list[Placement], list[Placement]]:
    """The placements with each clip `PRELOAD` the planning run found without room (`gone`: by unit, index and asset,
    the item of its unit where its load found room and the planning clock's time to it, us; None: none) moved there,
    its deadline less that time, and those left out (no room before their plays, or no time left; ruling LR-154)."""
    later: list[Placement] = []
    left: list[Placement] = []
    for p in placed:
        key = (p.unit, p.index, p.asset)
        if key not in gone:
            later.append(p)
            continue
        to = gone[key]
        ms = p.deadline_ms - to[1] // 1000 if to is not None else 0
        if to is None or ms <= 0:
            left.append(p)
        else:
            later.append(replace(p, index=to[0], deadline_ms=ms))
    return later, left


def _kind(asset: str, clips: Mapping[str, int], routes: Mapping[str, Route], smalls: Mapping[str, int]) -> str:
    """What a use of `asset` reads, as the facts count it: a clip, a stream's or a movie's header, a small asset (a
    keyframe track, a menu definition) or a picture."""
    r = routes.get(asset)
    if asset in clips:
        return "clip"
    if r is not None and r.path in ("stream", "movie"):
        return f"{r.path}_header"
    return "small" if asset in smalls else "picture"


@dataclass(frozen=True)
class _Played:
    """What a session's items read besides pictures: each clip's bytes (a SAS clip's buffer), each stream's and each
    movie's header bytes (a voice's or a sound effect's play on a stream and a movie read its length there), each
    track's length (ms; None: it loops) and properties, each small asset's read (a keyframe track's, a menu
    definition's: at most its slot)."""

    clips: Mapping[str, int]
    heads: Mapping[str, int]
    tracks: Mapping[str, int | None]
    props: Mapping[str, int] = MappingProxyType({})
    smalls: Mapping[str, int] = MappingProxyType({})


def _smalls(units: Mapping[str, ir.Unit]) -> set[str]:
    """The small assets the units name (play's small slots): keyframe tracks and menu definitions."""
    from ..ir import model as ir

    out: set[str] = set()
    for u in units.values():
        for o in u.ops():
            a = o["track"] if o.name == "OBJ_TRACK" else o["menu"] if o.name == "MENU" else None
            if isinstance(a, ir.AssetRef):
                out.add(a.identity)
    return out


def _plan(
    units: Mapping[str, ir.Unit],
    lowered: tuple[Game, Mapping[str, UnitLayout]],
    pins: Pins,
    pacing: Pacing,
    played: tuple[_Played, frozenset[tuple[str, int, str]]],
) -> tuple[Plan, list[list[Point]], list[list[Miss]], JsonObject]:
    """Every unit's sessions on the minimum-reading clock, callees first (choosers that together take every option of
    every choice: `ir.timeline.Covering`, the options none takes in `Plan.uncovered`), item by item with what it pins
    (what a layer's running motions still pass on the clock), the clips and headers it plays and the small assets it
    holds (`played`) and its call frames, planned; per session its start load. Then the remainder (ruling W4-R19): of
    the whole-game replay's uses (`played`'s second) those at items no session runs (a path a flag decides: the uses at
    items a session runs lack the scene another path or caller brings, which no entry state gives), each unit holding
    one, a `CALL` or any other item of the replay no session runs (a path a flag decides with no use of its own may hold
    the load of a use beyond it), and each unit calling it, run again from every state the replay enters it with
    (`ir.replay.Reach.entries`), a session kept where it plans an uncovered use or where the plan so far leaves a use on
    its path without its load (INV-IO-1 on its path from its own start load: a load another path holds for the same use
    does not serve it, ruling LR-109); its counts (units, sessions run and kept, those kept for an unserved use, the
    time they took)."""
    import time

    from ..ir import blocks, model, preload
    from ..ir import timeline as tl
    from .timeline import seen_reads

    game, layouts = lowered
    sounds, replayed = played
    clock = tl.Timeline(units, pacing, game.menus, seen=seen_reads(game, layouts))
    plan = preload.Plan(blocks.Leads(units), _arena_estimate())
    sessions: list[list[Point]] = []
    starts: list[list[Miss]] = []
    cover = tl.Covering()
    at: dict[tuple[str, int], list[Placement]] = {}  # the plan's placements by item, again after each kept session

    def keep(points: list[Point]) -> None:
        before = len(plan.starts)
        plan.session(points)
        sessions.append(points)
        starts.append(plan.starts[before:])
        at.clear()

    def unserved(points: list[Point]) -> bool:
        if not at:
            at.update(preload.at_items(plan.placements.values()))
        out = preload.Checked()
        preload.check(points, at, out, preload.start_load(points))
        return any(v.rule == "INV-IO-1" for v in out.violations)

    for name in tl.callees_first(units):
        for chooser in cover.choosers():
            keep(_session(units, (clock, pins, sounds), name, chooser))
    plan.uncovered += cover.uncovered()
    t0 = time.monotonic()
    ran_items = {(pt.unit, pt.index) for points in sessions for pt in points}
    left = {x for x in set(replayed) - _planned(sessions) if x[:2] not in ran_items}
    entries = game.reach.entries if game.reach is not None else {}
    # the CALLs the replay reaches that no session runs: their callees' blocks need a session's timing too (`ir.blocks`)
    reached = game.reach.reached if game.reach is not None else {}
    calls = {(n, k) for n, items in reached.items() if n in units for k in items if _is_call(units[n].body[k])}
    calls_left = calls - {(pt.unit, pt.index) for points in sessions for pt in points if pt.enters}
    items_left = {
        (n, k)
        for n, items in reached.items()
        if n in units
        for k in items
        if not isinstance(it := units[n].body[k], model.Label)
        and not (isinstance(it, model.Op) and it.name in tl.DEFERRED_FLOW)
    } - ran_items
    callers: dict[str, set[str]] = {}
    for n, u in units.items():
        for o in u.ops():
            if o.name == "CALL" and isinstance(o["unit"], model.UnitRef):
                callers.setdefault(o["unit"].name, set()).add(n)
    holding = {u for u, _, _ in left} | {u for u, _ in calls_left} | {u for u, _ in items_left}
    names = holding | {c for u in holding for c in callers.get(u, ())}
    ran = kept = for_load = 0
    for name in (n for n in tl.callees_first(units) if n in names):
        for state in sorted(entries.get(name, ()), key=repr):
            if not state:
                continue  # the empty state's sessions ran above
            saved = {x: v for x, v in state if v is not None}
            for chooser in cover.choosers():
                ran += 1
                points = _session(units, (clock, pins, sounds), name, chooser, saved)
                got = _planned([points]) & left
                got_calls = {(pt.unit, pt.index) for pt in points if pt.enters} & calls_left
                if got or got_calls or unserved(points):
                    kept += 1
                    for_load += 0 if got or got_calls else 1
                    left -= got
                    calls_left -= got_calls
                    keep(points)
    doc: JsonObject = {
        "remainder_units": len(holding),
        "remainder_sessions_run": ran,
        "remainder_sessions_kept": kept,
        "remainder_sessions_kept_for_a_load": for_load,
        "calls_no_session_runs": len(calls_left),
        "remainder_seconds": round(time.monotonic() - t0, 1),
    }
    return plan, sessions, starts, doc


def _session(
    units: Mapping[str, ir.Unit],
    run: tuple[Timeline, Pins, _Played],
    name: str,
    chooser: Chooser,
    saved: Mapping[Var, int] | None = None,
) -> list[Point]:
    """One session from unit `name` with `chooser` and the system save `saved`: its items with what each pins, the
    clips and headers it plays, the small assets it holds and its call frames (`_plan`)."""
    from ..ir.residency import State

    clock, pins, played = run
    points: list[Point] = []
    state = pins.start()
    assert isinstance(state, State)
    last: Mapping[str, int] = {}
    frames = _Frames(name)
    smalls = _Smalls(played.tracks, played.props)
    cur: tuple[str, int, int, str] | None = None
    held: Held | None = None  # the item's last wait on earlier changes (`ir.preload.Point.held`)
    until: int | None = None  # the end of the transition the item starts (`_transition_end`)
    for st in clock.run(name, chooser, saved=saved):
        if cur is not None and (st.unit, st.index) == cur[:2]:
            held = st.held or held
            until = _transition_end(st, until)
            continue
        if cur is not None:
            used = _played(units, cur, played, smalls.held(cur[2]))
            state, last = _point(pins, (state, last), (cur, held, until), points, (used, frames, smalls))
        cur, held, until = (st.unit, st.index, st.us, st.op), st.held, _transition_end(st, None)
    if cur is not None:
        used = _played(units, cur, played, smalls.held(cur[2]))
        _point(pins, (state, last), (cur, held, until), points, (used, frames, smalls))
    return points


def _transition_end(st: Step, until: int | None) -> int | None:
    """The end of the transition a step starts (us; `until` for a step that starts none): its own change's natural end
    on the clock (after its frees and lead: `presents.Request`, its one not staged), or its wait's end where it has no
    time (an end no later than the change's, which the step waits for)."""
    from ..ir.presents import ENDLESS
    from ..ir.timeline import TRANSITIONS

    if st.op not in TRANSITIONS:
        return until
    ends = [r.natural for r in st.levels if not r.staged and r.natural != ENDLESS]
    return max([st.us_end, *ends])


def _is_call(it: ir.Item) -> bool:
    from ..ir import model as ir

    return isinstance(it, ir.Op) and it.name == "CALL"


def _planned(sessions: Sequence[Sequence[Point]]) -> set[tuple[str, int, str]]:
    """The picture uses the sessions plan: (unit, body index, asset) where an item's pins gain the asset (over the
    pins at its start, `ir.preload.Point.base`)."""
    out: set[tuple[str, int, str]] = set()
    for points in sessions:
        prev: Mapping[str, int] = {}
        for pt in points:
            out.update((pt.unit, pt.index, a) for a in pt.pins.keys() - pt.base(prev).keys())
            prev = pt.pins
    return out


def use_min(op: str) -> int:
    """The least uses of op `op` the real data must make (spec/bytecode.toml `use_min`)."""
    return {o["name"]: int(o["use_min"]) for o in tomllib.loads(BYTECODE.read_text(encoding="utf-8"))["op"]}[op]


def vm_param(name: str) -> int:
    """The VM's parameter `name` (spec/modules.toml `runtime.vm.params`), which the converter's unit-block plan works to
    (`ir.blocks`)."""
    doc = tomllib.loads(MODULES.read_text(encoding="utf-8"))
    return int(doc["runtime"]["vm"]["params"][name])


def _arena_estimate() -> int:
    """The script arena's size before a game's floor is known (`runtime.vm.params.arena_estimate_bytes`): no unit block
    is larger, so a `CALL`'s walk past its lead-in stops where a block of these bytes fits (`ir.blocks`)."""
    return vm_param("arena_estimate_bytes")


class _Frames:
    """The call frames of a session's items as it runs them (`ir.preload.Point`): a `CALL` enters a new frame at the
    next item, a `RET` (or running off a body's end into its caller's unit) leaves one."""

    def __init__(self, root: str) -> None:
        self.units = [root]
        self.ids = [0]
        self.calls: list[int] = []
        self.next = 1
        self.call: int | None = None
        self.now: tuple[tuple[int, ...], tuple[int, ...]] = ((0,), ())

    def at(self, unit: str, index: int, op: str) -> tuple[tuple[int, ...], tuple[int, ...]]:
        """The frames body item `index` of `unit` (op `op`) runs in."""
        changed = False
        if self.call is not None:
            self.units.append(unit)
            self.ids.append(self.next)
            self.calls.append(self.call)
            self.next, self.call, changed = self.next + 1, None, True
        while len(self.units) > 1 and self.units[-1] != unit:
            self._leave()
            changed = True
        if changed:
            self.now = (tuple(self.ids), tuple(self.calls))
        got = self.now
        if op == "CALL":
            self.call = index
        elif op == "RET" and len(self.units) > 1:
            self._leave()
            self.now = (tuple(self.ids), tuple(self.calls))
        return got

    def _leave(self) -> None:
        self.units.pop()
        self.ids.pop()
        self.calls.pop()


def _played(
    units: Mapping[str, ir.Unit], cur: tuple[str, int, int, str], played: _Played, held: frozenset[str] = frozenset()
) -> Mapping[str, int]:
    """What the body item reads at its op, with its bytes (each a use the plan preloads, so no op stalls on a read:
    ruling LR-45): the clip a `VOICE_PLAY`, `SE_PLAY` or `MUS_PLAY` of a sound on a SAS clip plays; the header a
    `VOICE_PLAY` or `SE_PLAY` of a sound on a stream or a `MOVIE` reads its length from (a music stream's play reads
    none); the keyframe track an `OBJ_TRACK` runs or the menu definition a `MENU` shows, unless play holds it already
    (`held`: a small slot the scene still uses keeps it)."""
    from ..ir import model as ir
    from ..ir import preload

    it = units[cur[0]].body[cur[1]]
    if not isinstance(it, ir.Op):
        return preload.NO_CLIPS
    if it.name in ("OBJ_TRACK", "MENU"):
        s = it["track" if it.name == "OBJ_TRACK" else "menu"]
        if isinstance(s, ir.AssetRef) and s.identity in played.smalls and s.identity not in held:
            return {s.identity: played.smalls[s.identity]}
        return preload.NO_CLIPS
    if it.name not in ("VOICE_PLAY", "SE_PLAY", "MUS_PLAY", "MOVIE"):
        return preload.NO_CLIPS
    a = it["asset"]
    if not isinstance(a, ir.AssetRef):
        return preload.NO_CLIPS
    if a.identity in played.clips:
        return {a.identity: played.clips[a.identity]}
    if it.name != "MUS_PLAY" and a.identity in played.heads:
        return {a.identity: played.heads[a.identity]}
    return preload.NO_CLIPS


class _Smalls:
    """The small assets play holds along a session (see the module text), as the scene runs its objects' effects: per
    object the keyframe tracks it runs, each until its end (a looping one: until an op ends it), until an op of the
    object that drives one of its properties ends it (`OBJ_SET` all of them, `OBJ_TWEEN` and `OBJ_TRACK` theirs,
    `OBJ_REMOVE` the opacity at once and the rest at its fade's end, which frees the object; a staged op: not before its
    commit), or a full-screen transition frees the object (its sort key below the transition's `clear_below`); a staged
    `OBJ_TRACK` from its op (it holds its slot in the batch); a `MENU`'s definition while the menu waits."""

    def __init__(self, lengths: Mapping[str, int | None], props: Mapping[str, int]) -> None:
        self.lengths = lengths
        self.props = props  # each track's properties (tween_props)
        self.running: dict[int, dict[str, tuple[int | None, int]]] = {}  # object -> track -> (its end us, props)
        self.keys: dict[int, int] = {}  # each object's sort key, as its last OBJ_SET gave it

    def _end(self, k: int, props: int, at: int | None = None) -> None:
        tracks = self.running.get(k, {})
        for a, (e, q) in list(tracks.items()):
            if q & props:
                if at is None:
                    del tracks[a]
                else:
                    tracks[a] = (at if e is None else min(e, at), q)

    def held(self, t: int) -> frozenset[str]:
        """The keyframe tracks held at `t` (us), before the body item started then runs (those ended by then gone)."""
        for tracks in self.running.values():
            for a in [a for a, (end, _) in tracks.items() if end is not None and end <= t]:
                del tracks[a]
        return frozenset(a for tracks in self.running.values() for a in tracks)

    def at(self, it: ir.Item, t: int) -> frozenset[str]:
        """The small assets held once body item `it`, started at `t` (us), has run."""
        from ..gen import ops as g
        from ..ir import model as ir
        from ..ir.batch import staged
        from ..ir.residency import TRANSITIONS

        every = int(g.TweenProps.X | g.TweenProps.Y | g.TweenProps.SCALE | g.TweenProps.ANGLE | g.TweenProps.OPACITY)
        self.held(t)
        menu: frozenset[str] = frozenset()
        if isinstance(it, ir.Batch) and it.commit.name in TRANSITIONS and isinstance(it.commit["clear_below"], int):
            below = it.commit["clear_below"]
            for gone in [k for k, key in self.keys.items() if key < below]:
                self.running.pop(gone, None)
        elif isinstance(it, ir.Op):
            k = it["obj"] if it.name.startswith("OBJ_") else None
            now = not staged(it)
            if it.name == "OBJ_TRACK" and isinstance(k, int) and isinstance(it["track"], ir.AssetRef):
                a = it["track"].identity
                n, q = self.lengths.get(a), self.props.get(a, every)
                if now:
                    self._end(k, q)
                self.running.setdefault(k, {})[a] = (None if n is None else t + n * 1000, q)
            elif it.name == "OBJ_SET" and isinstance(k, int):
                if isinstance(it["key"], int):
                    self.keys[k] = it["key"]
                if now:
                    self.running.pop(k, None)
            elif it.name == "OBJ_TWEEN" and isinstance(k, int) and now and isinstance(it["props"], int):
                self._end(k, it["props"])
            elif it.name == "OBJ_REMOVE" and isinstance(k, int) and now and isinstance(it["fade"], int):
                self._end(k, int(g.TweenProps.OPACITY))
                self._end(k, every, t + it["fade"] * 1000)
            elif it.name == "MENU" and isinstance(it["menu"], ir.AssetRef):
                menu = frozenset({it["menu"].identity})
        return frozenset(a for tracks in self.running.values() for a in tracks) | menu


def _point(
    pins: Pins,
    held: tuple[State, Mapping[str, int]],
    item: tuple[tuple[str, int, int, str], Held | None, int | None],
    points: list[Point],
    played: tuple[Mapping[str, int], _Frames, _Smalls],
) -> tuple[State, Mapping[str, int]]:
    """The item (unit, index, its start, its op; its last wait on earlier changes; the end of the transition it
    starts) run: its point, with the pins once it has run (at a commit the scene before the batch's too), the pins at
    its start where the clock ended something before it (`Point.before`), what it reads at its op (`_played`), its call
    frames, the small assets held, its wait and whether it is paced, and the new state with its pins."""
    from ..ir import model, preload

    cur, wait, until = item
    state, last = held
    at = pins.at(state, cur[2])  # what ended before the item started: the frames from there on draw none of it
    before = None
    if at is not state and (pinned := pins.pinned(at, 0)) != last:
        before = pinned
    new, turn, union = pins.advance(at, cur[0], cur[1], cur[2], until)  # a motion's span settles at its end (W4-R18)
    if new is not state or union or turn != 1:
        got = pins.pinned(new, 0, turn)
        if union:
            got = pins.pinned(at, 0) | got
        last = got if got != last else last
    stack, calls = played[1].at(cur[0], cur[1], cur[3])
    frame = preload.starts_command(pins.bodies[cur[0]], cur[1])
    it = pins.bodies[cur[0]][cur[1]]
    smalls = played[2].at(it, cur[2])
    ops = list(it.ops()) if isinstance(it, model.Batch) else [it] if isinstance(it, model.Op) else []
    paced = any(o.spec.waits == "player" or o.name == "VOICE_WAIT" for o in ops)  # the minimum reading cuts a voice
    callee = it["unit"] if isinstance(it, model.Op) and it.name == "CALL" else None
    enters = callee.name if isinstance(callee, model.UnitRef) else ""  # a CALL uses its callee's block (`ir.blocks`)
    point = preload.Point(
        cur[0], cur[1], cur[2], last, played[0], stack, calls, frame, smalls, wait, paced, enters, before
    )
    points.append(point)
    return new, last
