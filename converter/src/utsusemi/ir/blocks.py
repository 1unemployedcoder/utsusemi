# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: script.md section 2 (unit blocks, the script arena, the blocks read ahead), resources.md section
# 6 (the preload plan: unit blocks before their CALL), spec/bytecode.toml (`PRELOAD`, `CALL`), ADR-0085, ADR-0018,
# ADR-0022, INV-IO-1; rulings LR-7, LR-12, LR-97, LR-102.
"""Pass 9, part three: the unit blocks' `PRELOAD`s (docs/design/subsystems/converter.md section 3 pass 9; resources.md
section 6; script.md section 2).

- The prefetch stack. The runtime reads a callee's block, at its `PRELOAD`, onto the end of the script arena the
  running unit's block is not at (its far end), above what the running level read there before (script.md section
  2): a level's prefetched blocks are a stack of their own on that end. A `CALL` enters its callee's block where it was
  read, dropping the level's blocks read after it (above it); those read before it stay where they are, under the
  callee's block, until the callee returns and the level can enter one of them in turn; a return drops what the level
  still holds; a `PRELOAD` of a block the level holds already reads nothing (ruling LR-97). So a callee's `PRELOAD`
  serves its `CALL` from any earlier item of the caller's own frame (its points in the `CALL`'s frame, the runs of the
  callees it entered between them skipped), as long as every `CALL` it passes on the way enters a block read after it
  (above it) and none enters the same callee (which would take its block).
- The lead-in first. `Leads` gives each `CALL`'s lead-in: the items of its unit from which every path reaches it
  passing no other `CALL`, no `RET` or `END` and not the body's end. A `PRELOAD` there is always used by that `CALL` and
  never parks under another callee. Where the lead-in holds no point that admits the block (a `CALL` right after a
  choice, a menu, a condition or another `CALL`: the lead-in-less `CALL`s of ruling LR-102), the walk goes on past it
  through the frame (`Use.extended`, with the `CALL`s it passes, `Use.calls`) as far as where any block fits (the
  capacity the arena's size admits, `Plan`'s cap) or the frame's start; a `PRELOAD` there may be read on a path that
  takes another branch, where the level's return or its next `CALL` drops it, and it parks under the callees entered
  before its own `CALL`.
- The rule is resources.md section 6's, as for any asset: the latest such point where deadline >= factor x (bytes
  queued ahead + the block's bytes) / throughput + slack, the deadline the least time to the `CALL` at any reading speed
  (`preload.Bounds`), the bytes queued ahead the reads the plan issued by then that are due by the `CALL`. The blocks'
  sizes come from the back end (ruling LR-7: the encoding and the placement iterate to a fixed point), so pass 9 records
  each `CALL`'s points as its session walks them back (`Use`: per point its item, the deadline and the capacity, the
  most bytes of block the rule admits there with the bytes queued ahead), and the plan's hook (`Hook`,
  `ir.plan.Preloads`) places, given the sizes, each use's `PRELOAD` at the latest lead-in point whose capacity holds
  the callee's block, else at the latest point past the lead-in that does and lies at or before the `PRELOAD` of every
  `CALL` between it and its own (so its block sits under theirs: `Blocks.choose`, the session's `CALL`s in order), or,
  where none does (a short use: the `CALL` stalls), at the earliest lead-in point (none past it: a block read there
  for a use it cannot serve would only be held under the level's callees); an item takes one `PRELOAD` per callee,
  with the least deadline where sessions differ, the later-needed first (deeper in the stack: `Blocks.order`).
  No release: a level's return drops its blocks.
- A `CALL` before anything of the session is shown (`Use.start`: no earlier point pins a picture or types a message)
  that no `PRELOAD` serves is a read of the session's load phase (resources.md section 6, ruling W4-R16 S4: from a
  session's start to its first present, a stall is the start's read), counted apart, not a residency stall.
- The price (`Blocks.check`, once the pack has the final sizes): each session's loader run again earliest deadline
  first, chunk by chunk, as `preload.check` ran it (its reads and drops as logged), with the blocks' reads where the
  session passes their `PRELOAD`s (its own walks, and its passes over the items `PRELOAD`s past a lead-in may take,
  `Blocks.passes`), the prefetch stack run per frame as the runtime runs it (a `CALL` drops the blocks read after its
  own, a frame's end drops its blocks: `Blocks.ends`); every read done by its deadline (INV-IO-1: a block's read a
  `CALL` uses late, or a picture's or a clip's read that the blocks' reads make late, fails the build) and each
  `CALL`'s block read by its start (else a residency stall, script.md section 8: counted with its site). A block lives
  in the script arena, which the arena floor holds (`psp.pack.arena`: the blocks parked under callees included,
  `psp.pack.holding`), never in the pool: it counts in the loader's queue, not in INV-MEM-3."""

