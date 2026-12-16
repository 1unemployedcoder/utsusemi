# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Pass 9's report (`cli.preload`): the working set on the plan's sessions (`working_set`), the failure line of a
check's violation (`violation`), timeline.json's `preload` facts (`facts`, `coverage`) and preload.json's rows
(`rows`), every site and asset by the FNV-1a 64 of its name (`name_hash`)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .. import common
from ..common import JsonObject, JsonValue

if TYPE_CHECKING:
    from ..ir import model as ir
    from ..ir.preload import Checked, Miss, Placement, Plan, Point, Violation
    from ..ir.residency import Pins, Sizes
    from ..ir.scale import Stored


def name_hash(name: str) -> str:
    """The FNV-1a 64 of a site's unit or an asset's key, as the report prints it."""
    return f"{common.fnv1a64(name.encode()):016x}"


_h = name_hash


def violation(v: Violation) -> str:
    from ..ir import preload

    if v.rule == "INV-MEM-3":
        return (
            f"preload: unit {_h(v.unit)} item {v.index}: {v.blocks} blocks pinned and preloading, above the pool's "
            f"(INV-MEM-3)"
        )
    if v.rule in ("head_slots", "small_slots"):
        what = "headers pinned" if v.rule == "head_slots" else "small slots taken (tracks and menus pinned or held)"
        return f"preload: unit {_h(v.unit)} item {v.index}: {v.blocks} {what}, above play's {v.rule} (ruling LR-35)"
    if v.late_us == preload.UNLOADED:
        return f"preload: unit {_h(v.unit)} item {v.index}: asset {_h(v.asset)} used with no load (INV-IO-1)"
    return f"preload: unit {_h(v.unit)} item {v.index}: asset {_h(v.asset)} read {v.late_us // 1000} ms late (INV-IO-1)"


@dataclass(frozen=True)
class Clocked:
    """The working set on the plan's sessions (a motion's span settled at its end on the clock): the most blocks the
    pins of one item take, their assets and site (unit, source offset), the sites whose pins alone exceed the pool,
    and every site the sessions run."""

    blocks: int
    assets: int
    site: tuple[str, int]
    over: frozenset[tuple[str, int]]
    ran: frozenset[tuple[str, int]]


def working_set(sessions: Sequence[Sequence[Point]], units: Mapping[str, ir.Unit]) -> Clocked:
    """The working set on the plan's sessions (`Clocked`): the whole-game replay has no clock, so it holds a motion's
    span until a wait; where a session runs a site, its clock settles the span at the motion's end (ruling W4-R18 item
    3), and INV-MEM-3 is the plan's check there."""
    from ..ir import model, preload

    best: tuple[int, int, tuple[str, int]] = (0, 0, ("", -1))
    over: set[tuple[str, int]] = set()
    ran: set[tuple[str, int]] = set()
    for points in sessions:
        prev: Mapping[str, int] | None = None
        total = 0
        for pt in points:
            it = units[pt.unit].body[pt.index]
            o = it.commit if isinstance(it, model.Batch) else it
            site = (pt.unit, -1 if not isinstance(o, model.Op) or o.src is None else o.src)
            ran.add(site)
            if pt.pins is not prev:
                total, prev = sum(pt.pins.values()), pt.pins
            if total > best[0]:
                best = (total, len(pt.pins), site)
            if total > preload.POOL:
                over.add(site)
    return Clocked(best[0], best[1], best[2], frozenset(over), frozenset(ran))


