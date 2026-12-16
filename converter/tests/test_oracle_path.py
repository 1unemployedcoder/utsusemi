# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""T-TRACE's oracle session on the reference's path (`bgi.tracepath`, ruling W3-R62): a trace whose session left the
reference's path fails (B1: critic 5's VMFLAG, the VM reading a local flag as 0, and ST0, the state input dropped,
each passed green before with only the unmatched count moving), and so does a trace entered with a state the whole-game
replay never enters its scene with, where the session reads it (M1); a variable the scene stores before it reads it
steers nothing. Each seeded case fails and the unseeded one passes."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from fractions import Fraction

import pytest

from utsusemi.bgi import lower, tracepath
from utsusemi.bgi import tracecheck as tc
from utsusemi.bgi import traceclock as tclock
from utsusemi.cli import traces
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import replay
from utsusemi.ir import session as sess
from utsusemi.ir import timeline as tl

REF = tl.Grid(Fraction(1_000_000, 60))  # the oracle's grid: the reference's 1000 / 60 ms frame
PACE = tl.Pacing({}, Fraction(45))
FLAG = ir.Val(g.ValKind.LFLAG, 1)
FLAG_SET = {(int(g.ValKind.LFLAG), 1): 1}


def h(name: str) -> str:
    return f"h-{name}"


def wait(src: int, ms: int = 100) -> ir.Op:
    return ir.op("WAIT", src, time=ms, flags=0)


def branch(src: int, target: str) -> ir.Op:
    return ir.op("JUMP_IF", src, a=FLAG, cmp=int(g.Cmp.NE), b=ir.imm(0), target=ir.LabelRef(target))


# the scene: a wait, a branch on local flag 1 (set: the wait at 4; clear: the wait at 3), a wait at 5
SCENE = ir.Unit(
    "scene",
    "0123456789abcdef",
    (
        wait(1),
        branch(2, "b"),
        wait(3),
        ir.op("JUMP", 6, target=ir.LabelRef("e")),
        ir.Label("b"),
        wait(4, 200),
        ir.Label("e"),
        wait(5),
        ir.op("END", 99),
    ),
)
KEPT = frozenset(("scene", o.src) for o in SCENE.ops() if o.src is not None) | {("boot", 0x34)}


def ev(file: str, off: int, t0: int, t1: int) -> tc.Event:
    return tc.Event(file, off, 0x110, t0, t1, 0, 0, (0,), None, (), ())


# the reference's commands: the start-up scenario's (the opening run), then the scene's on the flag's way (4)
TRACE = [ev("boot", 0x34, 0, 0), ev("scene", 1, 10, 110), ev("scene", 4, 110, 310), ev("scene", 5, 310, 410)]


def session(units: dict[str, ir.Unit], state: dict[tuple[int, int], int]) -> Callable[[traces.Given], list[tl.Step]]:
    def run(given: traces.Given) -> list[tl.Step]:
        clock = tl.Timeline(units, PACE, {}, grid=REF)
        return list(clock.run("scene", saved=state, origin=given[2]))

    return run


def checked(state: dict[tuple[int, int], int], evs: list[tc.Event] = TRACE) -> tuple[list[str], Counter[str]]:
    counts: Counter[str] = Counter()
    _, ms, _, _, _ = traces._matched(evs, session({"scene": SCENE}, state), tclock.Shift({}))
    bad, opening = tracepath.departed("T-TRACE", "scene", evs, ms, KEPT, counts, h)
    assert opening == {"h-boot": 1}  # the start-up scenario's command, before the scene: the opening run
    return bad, counts


def test_a_session_on_the_references_path_passes_and_its_opening_run_is_counted() -> None:
    """The reference's state (local flag 1 set) takes the scene the reference's way: every command of the scene
    matches; the start-up scenario's command before the scene is the opening run, counted, not a failure."""
    bad, counts = checked(FLAG_SET)
    assert not bad
    assert counts["unmatched_opening_kept"] == 1 and counts["unmatched_kept_past_opening"] == 0


def test_st0_the_state_input_dropped_leaves_the_references_path_and_fails() -> None:
    """Critic 5's ST0: the session entered with the fresh game's variables takes the scene's other way (the wait at 3);
    the reference's command at 4, a site the units hold, matches no step: the trace fails, naming it (before, only the
    unmatched count moved)."""
    bad, counts = checked({})
    assert bad == [
        "T-TRACE: trace h-scene leaves the reference's path: 1 of its commands at sites its units hold match no step "
        "of its session past its opening run, the first at (h-scene, 0x4)"
    ]
    assert counts["unmatched_kept_past_opening"] == 1 and counts["unmatched_tail_kept"] == 0


def test_vmflag_the_vm_reading_a_local_flag_as_zero_leaves_the_references_path_and_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Critic 5's VMFLAG: the runtime's VM reads local flag 1 as 0 (a VM-state error), so the branch goes the other way;
    the trace fails. A session that stops short of the trace's end fails on its unmatched tail too."""
    value = sess.Session.value

    def wrong(self: sess.Session, v: ir.Value) -> int:
        return 0 if v == FLAG else value(self, v)

    monkeypatch.setattr(sess.Session, "value", wrong)
    assert checked(FLAG_SET)[0] == checked({})[0] != []
    monkeypatch.undo()
    late = [*TRACE, ev("scene", 3, 410, 510)]  # the reference ran the wait at 3 after the scene's end
    bad, counts = checked(FLAG_SET, late)
    assert bad[-1] == (
        "T-TRACE: trace h-scene ends off the reference's path: its unmatched tail of 1 commands holds 1 at sites its "
        "units hold, the first at (h-scene, 0x3)"
    )
    assert counts["unmatched_tail_kept"] == 1


