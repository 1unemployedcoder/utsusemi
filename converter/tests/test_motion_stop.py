# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Rulings W3-R26 E and W3-R27: a sprite command whose procedure first stops its slot's running motion (sub_39d1, and
its sibling sub_390d) lowers to an object op with `stop` and `stop_new` (the procedure's hand-off yields for a motion
the manager has taken, and for one started in the same step); the timeline holds them only when the object runs a
motion (a timed change of its properties not yet ended, or a scroll), each by script.md section 5's hand-off rule,
and the motion ends there; a staged op and every other emitter carry 0. A waiting removal at time 0 holds its
fade-out thread's hand-off and its delete (W3-R27)."""

from __future__ import annotations

from fractions import Fraction

from test_lower import Asm, lower_one
from test_lower_effects import _ops, _sprite
from utsusemi.bgi.profiles.subahibi import procedures as pr
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import timeline as tl

PIC = ir.AssetRef("src:p/a:0")
G = tl.PSP


def _set(fade: int) -> ir.Op:
    return ir.op("OBJ_SET", 1, obj=0, asset=PIC, x=0, y=0, scale=0x10000, angle=0, origin_x=0, origin_y=0,
                 opacity=256, key=16, blend=0, fade=fade, flags=0, stop=0, stop_new=0, free=0, start=0)  # fmt: skip


def _remove(at: int, stop: int, stop_new: int | None = None) -> ir.Op:
    stop_new = stop if stop_new is None else stop_new
    return ir.op("OBJ_REMOVE", at, obj=0, fade=0, flags=0, stop=stop, stop_new=stop_new, free=0)


def run(*body: ir.Item) -> list[tl.Step]:
    u = ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 99)))
    return list(tl.Timeline({"main": u}, tl.Pacing({}, Fraction(45)), {}, grid=G).run("main"))


def test_an_object_op_stops_its_objects_running_motion_with_its_hand_off_yields() -> None:
    """The stop holds its yields only while a motion runs (each to the next vblank when the step presents)."""
    wait = ir.op("WAIT", 2, time=100, flags=0)
    # 100 ms into a 300 ms fade-in the motion runs, so the step presents: the yield ends at the next vblank
    (_, _, stop) = run(_set(300), wait, _remove(3, pr.MOTION_STOP_HANDOFF))[:3]
    assert stop.us == 100_000 and stop.us_end == G.yields(100_000)
    # the fade has ended, or the op has no stop: nothing is held
    late = run(_set(300), ir.op("WAIT", 2, time=400, flags=0), _remove(3, pr.MOTION_STOP_HANDOFF))[2]
    assert late.us_end == 400_000
    assert run(_set(300), wait, _remove(3, 0))[2].us_end == 100_000
    # a scroll keeps the object moving (and its frames presenting) until a stop or a removal ends it
    scroll = ir.op("OBJ_SCROLL", 2, obj=0, speed=16, stop=0, stop_new=0)
    steps = run(_set(0), scroll, ir.op("WAIT", 3, time=100, flags=0), _remove(4, 1), _set(0), _remove(6, 1))
    assert steps[3].us_end == G.yields(100_000) and steps[5].us_end == steps[5].us


def test_the_sprite_commands_that_stop_their_slots_motion_carry_stop() -> None:
    """0x300 and 0x308 (sub_39d1, sub_390d) put the procedure's count on their first immediate object op."""
    a = Asm()
    a.call(0x300, *_sprite(1, "fb01", 5, 300)).call(0x308, 1, 100, 0, 0, 0, 0, 1, 0, 400, 0)
    lw = lower_one(a)
    ((put,), (move,)) = _ops(lw, "OBJ_SET"), _ops(lw, "OBJ_TWEEN")
    assert put["stop"] == move["stop"] == pr.MOTION_STOP_HANDOFF
    assert {0x300, 0x306, 0x308, 0x30C, 0x30E} <= pr.MOTION_STOPS and 0x2C0 not in pr.MOTION_STOPS


def test_a_stop_of_a_motion_started_in_the_same_step_holds_stop_new() -> None:
    """A motion started in the op's own VM step (its virtual start in the op's frame) is ended with `stop_new` yields
    (W3-R27: the manager first starts it, then ends it); one from an earlier step with `stop`."""
    fresh = run(_set(300), ir.op("WAIT", 2, time=5, flags=0), _remove(3, 1, pr.MOTION_REPLACE_NEW_HANDOFF))[2]
    assert fresh.us == 5_000 and fresh.us_end == G.yields(5_000, pr.MOTION_REPLACE_NEW_HANDOFF)
    older = run(_set(300), ir.op("WAIT", 2, time=40, flags=0), _remove(3, 1, pr.MOTION_REPLACE_NEW_HANDOFF))[2]
    assert older.us_end == G.yields(40_000, 1)


def test_the_replace_flag_commands_hold_three_yields_for_a_new_motion_and_a_removal_waits_for_its_record() -> None:
    """0x308 and 0x309 (sub_390d, the replace flag) carry `stop_new` 3, the stop flag's commands 1 (sub_39d1: the
    manager clears an untaken record at once); a 0x306 with its wait argument, whatever its time, waits through its
    WAIT_FX alone, not polled, no PAUSE after it (ruling W3-R36: the WAIT_FX waits for the removal's record)."""
    a = Asm()
    a.call(0x300, *_sprite(1, "fb01", 5, 300)).call(0x308, 1, 100, 0, 0, 0, 0, 1, 0, 400, 0)
    lw = lower_one(a)
    ((put,), (move,)) = _ops(lw, "OBJ_SET"), _ops(lw, "OBJ_TWEEN")
    assert (put["stop_new"], move["stop_new"]) == (pr.MOTION_STOP_HANDOFF, pr.MOTION_REPLACE_NEW_HANDOFF) == (1, 3)
    for time in (0, 500):
        b = Asm()
        b.call(0x300, *_sprite(1, "fb01", 5, 0)).call(0x306, 1, time, 1)
        ops = [o.name for o in lower_one(b).unit.ops()]
        tail = list(lower_one(b).unit.ops())[ops.index("OBJ_REMOVE") :]
        assert [o.name for o in tail] == ["OBJ_REMOVE", "WAIT_FX", "RET"] and tail[1]["flags"] == 0
    c = Asm()
    c.call(0x300, *_sprite(1, "fb01", 5, 0)).call(0x306, 1, 0, 0)  # no wait: nothing held
    assert not [o for o in _ops(lower_one(c), "PAUSE") if o["flags"] == int(g.PauseFlags.HANDOFF)]
