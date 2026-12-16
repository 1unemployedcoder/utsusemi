# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: the reference player's traces (`utsusemi trace`), read as outputs.
"""The trace's inputs to T-TRACE's oracle session (`docs/design/testing.md` T-TRACE): the reference's rain redraws
(ruling W3-R40) and its motion manager's ticks of each traced shake (ruling W3-R45), each on the adjusted clock
(`traceclock.Shift.redraws`, `Shift.ticks`) and anchored at the matched commands (`traceclock.match`), as the session
places them (`ir.clock.Pacing.rain_dues`, `Pacing.shake_ticks`), the reference's frame sequences, which the session
checks against its own (`Pacing.seq_anchors`, rulings W3-R59, W3-R62: the session runs its own frames), the reference's
resume frame after each of the player's waits (ruling W3-R53, `Pacing.resumes`), and the state its scene was entered
with (`state`, ruling W3-R60)."""

from __future__ import annotations

import math
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Sequence
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING

from ..gen import ops as g
from . import player, tickgrid
from .skipcheck import PLAYER_WAITS
from .tracecheck import GRID, Event, frame_of
from .traceclock import Match

if TYPE_CHECKING:
    from ..ir.clock import Step

RainDues = dict[tuple[str, int], dict[int, tuple[tuple[int, int, int], ...]]]