from __future__ import annotations

from collections import Counter, deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from math import floor
from types import MappingProxyType
from typing import cast

from ..common import ConverterError, JsonObject, fnv1a64
from . import model as ir
from . import preload as pr

STOPS = ("CALL", "RET", "END")  # the items a lead-in never passes: another CALL enters a block, a return drops them


class BlocksError(ConverterError):
    """A unit-block plan the back end's sizes cannot take: a size for no unit the plan knows."""


def capacity(ahead_us: int, queued: int) -> int:
    """The most bytes of block a `PRELOAD` admits (resources.md section 6's rule) with `ahead_us` to its use and
    `queued` bytes queued ahead: `needed_us(queued + n) <= ahead_us` exactly when n <= the capacity."""
    return floor((ahead_us - pr.SLACK_US) * pr.RATE / pr.FACTOR) - queued


class Leads:
    """Each `CALL`'s lead-in (see the module text): the items of its unit from which every path reaches it passing no
    other `CALL`, no `RET` or `END` and not the body's end; computed on demand per `CALL` (the greatest set closed under
    every successor)."""

    def __init__(self, units: Mapping[str, ir.Unit]) -> None:
        self.units = units
        self.memo: dict[tuple[str, int], frozenset[int]] = {}
        self.flows: dict[str, tuple[pr.Flow, list[list[int]]]] = {}

    def _flow(self, unit: str) -> tuple[pr.Flow, list[list[int]]]:
        got = self.flows.get(unit)
        if got is None:
            flow = pr.Flow(self.units[unit])
            preds: list[list[int]] = [[] for _ in flow.succ]
            for k, succ in enumerate(flow.succ):
                for x in succ:
                    preds[x].append(k)
            got = self.flows[unit] = (flow, preds)
        return got

    def src(self, unit: str, index: int) -> int:
        """The source offset of item `index` of `unit` (-1: none)."""
        it = self.units[unit].body[index]
        return it.src if isinstance(it, ir.Op) and it.src is not None else -1

    def __call__(self, unit: str, call: int) -> frozenset[int]:
        key = (unit, call)
        got = self.memo.get(key)
        if got is not None:
            return got
        flow, preds = self._flow(unit)
        body = flow.body
        bad = [False] * len(body)
        todo: deque[int] = deque()
        for k, it in enumerate(body):
            stop = isinstance(it, ir.Op) and it.name in STOPS
            if k != call and (stop or not flow.succ[k]):
                bad[k] = True
                todo.append(k)
        while todo:
            for p in preds[todo.popleft()]:
                if p != call and not bad[p]:
                    bad[p] = True
                    todo.append(p)
        got = self.memo[key] = frozenset(k for k in range(len(body)) if not bad[k] and k != call)
        return got


@dataclass(frozen=True)
class Step:
    """A point of a `CALL`'s frame its session walked back: the point, its item, its start (us), the least time from
    there to the `CALL` at any reading speed (us) and the capacity there (`capacity`)."""

    point: int
    item: int
    us: int
    ahead_us: int
    capacity: int


