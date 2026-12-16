# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: resources.md sections 3-6 (the loader's classes and earliest deadline first, the block pool, the
# working set, the preload plan), script.md sections 2 and 8 (unit blocks, residency stalls), spec/bytecode.toml
# (`PRELOAD`), ADR-0022, INV-MEM-3, INV-IO-1.
"""Pass 9, part two: the preload plan (docs/design/subsystems/converter.md section 3; resources.md section 6; ADR-0022;
decision D10 of wave 4).

Input: a session as the minimum-reading timeline runs it (each message clicked through after its typing, waits
honoured; `cli.preload`), body item by body item (`Point`: the item, its virtual start, the assets the working set
pins once it has run, with their blocks, `ir.residency`, and the call frames it runs in). A use is an item whose pins
hold an asset the item before did not. For each use, in order, the plan puts `PRELOAD asset, deadline` before the latest
earlier item of the session where deadline >= factor x (bytes queued ahead + the asset's bytes) / throughput + slack
(`converter.ir.params.preload_read_factor`, `preload_mib_s`, `preload_slack_ms`: resources.md section 6), the deadline
being the least time from there to the use at any reading speed (ms, rounded down; `Bounds`) and the bytes queued ahead
the planned loads due between there and the use, issued by then or after (the loader reads the one due first: ruling
LR-154). That time is the minimum reading time but for the waits on
changes started before there (`Point.held`: a `COMMIT_NOW` after the running changes, a `WAIT_FX`, a removal's held
fade, a sound wait, `WAIT_UNTIL`): a slower reader can have let such a change end, so a wait counts only the changes
started from there on or before there with no paced item since (a player's wait or a voice wait: `Point.paced`); ruling
LR-66: a `COMMIT_NOW` that waits on running changes in fast reading waits none in auto mode, where its `PRELOAD` then
ran 0 ms before its use; never before the item the asset last left the scene at (it is resident until
then), and only in a unit whose run is still on the call stack at the use (the use is then in that unit, or inside the
callee its `CALL` there entered: the `PRELOAD`'s target in its unit, which the release below needs). Where no item
fits: an asset that left the scene earlier in the session is kept (its `PRELOAD` where it left: the pool keeps it
pinned until its use, `Placement.kept`); any other belongs to the session's start load (ruling W4-R16 S4: every
session start - a root's, a unit's run as its own session, and at run time a save's load point - loads, before its
first present, every asset whose use from the start comes sooner than its read allows; nothing has been presented
yet). A use no rule serves (a kept asset whose frame has returned) is short: its `PRELOAD` goes to the session's first
item, and its deadline is infeasible (converter.md section 3 pass 9: a failure).

`releases` then puts `PRELOAD asset, 0, release` (ruling W4-R16 S2) at the first op of every path on which a pinned use
is no longer reachable: from each `PRELOAD`, over its unit's control flow (`JUMP`, `JUMP_IF`, a `CALL` returning to
the next op, `RET` and `END` ending it), at each item from which none of the targets of that asset's `PRELOAD`s in the
unit is reachable, entered from one from which one is (a path that reaches a use in the unit itself stops there: the
pin is spent), moved past labels and to the next command's start (T-TRACE groups a command's steps); at the latest
before the unit's end. The runtime unpins the asset there and drops what of its read is still queued.

`check` runs a session with every `PRELOAD` the plan put at the items it runs (pinned until used, flag `pin_until_used`,
until a release or the session's end; one of an asset the scene shows is used by the next frame that still shows it,
frames coming only between source commands): the session's start load resident from its start, the loader at the
planning throughput, earliest deadline first chunk by chunk (`runtime.io.params.chunk_bytes`), every read complete by
its deadline (INV-IO-1), every use of an asset loaded (by a `PRELOAD` not released, or as a start load: INV-IO-1, else a
residency stall), and at every item the pinned blocks plus the blocks of the loads issued and not yet used within the
pool (`BUDGET_POOL_BLOCKS`, the script header's `pool_floor_blocks`: INV-MEM-3; so the bytes in flight never exceed the
free pool, INV-IO-1); and play's own slots (ruling LR-35): the headers pinned by `PRELOAD`s not yet used (a stream's,
whose play reads its length there: the asset's slot class `head`) within `runtime.play.params.head_slots`, and the
keyframe tracks and menu definitions pinned (class `small`) with those the session holds (`Point.smalls`: the tracks its
objects run, a menu while it waits) within `small_slots` - beyond them a stall takes a pinned header's slot, and a small
asset finds none (`US_E_MEM_POOL`). `insert` puts the `PRELOAD`s into the units (no source command makes them: `src`
None) and gives, per unit that gained ops, where each item of its old body now starts. Unit blocks (`PRELOAD` of a
callee's block before its `CALL`, script.md section 2) need the blocks' sizes, which the back end gives: with `leads`,
`Plan` records each `CALL`'s lead-in as its session walks it back, and `ir.blocks` places and prices them."""

