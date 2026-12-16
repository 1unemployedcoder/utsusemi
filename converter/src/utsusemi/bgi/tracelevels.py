# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: analysis note A-16 (the reference's present requests; rulings W3-R49, W3-R52, W3-R59); the
# reference player's traces and their background lines, read as outputs.
"""T-TRACE's running effects on the two clocks (`traceclock.Shift`; analysis note A-16): the timeline's changes, each
paired with the reference's own object wait of the same time in the trace's background lines (`sides.Background.waits`;
a commit's change only with a bust-shot controller's path wait, any other only with another thread's, ruling W3-R52),
and their present requests about a message's typing call on the reference's clock and on the clean one, which a
message's advance reads (`msgpolls.sources`).

A paired change runs on the reference's clock from its wait's start to the reference's own end of that wait: its end
step, or where the game's motion manager stopped its worker (`sides`: a stop of the object's motion by a later command,
ruling W3-R59); on the clean clock from its start's instant less the shift in force there (`place`), for its own time as
the reference ran it (the change runs in real time from its start, as a sound plays from its anchor). A level change
(`presents.STEPS`) requests on its level's steps up to its end; a change the original drives by its progress or a
moving fixed-point path (`presents.EVERY`) on every pass through its end; a commit's change that ran to its end also in
the pass after its end step's, where its bust-shot controller presents as its path wait returns (`Request.after`)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from fractions import Fraction

from ..ir import presents
from ..ir.clock import Grid
from ..ir.presents import Request
from . import curves

# The timeline's change and the reference's wait that runs it come with the same command or within the commands after
# it (the motion manager's worker calls the wait in the pass in which the command's procedure wrote its record,
# analysis note A-16 section 3.1: the next command may start in that pass); and how far past the reference's own return
# a message's clean advance may run (its changes' steps are placed that far)
PAIR_COMMANDS = 3
LEVEL_MARGIN_US = 2_000_000

Steps = tuple[
    list[int], list[tuple[int, int]]
]  # the requests' points (`textpoll.stepped`) and spans presenting every pass

__all__ = ["LEVEL_MARGIN_US", "PAIR_COMMANDS", "Changes", "Paired", "Steps"]


@dataclass(frozen=True)
class Paired:
    """A timeline change paired with the reference's wait (`Changes.pair`): the wait's start and the reference's own end
    of it (ms; its end step, or where its worker was stopped), the change, and its start on the clean clock (us; None
    until placed)."""

    start: int
    end: int
    change: Request
    at: int | None = None

    @property
    def ran(self) -> bool:
        """Whether the reference's wait ran to its own time (its end step), not stopped sooner."""
        return self.end >= self.start + self.change.total


class Changes:
    """The timeline's changes not yet paired with the reference's waits (each with the count of commands fed when it
    came) and the paired ones (an accumulator fed the trace's commands in order, `feed`)."""

    def __init__(self) -> None:
        self.unpaired: list[tuple[Request, int]] = []
        self.paired: list[Paired] = []
        self.fed = 0
        self.offered = 0  # how many of the current command's waits `pair` has looked at

    def feed(self, levels: Sequence[Request]) -> None:
        """A new command, the changes the timeline's ops at its site started (`levels`): those that came more than
        `PAIR_COMMANDS` commands ago unpaired are dropped."""
        self.fed, self.offered = self.fed + 1, 0
        self.unpaired = [(r, n) for r, n in self.unpaired if self.fed - n < PAIR_COMMANDS]
        self.unpaired += [(r, self.fed) for r in levels]

    def pair(self, waits: Sequence[tuple[int, int, bool, int]], upto: int) -> None:
        """Pair the unpaired changes with the current command's waits (`Event.waits`: start, own time, whether a
        bust-shot controller waits in it, the reference's own end; ms) that started by `upto`, in order: a change with
        the first wait of its own time whose kind (a controller's or another thread's) is its own (`Request.staged`)."""
        for t, own, controller, end in waits[self.offered :]:
            if t > upto:
                break
            self.offered += 1
            k = next((i for i, (r, _) in enumerate(self.unpaired) if (r.total, r.staged) == (own, controller)), None)
            if k is not None:
                self.paired.append(Paired(t, end, self.unpaired.pop(k)[0]))

    def place(self, clean: Callable[[int], int], before: int | None = None) -> None:
        """Place the paired changes not yet placed on the clean clock (those that started before the logged time
        `before`; None: all): `clean` gives a logged time's clean time (us; its instant less the shift in force
        there)."""
        self.paired = [
            p if p.at is not None or (before is not None and p.start >= before) else replace(p, at=clean(p.start))
            for p in self.paired
        ]

    def prune(self, t0: int) -> None:
        """Drop the changes the reference ended before the logged time `t0`."""
        self.paired = [p for p in self.paired if p.end >= t0]

    def reference(self, out: tuple[int, int], ref: Grid, lead_us: int) -> Steps:
        """The paired changes' requests about a typing call (`out`: its start and return, logged ms) on the reference's
        clock (`ref`: its boundaries in ms): each level change's steps up to its end, in (start - `lead_us`, return +
        `lead_us`], and the runners' presents in the pass after their end steps' (the boundary after the first at or
        after the change's end, `ir.threads`), as logged ms; the spans (start, end] of those that present every
        pass."""
        points: list[int] = []
        spans: list[tuple[int, int]] = []
        for p in self.paired:
            r = p.change
            if r.after and p.ran:
                points.append(ref.yields(ref.at(p.start + r.total)))
            if r.kind == presents.EVERY:
                spans.append((p.start, p.end))
                continue
            own = replace(r, start=p.start * 1000, natural=(p.start + r.total) * 1000)
            got = presents.changes(own, out[0] * 1000 - lead_us, out[1] * 1000 + lead_us, curves.factor)
            points.extend(-(-x // 1000) for x in got if x <= p.end * 1000)
        return sorted(points), spans

    def clean(self, out: tuple[int, int], start: int, grid: Grid, lead_us: int) -> Steps:
        """The paired changes' requests as `reference`, on the clean clock (`grid`, us) from the call's clean start
        `start` (us) over the call's span and `LEVEL_MARGIN_US` beyond: each change from its clean start, for its time
        as the reference ran it (to its end step, or to where its worker was stopped)."""
        points: list[int] = []
        spans: list[tuple[int, int]] = []
        span = (out[1] - out[0]) * 1000 + LEVEL_MARGIN_US
        for p in self.paired:
            r, at = p.change, p.at
            if at is None:  # not yet placed (a change paired in the call itself: placed after its typing)
                continue
            end = at + (p.end - p.start) * 1000
            if r.after and p.ran:
                points.append(grid.yields(grid.at(at + r.total * 1000)))
            if r.kind == presents.EVERY:
                spans.append((at, end))
                continue
            mine = replace(r, start=at, natural=at + r.total * 1000)
            points.extend(x for x in presents.changes(mine, start - lead_us, start + span, curves.factor) if x <= end)
        return sorted(points), spans


def lead(grid: Fraction) -> int:
    """How far before a typing call's start (us) the changes' steps are placed: two frames of the reference's `grid`
    (ms)."""
    return int(grid * 2000)