@dataclass(frozen=True)
class Use:
    """A `CALL` of one session (its index in the plan's sessions): its unit and item, its point and start (us), the unit
    it enters and its lead-in as the session walked it back from the `CALL`, the latest point first (only items that
    start a source command: a `PRELOAD` never parts a command, `preload.at_command_starts`), and the `CALL`'s source
    offset (its site; -1: none); past the lead-in (see the module text) the frame's points walked on (`extended`, the
    latest first) and the points of the frame's `CALL`s that walk passed (`calls`), the frame (`frame`: its call
    stack) and whether nothing of the session was shown before it (`start`)."""

    session: int
    unit: str
    index: int
    point: int
    us: int
    callee: str
    walk: tuple[Step, ...]
    src: int = -1
    extended: tuple[Step, ...] = ()
    calls: tuple[int, ...] = ()
    frame: tuple[int, ...] = ()
    start: bool = False
    near: tuple[Step, ...] = ()
    parent: str = ""
    inner: tuple[int, ...] = ()

    def chosen(self, size: int, ok: Callable[[Step], bool] = lambda s: True) -> tuple[Step | None, bool]:
        """Where the `PRELOAD` of a block of `size` bytes goes and whether the use is short (see the module text); `ok`
        says whether a point past the lead-in keeps the block under the blocks of the `CALL`s it passes. A point of
        `near` (in the frame that entered this one: `PRELOAD_FOR`, `for_level`) comes last."""
        for s in self.walk:
            if s.capacity >= size:
                return s, False
        for s in (*self.extended, *self.near):
            if s.capacity >= size and ok(s):
                return s, False
        return (self.walk[-1] if self.walk else None), True

    def for_level(self, s: Step | None) -> bool:
        """Whether point `s` is one where the frame that entered this one reads the block for it (`near`)."""
        return s is not None and any(s is x for x in self.near)


# a loader event `preload.check` logged at a session's point: ("read", point, us, due us, asset, bytes, unit, index) or
# ("drop", point, us, asset)
Event = tuple[object, ...]
Frame = tuple[int, ...]
Pass = tuple[int, int, str, int, Frame]  # a session's point at an item a PRELOAD past a lead-in may take: point, us,
# unit, item, frame