from __future__ import annotations

from bisect import bisect_right
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from fractions import Fraction
from types import MappingProxyType
from typing import TYPE_CHECKING

from ..common import ConverterError
from ..gen import formats as gf
from ..gen import ops as g
from ..gen import params
from . import model as ir

if TYPE_CHECKING:
    from .blocks import Leads, Step, Use

BLOCK = gf.META_BLOCK
POOL = params.BUDGET_POOL_BLOCKS
FACTOR = params.CONVERTER_IR_PARAMS_PRELOAD_READ_FACTOR
SLACK_US = params.CONVERTER_IR_PARAMS_PRELOAD_SLACK_MS * 1000
# the planning throughput in bytes per us (MiB/s)
RATE = Fraction(str(params.CONVERTER_IR_PARAMS_PRELOAD_MIB_S)) * (1 << 20) / 1_000_000
HEAD_SLOTS = params.RUNTIME_PLAY_PARAMS_HEAD_SLOTS  # play's slots for the headers of sounds and movies
SMALL_SLOTS = params.RUNTIME_PLAY_PARAMS_SMALL_SLOTS  # play's slots for keyframe tracks and menu definitions
HEAD_BYTES = params.RUNTIME_MEM_PARAMS_DMA_ALIGN_BYTES  # a header's read: its asset's first DMA granule
SMALL_BYTES = params.RUNTIME_PLAY_PARAMS_SMALL_SLOT_BYTES  # a small asset's read: at most its slot
HEAD, SMALL = "head", "small"  # the slot class of a preloaded asset held in play's own slots
PIN = int(g.PreloadFlags.PIN_UNTIL_USED)  # every PRELOAD: pinned until its use
RELEASE = int(g.PreloadFlags.RELEASE)  # a PRELOAD that undoes that pin where its use can no longer come
CHUNK = params.RUNTIME_IO_PARAMS_CHUNK_BYTES  # the loader's read, after which it re-picks the queue head
NO_CLIPS: Mapping[str, int] = MappingProxyType({})
Held = tuple[int, tuple[tuple[int, int], ...]]  # a wait on earlier changes: its end, each change's (start, end) (us)


class PreloadError(ConverterError):
    """A `PRELOAD` that cannot go where the plan puts it (the item is not what the session ran)."""


@dataclass(frozen=True)
class Point:
    """A body item a session ran: its unit and index, its virtual start (us), the pictures pinned once it has run (asset
    -> blocks), the clips it plays (asset -> bytes: a sound effect, a voice or a short loop on a SAS clip, whose buffer
    is the audio arena's, not the pool's) and the other assets its op reads (`clips` too: the header a voice's or a
    sound effect's play on a stream or a movie reads, in play's head slot; the keyframe track or menu definition it
    reads into play's small slot; each with the bytes it reads), its call frames: an id per unit run on the call stack,
    the root's first (`stack`; empty: one frame), and per frame but the last the index of the `CALL` there that entered
    the next (`calls`), whether its item starts a source command (`frame`: a frame may be drawn before it, never between
    two ops of one command), the small assets play holds once it has run (`smalls`: the keyframe tracks its objects
    run, a menu's definition while it waits), its last wait on changes an earlier item may have started (`held`: when
    the wait ended, each change's start and end; `clock.Step.held`), whether its time depends on the reader
    (`paced`: a player's wait, or a voice's wait, which the minimum reading cuts), the unit its item enters
    (`enters`: a `CALL`'s callee, whose block it uses, `ir.blocks`; "" for any other item) and, where the session's
    clock ended pictures inside the item before it (a rule transition's mask, a variant a motion has passed:
    `ir.residency`), the pictures pinned at its start (`before`: the frames from there on draw only these; None: the
    last item's pins), so a picture the item pins again is a use (`base`)."""

    unit: str
    index: int
    us: int
    pins: Mapping[str, int]
    clips: Mapping[str, int] = NO_CLIPS
    stack: tuple[int, ...] = ()
    calls: tuple[int, ...] = ()
    frame: bool = True
    smalls: frozenset[str] = frozenset()
    held: Held | None = None
    paced: bool = False
    enters: str = ""
    before: Mapping[str, int] | None = None

    def base(self, prev: Mapping[str, int]) -> Mapping[str, int]:
        """The pictures pinned at the item's start, `prev` the last item's pins: a use is a picture its pins hold and
        these do not."""
        return prev if self.before is None else self.before


