# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""Pass 4's whole-game replay (utsusemi.ir.replay) on synthetic IR units, and the lowering it settles
(utsusemi.bgi.lower with the object world of utsusemi.bgi.slots) on synthetic token streams: variables steer the
paths, every choice and every enabled menu button is taken, sessions carry the system save, unknown values fork,
an END in a callee ends the session, window styles per message and before each style change, unreached ops,
the observer's fall-through points, and a set-up site the static replay saw in two forms settled by the paths."""

from __future__ import annotations

from collections.abc import Hashable

from test_lower import RES, TABLE, Asm, _setup
from utsusemi.bgi import lower
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import replay

GF, LW, IMM = g.ValKind.GFLAG, g.ValKind.LWORK, g.ValKind.IMM


WINDOW = {
    "open_yields": 0,
    "fade": 0,
    "lead": 0,
    "tail": 0,
    "show_fade": 0,
    "show_lead": 0,
    "show_tail": 0,
    "options_fade": 0,
    "options_lead": 0,
    "options_tail": 0,
    "close_hold": 0,
    "close_tail": 0,
}  # CHOICE's windows


def v(kind: g.ValKind, n: int) -> ir.Val:
    return ir.Val(kind, n)


def unit(name: str, *body: ir.Item) -> ir.Unit:
    return ir.Unit(name, "0123456789abcdef", tuple(body))


def jif(a: ir.Val, cmp: g.Cmp, b: ir.Val, label: str, at: int) -> ir.Op:
    return ir.op("JUMP_IF", at, a=a, cmp=int(cmp), b=b, target=ir.LabelRef(label))


def wait(at: int) -> ir.Op:
    return ir.op("WAIT", at, time=10, flags=0)


def style(s: int, at: int) -> ir.Op:
    return ir.op("WINDOW_STYLE", at, style=s, fade=0, lead=0, tail=0, hold=0)


def msg(at: int) -> ir.Op:
    return ir.op("MSG", at, reveal_end=ir.imm(0), voice=None, auto_bytes=0, flags=int(g.MsgFlags.WAIT), pages=1)


def test_variables_steer_the_paths_and_dead_code_is_unreached() -> None:
    """A work word set to a constant decides its branch: the other side is unreached, a wait there reported."""
    u = unit(
        "main",
        ir.op("SET", 1, dst=v(LW, 5), src=ir.imm(1)),
        jif(v(LW, 5), g.Cmp.NE, ir.imm(0), "L", 2),
        wait(3),
        ir.Label("L"),
        wait(4),
        ir.op("END", 5),
    )
    r = replay.explore({"main": u}, ["main"], {})
    assert [o.src for _, _, o in r.unreached({"main": u})] == [3]


def test_every_choice_and_unknown_values_fork() -> None:
    """Every option of a CHOICE is taken; a branch on a RAND result or a system value takes both sides."""
    for first in (
        ir.op(
            "CHOICE", 1, dst=v(LW, 1), **WINDOW, count=3, options=(ir.TextRef("a"), ir.TextRef("b"), ir.TextRef("c"))
        ),
        ir.op("RAND", 1, dst=v(LW, 1), n=ir.imm(3)),
    ):
        u = unit(
            "main",
            first,
            jif(v(LW, 1), g.Cmp.EQ, ir.imm(2), "L", 2),
            wait(3),
            ir.Label("L"),
            jif(ir.Val(g.ValKind.SYS, int(g.SysVal.SKIPPING)), g.Cmp.EQ, ir.imm(0), "M", 4),
            wait(5),
            ir.Label("M"),
            ir.op("END", 6),
        )
        r = replay.explore({"main": u}, ["main"], {})
        assert not list(r.unreached({"main": u}))


def test_menu_buttons_follow_their_flags_across_sessions() -> None:
    """A menu button is offered only once its flag is set, by a previous session (the system save carries it)."""
    menu = ir.AssetRef("menu:m:")
    main = unit(
        "main",
        ir.op("MENU", 1, menu=menu, dst=v(LW, 0)),
        jif(v(LW, 0), g.Cmp.EQ, ir.imm(1), "B", 2),
        ir.op("SET", 3, dst=v(GF, 7), src=ir.imm(1)),
        ir.op("END", 4),
        ir.Label("B"),
        wait(5),
        ir.op("END", 6),
    )
    m = replay.Menu((ir.imm(1), v(GF, 7)))
    r = replay.explore({"main": main}, ["main"], {"menu:m:": m})
    assert not list(r.unreached({"main": main})) and r.saves == 2
    shut = replay.Menu((ir.imm(1), v(GF, 8)))  # flag 8 is never set: button 1 never offered
    r = replay.explore({"main": main}, ["main"], {"menu:m:": shut})
    assert [o.src for _, _, o in r.unreached({"main": main})] == [5, 6]


def test_end_in_a_callee_ends_the_session_and_styles_are_recorded() -> None:
    """An END in a called unit ends the session (the caller's next op is unreached); the window style is recorded
    per MSG and before each WINDOW_STYLE, and each unit's entry style."""
    callee = unit("c", style(int(g.Window.NVL), 1), msg(2), ir.op("END", 3))
    main = unit("main", msg(1), ir.op("CALL", 2, unit=ir.UnitRef("c"), mode=0), wait(3), ir.op("END", 4))
    units = {"main": main, "c": callee}
    r = replay.explore(units, ["main"], {})
    assert [o.src for _, _, o in r.unreached(units)] == [3, 4]
    assert r.msg_styles[("main", 1)] == {int(g.Window.ADV)} and r.msg_styles[("c", 2)] == {int(g.Window.NVL)}
    assert r.style_before[("c", 1)] == {(int(g.Window.ADV), False)}
    assert r.entry_styles == {"main": {int(g.Window.ADV)}, "c": {int(g.Window.ADV)}}