@dataclass(frozen=True)
class Blocks:
    """Pass 9's unit-block plan (see the module text): the uses of every session the plan ran, each session's loader
    events as `preload.check` logged them, pass 9's own insertions (per unit that gained ops, where each item of its
    body before them now starts: the items the uses name are of that body), and per session its passes over the items
    the walks past a lead-in took (`passes`) and where each frame those passes are in ends (`ends`: the first point
    outside it)."""

    uses: tuple[Use, ...] = ()
    logs: tuple[tuple[Event, ...], ...] = ()
    moved: Mapping[str, tuple[int, ...]] = field(default_factory=lambda: MappingProxyType({}))
    passes: tuple[tuple[Pass, ...], ...] = ()
    ends: tuple[Mapping[Frame, int], ...] = ()

    def _size(self, sizes: Mapping[str, int], unit: str) -> int:
        if unit not in sizes:
            raise BlocksError(f"no block size for a unit a CALL enters ({len(sizes)} sizes given)")
        return sizes[unit]

    def choose(self, sizes: Mapping[str, int]) -> list[tuple[Step | None, bool]]:
        """Each use's point and whether it is short, given each unit's block bytes: first every use's lead-in point;
        then per session its `CALL`s in order, a point past the lead-in only at or before the read of every `CALL` it
        passes or stands before (the first `PRELOAD` of its block the session passes, any session's lead-in placement
        among them, or the `CALL` itself where none serves it), so the block lies under theirs (see the module
        text)."""
        out = [u.chosen(self._size(sizes, u.callee), lambda s: False) for u in self.uses]
        lead = {(u.unit, s.item, u.callee) for u, (s, short) in zip(self.uses, out, strict=True) if s and not short}
        by_session: dict[int, list[int]] = {}
        for k, u in enumerate(self.uses):
            by_session.setdefault(u.session, []).append(k)
        for ks in by_session.values():
            read_at: dict[int, int] = {}  # a CALL's point -> the point the session first reads its block at
            for k in sorted(ks, key=lambda k: self.uses[k].point):
                u = self.uses[k]
                step, short = out[k]
                if short:

                    def ok(s: Step, u: Use = u, read_at: Mapping[int, int] = read_at) -> bool:
                        return all(read_at.get(c, c) >= s.point for c in u.calls if c >= s.point)

                    step, short = u.chosen(self._size(sizes, u.callee), ok)
                    out[k] = (step, short)
                first = [s.point for s in u.walk if (u.unit, s.item, u.callee) in lead]
                read_at[u.point] = min([*first, step.point if step is not None else u.point])
        return out

    def placements(self, sizes: Mapping[str, int]) -> dict[tuple[str, int, str], int]:
        """The `PRELOAD`s given each unit's block bytes: (unit, item of pass 9's body, callee) -> deadline (ms)."""
        out: dict[tuple[str, int, str], int] = {}
        for u, (s, _) in zip(self.uses, self.choose(sizes), strict=True):
            if s is not None and not u.for_level(s):
                key = (u.unit, s.item, u.callee)
                d = s.ahead_us // 1000
                out[key] = min(d, out.get(key, d))
        return out

    def placements_for(self, sizes: Mapping[str, int]) -> dict[tuple[str, int, str, str], int]:
        """The `PRELOAD_FOR`s given each unit's block bytes: (the entering frame's unit, its item, callee, the unit
        whose level it is read for) -> deadline (ms)."""
        out: dict[tuple[str, int, str, str], int] = {}
        for u, (s, _) in zip(self.uses, self.choose(sizes), strict=True):
            if s is not None and u.for_level(s):
                key = (u.parent, s.item, u.callee, u.unit)
                d = s.ahead_us // 1000
                out[key] = min(d, out.get(key, d))
        return out

    def order(self, sizes: Mapping[str, int]) -> dict[tuple[str, int], list[str]]:
        """Per item that takes block `PRELOAD`s, their callees in the order they go before it: the later-needed first
        (the longest least time to its `CALL`, then the most of the session's points to it), so the block read last,
        on top, is the one the first `CALL` enters; a `PRELOAD_FOR` as `<callee>><unit it is read for>`."""
        keys: dict[tuple[str, int, str], tuple[int, int]] = {}
        for u, (s, _) in zip(self.uses, self.choose(sizes), strict=True):
            if s is not None:
                k = (u.parent, s.item, f"{u.callee}>{u.unit}") if u.for_level(s) else (u.unit, s.item, u.callee)
                got = keys.get(k, (-1, -1))
                keys[k] = (max(got[0], s.ahead_us), max(got[1], u.point - s.point))
        out: dict[tuple[str, int], list[str]] = {}
        for (unit, item, callee), _ in sorted(keys.items(), key=lambda x: (x[0][:2], -x[1][0], -x[1][1], x[0][2])):
            out.setdefault((unit, item), []).append(callee)
        return out

    def walked(self) -> JsonObject:
        """What pass 9 found before any size: the `CALL` sites its sessions run, their uses, those whose lead-in holds
        no point to put a `PRELOAD` at (the `CALL` right after the frame's previous one, a branch or its start), the
        lead-in points walked and the points walked past a lead-in."""
        empty = {(u.unit, u.index) for u in self.uses if not u.walk}
        return {
            "calls": len({(u.unit, u.index) for u in self.uses}),
            "uses": len(self.uses),
            "uses_without_lead_in": sum(1 for u in self.uses if not u.walk),
            "calls_without_lead_in": len(empty),
            "lead_in_points": sum(len(u.walk) for u in self.uses),
            "points_past_lead_in": sum(len(u.extended) for u in self.uses),
            "points_for_callee": sum(len(u.near) for u in self.uses),
        }

    def hook(self, units: Mapping[str, ir.Unit]) -> Hook:
        """The plan's hook over the plan's units (`ir.plan.Preloads`)."""
        return Hook(self, dict(units))

    def check(self, sizes: Mapping[str, int], most: int | None = None) -> tuple[JsonObject, list[str]]:
        """The price at the final sizes (see the module text): the facts and the failures; with `most`, the blocks the
        runtime's table holds read ahead at once (`runtime.vm.params.prefetch_blocks_max`): more on a session fails."""
        chosen = self.choose(sizes)
        placed = self.placements(sizes)
        placed_for = self.placements_for(sizes)
        lead = {(u.unit, s.item, u.callee) for u, (s, _) in zip(self.uses, chosen, strict=True) for s in u.walk}
        by_item: dict[tuple[str, int], list[tuple[str, int, str]]] = {}  # (unit, item) -> (callee, deadline, for unit)
        for (unit, item), names in self.order(sizes).items():
            for n in names:
                callee, _, level = n.partition(">")
                d = placed_for[(unit, item, callee, level)] if level else placed[(unit, item, callee)]
                by_item.setdefault((unit, item), []).append((callee, d, level))
        by_session: dict[int, list[Use]] = {}
        for u in self.uses:
            by_session.setdefault(u.session, []).append(u)
        short = Counter((u.unit, u.src) for u, (_, sh) in zip(self.uses, chosen, strict=True) if sh and not u.start)
        stalls: Counter[tuple[str, int]] = Counter()
        starts: Counter[tuple[str, int]] = Counter()
        late: list[pr.Violation] = []
        made_late = parked = held = 0
        for s, log in enumerate(self.logs):
            uses = by_session.get(s, [])
            passes = self.passes[s] if s < len(self.passes) else ()
            ends = self.ends[s] if s < len(self.ends) else {}
            plain = _Replay(log, (), (), {})
            run = _Replay(log, _ops(uses, placed, by_item, passes), uses, ends)
            plain.run(sizes)
            run.run(sizes)
            stalls.update(run.stalls)
            starts.update(run.starts)
            parked = max(parked, run.parked)
            held = max(held, run.most)
            late += [v for v in run.out.violations if v.asset in run.used]
            made_late += sum(1 for v in run.out.violations if not v.asset.startswith(BLOCK_READ)) - sum(
                1 for v in plain.out.violations
            )
        facts: JsonObject = {
            "calls": len({(u.unit, u.index) for u in self.uses}),
            "uses": len(self.uses),
            "preloads": len(placed),
            "preloads_past_lead_in": sum(1 for k in placed if k not in lead),
            "preloads_for_callee": len(placed_for),
            "short_uses": sum(short.values()),
            "short_sites": len(short),
            "stalls": sum(stalls.values()),
            "stall_sites": len(stalls),
            "start_reads": sum(starts.values()),
            "start_read_sites": len(starts),
            "parked_bytes_most": parked,
            "held_blocks_most": held,
            "late_block_reads": len(late),
            "reads_made_late": made_late,
        }
        bad = [
            f"preload: unit {_h(unit)} site {src:#x}: a CALL whose callee's block no PRELOAD reads in time ({n} "
            f"sessions): a residency stall (resources.md section 6)"
            for (unit, src), n in sorted(stalls.items())[:50]
        ]
        bad += [
            f"preload: unit {_h(v.unit)} item {v.index}: a unit block's read is late for "
            f"its deadline by {v.late_us // 1000} ms (INV-IO-1)"
            for v in late[:50]
        ]
        if made_late > 0:
            bad.append(
                f"preload: the unit blocks' reads make {made_late} other reads late for their deadlines (INV-IO-1)"
            )
        if most is not None and held > most:
            bad.append(
                f"preload: the levels hold {held} unit blocks read ahead at once, the runtime's table {most} "
                f"(runtime.vm.params.prefetch_blocks_max; script.md section 2)"
            )
        return facts, bad


