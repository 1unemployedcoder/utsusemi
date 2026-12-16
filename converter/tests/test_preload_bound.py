# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The preload plan's deadline is the least time to the use at any reading speed (`ir.preload.Bounds`, ruling LR-66):
a wait on a change started before a `PRELOAD`, with a paced item (a player's wait) between, counts nothing (a slower
reader lets the change end: in auto mode a COMMIT_NOW that waited on running changes in fast reading waits none); a wait
on a change started from the `PRELOAD` on, or earlier in the same reading stretch, counts in full; the clock records
each such wait with the changes it ran on (`clock.Step.held`) and the session's points carry it and their pacing."""

from __future__ import annotations

from fractions import Fraction

from pinsets import FRAMES, ONE, TABLE, TILES, A, B, obj_set, tween, unit
from utsusemi.cli import preload as cp
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import preload, residency, span
from utsusemi.ir import timeline as tl

X = 16  # the used picture's blocks: 1 MiB, whose read needs 275.4 ms under the plan's rule


def pt(
    index: int, ms: int, held: tuple[int, int, int] | None = None, paced: bool = False, **pins: int
) -> preload.Point:
    """A point at `ms`; `held`: its wait ended at the first ms on a change from the second to the third ms."""
    wait = None if held is None else (held[0] * 1000, ((held[1] * 1000, held[2] * 1000),))
    return preload.Point("main", index, ms * 1000, dict(pins), held=wait, paced=paced)


def placed(points: list[preload.Point]) -> list[tuple[int, int]]:
    plan = preload.Plan()
    plan.session(points)
    return [(p.index, p.deadline_ms) for p in plan.placements.values()]


def test_a_wait_on_a_change_a_paced_item_parts_from_the_preload_counts_nothing() -> None:
    """Record 303's class: a change starts (item 0), the reader's wait follows (item 1, 500 ms at the minimum reading),
    then a COMMIT_NOW waits on that change until 1500 ms (item 3), then the use. On the minimum-reading clock item 3 is
    1000 ms ahead, but a reader slower by a second lets the change end first and reaches the use 0 ms after item 3: the
    PRELOAD goes before the reader's wait, where the change's whole time counts."""
    points = [pt(0, 0), pt(1, 0, paced=True), pt(2, 500), pt(3, 500, held=(1500, 0, 1500)), pt(4, 1500, x=X)]
    assert placed(points) == [(1, 1500)], (
        "minimum-reading bound: a PRELOAD's deadline counts a COMMIT_NOW's wait on a change a paced item parts from it"
    )


def test_a_wait_on_a_change_started_in_the_preloads_reading_stretch_counts() -> None:
    """No paced item between the change's start (item 0) and the PRELOAD (item 3): no reader can move them apart, so
    the wait counts what remains of the change on the clock (800 ms), as one on a change started at the PRELOAD does."""
    points = [pt(0, 0), pt(1, 0), pt(2, 200), pt(3, 200, held=(1000, 0, 1000)), pt(4, 1000, x=X)]
    assert placed(points) == [(3, 800)], "minimum-reading bound: a wait in the PRELOAD's own stretch was dropped"
    later = [pt(0, 0), pt(1, 0, paced=True), pt(2, 500), pt(3, 500, held=(1500, 500, 1500)), pt(4, 1500, x=X)]
    assert placed(later) == [(3, 1000)], "minimum-reading bound: a wait on a change started at the PRELOAD was dropped"


