# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""T-TRACE's criterion (`docs/design/testing.md` T-TRACE, ruling W3-R43 B1), shared by both checks: the auto traces'
(`cli.timeline.trace_check`) and the skip traces' (`skipcheck`).

A trace's matched commands (`traceclock.Match`, in order) form intervals, each compared or not: an interval the
player's time opened (a choice, a menu, a wait for a click, a message the reference ran with its auto advance off), one
whose site met a state the whole-game replay never reaches (a stub-entry state), one within which the game's read of
the skip key changed (a key-up moment, the skip check) and one whose ops an adaptation that touches time covers are not
compared: there the reference's own time is not the game's. Every compared interval's closing command is compared at
its frame offset from the last re-anchor, ours less the reference's: the frames from the anchor to it on our clock less
those on the reference's adjusted clock; the re-anchors are the trace's first matched command and the closing command
of every interval not compared. An offset beyond the tolerance fails. Comparing the interval lengths alone let a
systematic error of up to a frame per op pass (each interval within the tolerance, the drift unbounded); the offset
bounds the drift. The facts: the offsets' and the interval differences' histograms, per class (the opening command's
token and ops, and whether a voice paced it) the interval differences signed with their sum, per trace its drift (the
last offset and the extreme one), and where the offset first went beyond the tolerance, per class (the onsets)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from itertools import pairwise

from ..common import JsonObject, JsonValue
from .traceclock import Match

# Why an interval is not compared: the player's time, a stub-entry state, a key-up moment, an adaptation's ops
Why = Callable[[Match, Match], str | None]


@dataclass(frozen=True)
class Interval:
    """An interval between two consecutive matched commands of a trace: the command that opens it, the one that closes
    it, why it is not compared (None: compared) and, compared, its closing command's frame offset from the last
    re-anchor, ours less the reference's (None when not compared: its closing command is a re-anchor)."""

    opens: Match
    closes: Match
    skipped: str | None
    offset: int | None
    # the opening choice's options-up frame offset from the last re-anchor, ours less the reference's input-wait start
    # (None: no choice's wait; ruling W3-R55 M2)
    ready: int | None = None

    @property
    def ours(self) -> int:
        """The interval's frames on our clock."""
        return self.closes.ours_frame - self.opens.ours_frame

    @property
    def ref(self) -> int:
        """The interval's frames on the reference's adjusted clock."""
        return self.closes.ref_frame - self.opens.ref_frame

    @property
    def diff(self) -> int:
        """The interval's own difference in frames, ours less the reference's (a step of the offset)."""
        return self.ours - self.ref


def anchored(ms: Sequence[Match], why: Why) -> list[Interval]:
    """The intervals between consecutive matched commands `ms`, each with the reason it is not compared (`why`) and,
    compared, its closing command's offset from the last re-anchor (see the module text); a choice whose wait for the
    player the trace shows (`Match.wait`) has its options-up frame compared with the reference's input-wait start from
    the last re-anchor and re-anchors at the input only, its closing command compared from there (ruling W3-R55 M2)."""
    out: list[Interval] = []
    anchor = (ms[0].ours_frame, ms[0].ref_frame) if ms else (0, 0)
    for a, b in pairwise(ms):
        reason = why(a, b)
        ready = None if a.wait is None else (a.wait[0] - anchor[0]) - (a.wait[1] - anchor[1])
        if reason == "player_wait" and a.wait is not None:
            anchor, reason = (a.wait[2], a.wait[3]), None
        if reason is not None:
            anchor = (b.ours_frame, b.ref_frame)
            out.append(Interval(a, b, reason, None, ready))
        else:
            out.append(Interval(a, b, None, (b.ours_frame - anchor[0]) - (b.ref_frame - anchor[1]), ready))
    return out


def failing(ivs: Sequence[Interval], tolerance: int) -> list[Interval]:
    """The compared intervals whose closing command's offset, or whose opening choice's options-up offset, is beyond
    `tolerance` frames."""
    return [
        iv
        for iv in ivs
        if (iv.offset is not None and abs(iv.offset) > tolerance)
        or (iv.ready is not None and abs(iv.ready) > tolerance)
    ]


def onsets(ivs: Sequence[Interval], tolerance: int) -> list[Interval]:
    """The compared intervals at which the offset went beyond `tolerance` from within it (the previous compared
    command's offset, or the re-anchor's zero): where a drift or a single difference first fails."""
    out: list[Interval] = []
    last = 0
    for iv in ivs:
        if iv.offset is None:
            last = 0
            continue
        if abs(iv.offset) > tolerance >= abs(last):
            out.append(iv)
        last = iv.offset
    return out


def name(m: Match) -> str:
    """An interval's class: its opening command's token and ops, and whether a voice paced it."""
    return f"{m.token:#05x} {'+'.join(sorted(set(m.ops)))}{' voiced' if m.voiced else ''}"


def drift(ivs: Sequence[Interval], h: Callable[[str], str]) -> JsonObject:
    """One trace's drift: its last compared offset and its extreme one with the command it is at (`h`: unit name ->
    its file hash)."""
    compared = [iv for iv in ivs if iv.offset is not None]
    if not compared:
        return {"last": 0, "extreme": 0}
    top = max(compared, key=lambda iv: abs(iv.offset or 0))
    at: JsonValue = {"file_hash": h(top.closes.file), "src": f"{top.closes.off:#x}"}
    return {"last": compared[-1].offset, "extreme": top.offset, "at": at}


def facts(ivs: Sequence[Interval], tolerance: int, h: Callable[[str], str]) -> JsonObject:
    """The facts of a check's intervals (all its traces'; see the module text): the compared offsets' histogram, the
    compared intervals' differences' histogram, per class with any difference its differences (signed) and their sum
    (most negative first), the findings and their onsets per class with an example."""
    compared = [iv for iv in ivs if iv.offset is not None]
    steps: dict[str, Counter[int]] = {}
    for iv in compared:
        steps.setdefault(name(iv.opens), Counter())[iv.diff] += 1
    classes = sorted(
        ((sum(d * n for d, n in c.items()), k, c) for k, c in steps.items() if any(d for d in c)),
        key=lambda x: (x[0], x[1]),
    )
    first: Counter[str] = Counter()
    example: dict[str, JsonValue] = {}
    for iv in onsets(ivs, tolerance):  # across the re-anchors, each of which resets the offset (ruling W3-R55 m3)
        k = name(iv.opens)
        first[k] += 1
        example.setdefault(k, {"file_hash": h(iv.opens.file), "src": f"{iv.opens.off:#x}", "offset": iv.offset})
    return {
        "offset_frames": _hist(iv.offset or 0 for iv in compared),
        "choice_ready_offset_frames": _hist(iv.ready for iv in ivs if iv.ready is not None),
        "interval_frames_differ": _hist(iv.diff for iv in compared),
        "classes": {
            k: {"net": net, "frames": {f"{d:+d}": n for d, n in sorted(c.items()) if d}, "compared": sum(c.values())}
            for net, k, c in classes
        },
        "findings": len(failing(ivs, tolerance)),
        "onsets": {k: {"n": n, "example": example[k]} for k, n in first.most_common()},
    }


def _hist(values: Iterable[int]) -> JsonObject:
    c: Counter[int] = Counter(values)
    return {str(d): n for d, n in sorted(c.items())}