def near_walk(
    points: Sequence[pr.Point],
    entry: int,
    issued: Sequence[tuple[int, int, int]],
    ahead: Callable[[int], int],
    cap: int,
) -> tuple[Step, ...]:
    """The points of the frame that entered a `CALL`'s frame by its `CALL` at point `entry`, walked back from that
    `CALL` (the runs of the callees it entered skipped) to the first that admits `cap`, a `CALL` of the same unit or its
    frame's start: where it may read the `CALL`'s block for that level (`PRELOAD_FOR`, `Use.near`)."""
    q0 = points[entry]
    frame, depth = q0.stack, len(q0.stack)
    out: list[Step] = []
    for p in range(entry, -1, -1):
        q = points[p]
        if q.stack != frame:
            if len(q.stack) > depth and q.stack[:depth] == frame:
                continue  # a callee's run
            break
        if p != entry and q.enters == q0.enters:
            break  # an earlier entry of the same unit would have taken the block
        if q.frame:
            a = ahead(p)
            out.append(Step(p, q.index, q.us, a, capacity(a, pr.queued(issued, q.us))))
            if out[-1].capacity >= cap:
                break
    return tuple(out)


def passes(
    sessions: Sequence[Sequence[pr.Point]], uses: Sequence[Use]
) -> tuple[tuple[tuple[Pass, ...], ...], tuple[dict[Frame, int], ...]]:
    """Per session (the plan's, in order) its points at the items the uses' walks past a lead-in took (where a
    `PRELOAD` read on another branch may go) and, for each frame those points and its `CALL`s are in, the first point
    outside it (its end): `Blocks.passes`, `Blocks.ends`."""
    items = {(u.unit, s.item) for u in uses for s in u.extended} | {(u.parent, s.item) for u in uses for s in u.near}
    frames: dict[int, set[Frame]] = {}
    for u in uses:
        frames.setdefault(u.session, set()).update({u.frame, u.inner} - {()})
    out: list[tuple[Pass, ...]] = []
    ends: list[dict[Frame, int]] = []
    for k, points in enumerate(sessions):
        got = tuple(
            (p, q.us, q.unit, q.index, q.stack) for p, q in enumerate(points) if q.frame and (q.unit, q.index) in items
        )
        out.append(got)
        want = frames.get(k, set()) | {x[4] for x in got}
        first: dict[Frame, int] = {}
        for p, q in enumerate(points):
            if want and q.stack in want and q.stack not in first:
                first[q.stack] = p
        end: dict[Frame, int] = {}
        for f, p0 in first.items():
            n = len(f)
            for p in range(p0 + 1, len(points)):
                if points[p].stack[:n] != f:
                    end[f] = p
                    break
        ends.append(end)
    return tuple(out), tuple(ends)


