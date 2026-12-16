# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work. Behaviour: the reference player's skip traces (`utsusemi trace --skip`), read as outputs.
"""The timeline's skip-mode run against the reference's skip traces (script.md section 7, rulings W3-R16, W3-R17 (6)):
each skip trace's commands matched by site to the skip-mode session of its scene on the reference's frame grid, and each
interval between matched commands compared in frames, the reference's clock adjusted by the carried shift as T-TRACE
adjusts it (`traceclock.Shift` on a skip trace: no deadline waits, the filter without time).

The trace's input lets the skip key go for a moment once a second (`player.input_script`), and the game sees it as its
own reads of the key show (the engine's `check_skip`, which its procedures call, census
b566d4fa0f3a2c1c:204-211, logged with its return, `tracecheck.Event.skip_reads`; a change is seen from the
second pass at or after the key's edge, report 99): a command runs in normal play when the game's read in force at its
start says so (its own first read, else the next, `normal_starts`), and what it starts runs on after the game reads
skipping again (a bust-shot change staged then keeps its time for the commit that runs it); the oracle's session is
given those commands (`normal_play`) and runs them in normal play too (rulings W3-R38, W3-R40: the input script is the
harness, the reads are the game). An interval is not compared when the game's read changes within it (a key-up moment:
it meets a span from one read to the next that differs from it, `changes`; the waiting engine primitives' early returns
count as reads of skipping, `game_reads`), when a choice, a menu or a wait for a click opened it (the player's time),
when the reference ran its message with the auto advance off (in normal play, waiting for input), or when its site met a
state the whole-game replay never reaches there (a scene entered by the reference's stub, ruling W3-R17 (4)). The
messages' pacing is measured on both clocks over the compared intervals: messages per frame and the frames after a
waiting message (the reference's own measurement, `tracecheck.skip_pacing`, counts its frame counter over all its
messages, key-up moments included). The check is T-TRACE's criterion (testing.md T-TRACE, rulings W3-R38, W3-R43 B1,
`tracecompare`): every compared interval's closing command at its frame offset from the last re-anchor (an interval not
compared, or one whose ops but the wait an adaptation that touches time covers, `covered`, re-anchors) within the
tolerance; the differences are facts."""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from collections.abc import Mapping, Sequence
from itertools import pairwise

from ..common import JsonObject, JsonValue
from ..gen import ops as g
from ..ir import model as ir
from . import tracecheck as tc
from . import traceclock as tclock
from . import tracecompare as tcmp
from .tracecompare import Interval

PLAYER_WAITS = frozenset({"CHOICE", "MENU", "WAIT_CLICK"})
Start = tuple[str, int, int]  # a command's site (file, offset) and start (ms)
# The game's query of skipping (folded: the lowering makes its return the `sys.skipping` operand of the JUMP_IF that
# consumes it, spec/bgi-coverage.toml 0x12c): its own read of the skip key is the trace's (ruling W3-R62 B1)
SKIP_QUERY = 0x12C
SKIPPING = ir.Val(g.ValKind.SYS, g.SysVal.SKIPPING)


def game_reads(evs: Sequence[tc.Event]) -> list[tuple[int, int]]:
    """The game's own reads of the skip key along a trace's commands `evs`, in the commands' order (time, value; 0:
    normal play): its procedures' `check_skip` returns (`tracecheck.Event.skip_reads`) and, as a read of skipping at its
    return, every waiting engine primitive (`tracecheck.WAITING_PRIMS`) that returned before its own time ran out: the
    engine ends such a wait at once when it sees the skip key (on the skip traces 103 such returns, each where the
    procedures' reads around it read skipping or change; ruling W3-R40)."""
    return [r for e in evs for r in _reads(e)]


def _reads(e: tc.Event) -> list[tuple[int, int]]:
    early = [
        (end, 1)
        for (name, args), (start, end) in zip(e.prims, e.prim_ms, strict=True)
        if (own := tc.own_time(name, args)) is not None and end < start + own
    ]
    return sorted([*e.skip_reads, *early], key=lambda r: r[0])


def normal_starts(evs: Sequence[tc.Event]) -> frozenset[Start]:
    """The commands of `evs` that run in normal play (the module text, ruling W3-R40): a command's own first
    `check_skip` read is 0; without one, the game's next read (`game_reads`: the first of the commands after it; with
    none, the last before it) is 0, or the game has not read the key yet (its procedures read it only where it lets the
    player skip). A command without a read of its own between two reads that differ ran in a mode the reads do not
    show: on the skip traces 65 such commands, the next read moving one compared interval to 0 that the last before it
    leaves at +1 (a path move that the reference ran without time)."""
    reads = [_reads(e) for e in evs]
    nexts: list[int | None] = []  # per command: the first read of the commands after it
    after: int | None = None
    for rs in reversed(reads):
        nexts.append(after)
        after = rs[0][1] if rs else after
    out: set[Start] = set()
    last: int | None = None
    for e, rs, nxt in zip(evs, reads, reversed(nexts), strict=True):
        read = e.skip_reads[0][1] if e.skip_reads else last if last is None or nxt is None else nxt
        if not read:
            out.add((e.file, e.off, e.t0))
        last = rs[-1][1] if rs else last
    return frozenset(out)