def entries(*main: ir.Item) -> frozenset[replay.Frozen]:
    """The states the whole-game replay enters the scene with when the root unit runs `main` before calling it."""
    units = {"main": ir.Unit("main", "0123456789abcdef", (*main, ir.op("CALL", 9, unit=ir.UnitRef("scene"), mode=0))),
             "scene": SCENE}  # fmt: skip
    reach = replay.explore(units, ["main"], {})
    return reach.entries["scene"]


def state_checked(state: dict[tuple[int, int], int], reached: frozenset[replay.Frozen]) -> list[str]:
    _, ms, _, _, _ = traces._matched(TRACE, session({"scene": SCENE}, state), tclock.Shift({}))
    steps = session({"scene": SCENE}, state)((None, None, 0, None, None))
    counts: Counter[str] = Counter()
    return tracepath.state_failures("T-TRACE", "scene", steps, ms, reached, counts, h)


def test_a_state_the_replay_never_enters_the_scene_with_fails_where_the_session_reads_it() -> None:
    """Ruling W3-R62 M1: the trace's state sets local flag 1, which the scene reads before it stores it; where no path
    of the game sets it before the scene (the replay enters the scene with it clear only) the trace fails, naming it;
    where one does (a choice's result reaching its scene), it passes."""
    never = entries()
    assert never == {()}
    assert state_checked(FLAG_SET, never) == [
        "T-TRACE: trace h-scene was entered with a state the whole-game replay never enters its scene with, where its "
        "session read it: LFLAG1=1 (replay 0)"
    ]
    choice = ir.op("CHOICE", 1, dst=ir.Val(g.ValKind.LWORK, 0), open_yields=0, fade=0, lead=0, tail=0, show_fade=0,
                   show_lead=0, show_tail=0, options_fade=0, options_lead=0, options_tail=0, close_hold=0,
                   close_tail=0, count=2, options=(ir.TextRef("a"), ir.TextRef("b")))  # fmt: skip
    chosen = entries(
        choice,
        ir.op("JUMP_IF", 2, a=ir.Val(g.ValKind.LWORK, 0), cmp=int(g.Cmp.EQ), b=ir.imm(0), target=ir.LabelRef("s")),
        ir.op("SET", 3, dst=FLAG, src=ir.imm(1)),
        ir.Label("s"),
    )
    assert state_checked(FLAG_SET, chosen) == []
    assert state_checked({}, chosen) == []
    assert state_checked(FLAG_SET, frozenset())[0].endswith("the replay never enters its scene")


def test_a_variable_the_scene_stores_before_it_reads_it_steers_nothing() -> None:
    """The lowering's registers and the local words it holds its computed locals in (zeroed at a unit's start), and a
    local word the original left a result in that the scene overwrites first: the replay enters the scene with a
    caller's leftovers in them, the trace with the original's values; the session stores each before it reads it, so
    neither the trace's values nor the replay's are read and the trace passes."""
    reg, spare = ir.Val(g.ValKind.REG, 0), ir.Val(g.ValKind.LWORK, 255)
    scene = ir.Unit(
        "scene",
        "0123456789abcdef",
        (
            ir.op("SET", 7, dst=reg, src=ir.imm(0)),
            ir.op("SET", 8, dst=spare, src=reg),
            ir.op("JUMP_IF", 10, a=spare, cmp=int(g.Cmp.EQ), b=ir.imm(0), target=ir.LabelRef("z")),
            ir.Label("z"),
            *SCENE.body,
        ),
    )
    caller = (ir.op("SET", 1, dst=reg, src=ir.imm(3)), ir.op("SET", 2, dst=spare, src=reg))
    units = {"main": ir.Unit("main", "0123456789abcdef", (*caller, ir.op("CALL", 9, unit=ir.UnitRef("scene"), mode=0))),
             "scene": scene}  # fmt: skip
    reached = replay.explore(units, ["main"], {}).entries["scene"]
    assert reached == {(((int(g.ValKind.LWORK), 255), 3), ((int(g.ValKind.REG), 0), 3))}  # the caller's leftovers
    state = {(int(g.ValKind.LWORK), 0): 3}  # the original's leftover: the scene's session reads no variable of it
    steps = list(tl.Timeline({"scene": scene}, PACE, {}, grid=REF).run("scene", saved={**FLAG_SET, **state}))
    read = {x: v for st in steps for x, v in st.entry}
    assert read == FLAG_SET  # only local flag 1, read by the branch; the registers and the local word were stored first


def test_both_checks_call_the_path_and_state_checks() -> None:
    """`cli.traces.on_path`, which T-TRACE and the skip check call for every compared recording: the unseeded trace
    passes, ST0 fails on the path, a state the replay never enters the scene with fails on the state."""
    reach = replay.Reach({}, {}, {}, {}, 0, 0, {"scene": frozenset({(((int(g.ValKind.LFLAG), 1), 1),)})})
    game = lower.Game({}, (), (), reach=reach)

    def on(state: dict[tuple[int, int], int]) -> list[str]:
        run = session({"scene": SCENE}, state)
        steps, ms, _, _, _ = traces._matched(TRACE, run, tclock.Shift({}))
        return traces.on_path("skip check", ("scene", TRACE, steps, ms), game, KEPT, traces.Tally())

    assert on(FLAG_SET) == []
    lost = on({})
    assert len(lost) == 2 and "leaves the reference's path" in lost[0] and "LFLAG1=0 (replay 1)" in lost[1]