def _h(unit: str) -> str:
    return f"{fnv1a64(unit.lower().encode('ascii')):016x}"


BLOCK_READ = "unit-read:"  # a block's read in the replay's loader, one asset name per read


Op = tuple[
    int, int, str, int, str, int, Frame, str
]  # a block PRELOAD a session passes: point, us, callee, deadline ms,
# unit, item, frame, the unit whose level it is read for ("": the frame's own, a PRELOAD; else a PRELOAD_FOR)


def _ops(
    uses: Sequence[Use],
    placed: Mapping[tuple[str, int, str], int],
    by_item: Mapping[tuple[str, int], Sequence[tuple[str, int, str]]],
    passes: Sequence[Pass],
) -> list[Op]:
    """The block `PRELOAD`s and `PRELOAD_FOR`s a session passes, from each use's lead-in walk and from its passes over
    the items past a lead-in, at one point in the order `Hook` inserts them in (`Blocks.order`)."""
    out: dict[tuple[int, str, str], Op] = {
        (s.point, u.callee, ""): (
            s.point,
            s.us,
            u.callee,
            placed[(u.unit, s.item, u.callee)],
            u.unit,
            s.item,
            u.frame,
            "",
        )
        for u in uses
        for s in u.walk
        if (u.unit, s.item, u.callee) in placed
    }
    for point, us, unit, item, frame in passes:
        for callee, d, level in by_item.get((unit, item), ()):
            out.setdefault((point, callee, level), (point, us, callee, d, unit, item, frame, level))
    rank = {(unit, item, c, lv): r for (unit, item), cs in by_item.items() for r, (c, _, lv) in enumerate(cs)}
    return sorted(out.values(), key=lambda o: (o[0], rank.get((o[4], o[5], o[2], o[7]), 0)))