def normal_play(
    evs: Sequence[tc.Event], starts: frozenset[Start], units: Mapping[str, ir.Unit] | None = None
) -> dict[tuple[str, int], frozenset[int]]:
    """The trace's commands that run in normal play (`starts`, `normal_starts`), by site (file, offset) and
    occurrence (the n-th time the trace runs that site, from 1): the oracle's session runs them so
    (`ir.timeline.Timeline`'s `normal`); and a folded query of skipping in normal play (`SKIP_QUERY`) puts the JUMP_IF
    that consumes it in normal play at the same occurrence, so the session's branch reads the game's own read there
    (`units`: the first op after the query's site in its unit that reads `sys.skipping`; ruling W3-R62 B1: a key-up the
    game read there took the reference's path the other way)."""
    runs: Counter[tuple[str, int]] = Counter()
    out: dict[tuple[str, int], set[int]] = {}
    for e in evs:
        runs[(e.file, e.off)] += 1
        if (e.file, e.off, e.t0) not in starts:
            continue
        site = _consumer(units, e.file, e.off) if e.token == SKIP_QUERY and units is not None else (e.file, e.off)
        if site is not None:
            out.setdefault(site, set()).add(runs[(e.file, e.off)])
    return {k: frozenset(v) for k, v in out.items()}


def _consumer(units: Mapping[str, ir.Unit], unit: str, off: int) -> tuple[str, int] | None:
    """The site of the op that consumes the folded query of skipping at (`unit`, `off`): the first op after it in the
    unit that reads `sys.skipping` (None: the unit has none)."""
    u = units.get(unit)
    srcs = [
        o.src for o in (u.ops() if u is not None else ()) if o.src is not None and o.src > off and SKIPPING in o.args
    ]
    return (unit, min(srcs)) if srcs else None


def changes(reads: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """Where the game's read of the skip key changes (`reads`, `game_reads`): between two successive reads that differ,
    the span (ms) after the first up to the second, within which the game came to see the change."""
    return [(t1, t2) for (t1, r1), (t2, r2) in pairwise(reads) if r1 != r2]


def intervals(
    ms: Sequence[tclock.Match], spans: Sequence[tuple[int, int]], timed: frozenset[str] = frozenset()
) -> list[Interval]:
    """The intervals between the matched commands `ms`, each marked with the reason it is not compared, if any
    (`spans`: where the game's read of the skip key changes, `changes`: an interval that meets one is a key-up moment,
    ruling W3-R40; `timed`: the ops of the adaptations that touch time, `covered`), and the compared ones with their
    closing command's offset from the last re-anchor (`tracecompare.anchored`, ruling W3-R43 B1)."""
    starts = [u for u, _ in spans]

    def why(a: tclock.Match, b: tclock.Match) -> str | None:
        k = bisect_left(starts, b.ref_ms)  # the spans that start before b starts: the last reaches furthest
        if k and spans[k - 1][1] >= a.ref_ms:
            return "key_up"
        if set(a.ops) & PLAYER_WAITS:
            return "player_wait"
        if a.manual:
            return "normal_play_msg"
        if a.stub:
            return "stub_entry_state"
        return "adaptation" if covered(a, timed) else None

    return tcmp.anchored(ms, why)


def covered(m: tclock.Match, timed: frozenset[str]) -> bool:
    """Whether a conscious adaptation that touches time covers every op of the command's site but its wait (`timed`:
    those adaptations' ops): its interval is then the adaptation's, not compared, and its closing command re-anchors."""
    ops = set(m.ops) - {"WAIT_FX"}
    return bool(ops) and ops <= timed


def pacing(ivs: Sequence[Interval], waiting: frozenset[tuple[str, int]]) -> tuple[Counter[str], Counter[int]]:
    """The messages' pacing over one trace's compared intervals from its first matched message to its last, but those
    the player's time opens (a choice compared from its input holds the player's wait, ruling W3-R55 M2): the
    messages that open one, the frames of those intervals on our clock and on the reference's, the waiting messages
    the next command follows one frame later on each clock, and per waiting message whose next command is a message
    the frames to it on our clock less the reference's (`waiting`: the sites of the messages with their wait flag)."""
    at = [k for k, iv in enumerate(ivs) if iv.opens.token == tc.MSG]
    counts: Counter[str] = Counter()
    gaps: Counter[int] = Counter()
    for k in range(at[0], at[-1]) if at else ():
        iv = ivs[k]
        if iv.skipped is not None or set(iv.opens.ops) & PLAYER_WAITS:
            continue
        counts.update(frames_ours=iv.ours, frames_reference=iv.ref)
        m = iv.opens
        if m.token != tc.MSG:
            continue
        counts["msgs"] += 1
        if (m.file, m.off) in waiting:
            counts.update(waiting_msgs=1, one_frame_ours=iv.ours == 1, one_frame_reference=iv.ref == 1)
            gaps[iv.diff] += 1
    return counts, gaps


def classes(found: Sequence[Interval], name: object) -> JsonObject:
    """The compared intervals that differ, by class (the opening command's token and ops, the difference), with their
    count and one example site (`name`: unit name -> its file hash)."""
    n: Counter[str] = Counter()
    ex: dict[str, JsonValue] = {}
    assert callable(name)
    for iv in found:
        if iv.skipped is None and iv.diff:
            m = iv.opens
            c = f"{m.token:#05x} {'+'.join(sorted(set(m.ops)))} {iv.diff:+d}"
            n[c] += 1
            ex.setdefault(c, {"file_hash": name(m.file), "src": f"{m.off:#x}"})
    return {c: {"n": k, "example": ex[c]} for c, k in n.most_common()}