def test_the_clock_records_a_wait_on_earlier_changes_and_the_sessions_points_carry_it() -> None:
    """End to end on the clock: a COMMIT_NOW after the running changes (and a WAIT_FX, a sound wait, WAIT_UNTIL) records
    when its wait ended and the change it ran on; the session's points carry it and mark the player's wait paced; the
    plan then puts the picture's PRELOAD before the player's wait, not after it."""
    staged = int(g.ObjFlags.STAGED)
    after = int(g.CommitFlags.AFTER_RUNNING)
    u = unit(
        obj_set(1, A),
        tween(2, 2 * ONE, time=1500),
        ir.op("WAIT_CLICK", 3),
        ir.op(
            "OBJ_TWEEN", 4, obj=0, props=int(g.TweenProps.SCALE), x=0, y=0, scale=ONE, angle=0, opacity=0,
            time=ir.imm(0), curve_move=ir.CurveRef("c"), curve_rot=ir.CurveRef("c"), flags=staged, stop=0, stop_new=0,
        ),
        ir.op("COMMIT_NOW", 5, flags=after, tail=0),
        obj_set(6, B, obj=1),
    )  # fmt: skip
    pace = tl.Pacing({}, Fraction(45))
    steps = {st.src: st for st in tl.Timeline({"main": u}, pace, {}).run("main")}
    held = steps[5].held
    assert held is not None and held[1] == ((steps[2].us, steps[2].us + 1_500_000),), "the clock records no wait"
    pins = residency.Pins({"main": u.body}, {}, {}, [residency.Sizes(FRAMES, TABLE, TILES)], clock=span.Clock({}))
    clock = tl.Timeline({"main": u}, pace, {})
    points = cp._session({"main": u}, (clock, pins, cp._Played({}, {}, {})), "main", tl.first_offered)
    assert [p.paced for p in points] == [False, False, True, False, False, False, False]
    assert points[4].held == held
    plan = preload.Plan()
    plan.session(points)
    (got,) = [p for p in plan.placements.values() if p.asset == B.identity]
    assert got.index <= 2, "minimum-reading bound: the PRELOAD runs after the player's wait (body item 2)"


def test_each_wait_on_earlier_changes_records_the_change_it_ran_on() -> None:
    """`WAIT_FX` on a tween, a removal's record, `SE_WAIT` on a sound effect and `WAIT_UNTIL` on the timer base each
    record their end and the change's (start, end); a wait that does not wait records nothing."""
    snd = ir.AssetRef("src:s/e:0000000000000000")
    u = unit(
        obj_set(1, A),
        tween(2, 2 * ONE, time=300),
        ir.op("WAIT", 3, time=100, flags=0),
        ir.op("WAIT_FX", 4, target=0, flags=0),
        ir.op("SE_PLAY", 5, ch=0, asset=snd, volume=256, pan=0, flags=0),
        ir.op("SE_WAIT", 6, ch=0, fade=0),
        ir.op("TIMER_BASE", 7, advance=0),
        ir.op("WAIT_UNTIL", 8, time=200, dst=ir.Val(g.ValKind.LWORK, 1)),
        ir.op("OBJ_REMOVE", 9, obj=0, fade=400, flags=0, stop=0, stop_new=0, free=1),
        ir.op("WAIT_FX", 10, target=0, flags=0),
        ir.op("WAIT_FX", 11, target=0, flags=0),
    )
    steps = {
        st.src: st
        for st in tl.Timeline({"main": u}, tl.Pacing({snd.identity: Fraction(250)}, Fraction(45)), {}).run("main")
    }
    for src, start_src, length in ((4, 2, 300_000), (6, 5, 250_000), (8, 7, 200_000)):
        held = steps[src].held
        why = f"the clock records no wait (or not its change) for the wait at {src:#x}"
        assert held is not None and held[1] == ((steps[start_src].us, steps[start_src].us + length),), why
        assert held[0] == steps[src].us_end, why
    removal = steps[10].held
    assert removal is not None and removal[1][0][0] == steps[9].us and removal[0] == steps[10].us_end, (
        "the clock records no wait on the removal's record"
    )
    assert steps[11].held is None, "the clock records a wait that did not wait"


def test_a_stop_held_by_a_removals_record_records_the_removal() -> None:
    """An object op with `stop` meeting a taken removal's record holds until the record has ended: a wait on the
    earlier op's removal, recorded as one."""
    u = unit(
        obj_set(1, A),
        ir.op("OBJ_REMOVE", 2, obj=0, fade=300, flags=0, stop=0, stop_new=0, free=1),
        ir.op("WAIT", 3, time=50, flags=0),
        ir.op(
            "OBJ_SET", 4, obj=0, asset=B, x=0, y=0, scale=ONE, angle=0, origin_x=0, origin_y=0, opacity=255, key=16,
            blend=0, fade=0, flags=0, stop=1, stop_new=1, free=0, start=0,
        ),
    )  # fmt: skip
    steps = {st.src: st for st in tl.Timeline({"main": u}, tl.Pacing({}, Fraction(45)), {}).run("main")}
    held = steps[4].held
    assert held is not None and held[1] == ((steps[2].us, held[0]),) and held[0] >= steps[2].us + 300_000, (
        "the clock records no wait on the removal's record"
    )