class _Replay:
    """One session's loader run again (see the module text): its logged events, the block `PRELOAD`s it passes, its
    `CALL`s and the ends of the frames they are in, in point order, the prefetch stack per frame."""

    def __init__(self, log: Sequence[Event], ops: Sequence[Op], uses: Sequence[Use], ends: Mapping[Frame, int]) -> None:
        self.out = pr.Checked()
        self.loader = pr.Loader(self.out, {})
        self.log = log
        self.ops = ops
        self.uses = uses
        self.ends = ends
        self.stalls: Counter[tuple[str, int]] = Counter()
        self.starts: Counter[tuple[str, int]] = Counter()
        self.used: set[str] = set()  # the reads a CALL took
        self.parked = 0  # the most bytes of blocks a frame held at once under a callee's
        self.most = 0  # the most blocks read ahead held at once, the dropped ones still being read included

    def run(self, sizes: Mapping[str, int]) -> None:
        events: list[tuple[int, int, int, object]] = []  # (point, order, us, what): ends, blocks, log, CALLs
        for e in self.log:
            p, us = e[1], e[2]
            assert isinstance(p, int) and isinstance(us, int)
            events.append((p, 1, us, e))
        events += [(op[0], 0, op[1], op) for op in self.ops]
        events += [(u.point, 2, u.us, u) for u in self.uses]
        events += [(p, -1, -1, f) for f, p in self.ends.items()]
        events.sort(key=lambda x: (x[0], x[1]))
        loader = self.loader
        stacks: dict[Frame, list[tuple[str, str]]] = {}  # per frame its blocks read or being read: (callee, read)
        held_for: dict[
            Frame, list[tuple[str, str, str]]
        ] = {}  # per frame what it reads for a callee: (callee, read, unit)
        reads = 0
        last = 0
        for _, order, at_us, what in events:
            us = last if at_us < 0 else at_us
            last = us
            loader.serve(us)
            if order == -1:  # the frame returned: what it holds is dropped (play_assets.c)
                f = cast("Frame", what)
                for name in [n for _, n in stacks.pop(f, [])] + [n for _, n, _ in held_for.pop(f, [])]:
                    loader.drop(name)
                continue
            if order == 0:
                _, _, callee, d, unit, item, frame, level = cast("Op", what)
                if level:  # PRELOAD_FOR: read for the level of `level`, which its CALL of `level` hands it to
                    mine = held_for.setdefault(frame, [])
                    if any(c == callee and lv == level for c, _, lv in mine):
                        continue
                else:
                    stack = stacks.setdefault(frame, [])
                    if any(c == callee for c, _ in stack):
                        continue  # the level holds it, read or being read: nothing to read again (ruling LR-97)
                reads += 1
                name = f"{BLOCK_READ}{reads}:{callee}"
                if level:
                    mine.append((callee, name, level))
                else:
                    stack.append((callee, name))
                loader.queue.append((us + d * 1000, us, name, sizes[callee], unit, item))
                held = {n for st in stacks.values() for _, n in st} | {n for st in held_for.values() for _, n, _ in st}
                landing = {q[2] for q in loader.queue if q[2].startswith(BLOCK_READ)} - held
                self.most = max(self.most, len(held) + len(landing))
                continue
            if order == 2:
                use = cast("Use", what)
                self._call(use, stacks.get(use.frame, []), us, sizes)
                given = [x for x in held_for.get(use.frame, []) if x[2] == use.callee]
                if given and use.inner:  # the CALL hands them to the level it enters, as read ahead by it
                    held_for[use.frame] = [x for x in held_for[use.frame] if x[2] != use.callee]
                    stacks.setdefault(use.inner, []).extend((c, n) for c, n, _ in given)
                continue
            e = cast("Event", what)
            if e[0] == "read":
                at, due, asset, nbytes, owner, index = e[2:]
                assert isinstance(at, int) and isinstance(due, int) and isinstance(nbytes, int)
                assert isinstance(index, int)
                loader.queue.append((due, at, str(asset), nbytes, str(owner), index))
            else:
                loader.drop(str(e[3]))
        loader.serve(1 << 62)

    def _call(self, use: Use, stack: list[tuple[str, str]], us: int, sizes: Mapping[str, int]) -> None:
        """A `CALL`: its block where its frame read it (those read after it dropped, those before it parked under it),
        or a stall (a start read before anything was shown)."""
        at = next((k for k in range(len(stack) - 1, -1, -1) if stack[k][0] == use.callee), None)
        served = False
        if at is not None:
            name = stack[at][1]
            for _, above in stack[at + 1 :]:
                self.loader.drop(above)
            del stack[at:]
            if not use.start:  # a start's read may end when it ends (the load phase's)
                self.used.add(name)
            served = self.loader.read_by(name, us)
            self.parked = max(self.parked, sum(sizes[c] for c, _ in stack))
        if not served:  # the block read when the stall wants it, its own time
            (self.starts if use.start else self.stalls)[(use.unit, use.src)] += 1


@dataclass(frozen=True)
class Hook:
    """The plan's unit-block hook (`ir.plan.Preloads`, ruling LR-7): given each unit's block bytes, the plan's units
    with the `PRELOAD`s placed before the items pass 9's insertions moved (before the ops pass 9 put there; at one item
    the later-needed first, so the soonest-needed block is read last, on top) and, per unit that gained ops, where each
    item of its body now starts."""

    blocks: Blocks
    units: Mapping[str, ir.Unit]

    def __call__(self, sizes: Mapping[str, int]) -> tuple[dict[str, ir.Unit], dict[str, tuple[int, ...]]]:
        at: dict[tuple[str, int], list[pr.Placement]] = {}
        placed = self.blocks.placements(sizes)
        placed_for = self.blocks.placements_for(sizes)
        for (unit, item), names in sorted(self.blocks.order(sizes).items()):
            moved = self.blocks.moved.get(unit)
            k = moved[item] if moved is not None else item
            for n in names:
                callee, _, level = n.partition(">")
                d = placed_for[(unit, item, callee, level)] if level else placed[(unit, item, callee)]
                at.setdefault((unit, k), []).append(
                    pr.Placement(unit, k, ir.unit_block(callee), d, 0, False, sizes[callee], for_unit=level)
                )
        return pr.insert(self.units, at)
