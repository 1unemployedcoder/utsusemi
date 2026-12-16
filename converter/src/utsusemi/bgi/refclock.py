# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: the reference player's traces (`utsusemi trace`), read as outputs; OpenBGI's documentation of
# its test host (docs/dev/testing.md, docs/dev/vm.md: format documentation, style.md L-CR-5).
"""The reference's clock and the instant each of its logged times stands for (`docs/design/testing.md` T-TRACE, ruling
W3-R39).

The reference player runs the engine on a clock of its own that counts whole ms and moves only between passes
(OpenBGI's docs dev/testing.md: the clock starts at 0 and moves only between frames; dev/vm.md: one pass of every
thread per frame). Its traces show the rule: a pass that presents nothing costs 2 ms, and a pass that presents ends
at the first boundary of the reference's 1000 / fps grid after its start, rounded up to the whole ms (on every trace:
the logged times between which nothing presented lie a whole number of 2 ms passes apart, and the script's pass after
its own present resumes at that rounded boundary, measured in report 99). So after the clock has jumped to a boundary
it runs that boundary's rounding (0, 1/3 or 2/3 ms) ahead of exact time until its next jump, and a logged whole ms t
stands for the instant t less the rounding of the boundary the clock last jumped to (`Clock.instant`). The present
counter every logged call carries (`f`) says how many passes presented between two logged times; the last of them
jumped to the latest boundary from which the later time is reached by whole 2 ms passes. Where two such boundaries
remain (a span in which presents happened and nothing was logged: a typing call's cursor, a wait's other threads), the
later one is taken: the rounding there is the trace's ambiguity, counted (`Clock.ambiguous`); a span with presents for
which no boundary qualifies keeps the rounding in force, counted (`Clock.unresolved`; both in T-TRACE's facts).

T-TRACE keeps the reference's decisions on its whole-ms clock (where its passes end, which frame an event runs in on
its own grid) and takes every time it carries into the clean clock (an event's start, a cost, the start of a wait
that re-syncs the carried shift, a condition) as its instant (`traceclock.Shift`)."""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Iterable
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise

from ..gen import tests as gt

GRID = Fraction(1000, gt.CHECK_T_TRACE_REFERENCE_FPS)  # the reference's frame (ms)
SILENT_PASS_MS = 2  # what a pass that presents nothing costs the reference's clock


def boundary(k: int) -> int:
    """The reference's clock at its k-th boundary: the boundary rounded up to the whole ms."""
    return math.ceil(k * GRID)


def rounding(k: int) -> Fraction:
    """How far the reference's clock runs ahead of exact time after it jumped to its k-th boundary (ms)."""
    return boundary(k) - k * GRID


@dataclass(frozen=True)
class Clock:
    """A trace's clock: each jump to a boundary, as the whole ms it jumped to and that boundary's rounding, in order;
    how many of the jumps the trace leaves ambiguous (two boundaries qualify: the later one taken) and how many spans
    with presents no boundary qualifies for (the pass model does not hold there: no jump, the rounding stays)."""

    jumps: tuple[tuple[int, Fraction], ...] = ()
    ambiguous: int = 0
    unresolved: int = 0

    def rounding_at(self, ms: int) -> Fraction:
        """The rounding in force at the logged time `ms`: the last jump's at or before it (0 before the first)."""
        k = bisect_right(self.jumps, (ms, Fraction(2)))
        return self.jumps[k - 1][1] if k else Fraction(0)

    def instant(self, ms: int) -> Fraction:
        """The instant (exact ms) the logged whole ms `ms` stands for."""
        return ms - self.rounding_at(ms)

    def window(self, start: int, end: int) -> tuple[tuple[int, Fraction], ...]:
        """The jumps in force from `start` to `end`: the last at or before `start` and those up to `end`."""
        a = max(0, bisect_right(self.jumps, (start, Fraction(2))) - 1)
        b = bisect_right(self.jumps, (end, Fraction(2)))
        return self.jumps[a:b]


def instant(jumps: tuple[tuple[int, Fraction], ...], ms: int) -> Fraction:
    """`Clock.instant` over a window of jumps (`Clock.window`)."""
    return Clock(jumps).instant(ms)


def infer(points: Iterable[tuple[int, int]]) -> Clock:
    """A trace's clock from its logged times and present counters (`points`: (ms, presents so far)), by the pass
    model of the module text: where the counter moved by m between two logged times a and t, the last jump went to a
    boundary k in (a, t] with at least m boundaries in (a, k] (one per present) and t a whole number of silent passes
    after it; of those, the latest (the rounding of the others counted as ambiguous); none: counted as unresolved."""
    jumps: list[tuple[int, Fraction]] = []
    ambiguous = unresolved = 0
    ordered = sorted(set(points))
    for (a, fa), (t, ft) in pairwise(ordered):
        m = ft - fa
        if m <= 0 or t <= a:
            continue
        lo, hi = math.floor(a / GRID) + 1, math.floor(t / GRID)  # the boundaries after a, up to t
        # the roundings repeat every 6 boundaries (3 for the rounding, 2 for the parity): the latest 6 decide
        ks = [k for k in range(hi, max(lo + m - 1, hi - 5) - 1, -1) if (t - boundary(k)) % SILENT_PASS_MS == 0]
        if not ks:  # nothing qualifies: the pass model does not hold there; the rounding stays as it was
            unresolved += 1
            continue
        ambiguous += len({rounding(k) for k in ks}) > 1
        jumps.append((boundary(ks[0]), rounding(ks[0])))
    return Clock(tuple(jumps), ambiguous, unresolved)