def dues(evs: Sequence[Event], ms: Sequence[Match], times: Sequence[tuple[int, Fraction]]) -> RainDues:
    """The reference's rain redraws (`Shift.redraws`, ruling W3-R40) on its adjusted clock for the oracle's session
    (`ir.clock.Pacing.rain_dues`): each anchored at the last matched command (`ms`, matched from `evs`) that started at
    or before it, by that command's site and occurrence (the n-th time the trace runs the site, as the session counts
    its runs), as the
    frames after the one the command starts in on the adjusted clock, its offset into its own frame (us, rounded up)
    and its time on the reference's engine clock (ms), against which the session checks its own rain's grid
    (`ir.threads.Threads.rain_fit`, ruling W3-R55 M1)."""
    runs: defaultdict[tuple[str, int], int] = defaultdict(int)
    occurrence: list[int] = []  # per match: the occurrence of its site
    for e in evs:
        runs[(e.file, e.off)] += 1
        k = len(occurrence)
        if k < len(ms) and (ms[k].file, ms[k].off, ms[k].ref_ms) == (e.file, e.off, e.t0):
            occurrence.append(runs[(e.file, e.off)])
    starts = [m.ref_ms for m in ms]
    out: defaultdict[tuple[str, int], defaultdict[int, list[tuple[int, int, int]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for d, at in times:
        k = bisect_right(starts, d) - 1
        if k >= 0:
            m, frame = ms[k], frame_of(at)
            out[(m.file, m.off)][occurrence[k]].append((frame - m.ref_frame, math.ceil((at - frame * GRID) * 1000), d))
    return {site: {n: tuple(v) for n, v in by.items()} for site, by in out.items()}


ShakeTicks = dict[tuple[str, int], dict[int, tuple[tuple[int, int], ...]]]


def shake_ticks(
    evs: Sequence[Event], ms: Sequence[Match], ticks: Sequence[tuple[tickgrid.Key, int, Fraction]]
) -> ShakeTicks:
    """The reference's motion-manager ticks of each traced shake on its adjusted clock (`Shift.ticks`) for the oracle's
    session (`ir.clock.Pacing.shake_ticks`, ruling W3-R45): anchored at the shake's command where it is matched (`ms`,
    matched from `evs`), by its site and occurrence (the n-th time the trace runs the site, as the session counts its
    runs), each as the frames after the one the command starts in on the adjusted clock and its offset into its own
    frame (us, rounded up), in order; a command not matched gives none (the session's own grid)."""
    runs: defaultdict[tuple[str, int], int] = defaultdict(int)
    anchors: dict[tickgrid.Key, tuple[Match, int]] = {}
    k = 0
    for e in evs:
        runs[(e.file, e.off)] += 1
        if k < len(ms) and (ms[k].file, ms[k].off, ms[k].ref_ms) == (e.file, e.off, e.t0):
            anchors[(e.file, e.off, e.t0)] = (ms[k], runs[(e.file, e.off)])
            k += 1
    out: defaultdict[tuple[str, int], defaultdict[int, list[tuple[int, int]]]] = defaultdict(lambda: defaultdict(list))
    for key, _, at in ticks:
        if key in anchors:
            m, n = anchors[key]
            frame = frame_of(at)
            out[(m.file, m.off)][n].append((frame - m.ref_frame, math.ceil((at - frame * GRID) * 1000)))
    return {site: {n: tuple(sorted(v)) for n, v in by.items()} for site, by in out.items()}


SeqAnchors = dict[tuple[str, int], dict[int, tuple[int, tuple[int, ...], tuple[int, ...]]]]


def seq_anchors(
    evs: Sequence[Event], ms: Sequence[Match], sequences: Sequence[tuple[tickgrid.Key, int, list[int], list[int]]]
) -> SeqAnchors:
    """The reference's frame sequences (`Shift.sequences`) for the oracle's session to check against its own rate
    (`ir.clock.Pacing.seq_anchors`, ruling W3-R59): each one's anchor and its frames' decodes and presents after it on
    the reference's engine clock (ms), by the site and occurrence (the n-th time the trace runs the site, as the session
    counts its runs) of the matched command it fell in (`ms`, matched from `evs`); a command not matched gives none."""
    runs: defaultdict[tuple[str, int], int] = defaultdict(int)
    anchors: dict[tickgrid.Key, tuple[Match, int]] = {}
    k = 0
    for e in evs:
        runs[(e.file, e.off)] += 1
        if k < len(ms) and (ms[k].file, ms[k].off, ms[k].ref_ms) == (e.file, e.off, e.t0):
            anchors[(e.file, e.off, e.t0)] = (ms[k], runs[(e.file, e.off)])
            k += 1
    out: SeqAnchors = {}
    for key, t, decodes, presents in sequences:
        if key in anchors:
            m, n = anchors[key]
            out.setdefault((m.file, m.off), {})[n] = (t, tuple(decodes), tuple(presents))
    return out


Resumes = dict[tuple[str, int], dict[int, tuple[int, int]]]


def player_wait(m: Match) -> bool:
    """Whether the matched command `m` opens the player's time: a choice, a menu, a wait for a click, or a waiting
    message the reference ran with its auto advance off (both checks re-anchor after it, `tracecompare`)."""
    return bool(set(m.ops) & PLAYER_WAITS) or m.manual


def resumes(evs: Sequence[Event], ms: Sequence[Match], steps: Sequence[Step]) -> Resumes:
    """The reference's resume after each of the player's waits for the oracle's session (`ir.clock.Pacing.resumes`,
    ruling W3-R53: the origin alignment of ruling W3-R52 at every re-anchor where the session waits for the player):
    for each matched command (`ms`, matched from `evs` to the session's `steps`) that opens the player's time
    (`player_wait`), the frame its wait should end at so that the next matched command starts in the frame the
    reference's does on the adjusted clock: where the session's wait ended plus the frames the next command's start
    lies behind the reference's, by the opening command's site and occurrence (the n-th time the trace runs the site,
    as the session counts its runs)."""
    runs: defaultdict[tuple[str, int], int] = defaultdict(int)
    occurrence: list[int] = []  # per match: the occurrence of its site
    for e in evs:
        runs[(e.file, e.off)] += 1
        k = len(occurrence)
        if k < len(ms) and (ms[k].file, ms[k].off, ms[k].ref_ms) == (e.file, e.off, e.t0):
            occurrence.append(runs[(e.file, e.off)])
    out: Resumes = {}
    for k, (a, b) in enumerate(pairwise(ms)):
        site = steps[a.step : a.step + len(a.ops)]
        own = [st for st in site if st.op in PLAYER_WAITS] or [st for st in site if a.manual and st.op == "MSG"]
        if player_wait(a) and own:  # a choice whose input the trace shows ends at the input's (ruling W3-R55 M2)
            mine = own[0].chosen if own[0].chosen is not None else own[0].end  # a choice's wait ends at its input
            at = (mine + b.ref_frame - b.ours_frame, 0) if a.wait is None else (a.wait[3], a.wait[4])
            out.setdefault((a.file, a.off), {})[occurrence[k]] = at
    return out


# The game's variables in the state a trace's scene was entered with, by region (`player.GLOBAL_REGION`,
# `player.LOCAL_REGION`, census 0e9dec63fbc73d2b sub_1a28-sub_1cc8): the flags' bits, then the work words
# (32-bit, little-endian, signed)
_FLAGS = (
    (player.GLOBAL_REGION, g.ValKind.GFLAG, 256, g.ValKind.GWORK, 64),
    (player.LOCAL_REGION, g.ValKind.LFLAG, 2048, g.ValKind.LWORK, 256),
)
STATE_IN = "state-in.txt"


def state(folder: Path) -> dict[tuple[int, int], int]:
    """The state a trace's scene was entered with (ruling W3-R60): the flags and work words the reference's machine was
    given when the scene's first command was dispatched (`STATE_IN` beside the trace, a playthrough's state at the
    scene, `player`), global and local, as the oracle's session's variables (`ir.replay.Var` to value; the ones not
    zero); none when the trace has no state (a scene entered with the fresh game's, all zero)."""
    path = folder / STATE_IN
    if not path.is_file():
        return {}
    regions = player.parse_state(path.read_text(encoding="utf-8"))
    out: dict[tuple[int, int], int] = {}
    for (at, size), flag, flags, word, words in _FLAGS:
        data = regions.get(at)
        if data is None or len(data) != size:
            continue
        for i in range(flags):
            if data[i >> 3] >> (i & 7) & 1:
                out[(int(flag), i)] = 1
        base = (flags + 7) // 8
        for i in range(words):
            v = int.from_bytes(data[base + 4 * i : base + 4 * i + 4], "little", signed=True)
            if v:
                out[(int(word), i)] = v
    return out