def test_style_before_carries_a_window_shake_through_its_stop() -> None:
    """A window shake not yet stopped reaches the style change, read before the command's own stop."""
    shake = ir.op(
        "SHAKE",
        1,
        target=int(g.Target.WINDOW),
        amplitude=8,
        segment=ir.imm(10),
        tick=4,
        decay=0,
        angle=0,
        spread=0,
        count=0,
        unit=1,
        distance=0,
        seed=1,
        flags=0,
    )
    stop = ir.op("SHAKE_STOP", 2, target=int(g.Target.WINDOW), settle=0)
    u = unit("main", shake, stop, style(int(g.Window.NVL), 2), ir.op("END", 3))
    r = replay.explore({"main": u}, ["main"], {})
    assert r.style_before[("main", 2)] == {(int(g.Window.ADV), True)}


def test_layout_styles_follow_the_replay() -> None:
    """The layout's start style per unit is the replay's entry style (settled when it is one), and each message
    carries the one style the replay met it in."""
    caller = unit("a", style(int(g.Window.NVL), 1), ir.op("CALL", 2, unit=ir.UnitRef("b"), mode=0), ir.op("END", 3))
    other = unit("o", ir.op("CALL", 3, unit=ir.UnitRef("b"), mode=0), ir.op("END", 4))
    callee = unit("b", msg(0x10), ir.op("RET", None))
    both = {"a": caller, "b": callee, "o": other}
    got = replay.layout_styles(both, replay.explore(both, ["a", "o"], {}))
    assert got["a"][0] == ("adv", True) and got["b"] == (("adv", False), {})  # two entry styles: no message style
    alone = {"a": caller, "b": callee}
    assert replay.layout_styles(alone, replay.explore(alone, ["a"], {}))["b"] == (("nvl", True), {0x10: "nvl"})


class _Count:
    def __init__(self) -> None:
        self.points: list[tuple[str, int]] = []

    def start(self) -> Hashable:
        return 0

    def after(self, state: Hashable, unit: str, index: int) -> Hashable:
        self.points.append((unit, index))
        return state


def test_observer_sees_each_fall_through_once() -> None:
    """The observer runs at a unit's entry (-1) and when control falls past an item, not when it jumps from it."""
    u = unit("main", ir.op("JUMP", None, target=ir.LabelRef("L")), wait(1), ir.Label("L"), ir.op("END", 2))
    obs = _Count()
    replay.explore({"main": u}, ["main"], {}, obs)
    assert obs.points == [("main", -1), ("main", 2)]


def test_the_replay_settles_a_set_up_the_static_replay_saw_in_two_forms() -> None:
    """W3-R2: the static replay follows both sides of a branch on a work word set to a constant and sees the set-up
    at a new placement on one path and the same on the other (both forms); the timeline's replay takes only the
    path the word allows, so the second lowering gives the cross-fade form and nothing waits."""
    a = Asm().call(0x0E0, 10, 1)
    _setup(a, 1, "bs01", 0)
    a.line().push(10).t(0x0E1).push(0).t(0x30).t(0x01, ("label", "x")).t(0x19, 0)  # if lwork 10 == 0
    _setup(a, 1, "bs01", 100)
    a.label("x")
    _setup(a, 1, "bs01", 0)
    payload = a.build()
    unsettled = lower.lower_game([("main", payload)], TABLE, RES, {"main": "0123456789abcdef"}, settle=False)
    assert [p.what for p in unsettled.units["main"].awaiting] == ["both-forms"]
    game = lower.lower_game([("main", payload)], TABLE, RES, {"main": "0123456789abcdef"})
    assert not game.units["main"].awaiting and not game.unsettled()
    objs = [o.name for o in game.units["main"].unit.ops() if o.name.startswith("OBJ_")]
    assert objs[-2:] == ["OBJ_TWEEN", "OBJ_XFADE"]
    assert isinstance(game.reach, replay.Reach)


def test_dead_converter_made_ops_are_not_emitted() -> None:
    """W3-R13: the converter-made ops no path reaches (a RET after an END, a JUMP after a CALL of a unit that always
    ends the session) are removed, the reach moves with the body, and nothing reached is lost."""
    callee = unit("b", wait(1), ir.op("END", 2))
    main = unit(
        "main",
        ir.op("CALL", 3, unit=ir.UnitRef("b"), mode=0),
        ir.op("JUMP", None, target=ir.LabelRef("L")),
        ir.Label("L"),
        wait(4),
        ir.op("END", 5),
        ir.op("RET", None),
    )
    units = {"main": main, "b": callee}
    reach = replay.explore(units, ["main"], {})
    assert len(list(reach.unreached(units))) == 4  # the JUMP, the wait, the END, the RET
    pruned, moved_reach, moved = replay.prune(units, reach)
    assert [it.name for it in pruned["main"].body if not isinstance(it, ir.Batch)] == ["CALL", "L", "WAIT", "END"]
    assert moved["main"] == [0, -1, 1, 2, 3, -1] and pruned["b"] is callee
    assert [(n, o.name) for n, _, o in moved_reach.unreached(pruned)] == [("main", "WAIT"), ("main", "END")]
