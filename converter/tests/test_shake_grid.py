# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The motion manager's tick grid (ruling W3-R45; script.md section 5): the session's shakes tick on a global grid of
its clock, every `tick` ms from its start, and the pass of each VM step, at its vblank, applies every tick due since
the previous step's, the first pass of a shake those due before its op included; a shake ends in the pass that applies
its last tick and a wait on it resumes a vblank later (utsusemi.ir.effects). The oracle's side: the reference's own
ticks read from its motion manager's offset calls in the background lines (utsusemi.bgi.tickgrid: the grid's phase,
each shake's first tick) and given to the oracle's session on the adjusted clock, anchored at the shake's command
(utsusemi.bgi.traceinputs.shake_ticks)."""

from __future__ import annotations

from dataclasses import replace
from fractions import Fraction

import pytest

from synthetic import PROGRAMS
from utsusemi.bgi import refclock, tickgrid, traceinputs
from utsusemi.bgi import tracecheck as tc
from utsusemi.bgi import traceclock as tclock
from utsusemi.common import JsonObject
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import timeline as tl

G = tl.PSP  # vblank k at k x 16 680 us
BG = int(g.Target.BACKGROUND)
M = PROGRAMS["motion_manager"]  # the motion manager by its synthetic name (conftest.py)


def _shake(src: int, count: int, segment: int = 2) -> ir.Op:
    return ir.op(
        "SHAKE", src, target=BG, amplitude=4, segment=ir.imm(segment), tick=4, decay=0, angle=0, spread=0,
        count=count, unit=1, seed=0, flags=0, distance=0,
    )  # fmt: skip


PACE = tl.Pacing({}, Fraction(45))


def run(*body: ir.Item, pacing: tl.Pacing = PACE) -> list[tl.Step]:
    u = ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 99)))
    return list(tl.Timeline({"main": u}, pacing, {}, grid=G).run("main"))


AT_V6 = ir.op("PAUSE", 1, yields=6, time=0, flags=0)  # to vblank 6 (100 080 us)
WAIT = ir.op("WAIT_FX", 3, target=BG, flags=int(g.WaitFlags.CLICKABLE))


def test_a_shake_ends_in_the_pass_that_applies_its_last_tick_and_its_wait_resumes_a_vblank_later() -> None:
    """At vblank 6 (100 080 us) the grid's ticks due since vblank 5 (83 400 us) are 84 000 ... 100 000 us: the shake's
    first pass, in its own step, applies all five before its op; a five-tick shake (two segments of two ticks and the
    first tick of the third) ends there and its wait resumes at vblank 7 (the op-anchored grid ended it at vblank 8: its
    fifth tick 20 ms after the op). A nine-tick shake's ninth tick (116 000 us) falls to vblank 7's pass, its wait
    resumes at vblank 8 (the op-anchored grid: vblank 9)."""
    five = run(AT_V6, _shake(2, 2), WAIT)
    assert five[1].us == G.time(6) and five[2].us_end == G.time(7)
    nine = run(AT_V6, _shake(2, 4), WAIT)
    assert nine[2].us_end == G.time(8)


def test_the_oracle_gives_the_references_own_ticks_anchored_at_the_shakes_command() -> None:
    """`Pacing.shake_ticks`: per site and occurrence of the shake's command its ticks as the frames after the one its
    command starts in and their offsets into their own frame; the session counts the shake's end from them (here the
    reference's first tick 2 ms after the frame's start, as after a silent pass): the fifth at 118 080 us falls to
    vblank 8's pass, the wait resumes at vblank 9 (the session's own grid: vblank 7)."""
    given = ((0, 2_000), (0, 6_000), (0, 10_000), (0, 14_000), (1, 1_320))
    paced = tl.Pacing({}, Fraction(45), shake_ticks={("main", 2): {1: given}})
    steps = run(AT_V6, _shake(2, 2), WAIT, pacing=paced)
    assert steps[2].us_end == G.time(9)
    other = tl.Pacing({}, Fraction(45), shake_ticks={("main", 2): {2: given}})  # another occurrence: the grid
    assert run(AT_V6, _shake(2, 2), WAIT, pacing=other)[2].us_end == G.time(7)


def test_a_settle_counts_from_the_ticks_its_steps_pass_applies() -> None:
    """SHAKE_STOP 30 ms after an endless shake started at vblank 6, in vblank 7's step: that step's pass applies the
    ticks due since vblank 6 (104 000 ... 116 000 us), the settle's two (8 ms) among them, and ends the shake; the wait
    after the stop resumes at vblank 8 (the op-anchored grid: the settle's second tick 6 ms after the stop, vblank
    9)."""
    stop = ir.op("SHAKE_STOP", 5, target=BG, settle=8)
    steps = run(AT_V6, _shake(2, 0), ir.op("WAIT", 4, time=30, flags=0), stop, WAIT)
    assert steps[3].us == G.time(6) + 30_000 and steps[4].us_end == G.time(8)


def _off(t: int, n: int, obj: int = 5, x: int = 1) -> list[JsonObject]:
    """A pass of the manager at `t`: `n` offsets of `obj` (one folded call) and its present."""
    call: JsonObject = {"ev": "op", "tid": 17, "pc": M, "n": "gfx0.obj_set_offset", "a": [obj, x, 0], "t": t}
    return [{**call, "x": n, "t1": t} if n > 1 else call, {"ev": "op", "tid": 17, "pc": M, "n": "gfx0.present", "t": t}]


# A record's passes at the boundaries from 100 ms on (the first after a silent pass at 96 ms), each applying the grid
# points of phase 2 since the one before (98; 102-114; 118-134; 138-150; 154-166; 170-182; 186-198); the passes at 150
# and 167 ms logged as one folded cycle of four offsets and a present
FOLD: JsonObject = {
    "ev": "cyc", "tid": 17, "t": 150, "t1": 167, "x": 2,
    "ops": [{"pc": M, "n": "gfx0.obj_set_offset", "a": [5, 0, 0], "x": 4}, {"pc": M, "n": "gfx0.present", "a": [0]}],
}  # fmt: skip
LINES: list[JsonObject] = [*_off(100, 1), *_off(117, 4), *_off(134, 5), FOLD, *_off(184, 4), *_off(200, 4)]


def test_the_references_grid_phase_and_a_shakes_ticks_from_the_managers_offset_calls() -> None:
    """`tickgrid`: the passes (a fold's repetitions each a pass, at the next boundary, the last at its `t1`); the one
    phase that explains every pass of the record between two of its own (phase 2: the counts 4, 5, 4, 4, 4); a shake
    command at 98 ms: its first tick the c-th grid point back from its first pass (c = 1 at 100 ms: 98), its ticks
    through its record's last pass (200 ms: 198), each with the pass that applied it."""
    ps = tickgrid.passes(LINES, "t")
    assert [(p.time, p.offsets) for p in ps] == [
        (100, ((5, 1),)), (117, ((5, 4),)), (134, ((5, 5),)), (150, ((5, 4),)), (167, ((5, 4),)), (184, ((5, 4),)),
        (200, ((5, 4),)),
    ]  # fmt: skip
    assert tickgrid.phase(ps, [98], [], "t") == 2
    passes = (100, 117, 134, 150, 167, 184, 200)
    assert tickgrid.shake_ticks(ps, 2, 98) == tuple((d, next(p for p in passes if p >= d)) for d in range(98, 199, 4))
    assert tickgrid.shake_ticks(ps, 2, 300) == ()  # no pass within a frame: the command made no record
    one = [*LINES[:2], *_off(117, 3), *LINES[4:]]  # a count no phase explains
    with pytest.raises(tickgrid.TickGridError, match="0 phases"):
        tickgrid.phase(tickgrid.passes(one, "t"), [98], [], "t")
    camera: JsonObject = {"ev": "op", "tid": 17, "pc": M, "n": "gfx1.obj_get_param", "a": [1, 3], "t": 90}
    with pytest.raises(tickgrid.TickGridError, match="camera"):
        tickgrid.passes([camera, *LINES], "t")


def test_the_references_ticks_go_to_the_oracles_session_on_the_adjusted_clock_anchored_at_their_shake() -> None:
    """`tracecheck.Event.ticks` (each command's share by the pass that applied the tick, `tickgrid.by_line`) on the
    adjusted clock, the instant less the shift in force at that pass (a 10 ms load before them moves them 10 ms
    earlier), anchored at their shake's command by its site and occurrence, as the frames after the one it starts in on
    the adjusted clock and the offset into their own frame (us, rounded up); an unmatched shake's ticks give nothing."""
    lines = [
        {"ev": "cmd", "file": "A", "off": "0x10", "token": "0x110", "t0": 80, "t1": 98},
        {"ev": "cmd", "file": "A", "off": "0x20", "token": "0x232", "t0": 98, "t1": 120},
        {"ev": "cmd", "file": "A", "off": "0x30", "token": "0x110", "t0": 120, "t1": 300},
    ]
    shares = tickgrid.by_line(lines, [0, 1, 2], LINES, "t")  # type: ignore[arg-type]
    key, passes = ("a", 0x20, 98), (100, 117, 134, 150, 167, 184, 200)
    applied = [(key, d, next(p for p in passes if p >= d)) for d in range(98, 199, 4)]
    assert shares == {1: tuple(applied[:5]), 2: tuple(applied[5:])}  # the passes at 100 and 117 ms in the second
    load = (("snd.se_load_ex", (16,), 0, 10), ("snd.se_play", (16,), 10, 10))
    mine = ("main", 2, 98)
    evs = [
        tc.Event("main", 1, 0x110, 0, 98, 0, 0, (0,), None, tuple(p[:2] for p in load), tuple(p[2:] for p in load)),
        replace(tc.Event("main", 2, 0x232, 98, 120, 0, 0, (0,), None, ()), ticks=((mine, 98, 100),)),
        replace(tc.Event("main", 3, 0x110, 120, 300, 0, 0, (0,), None, ()), ticks=((mine, 122, 134),)),
    ]
    evs = [replace(e, rounds=((0, refclock.rounding(0)),)) for e in evs]
    steps = [tl.Step("main", k, e.off, "X", k, k, tl.Assets()) for k, e in enumerate(evs)]
    shift = tclock.Shift({})
    ms, _ = tclock.match(evs, steps, shift=shift)
    assert shift.ticks == [(mine, 98, Fraction(88)), (mine, 122, Fraction(112))]
    # the shake starts at 88 ms adjusted, in frame 5 (83.33 ms): 88 ms 4.67 ms into it, 112 ms 1 frame later, 12 ms in
    assert traceinputs.shake_ticks(evs, ms, shift.ticks) == {("main", 2): {1: ((0, 4_667), (1, 12_000))}}
    assert traceinputs.shake_ticks(evs, ms[:1], shift.ticks) == {}
    assert shift.fresh().ticks == []