def facts(
    measured: tuple[Pins, Clocked],
    planned: tuple[Plan, Sequence[Sequence[Miss]], Sequence[Placement], Sequence[Placement]],
    checked: Checked,
    tables: tuple[Mapping[str, Stored], Mapping[str, Stored]],
    sizes: Sequence[Sizes],
    counts: tuple[int, Mapping[str, int], Mapping[str, int]],
) -> JsonObject:
    """timeline.json's `preload`: the working set on the plan's sessions and the pool's margin, the replay's bound
    (every path, a motion's span held until a wait) and its sites above the pool no session runs, the plan (its start
    loads per session, the clip loads left out for want of room, the releases; `counts`: the `PRELOAD`s inserted and
    those by what they load: a picture, a clip, a stream's or a movie's header, a small asset) and its checks with
    play's slots (`counts`' last: the uses no load served by what they read, each a read at its op: INV-IO-1, ruling
    LR-45), the zoom-through revisit's counts."""
    from ..ir import preload
    from ..ir.scale import NATIVE

    used, kinds, unserved = counts
    pins, clocked = measured
    plan, starts, no_room, released = planned
    main, alt = sizes
    stored, plain = tables
    peak, peak_alt = pins.peaks
    turn = sorted(p for p, t in stored.items() if t.scale == NATIVE and p in plain and plain[p].scale != t.scale)
    loads = [(sum(m.blocks for m in ms), sum(m.nbytes for m in ms)) for ms in starts]
    late = [v for v in checked.violations if v.rule == "INV-IO-1"]
    return {
        "pool_blocks": preload.POOL,
        "working_set": {
            "largest_blocks": clocked.blocks,
            "largest_assets": clocked.assets,
            "largest_site": {"file_hash": _h(clocked.site[0]), "src": f"{clocked.site[1]:#x}"},
            "margin_blocks": preload.POOL - clocked.blocks,
            "over_pool_sites": len(clocked.over),
            "replay_largest_blocks": peak.blocks,
            "replay_largest_site": {"file_hash": _h(peak.site[0]), "src": f"{peak.site[1]:#x}"},
            "replay_over_pool_sites": len(pins.over),
            "replay_over_pool_sites_no_session_runs": sum(1 for x in pins.over if x not in clocked.ran),
            "unsized_pictures": len(main.unsized),
            "cropped_pictures": sum(1 for t in stored.values() if t.regions),
        },
        "plan": {
            "uses": plan.uses,
            "clip_uses": plan.clip_uses,
            "preloads": used,
            "header_preloads": kinds.get("stream_header", 0),
            "preloads_by_kind": dict(sorted(kinds.items())),
            "op_time_reads": dict(sorted(unserved.items())),
            "releases": len(released),
            "kept": sum(1 for p in plan.placements.values() if p.kept),
            "start_loads": len(plan.starts),
            "start_load_most_blocks": max((b for b, _ in loads), default=0),
            "start_load_most_bytes": max((n for _, n in loads), default=0),
            "clip_preloads_without_room": len(no_room),
            "short": len(plan.short),
            "reads": checked.reads,
            "unused": checked.unused,
            "released_unused": checked.released,
            "most_blocks": checked.most,
            "inv_mem_3_violations": sum(1 for v in checked.violations if v.rule == "INV-MEM-3"),
            "inv_io_1_violations": len(late),
            "inv_io_1_unloaded": sum(1 for v in late if v.late_us == preload.UNLOADED),
            "most_headers_pinned": checked.most_heads,
            "head_slots": preload.HEAD_SLOTS,
            "most_small_slots_taken": checked.most_smalls,
            "small_slots": preload.SMALL_SLOTS,
            "slot_violations": sum(1 for v in checked.violations if v.rule in ("head_slots", "small_slots")),
        },
        "zoom_through": {
            "native_only_for_the_turn": len(turn),
            "card_blocks": sum(main.card(p) for p in turn),  # the blocks their variants take on the card, 8888
            "card_blocks_without_the_turn": sum(alt.card(p) for p in turn),
            "largest_working_set_without_the_turn": peak_alt.blocks,
        },
    }


def coverage(pins: Pins, plan: Plan, sessions: Sequence[Sequence[Point]]) -> JsonObject:
    """What the plan's sessions leave uncovered (ruling W4-R18 item 5): the choice options no session takes, and the
    uses the whole-game replay meets that no session plans - at items no session runs (a path a flag or an earlier
    choice decides) and at items a session runs whose asset no session uses there (the scene another path or caller
    brings, or a motion's span the replay cannot settle by time) - with their units."""
    replayed = pins.uses or set()
    ran: set[tuple[str, int]] = set()
    planned: set[tuple[str, int, str]] = set()
    for points in sessions:
        prev: Mapping[str, int] = {}
        for pt in points:
            ran.add((pt.unit, pt.index))
            planned.update((pt.unit, pt.index, a) for a in pt.pins.keys() - pt.base(prev).keys())
            prev = pt.pins
    off = [u for u in replayed if u[:2] not in ran]
    other = [u for u in replayed - planned if u[:2] in ran]
    return {
        "choice_options_untaken": len(plan.uncovered),
        "choice_sites_untaken": len({site for site, _ in plan.uncovered}),
        "replay_uses": len(replayed),
        "uses_at_items_no_session_runs": len(off),
        "units_with_them": len({u for u, _, _ in off}),
        "uses_no_session_plans_at_items_run": len(other),
        "units_with_those": len({u for u, _, _ in other}),
    }


def rows(placed: Sequence[Placement]) -> list[JsonValue]:
    return [
        [_h(p.unit), p.index, _h(p.asset), p.deadline_ms, p.blocks, p.nbytes, p.kept, p.release]
        for p in sorted(placed, key=lambda x: (x.unit, x.index, not x.release, x))
    ]