@dataclass(frozen=True, order=True)
class Placement:
    """A `PRELOAD`: before body item `index` of `unit`, of `asset` (its blocks in the pool: 0 for a clip) with its
    deadline (ms) and the bytes it reads; `kept`: the asset is still resident there (a picture that left the scene at
    that item, a clip whose previous play holds its buffer), so it reads nothing; `release`: it undoes the asset's pin
    (deadline 0); `targets`: the items of `unit` its uses are at (a use inside a callee: the `CALL` that entered it)."""

    unit: str
    index: int
    asset: str
    deadline_ms: int
    blocks: int
    kept: bool = False
    nbytes: int = 0
    release: bool = False
    targets: frozenset[int] = field(default=frozenset(), compare=False)
    for_unit: str = ""  # a unit block read for the level the unit's CALL of this unit enters (`PRELOAD_FOR`, ir.blocks)


@dataclass(frozen=True)
class Miss:
    """A use no `PRELOAD` serves in time: where (unit, index), the asset, its bytes, the time its read lacks from the
    session's start (us; a start load's: what the session's load phase gives it) and its blocks in the pool (0: a
    clip)."""

    unit: str
    index: int
    asset: str
    nbytes: int
    short_us: int
    blocks: int = 0


@dataclass(frozen=True)
class Violation:
    """A check that failed at a body item: INV-MEM-3 (`blocks` pinned and pending, above the pool), INV-IO-1 (an
    asset's read late by `late_us`, or used with no load: `late_us` -1), `head_slots` or `small_slots` (`blocks` the
    slots taken, above play's)."""

    unit: str
    index: int
    rule: str
    blocks: int = 0
    asset: str = ""
    late_us: int = 0


UNLOADED = -1  # a Violation's `late_us`: a use no load served


def target(at: Point, use: Point) -> int | None:
    """The item of `at`'s unit a `PRELOAD` there serves `use` through: the use itself (one frame), the `CALL` that
    entered the frame the use runs in (`at`'s frame still on the use's call stack), else None (`at`'s frame has
    returned by the use)."""
    d = len(at.stack)
    if d > len(use.stack) or (d and use.stack[d - 1] != at.stack[-1]):
        return None
    return use.index if d == len(use.stack) else use.calls[d - 1]


