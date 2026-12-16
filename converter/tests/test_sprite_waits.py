# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Ruling W3-R37: a waiting sprite command waits on its own motion record (census 76c05c2cc51479f7:770-801,
:841-863; 30f97d339010e6cb:11-21; e8937c67f29cb361:35-51). The lowering: a set-up with a positive fade, its WAIT_FX
polled
and the manager's clear a gated hand-off PAUSE (no record without time); a path move with a positive time, its WAIT_FX
polled with `record` (in skip mode its record's thread still presents) and the gated clear, without time its WAIT_FX
polled with `record` alone (its record exists whatever its time, ruling W3-R65's Fix A). The timeline: the polled wait
at the first vblank at or after the change's end, the clear by the presents rule, skip mode ending the set-up's at once
and holding the path move's one yield, as normal play holds a path move's without time. T-TRACE: the instruction trace's
return of the command's own record (`returns.jsonl` beside the trace): the script's loop re-syncs the carried shift at
the change's end, counted from the turn's last boundary instant, and the return past that end's boundary is primitive
overrun."""

from __future__ import annotations

import json
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest

from test_lower import Asm, lower_one
from test_lower_effects import _sprite
from utsusemi.bgi import sides
from utsusemi.bgi import tracecheck as tc
from utsusemi.bgi import traceclock as tclock
from utsusemi.common import JsonObject
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import timeline as tl

POLLED, RECORD = int(g.WaitFlags.POLLED), int(g.WaitFlags.RECORD)
CLEAR = int(g.PauseFlags.HANDOFF) | int(g.PauseFlags.GATED)
PIC = ir.AssetRef("src:p/a:0")
G = tl.PSP


def _tail(a: Asm) -> list[tuple[str, object]]:
    ops = list(lower_one(a).unit.ops())
    k = max(i for i, o in enumerate(ops) if o.name in ("OBJ_SET", "OBJ_TWEEN", "OBJ_TRACK"))
    return [(o.name, o["flags"] if o.name in ("WAIT_FX", "PAUSE") else 0) for o in ops[k + 1 : -1]]


def test_a_waiting_sprite_command_lowers_to_its_record_wait() -> None:
    """0x300 with its wait argument: a positive fade, WAIT_FX polled and the gated clear; no fade, the WAIT_FX alone.
    0x308 with its wait argument: a positive time, WAIT_FX polled with `record` and the gated clear; no time, the
    WAIT_FX polled with `record` alone (sub_357c creates its record whatever its time; its thread presents the end state
    and the manager clears it in that frame: the auto trace's one frame at (9ccb7abf9a94fa6c, 0x5278), ruling
    W3-R65)."""
    for fade, tail in ((300, [("WAIT_FX", POLLED), ("PAUSE", CLEAR)]), (0, [("WAIT_FX", 0)])):
        args = _sprite(1, "fb01", 5, fade)
        args[15] = 1
        a = Asm()
        a.call(0x300, *args)
        assert _tail(a) == tail
    for time, tail in ((400, [("WAIT_FX", POLLED | RECORD), ("PAUSE", CLEAR)]), (0, [("WAIT_FX", POLLED | RECORD)])):
        b = Asm()
        b.call(0x300, *_sprite(1, "fb01", 5, 0)).call(0x308, 1, 100, 0, 0, 0, 0, 1, 0, time, 1)
        assert _tail(b) == tail


def _run(*body: ir.Item, skip: int = 0) -> list[tl.Step]:
    u = ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 99)))
    return list(tl.Timeline({"main": u}, tl.Pacing({}, Fraction(45)), {}, grid=G, skip=skip).run("main"))


def _set(fade: int) -> ir.Op:
    return ir.op("OBJ_SET", 1, obj=0, asset=PIC, x=0, y=0, scale=0x10000, angle=0, origin_x=0, origin_y=0,
                 opacity=256, key=16, blend=0, fade=fade, flags=0, stop=0, stop_new=0, free=0, start=0)  # fmt: skip


def _move(time: int) -> ir.Op:
    return ir.op(
        "OBJ_TWEEN", 3, obj=0, props=int(g.TweenProps.X), x=10, y=0, scale=0, angle=0, opacity=0, time=ir.imm(time),
        curve_move=ir.CurveRef("c"), curve_rot=ir.CurveRef("c"), flags=0, stop=0, stop_new=0,
    )  # fmt: skip


def test_the_record_wait_on_the_timeline() -> None:
    """The set-up's polled wait ends at the first vblank at or after its fade's end and the clear's pass presents only
    when the step does; in skip mode nothing is held. The path move's `record` wait holds one yield in skip mode (its
    thread's present), the gated clear none; a path move written with no time holds that one yield in normal play too
    (its record's thread presents the end state at once; ruling W3-R65's Fix A)."""
    wait, clear = ir.op("WAIT_FX", 2, target=0, flags=POLLED), ir.op("PAUSE", 2, yields=1, time=0, flags=CLEAR)
    steps = _run(_set(100), wait, clear)
    assert steps[1].us_end == G.at(100_000) and steps[2].us_end == steps[2].us  # nothing draws: the clear at once
    assert [st.us_end for st in _run(_set(100), wait, clear, skip=1)] == [0, 0, 0, 0]  # with END
    record = ir.op("WAIT_FX", 4, target=0, flags=POLLED | RECORD)
    moved = _run(_set(0), ir.op("PAUSE", 2, yields=1, time=0, flags=0), _move(400), record, clear, skip=1)
    assert moved[3].us == G.time(1) and moved[3].us_end == G.time(2) and moved[4].us_end == G.time(2)
    still = _run(_set(0), ir.op("PAUSE", 2, yields=1, time=0, flags=0), _move(0), record)
    assert still[3].us == G.time(1) and still[3].us_end == G.time(2)


def _event(t0: int, prims: list[tuple[str, tuple[int, ...]]], spans: list[tuple[int, int]], t1: int) -> tc.Event:
    return tc.Event("main", 1, 0x300, t0, t1, 0, 0, (0,), None, tuple(prims), tuple(spans))


def test_the_records_return_is_taken_out_and_its_loop_resyncs_the_shift(tmp_path: Path) -> None:
    """A set-up at a boundary (100 ms, frame 6), a 2 ms silent free post, a 4 ms load, the record's path from 106 ms
    for 1000 ms: its change ends at the boundary plus 6 ms plus 1000 (from the instant its start stands for);
    its first boundary at or after is 1116.67 ms and the return past it is primitive overrun; the loop re-syncs the
    shift at the change's end, so the script's resume after a silent clear lands on the adjusted clock in frame 66,
    the clean model's 60 frames after the start (the free post's and the load's 6 ms being the machinery's). The
    record comes from `returns.jsonl` (the own time from the background lines), whose run must be the trace's."""
    prims = [("sys.thread_post_n", (16, 2, 0)), ("gfx0.bmp_load", (0,)), ("gfx0.present", (0,))]
    spans = [(100, 102), (102, 106), (106, 1135)]
    e = _event(100, prims, spans, 1135)
    rec = replace(e, side_record=((106, 1000, 1134),))
    assert tc.record_end(rec, 106, 1000) == Fraction(1000 * 6, 60) + 1006
    costs = {(c.adaptation, c.ms) for c in rec.costs()}
    assert costs == {("silent-pass", Fraction(2)), ("load-latency", Fraction(4))}
    shift = tclock.Shift({})
    shift.feed(rec)
    assert shift.ms["primitive-overrun"] == Fraction(1134) - Fraction(3350, 3)  # past 1116.67 ms
    assert tc.frame_of(1135 - shift.s) == 66  # the vblank the clean change ends at
    # a turn whose clock jumped to the boundary at 116.67 ms, logged 117: the record's start counts from that instant
    late = replace(rec, t0=117, prim_ms=((117, 119), (119, 123), (123, 1152)), rounds=((117, Fraction(1, 3)),))
    assert tc.record_end(late, 123, 1000) == 7 * tc.GRID + 6 + 1000
    # the file beside a trace: its header's digest guards the run
    line: JsonObject = {"ev": "cmd", "seq": 1, "token": "0x300", "t0": 100, "t1": 1135, "f0": 0, "f1": 0}
    trace = tmp_path / "trace.jsonl"
    trace.write_text(json.dumps(line) + "\n", encoding="utf-8")
    bg = {
        "ev": "op",
        "tid": 7,
        "pc": "pathprog._bp",
        "n": "gfx0.obj_path",
        "a": [0, 0, 0, 0, 0, 0, 0, 1000],
        "t": 106,
    }
    (tmp_path / sides.BACKGROUND).write_text(json.dumps(bg) + "\n", encoding="utf-8")
    head = {"ev": "returns", "digest": sides.command_digest([line]), "commands": 1}
    ret = {"ev": "ret", "tid": 7, "pc": "pathprog._bp", "call": 106, "back": 1134}
    (tmp_path / sides.RETURNS).write_text(json.dumps(head) + "\n" + json.dumps(ret) + "\n", encoding="utf-8")
    assert sides.returns(trace, [line]) == [(106, 1000, 1134)]
    with pytest.raises(sides.SidesError, match="utsusemi retrace"):
        sides.returns(trace, [{**line, "t1": 1136}])  # another run's commands