def needed_us(nbytes: int) -> int:
    """The least deadline (us) a read of `nbytes` (with the bytes queued ahead) needs under the plan's rule."""
    return -(-FACTOR * nbytes // RATE) + SLACK_US


class Bounds:
    """The least time from one item of a session to a later one at any reading speed (see the module text). Each item
    has its own time: its time on the minimum-reading clock, but for an item whose wait ran on changes an earlier item
    may have started (`Point.held`), only its time after that wait ended. A reading stretch is a run of items with no
    paced one before its last (`Point.paced`: only a paced item takes longer for a slower reader, and the others' times
    then only shrink, so within a stretch the minimum-reading clock's gaps are the largest). A change such a wait ran on
    counts from where it started (the last item starting at or before it): from an item p at or before that, its end
    less that item's start; from an item p after it in the same stretch, its end less p's start on the clock; from an
    item past the stretch, nothing (a slower reader may have let it end). `upto` gives the longest path to a use."""

    def __init__(self, points: Sequence[Point]) -> None:
        starts = [p.us for p in points]
        self.starts = starts
        self.own: list[int] = []
        self.edges: list[list[tuple[int, int]]] = [[] for _ in points]  # from the change's item: (wait item, weight)
        self.later: list[list[tuple[int, int]]] = [[] for _ in points]  # from an item after it: (wait item, end + own)
        stretch, first = [], 0
        for k, p in enumerate(points):
            stretch.append(first)
            first = k + 1 if p.paced else first
        for k, p in enumerate(points):
            end = starts[k + 1] if k + 1 < len(points) else p.us
            if p.held is None:
                self.own.append(end - p.us)
                continue
            until, changes = p.held
            after = max(0, end - max(until, p.us))
            self.own.append(after)
            for start, stop in changes:
                q = min(k, bisect_right(starts, start) - 1)
                if q < 0:
                    continue
                self.edges[q].append((k, stop - starts[q] + after))
                for x in range(q + 1, k + 1):
                    if stretch[x] > q:
                        break
                    self.later[x].append((k, stop + after))

    def upto(self, i: int) -> Callable[[int], int]:
        """The bound from item p to item `i` (us) as a function of p <= `i` (the paths computed down to p on demand)."""
        least = {i: 0}
        low = [i]

        def bound(p: int) -> int:
            for k in range(low[0] - 1, p - 1, -1):
                best = self.own[k] + least[k + 1]
                for w, weight in self.edges[k]:
                    if w < i:
                        best = max(best, weight + least[w + 1])
                for w, weight in self.later[k]:
                    if w < i:
                        best = max(best, weight - self.starts[k] + least[w + 1])
                least[k] = best
            low[0] = min(low[0], p)
            return least[p]

        return bound


class Plan:
    """The plan over the sessions given to `session` (an accumulator; see the module text): the placements by (unit,
    index, asset) (the least deadline where two sessions put one, with both one's targets), the start loads, the short
    uses and the uses (pictures, clips); with `leads` (each `CALL`'s lead-in, `ir.blocks.Leads`) also each session's
    `CALL`s with their lead-ins walked back, and past them up to the capacity `cap` (`blocks`, `ir.blocks.Use`: placed
    once the back end gives the blocks' sizes), the sessions counted in the order given."""

    def __init__(self, leads: Leads | None = None, cap: int | None = None) -> None:
        self.leads = leads
        self.cap = cap  # the capacity where a CALL's walk past its lead-in stops: any block fits (None: no such walk)
        self.blocks: list[Use] = []
        self.sessions = 0
        self.placements: dict[tuple[str, int, str], Placement] = {}
        self.starts: list[Miss] = []
        self.short: list[Miss] = []
        self.uses = 0
        self.clip_uses = 0
        self.uncovered: list[tuple[tuple[str, int | None], int]] = []  # choice options no session takes (by site)

    def _place(self, p: Placement) -> None:
        key = (p.unit, p.index, p.asset)
        old = self.placements.get(key)
        if old is None:
            self.placements[key] = p
            return
        best = p if p.deadline_ms < old.deadline_ms else old
        self.placements[key] = replace(best, kept=p.kept and old.kept, targets=p.targets | old.targets)

    def session(self, points: Sequence[Point]) -> None:
        """Plan one session's uses: a picture where it enters the pins, a clip at every play (after a play its
        buffer is resident through the next item), a `CALL`'s block (its lead-in walked back, with `leads`)."""
        session = self.sessions
        self.sessions += 1
        if not points:
            return
        bounds = Bounds(points)
        left: dict[str, int] = {}  # per asset, the item it last left the scene at (a clip: the item after its play)
        issued: list[tuple[int, int, int]] = []  # the planned reads: (due us, issue us, bytes), in order of use
        prev: Mapping[str, int] = {}
        shown = False  # an earlier item pinned a picture or typed a message: the session has shown something
        for i, pt in enumerate(points):
            base = pt.base(prev)
            for a in prev.keys() - base.keys():  # ended inside the item before: resident until here, unpinned
                left[a] = i
            if pt.pins is not base:
                for a in sorted(pt.pins.keys() - base.keys()):
                    self.uses += 1
                    self._use(points, i, (a, pt.pins[a], pt.pins[a] * BLOCK), left, issued, bounds)
                for a in base.keys() - pt.pins.keys():
                    left[a] = i
            for a, n in sorted(pt.clips.items()):
                self.clip_uses += 1
                self._use(points, i, (a, 0, n), left, issued, bounds)
                if i + 1 < len(points):
                    left[a] = i + 1
            if pt.enters and self.leads is not None:
                self._block(points, (session, i), issued, (bounds, shown))
            shown = shown or bool(pt.pins) or self._types(pt)
            prev = pt.pins

    def _types(self, pt: Point) -> bool:
        """Whether the item types a message (it shows a page)."""
        if self.leads is None:
            return False
        it = self.leads.units[pt.unit].body[pt.index]
        return isinstance(it, ir.Op) and it.name == "MSG"

    def _block(
        self,
        points: Sequence[Point],
        at: tuple[int, int],
        issued: Sequence[tuple[int, int, int]],
        seen: tuple[Bounds, bool],
    ) -> None:
        """A `CALL`'s use of its callee's block (`ir.blocks`): its lead-in walked back in its frame, from the `CALL` to
        the frame's previous `CALL` or start, through the items of its lead-in that start a command, each with the
        least time to the `CALL` and the capacity the bytes queued ahead leave there; where the lead-in admits less
        than `cap`, the frame walked on past it (the runs of the callees it entered skipped, the `CALL`s it passes
        noted) to the first point that admits `cap` outside the lead-in of the last `CALL` passed (whose block is read
        there: a point before that read may be wanted), a `CALL` of the same callee or the frame's start."""
        from .blocks import Step, Use, capacity, near_walk

        assert self.leads is not None
        session, i = at
        bounds, shown = seen
        pt = points[i]
        leads = self.leads
        lead = leads(pt.unit, pt.index)
        ahead = bounds.upto(i)
        walk: list[Step] = []
        extended: list[Step] = []
        calls: list[int] = []
        depth = len(pt.stack)
        cap = self.cap or 0
        guard: frozenset[int] | set[int] = frozenset()  # the last CALL passed and its lead-in
        inside = True  # still in the lead-in
        entry = -1  # the point of the CALL that entered the frame, when the walk got back to it
        for p in range(i - 1, -1, -1):
            q = points[p]
            deeper = len(q.stack) > depth and q.stack[:depth] == pt.stack  # a callee's run the frame entered
            if q.stack != pt.stack and not deeper:
                entry = p if q.stack == pt.stack[:-1] and q.enters == pt.unit else -1
                break  # before the frame's start
            if inside and (deeper or q.index not in lead):  # past the lead-in (a CALL is never in it)
                inside = False
                if self.cap is None or (walk and walk[-1].capacity >= self.cap):
                    break  # every block fits there: no point past it can be wanted
            if deeper:
                continue
            if inside:
                if q.frame:
                    a = ahead(p)
                    walk.append(Step(p, q.index, q.us, a, capacity(a, queued(issued, q.us))))
                continue
            if q.enters:
                if q.enters == pt.enters:
                    break  # a CALL of the same callee: its block taken there
                calls.append(p)
                guard = leads(pt.unit, q.index) | {q.index}  # its block is read in its lead-in: go on past it
            if q.frame:
                a = ahead(p)
                step = Step(p, q.index, q.us, a, capacity(a, queued(issued, q.us)))
                extended.append(step)
                if step.capacity >= cap and q.index not in guard:
                    break
        near = near_walk(points, entry, issued, ahead, cap) if entry >= 0 and self.cap is not None else ()
        inner = points[i + 1].stack if i + 1 < len(points) and len(points[i + 1].stack) > depth else ()
        self.blocks.append(
            Use(
                session,
                pt.unit,
                pt.index,
                i,
                pt.us,
                pt.enters,
                tuple(walk),
                leads.src(pt.unit, pt.index),
                tuple(extended),
                tuple(calls),
                pt.stack,
                not shown,
                near,
                points[entry].unit if near else "",
                inner,
            )
        )

    def _use(
        self,
        points: Sequence[Point],
        i: int,
        use: tuple[str, int, int],
        left: Mapping[str, int],
        issued: list[tuple[int, int, int]],
        bounds: Bounds,
    ) -> None:
        pt = points[i]
        asset, blocks, nbytes = use
        lo = left.get(asset, 0)
        ahead = bounds.upto(i)  # the deadline from an item: the least time to the use at any reading speed
        for p in range(i - 1, lo - 1, -1):
            via = target(points[p], pt)
            if via is None:  # its unit's run returned before the use
                continue
            at = points[p].us
            ahead_bytes = queued(issued, at)
            if ahead(p) >= needed_us(ahead_bytes + nbytes):
                q = points[p]
                kept = p == lo and asset in left  # where it leaves the scene: resident, it reads nothing
                self._place(
                    Placement(q.unit, q.index, asset, ahead(p) // 1000, blocks, kept, nbytes, False, frozenset({via}))
                )
                if not kept:
                    issued.append((pt.us, at, nbytes))
                return
        if asset in left and (via := target(points[left[asset]], pt)) is not None:
            q = points[left[asset]]
            d = ahead(left[asset]) // 1000
            self._place(Placement(q.unit, q.index, asset, d, blocks, True, nbytes, False, frozenset({via})))
            return
        if asset not in left:  # the session's start load (ruling W4-R16 S4)
            self.starts.append(Miss(pt.unit, pt.index, asset, nbytes, max(0, needed_us(nbytes) - ahead(0)), blocks))
            return
        self.short.append(Miss(pt.unit, pt.index, asset, nbytes, needed_us(nbytes) - ahead(0), blocks))
        via0 = target(points[0], pt)
        q = points[0]
        targets = frozenset({via0}) if via0 is not None else frozenset()
        self._place(Placement(q.unit, q.index, asset, ahead(0) // 1000, blocks, False, nbytes, False, targets))
        issued.append((pt.us, points[0].us, nbytes))


def start_load(points: Sequence[Point]) -> dict[str, int]:
    """A session's start load (asset -> blocks) as `Plan.session` plans it: the uses no item before them leaves time to
    read, which the session alone decides."""
    plan = Plan()
    plan.session(points)
    return {m.asset: m.blocks for m in plan.starts}


def queued(issued: Sequence[tuple[int, int, int]], at: int) -> int:
    """The bytes queued ahead of a read issued at `at` (us) for the use being planned: of the planned reads (due,
    issue, bytes; in order of use, so of due, none due after this use), those not due by then, whether issued by then
    or after (one issued after it but due before it takes the loader first, earliest deadline first: ruling LR-154)."""
    total = 0
    for due, _, b in reversed(issued):
        if due <= at:
            break
        total += b
    return total


def at_command_starts(placements: Iterable[Placement], units: Mapping[str, ir.Unit]) -> list[Placement]:
    """The placements each moved back to the first body item of the source command whose item it goes before (so a
    `PRELOAD` never parts two ops of one command: T-TRACE groups a command's steps), keeping its deadline (the read
    then has longer than it counts on); where two meet, the least deadline, with both one's targets."""
    out: dict[tuple[str, int, str], Placement] = {}
    for p in placements:
        body = units[p.unit].body
        k = p.index
        while k > 0 and _src(body[k]) is not None and _src(body[k - 1]) == _src(body[k]):
            k -= 1
        q = replace(p, index=k)
        old = out.get((q.unit, k, q.asset))
        if old is not None:
            best = q if q.deadline_ms < old.deadline_ms else old
            q = replace(best, kept=q.kept and old.kept, targets=q.targets | old.targets)
        out[(q.unit, k, q.asset)] = q
    return list(out.values())


def starts_command(body: Sequence[ir.Item], k: int) -> bool:
    """Whether body item `k` starts a source command (a frame may come before it), as `at_command_starts` reads it."""
    s = _src(body[k])
    return s is None or k == 0 or _src(body[k - 1]) != s


def _src(it: ir.Item) -> int | None:
    if isinstance(it, ir.Batch):
        return it.commit.src
    return it.src if isinstance(it, ir.Op) else None


class Flow:
    """A unit's control flow (see the module text): each body item's successors (the body's end: none)."""

    def __init__(self, unit: ir.Unit) -> None:
        body = unit.body
        labels = {it.name: k for k, it in enumerate(body) if isinstance(it, ir.Label)}
        n = len(body)
        self.body = body
        self.succ: list[tuple[int, ...]] = []
        for k, it in enumerate(body):
            nxt = (k + 1,) if k + 1 < n else ()
            if isinstance(it, ir.Op) and it.name in ("RET", "END"):
                self.succ.append(())
            elif isinstance(it, ir.Op) and it.name == "JUMP":
                self.succ.append((_label(labels, it),))
            elif isinstance(it, ir.Op) and it.name == "JUMP_IF":
                self.succ.append((*nxt, _label(labels, it)))
            else:
                self.succ.append(nxt)

    def reaches(self, x: int, targets: frozenset[int], memo: dict[int, bool]) -> bool:
        """Whether one of `targets` is reachable from item `x` (the targets themselves included); `memo` holds what
        earlier queries for these targets found (the items on a path to a target can reach one; every item reachable
        from an item that cannot, cannot either)."""
        got = memo.get(x)
        if got is not None:
            return got
        parent: dict[int, int] = {x: x}
        todo = deque([x])
        hit = None
        while todo:
            k = todo.popleft()
            if k in targets or memo.get(k) is True:
                hit = k
                break
            for y in self.succ[k]:
                if y not in parent and memo.get(y) is not False:
                    parent[y] = k
                    todo.append(y)
        if hit is None:
            memo.update(dict.fromkeys(parent, False))
            return False
        while True:
            memo[hit] = True
            if hit == x:
                return True
            hit = parent[hit]

    def command_starts(self, k: int) -> set[int]:
        """The items a release meant for item `k` goes before: `k` itself when it starts a command (a label: the item
        after it; the body's end: none), else the command's next items on every path."""
        out: set[int] = set()
        todo, seen = [k], set()
        while todo:
            x = todo.pop()
            if x in seen or x >= len(self.body):
                continue
            seen.add(x)
            it = self.body[x]
            if isinstance(it, ir.Label) or (x > 0 and _src(it) is not None and _src(self.body[x - 1]) == _src(it)):
                todo += self.succ[x]
                continue
            out.add(x)
        return out


def _label(labels: Mapping[str, int], o: ir.Op) -> int:
    t = o["target"]
    if not isinstance(t, ir.LabelRef) or t.name not in labels:
        raise PreloadError(f"{o.name} at {o.src}: a jump whose label the unit lacks")
    return labels[t.name]


def releases(placements: Iterable[Placement], units: Mapping[str, ir.Unit]) -> list[Placement]:
    """The releases of the pins the placements take (see the module text): `PRELOAD asset, 0, release` before every
    command start from which no target of the asset's `PRELOAD`s in that unit is reachable, entered from an item from
    which one is, on a path from a `PRELOAD` of it that has not met a use in the unit (a `CALL` target is passed)."""
    by: dict[tuple[str, str], list[Placement]] = {}
    for p in placements:
        if not p.release:
            by.setdefault((p.unit, p.asset), []).append(p)
    flows: dict[str, Flow] = {}
    out: dict[tuple[str, int, str], Placement] = {}
    for (unit, asset), ps in sorted(by.items()):
        flow = flows.get(unit) or flows.setdefault(unit, Flow(units[unit]))
        targets = frozenset(t for p in ps for t in p.targets)
        memo: dict[int, bool] = {}
        uses = {t for t in targets if not _is_call(flow.body[t])}  # a use in the unit spends the pin there
        seen: set[int] = set()
        todo = [p.index for p in ps]
        while todo:
            k = todo.pop()
            if k in seen:
                continue
            seen.add(k)
            if k in uses:
                continue
            for x in flow.succ[k]:
                if flow.reaches(x, targets, memo):
                    todo.append(x)
                    continue
                for at in flow.command_starts(x):
                    out[(unit, at, asset)] = Placement(unit, at, asset, 0, 0, False, 0, True)
    return list(out.values())


def _is_call(it: ir.Item) -> bool:
    return isinstance(it, ir.Op) and it.name == "CALL"


def at_items(placements: Iterable[Placement]) -> dict[tuple[str, int], list[Placement]]:
    """The placements by the body item they go before, each item's releases first, then in order of asset."""
    out: dict[tuple[str, int], list[Placement]] = {}
    for p in sorted(placements, key=lambda x: (x.unit, x.index, not x.release, x)):
        out.setdefault((p.unit, p.index), []).append(p)
    return out


class Checked:
    """What `check` measured over the sessions (an accumulator): the most blocks pinned and pending at once (with
    where), the most headers pinned and small slots taken at once, the loads read, the loads a session never used, the
    pins released unused, the violations and the assets pinned or preloading where INV-MEM-3 fails (`crowded`: pass 9's
    feedback to pass 6, ruling W4-R19)."""

    def __init__(self) -> None:
        self.most = 0
        self.most_at: tuple[str, int] = ("", -1)
        self.most_heads = 0  # the most headers pinned at once
        self.most_smalls = 0  # the most small slots taken at once
        self.reads = 0
        self.unused = 0
        self.released = 0
        self.violations: list[Violation] = []
        self.crowded: set[str] = set()


class Loader:
    """The loader of one session as `check` runs it (see the module text): its queue of reads, earliest deadline first
    chunk by chunk, the loads issued and not yet used (`pending`, asset -> blocks), when each read ended (`done`) and,
    with `log`, its reads and drops as events at the session's points (`ir.blocks` runs the loader again from them)."""

    def __init__(self, out: Checked, starts: Mapping[str, int], log: list[tuple[object, ...]] | None = None) -> None:
        self.out = out
        self.pending: dict[str, int] = dict(starts)
        self.queue: list[tuple[int, int, str, int, str, int]] = []  # (deadline us, issue us, asset, bytes, unit, index)
        self.free_at = 0  # the loader is busy until then (us)
        self.done: dict[str, int] = {}  # each asset's last read: when it ended (us)
        self.log = log

    def serve(self, until: int) -> None:
        """The loader up to `until`, chunk by chunk (resources.md section 3: between two chunk reads it re-picks the
        queue head): when it is free, a chunk of the read due first among those issued by then."""
        queue = self.queue
        while queue:
            now = max(self.free_at, min(q[1] for q in queue))
            if now > until:
                return
            got = min((q for q in queue if q[1] <= now), key=lambda q: (q[0], q[1], q[2]))
            k = queue.index(got)
            due, issue, asset, nbytes, unit, index = got
            self.free_at = now + -(-min(nbytes, CHUNK) // RATE)
            if nbytes > CHUNK:
                queue[k] = (due, issue, asset, nbytes - CHUNK, unit, index)
                continue
            queue.pop(k)
            self.done[asset] = int(self.free_at)
            if self.free_at > due:
                self.out.violations.append(
                    Violation(unit, index, "INV-IO-1", asset=asset, late_us=int(self.free_at - due))
                )

    def read_by(self, asset: str, us: int) -> bool:
        """Whether the read of `asset` has ended by `us` (no part of it still queued)."""
        return asset in self.done and self.done[asset] <= us and all(q[2] != asset for q in self.queue)

    def drop(self, asset: str) -> None:
        """What of `asset`'s read is still queued is dropped."""
        self.queue[:] = [q for q in self.queue if q[2] != asset]

    def place(self, pt: Point, p: Placement, prev: Mapping[str, int], point: int = 0) -> bool:
        """A `PRELOAD` run before item `pt` (the session's point `point`); whether the scene shows its asset there (its
        pin is used by the next frame that still shows it)."""
        pending = self.pending
        if p.release:  # unpinned; what of its read is still queued is dropped
            if pending.pop(p.asset, None) is not None:
                self.out.released += 1
                self.drop(p.asset)
                if self.log is not None:
                    self.log.append(("drop", point, pt.us, p.asset))
            return False
        if p.asset in prev or p.asset in pending or p.kept:
            pending.setdefault(p.asset, p.blocks)  # resident: it reads nothing and stays pinned until its use
            return p.asset in prev
        pending[p.asset] = p.blocks
        self.out.reads += 1
        read = (pt.us + p.deadline_ms * 1000, pt.us, p.asset, p.nbytes, pt.unit, pt.index)
        self.queue.append(read)
        if self.log is not None:
            self.log.append(("read", point, pt.us, *read[:1], *read[2:]))
        return False


def check(
    points: Sequence[Point],
    at: Mapping[tuple[str, int], Sequence[Placement]],
    out: Checked,
    starts: Mapping[str, int] = NO_CLIPS,
    slots: Mapping[str, str] = MappingProxyType({}),
    log: list[tuple[object, ...]] | None = None,
) -> None:
    """INV-MEM-3, INV-IO-1 and play's slots over one session (see the module text); `starts` its start load (asset ->
    blocks), `slots` the slot class of each asset held in play's own slots (`HEAD`, `SMALL`), `log` the list its
    loader's reads and drops go to (`Loader`)."""
    loader = Loader(out, starts, log)
    pending = loader.pending
    prev: Mapping[str, int] = {}
    shown: set[str] = set()  # pins of assets the scene showed where their PRELOAD ran: used by the next frame
    for n, pt in enumerate(points):
        loader.serve(pt.us)
        if pt.frame:  # a frame may come before this item: the pins of what it still shows are used
            for a in shown & prev.keys():
                pending.pop(a, None)
            shown.clear()
        shown.update(p.asset for p in at.get((pt.unit, pt.index), ()) if loader.place(pt, p, prev, n))
        for a in sorted((pt.pins.keys() - pt.base(prev).keys()) | pt.clips.keys()):
            if pending.pop(a, None) is None:
                out.violations.append(Violation(pt.unit, pt.index, "INV-IO-1", asset=a, late_us=UNLOADED))
            shown.discard(a)
        shown &= pt.pins.keys()  # one that left the scene before any frame stays pinned until its use
        total = sum(pt.pins.values()) + sum(b for a, b in pending.items() if a not in pt.pins)
        if total > out.most:
            out.most, out.most_at = total, (pt.unit, pt.index)
        if total > POOL:
            out.violations.append(Violation(pt.unit, pt.index, "INV-MEM-3", blocks=total))
            out.crowded.update(pt.pins.keys() | {a for a, b in pending.items() if b})
        heads = sum(1 for a in pending if slots.get(a) == HEAD)
        smalls = len(pt.smalls | {a for a in pending if slots.get(a) == SMALL})
        out.most_heads, out.most_smalls = max(out.most_heads, heads), max(out.most_smalls, smalls)
        if heads > HEAD_SLOTS:
            out.violations.append(Violation(pt.unit, pt.index, "head_slots", blocks=heads))
        if smalls > SMALL_SLOTS:
            out.violations.append(Violation(pt.unit, pt.index, "small_slots", blocks=smalls))
        prev = pt.pins
    loader.serve(1 << 62)
    out.unused += len(pending.keys() - (shown & prev.keys()))


def insert(
    units: Mapping[str, ir.Unit], at: Mapping[tuple[str, int], Sequence[Placement]]
) -> tuple[dict[str, ir.Unit], dict[str, tuple[int, ...]]]:
    """The units with each `PRELOAD` before its item (its releases first), and per unit that gained ops where each
    item of its old body (and its end) now starts (the ops inserted before it first)."""
    by_unit: dict[str, dict[int, list[Placement]]] = {}
    for (unit, index), ps in at.items():
        by_unit.setdefault(unit, {})[index] = list(ps)
    out = dict(units)
    moved: dict[str, tuple[int, ...]] = {}
    for name, inserts in sorted(by_unit.items()):
        u = units[name]
        for k in inserts:
            if not 0 <= k < len(u.body) or isinstance(u.body[k], ir.Label):
                raise PreloadError(f"unit {u.file_hash:016x} body item {k} is not an item a session runs")
        new: list[ir.Item] = []
        where: list[int] = []
        for k in range(len(u.body) + 1):
            where.append(len(new))
            for p in inserts.get(k, ()):
                if p.for_unit:
                    level = ir.UnitRef(p.for_unit)
                    new.append(
                        ir.op("PRELOAD_FOR", None, asset=ir.AssetRef(p.asset), unit=level, deadline=p.deadline_ms)
                    )
                    continue
                flags, deadline = (RELEASE, 0) if p.release else (PIN, p.deadline_ms)
                new.append(ir.op("PRELOAD", None, asset=ir.AssetRef(p.asset), deadline=deadline, flags=flags))
            if k < len(u.body):
                new.append(u.body[k])
        out[name] = replace(u, body=tuple(new))
        moved[name] = tuple(where)
    return out, moved
