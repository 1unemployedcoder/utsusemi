# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""T-TRACE's clock (utsusemi.bgi.traceclock) on synthetic traces: the reference's machinery taken out of its clock in
ms and carried to its next wait that ends at a boundary (ruling W3-R26 D): the primitive overrun in every command and
the hand-off phase (W3-R23), a bust-shot commit's controllers' picture loads (W3-R25), an absolute deadline that
absorbs the shift carried before it, the re-sync at the reference's boundary waits (W3-R27), the window fade loop's
re-sync at its own end condition (W3-R30; the host-pass tie: test_host_tie), a zero-time transition tween's present
(W3-R33), a layer fade's present and the key-up moments of a skip trace (W3-R34), a commit's loop on its controllers'
records (W3-R41)."""

from __future__ import annotations

from dataclasses import replace
from fractions import Fraction

import pytest

import tracefiles
from synthetic import PROGRAMS
from utsusemi.bgi import msgpolls, refclock, sides, traceinputs, traceloops
from utsusemi.bgi import tracecheck as tc
from utsusemi.bgi import traceclock as tclock
from utsusemi.ir import timeline as tl
from utsusemi.ir.clock import Glyphs


def test_hand_off_phase_and_the_primitive_overrun_in_every_command(tmp_path: object) -> None:
    """Ruling W3-R23: a wait in an engine primitive is timed in our op and the time the reference's call ran past its
    own is taken out in every command (a fade of time 0 and the window bar's included; a negative time is a frame
    yield, not counted; in ms, carried, W3-R26 D); a hand-off to the icon panel's thread counts one frame by the
    procedure and the frames beyond its first that the reference's took (its thread's order) are taken out: a mode
    command's whole
    span, a hide's before it opens input layer 112, a show's after it closes it, a style change's before it reads
    the cursor; a command a procedure called (logged without a file, before its caller) lends its calls to it."""
    import json
    from pathlib import Path

    from utsusemi.bgi import tracecheck as tc
    from utsusemi.bgi import traceclock as tclock

    def ev(
        token: int, prims: list[tuple[str, tuple[int, ...]]], spans: list[tuple[int, int]], t1: int = 100
    ) -> tc.Event:
        return tc.Event("main", 1, token, 0, t1, 0, 0, (0,), None, tuple(prims), tuple(spans))

    def costs(e: tc.Event) -> list[tuple[str, Fraction]]:
        return [(c.adaptation, c.ms) for c in e.costs()]

    over, frame = "primitive-overrun", ("hand-off-phase", tc.GRID)
    assert costs(ev(0x15E, [("gfx0.obj_fade_ex", (0, 256, 150))], [(5, 183)])) == [
        (over, Fraction(28))
    ]  # 155 -> 183 ms
    # without time the layer fade presents its end state at the first boundary after its start (50 ms), the
    # script's wait (W3-R34): only its run past it is overrun; one whose time ends before that boundary alike
    assert costs(ev(0x3C1, [("gfx0.obj_fade_ex", (0, 256, 0))], [(34, 67)])) == [(over, Fraction(17))]
    assert costs(ev(0x240, [("gfx0.obj_fade_ex", (0, 0, 10))], [(34, 84)])) == [(over, Fraction(34))]
    assert costs(ev(0x240, [("gfx0.obj_fade_ex", (0, 0, 10))], [(34, 50)])) == []
    assert costs(ev(0x151, [("sys.wait_time_key", (-1, 0, 0))], [(500, 517)])) == []  # a frame yield
    assert [costs(ev(0x122, [], [], t1)) for t1 in (17, 34)] == [[], [frame]]
    assert costs(ev(0x151, [("sys.input_layer_push", (112,))], [(34, 34)])) == [frame]
    show = [("sys.input_layer_pop", (112,)), ("sys.check_skip", ())]
    assert costs(ev(0x140, show, [(517, 550), (550, 550)])) == [frame]  # frames 31 to 33
    assert costs(ev(0x158, [("gfx1.window_get_cursor", (0,))], [(34, 34)])) == [frame]
    shift = tclock.Shift({})
    shift.feed(ev(0x122, [], [], 34))  # its hand-off ends at a boundary: a whole frame beyond the first
    assert shift.s == tc.GRID
    assert isinstance(tmp_path, Path)
    nested = {
        "ev": "cmd",
        "file": None,
        "off": None,
        "token": "0x151",
        "t0": 0,
        "t1": 200,
        "ops": [{"n": "sys.input_layer_push", "a": [112], "t": 34}, {"n": "sys.check_skip", "a": [], "t": 34}],
    }
    ops = [{"n": "sys.file_exists", "a": [], "t": 0}, {"n": "gfx0.snapshot_prio", "a": [], "t": 200}]
    caller = {"ev": "cmd", "file": "Main", "off": "0x10", "token": "0x280", "t0": 0, "t1": 300, "f0": 0, "f1": 18,
              "args": [0], "ops": ops}  # fmt: skip
    trace = tmp_path / "trace.jsonl"
    trace.write_text(json.dumps(nested) + "\n" + json.dumps(caller) + "\n")
    tracefiles.write(tmp_path)
    (e,) = tc.events(trace)
    assert [n for n, _ in e.prims] == [
        "sys.file_exists",
        "sys.input_layer_push",
        "sys.check_skip",
        "gfx0.snapshot_prio",
    ]
    assert costs(e) == [frame] and e.prim_ms[0] == (0, 34)


def test_a_bust_shot_commit_takes_its_controllers_picture_loads_out(tmp_path: object) -> None:
    """Ruling W3-R25: a background file beside a trace (the re-run's other threads' lines) gives each bust-shot
    command the spans of the picture loads of the controllers started during it, merged where they overlap and only
    those it waited through; they join its load latency (their ms, carried, W3-R26 D). A load during another
    command (a message the script went on to) is not that command's. A file from another run fails."""
    import json
    from pathlib import Path

    from utsusemi.bgi import tracecheck as tc
    from utsusemi.common import JsonObject

    assert isinstance(tmp_path, Path)
    cmds: list[JsonObject] = [
        {"ev": "cmd", "seq": 5, "file": "Main", "off": "0x10", "token": "0x2c6", "t0": 0, "t1": 100, "f0": 0, "f1": 6,
         "args": [0], "ops": []},
        {"ev": "cmd", "seq": 6, "file": "Main", "off": "0x20", "token": "0x140", "t0": 100, "t1": 300, "f0": 6,
         "f1": 18, "args": [0], "ops": []},
    ]  # fmt: skip

    def op(tid: int, during: int, n: str, t: int) -> str:
        return json.dumps({"ev": "op", "tid": tid, "during": during, "pc": PROGRAMS["controller"], "n": n, "t": t})

    rcv, pic = sides.RECEIVE, sides.PICTURE_LOAD
    lines = [op(50, 5, rcv, 0), op(50, 5, pic, 0), op(51, 5, rcv, 0),
             op(51, 5, pic, 2), op(50, 5, "gfx0.obj_path", 17), op(51, 5, "gfx0.obj_path", 18),
             op(52, 6, rcv, 100), op(52, 6, pic, 100), op(52, 6, "gfx0.obj_path", 120)]  # fmt: skip
    (tmp_path / "trace.jsonl").write_text("".join(json.dumps(c) + "\n" for c in cmds))
    head = {"ev": "background", "digest": sides.command_digest(cmds)}
    (tmp_path / sides.BACKGROUND).write_text(json.dumps(head) + "\n" + "\n".join(lines) + "\n")
    commit, msg = tc.events(tmp_path / "trace.jsonl")
    assert commit.side_loads == ((0, 18),) and commit.load_ms == 18
    (load,) = commit.costs()  # another thread's span: the commit's own boundary waits meanwhile still count
    assert (load.adaptation, load.ms, load.at, load.own) == ("load-latency", Fraction(18), Fraction(18), False)
    assert msg.side_loads == () and msg.costs() == ()
    (tmp_path / sides.BACKGROUND).write_text(json.dumps(head | {"digest": "0"}) + "\n")
    with pytest.raises(tc.TraceCheckError, match="utsusemi retrace"):
        list(tc.events(tmp_path / "trace.jsonl"))


def test_a_bust_shot_commit_takes_its_controllers_path_overrun_out(tmp_path: object) -> None:
    """Ruling W3-R30: a controller's loads belong to the last command that started at or before it received its slot
    (a staged command that started in the same ms is not the commit); its path primitive blocks until the change's
    time and the reference's returns past it, which counts for the bust-shot command that runs while it returns:
    with controllers side by side the last return past the last change end is that command's primitive overrun,
    another thread's; each path carries its controller's receipt, and the commit's loop, resuming at the boundary
    after the return, re-syncs the shift there (ruling W3-R41)."""
    import json
    from pathlib import Path

    from utsusemi.common import JsonObject

    assert isinstance(tmp_path, Path)
    cmds: list[JsonObject] = [
        {"ev": "cmd", "seq": 5, "file": "Main", "off": "0x10", "token": "0x2c6", "t0": 0, "t1": 0, "f0": 0, "f1": 0,
         "args": [0], "ops": []},
        {"ev": "cmd", "seq": 6, "file": "Main", "off": "0x20", "token": "0x2dc", "t0": 0, "t1": 334, "f0": 0,
         "f1": 20, "args": [0], "ops": []},
    ]  # fmt: skip

    def op(tid: int, n: str, t: int, a: tuple[int, ...] = ()) -> str:
        return json.dumps(
            {"ev": "op", "tid": tid, "during": 5, "pc": PROGRAMS["controller"], "n": n, "t": t, "a": list(a)}
        )

    path = (0, 1, 0, 1, 0, 0, 256, 300, 250)  # the path move's arguments: its time is the eighth
    lines = [op(50, sides.RECEIVE, 0), op(50, sides.PICTURE_LOAD, 0), op(50, "gfx0.obj_path", 3, path),
             op(50, "gfx0.present", 320), op(51, sides.RECEIVE, 0), op(51, "gfx0.obj_path", 2, path),
             op(51, "gfx0.present", 330)]  # fmt: skip
    (tmp_path / "trace.jsonl").write_text("".join(json.dumps(c) + "\n" for c in cmds))
    head = {"ev": "background", "digest": sides.command_digest(cmds)}
    (tmp_path / sides.BACKGROUND).write_text(json.dumps(head) + "\n" + "\n".join(lines) + "\n")
    staged, commit = tc.events(tmp_path / "trace.jsonl")
    assert staged.side_paths == () and commit.side_paths == ((2, 330, 300, 0), (3, 320, 300, 0))
    (load,) = commit.costs()
    assert (load.adaptation, load.ms) == ("load-latency", Fraction(3))
    shift = tclock.Shift({})
    shift.feed(commit)  # the change ends at 300 ms (frame 18), the clean loop a frame later; resumed at 334 (frame 20)
    assert shift.ms["primitive-overrun"] == 27 and shift.s == tc.GRID


def test_a_commits_loop_resyncs_where_it_resumes_from_the_change_end_counted_from_the_batchs_receipt() -> None:
    """Ruling W3-R41: a commit without wait at 1000 ms (a boundary) applies its batch; the controller receives its slot
    there and its picture load ends its turn, so its 300 ms change starts at the next boundary (1017 ms) and ends on one
    (1316.67 ms); the controller returns a boundary later and the script's loop on the record, checking in that pass
    before the motion manager clears it, resumes a boundary after that (1350 ms, frame 81). The runtime applies the
    batch at the commit: the change ends at 1300 ms (frame 78), its commit's loop a frame later (79). The loop re-syncs
    the shift at its resume from the change's end counted from the receipt at the shift in force there, as a deadline
    counts from its anchor: 2 frames, so the next command is in frame 79, a 10 ms load taken out between the receipt
    and the commit absorbed; the run past the change end counted from the change's own start, 1333.33 - 1316.67, is the
    primitive overrun. A loop that ran on without a boundary (a zoom's controller returns without a present) carries
    that overrun instead (ruling W3-R30), from its end state's present on (ruling W3-R43)."""
    commit = _ev(1, 0x2DC, 1000, 1000, (), jumps=(1000,))
    load = _ev(2, 0x1A5, 1000, 1010, (("snd.se_load_ex", (16,), 1000, 1010), ("snd.se_play", (16,), 1010, 1010)))
    wait = replace(_ev(3, 0x2DC, 1017, 1350, (), jumps=(1017, 1334, 1350)), side_paths=((1017, 1334, 300, 1000),))
    after = _ev(4, 0x110, 1350, 1350, (), jumps=(1350,))
    evs = [commit, load, wait, after]
    steps = [tl.Step("main", k, e.off, "X", k, k, tl.Assets()) for k, e in enumerate(evs)]
    shift = tclock.Shift({})
    ms, _ = tclock.match(evs, steps, shift=shift)
    assert [m.ref_frame for m in ms] == [60, 60, 60, 79]
    assert shift.ms["primitive-overrun"] == tc.GRID and shift.ms["load-latency"] == 10
    zoom = replace(_ev(5, 0x2CA, 1017, 1336, (), jumps=(1017,)), side_paths=((1017, 1334, 300, 1017),))
    carried = tclock.Shift({})
    carried.feed(zoom)
    assert carried.s == 17 and carried.waits == 0  # 1333.67 (its clock last jumped at 1017) less 1316.67
    # ruling W3-R43: a change that ends inside a frame (1319.67 ms) presents its end state at the next boundary
    # (1333.33 ms), the commit's busy tail the runtime holds: only the run past that present is overrun
    # a second controller that received its slot in the commit's pass but started its change a pass later returns
    # exactly at its own change's end (1317 ms, a boundary): the loop still resumes at the next boundary (1334 ms) and
    # re-syncs there from the batch's receipt (ruling W3-R43): the next command is in frame 79 (without, 80)
    tie = replace(_ev(7, 0x2DC, 1000, 1334, (), jumps=(1000, 1300, 1317, 1334)),
                  side_paths=((1000, 1300, 300, 1000), (1017, 1317, 300, 1000)))  # fmt: skip
    evs = [tie, _ev(8, 0x110, 1334, 1334, (), jumps=(1334,))]
    steps = [tl.Step("main", k, e.off, "X", k, k, tl.Assets()) for k, e in enumerate(evs)]
    assert [m.ref_frame for m in tclock.match(evs, steps)[0]] == [60, 79]
    late = replace(_ev(6, 0x2CA, 1017, 1336, (), jumps=(1017,)), side_paths=((1020, 1334, 300, 1017),))
    held = tclock.Shift({})
    held.feed(late)
    assert held.s == Fraction(1, 3)


def test_an_absolute_deadline_absorbs_the_shift_carried_before_it() -> None:
    """Ruling W3-R23 (STOP-3): an interval ending at an absolute deadline (a sound effect's or a voice's wait at its
    sound's end, the timer's at its base plus its time, a voiced message's advance after its voice) is compared at the
    later of its own adjusted start and its anchor's adjusted time plus the length or the target: the time taken out
    between the anchor and the wait was absorbed by the deadline (the sound plays and the timer runs in real time),
    so the commands after it keep only the shift up to the anchor; a deadline already past at the wait's adjusted
    start absorbs only what lies beyond it (in the carried shift's clock, W3-R26 D)."""
    from utsusemi.bgi import tracecheck as tc
    from utsusemi.bgi import traceclock as tclock

    def ev(off: int, token: int, t0: int, t1: int, prims: tuple[tuple[str, tuple[int, ...], int, int], ...] = (),
           args: tuple[int, ...] = (0,), rets: tuple[int | None, ...] = ()) -> tc.Event:  # fmt: skip
        return tc.Event("main", off, token, t0, t1, 0, 0, args, None, tuple(p[:2] for p in prims),
                        tuple(p[2:] for p in prims), rets=rets)  # fmt: skip

    def shifts(evs: list[tc.Event], sounds: dict[tuple[str, int], Fraction]) -> list[Fraction]:
        steps = [tl.Step("main", k, e.off, "X", k, k, tl.Assets()) for k, e in enumerate(evs)]
        return [m.shift for m in tclock.match(evs, steps, sounds=sounds)[0]]

    # the sound's play: its end where the reference's game put it, the length its engine returned (ruling W3-R55 B2)
    play = ev(1, 0x1A1, 0, 0, (("snd.se_play", (16, 128, 64), 0, 0),), rets=(500,))
    load = ev(2, 0x2C0, 10, 45, (("gfx0.bmp_load", (1,), 10, 45),))  # 35 ms of load
    wait = ev(3, 0x1A3, 100, 500, (("sys.wait_time_key", (400, 1, 113), 100, 500),))
    after = ev(4, 0x110, 500, 500)
    length = {("main", 1): Fraction(500)}
    assert shifts([play, load, wait, after], length) == [0, 0, 35, 0]
    assert shifts([play, load, wait, after], {}) == [0, 0, 35, 0]  # the reference's own end, the converter's unknown
    unheard = ev(1, 0x1A1, 0, 0, (("snd.se_play", (16, 128, 64), 0, 0),))
    assert shifts([unheard, load, wait, after], length) == [0, 0, 35, 35]  # its end not logged: no deadline
    late = ev(3, 0x1A3, 600, 600)  # the sound ended 100 ms before the wait: of the 170 ms taken out 70 are absorbed
    slow = ev(2, 0x2C0, 10, 180, (("gfx0.bmp_load", (1,), 10, 180),))
    assert shifts([play, slow, late, ev(4, 0x110, 600, 600)], length) == [0, 0, 170, 100]
    base, until = ev(1, 0x112, 0, 0), ev(3, 0x113, 100, 500, args=(500,))
    assert shifts([base, load, until, after], {}) == [0, 0, 35, 0]  # the timer's target


def test_the_carried_shift_resyncs_at_the_references_boundary_waits() -> None:
    """Ruling W3-R26 D: the reference's machinery is taken out in ms and carried: a 10 ms load and a wait primitive's
    1 ms past its time leave an 11 ms shift on a chain of timed waits, which pushes a command at 601 ms back over the
    boundary at 600 ms (the frames each crossed: none); at the next wait that ends at a boundary (a present whose
    pass ends at the next boundary instant) the shift becomes the frames of the boundaries after t - s up to t: one
    here, none where t - s stays in t's frame (the 11 ms absorbed)."""
    from utsusemi.bgi import tracecheck as tc
    from utsusemi.bgi import traceclock as tclock

    def ev(off: int, t0: int, t1: int, prims: tuple[tuple[str, tuple[int, ...], int, int], ...]) -> tc.Event:
        return _ev(off, 0x110, t0, t1, prims, jumps=(t1,) if prims and prims[-1][0] == "gfx0.present" else ())

    assert refclock.boundary(37) == 617 and refclock.boundary(36) == 600  # 616.7 rounds up to 617

    def run(wait_end: int, present_end: int) -> list[Fraction]:
        load = ev(1, 0, 10, (("snd.se_load_ex", (16,), 0, 10), ("snd.se_play", (16,), 10, 10)))
        wait = ev(2, 10, wait_end, (("sys.wait_time_key", (wait_end - 11, 0, 0), 10, wait_end),))
        show = ev(3, wait_end, present_end, (("gfx0.present", (0,), wait_end, present_end),))
        after = _ev(4, 0x110, present_end, present_end, (), jumps=(present_end,))
        evs = [load, wait, show, after]
        steps = [tl.Step("main", k, e.off, "X", k, k, tl.Assets()) for k, e in enumerate(evs)]
        ms, _ = tclock.match(evs, steps)
        return [m.shift for m in ms] + [Fraction(m.ref_frame) for m in ms]

    # 601 ms less 11 is in frame 35; the present at 601 ms: the boundary at 600 ms lies after 590 ms: a whole frame
    assert run(601, 617) == [0, 10, 11, tc.GRID, 0, 0, 35, 36]
    # the present at 595 ms: 584 ms is in its frame (35): the 11 ms are absorbed, nothing is carried on
    assert run(595, 600) == [0, 10, 11, 0, 0, 0, 35, 36]


def _ev(
    off: int,
    token: int,
    t0: int,
    t1: int,
    prims: tuple[tuple[str, tuple[int, ...], int, int], ...],
    args: tuple[int | None, ...] = (0,),
    frames: tuple[int, int] = (0, 0),
    jumps: tuple[int, ...] = (),
) -> tc.Event:
    """A command; `jumps`: the boundary instants its clock jumped to (a pass that presented ended there, `refclock`)."""
    rounds = tuple((ms, refclock.rounding(tc.frame_of(ms))) for ms in jumps)
    return tc.Event("main", off, token, t0, t1, *frames, args, None, tuple(p[:2] for p in prims),
                    tuple(p[2:] for p in prims), rounds=rounds)  # fmt: skip


def test_a_window_fade_loop_resyncs_the_shift_at_its_end_condition() -> None:
    """Ruling W3-R30: the window's fade loop (input layer 113 open, its clock read, then a fade step and a present per
    pass until its first check at or after its start plus the fade's whole 4 ms ticks, then the closing frame wait)
    re-syncs the carried shift at that end condition c, to the boundaries in [c - s, c), and not at its own presents:
    a 10 ms shift carried into a 150 ms show from 1000 ms (c = 1148 ms) is absorbed, where the loop's first present
    would have counted the boundary at 1000 ms and carried a whole frame on; in skip mode the loop has one tick."""
    load = _ev(1, 0x1A5, 0, 10, (("snd.se_load_ex", (16,), 0, 10), ("snd.se_play", (16,), 10, 10)))
    prims: list[tuple[str, tuple[int, ...], int, int]] = [
        ("sys.input_layer_push", (113,), 1000, 1000),
        ("sys.count_keys", (8577,), 1000, 1004),
    ]
    t = 1004
    for b in (1017, 1034, 1050, 1067, 1084, 1100, 1117, 1134, 1150):
        prims += [("gfx0.obj_set_fade", (0, 1), t, t), ("gfx0.present", (0,), t, b), ("sys.count_keys", (8577,), b, b)]
        t = b
    prims += [("sys.wait_time_key", (-1, 0, 0), 1150, 1167), ("sys.input_layer_pop", (113,), 1167, 1167)]
    boundaries = (1017, 1034, 1050, 1067, 1084, 1100, 1117, 1134, 1150, 1167)
    show = _ev(2, 0x152, 1000, 1167, tuple(prims), args=(150,), jumps=boundaries)
    assert traceloops.fade_loops(show, False) == [(1000, 1150, 1148)]
    assert traceloops.fade_loops(show, True) == [(1000, 1150, 1004)]
    shift = tclock.Shift({})
    shift.feed(load)
    assert shift.s == 10
    shift.feed(show)
    assert shift.s == 0 and shift.waits == 2  # the condition and the closing frame wait


def test_a_transition_tween_without_time_presents_its_end_state_as_the_scripts_wait() -> None:
    """Ruling W3-R33 (a): the reference's transition tween with no time presents its end state at the next boundary
    and returns after that present, a constant of the primitive: that frame is the script's own wait (a boundary
    wait the shift re-syncs at), as the runtime holds a frame yield there, not overrun; only a return past that
    boundary is taken out. The two 2 ms passes of the procedure's zero waits around it are overrun as before."""
    over = "primitive-overrun"
    zero = ("sys.wait_time_key", (0, 0, 0))
    tween = ("gfx0.obj_tween_full", (0, 0, 0, 0, 0, 0, 0, 0, 250))

    def ev(back: int) -> tc.Event:
        prims = ((*zero, 1000, 1002), (*tween, 1002, back), (*zero, back, back + 2))
        return _ev(1, 0x280, 1000, back + 2, prims, jumps=tuple(b for b in (1017, 1034) if b <= back))

    on_time = ev(1017)  # 1016.7 ms, the first boundary after 1002 ms, rounds up to 1017
    assert [(c.adaptation, c.ms) for c in on_time.costs(True)] == [(over, Fraction(2)), (over, Fraction(2))]
    late = ev(1034)  # a frame past its end state's present: that frame is overrun (the whole call its span, W3-R60)
    assert [(c.adaptation, c.ms, c.span) for c in late.costs(True)][1] == (over, tc.GRID, (1002, 1034))
    shift = tclock.Shift({}, skip=True)
    shift.feed(on_time)
    assert shift.waits == 1 and shift.s == 2 and shift.ms[over] == 4  # re-synced at 1017 ms, then the last pass


def test_a_layer_fade_presents_its_end_state_and_the_shift_resyncs_there() -> None:
    """Ruling W3-R34: the reference's layer fade (and filter) presents its end state at the first boundary after its
    start whatever its time; when its time ends before that boundary, that present is the script's own wait: the shift
    re-syncs there (from the call's start), and only the return past it is overrun, carried after the re-sync. A call at
    a boundary instant (1000 ms) without time that returns two boundaries later (1034 ms): one frame of the script's,
    one of overrun; a filter whose command a skip trace's game ran in normal play (its read of the skip key, ruling
    W3-R40) runs its own time (the duration filter reads the key, census b566d4fa0f3a2c1c:204-211)."""
    fade = _ev(1, 0x3C1, 1000, 1034, (("gfx0.obj_fade_ex", (0, 256, 0), 1000, 1034),), jumps=(1017, 1034))
    (cost,) = fade.costs()
    assert (cost.ms, cost.span, cost.clean) == (tc.GRID, (1000, 1034), (1000, 0))  # 1033.33 less 1016.67 ms
    shift = tclock.Shift({})
    shift.feed(fade)
    assert shift.waits == 1 and shift.s == tc.GRID
    assert tc.frame_of(fade.instant(1034) - shift.s) - tc.frame_of(1000) == 1  # the next command a frame later, as ours
    show = (("gfx0.filter_show", (1, 1), 102, 186),)
    up = _ev(2, 0x391, 102, 186, show, (1000, 1))
    skipping = tclock.Shift({}, skip=True)
    skipping.feed(up)
    keyup = tclock.Shift({}, skip=True, normal=frozenset({("main", 2, 102)}))
    keyup.feed(up)
    assert skipping.s == 186 - 7 * tc.GRID and keyup.s == 0  # its first boundary 116.67 ms: overrun past it, or none


def test_a_filter_whose_time_ends_after_its_end_states_boundary_carries_the_shift() -> None:
    """Ruling W3-R59: a filter (or layer fade) whose time ends after the first boundary after its start is a timed wait
    of the script, its return past its time the primitive overrun: the whole call is the overrun's span, so the boundary
    it returned on re-syncs nothing and a sub-frame shift carried into it stays (here 10 ms, plus the 2 frames it ran
    past 1 700 ms); re-synced from the call's start, as a single presenting pass, it would drop to whole frames (50 ms),
    the next command a frame late against ours (the persistent +1 of (2269f56de7c8d3fc, 0x1cd3c))."""
    show = (("gfx0.filter_show", (1, 1), 1000, 1734),)
    up = _ev(1, 0x391, 1000, 1734, show, (700, 1), jumps=(1734,))
    (cost,) = up.costs()
    assert (cost.adaptation, cost.ms, cost.span, cost.clean) == (
        "primitive-overrun",
        2 * tc.GRID,
        (1000, 1734),
        (1000, 700),
    )
    shift = tclock.Shift({})
    shift.s = Fraction(10)
    shift.feed(up)
    assert shift.s == 10 + 2 * tc.GRID and shift.waits == 0


def test_every_command_that_loops_on_its_own_motion_record_takes_its_run_past_its_time_out() -> None:
    """Ruling W3-R61 (the -1 segments from (464134f738b015f5, 0xcd2c), (226d7b6de7cbed85, 0x244), (fdcfdf5935ec9bbe,
    0x7150)): every filter command and the background's pan and zoom stage their change as their own motion record and
    loop on it until the worker's tween clears it (`tracecheck.OVERRUN`): a preset's 200 ms filter and a pan's 1 500 ms
    from 1000 ms that returned 19 ms past (the tween's end step at the boundary, its return a frame later, then a silent
    pass) have that run taken out as the filter's (`_past`); only 0x391 and 0x393 had it, so it stayed in the clock."""
    for token, prim, args, t in (
        (0x390, "filter_show", (200, 1), 200),
        (0x248, "bg_show", (None, *(0,) * 8, 1500, 1), 1500),
    ):
        e = _ev(1, token, 1000, 1019 + t, ((f"gfx0.{prim}", (1, 1), 1000, 1019 + t),), args, jumps=(1017 + t,))
        assert [(c.adaptation, c.ms, c.clean) for c in e.costs()] == [("primitive-overrun", Fraction(56, 3), (1000, t))]
        shift = tclock.Shift({})
        shift.feed(e)
        assert shift.s == Fraction(56, 3)


def test_a_layer_fades_own_wait_ends_where_the_clean_clock_has_its_end_states_present() -> None:
    """Ruling W3-R60 (T-TRACE; trace 10's loop of 2-11 ms background fades at (2269f56de7c8d3fc, 0x471a8...)): the
    script's own wait in a layer fade ends at the later of its start plus its time and the first boundary after its
    start on the clean clock, where the runtime's ends, not the reference's own first boundary: its loads and
    overruns taken out before the call leave the call elsewhere in its frame. A fade of 8 ms called at 1048 ms, 2 ms
    before the reference's boundary (1050), returned two boundaries later (1084): with 10 ms carried, the clean call is
    at 1038, its first boundary 1050 after its 8 ms, so its wait ends there (a boundary wait) and the shift becomes
    the 33.33 ms from it to the return; the reference's own boundary (before its time) would have kept the 10 ms and
    taken out the 28 ms past 1056, ending the clean wait 4 ms sooner than the runtime's."""
    fade = _ev(
        1, 0x240, 1048, 1084, (("gfx0.obj_fade_ex", (0, 0, 8), 1048, 1084),), args=(0, 8, 1), jumps=(1050, 1067, 1084)
    )
    (cost,) = fade.costs()
    assert (cost.span, cost.clean, cost.ms) == ((1048, 1084), (1048, 8), fade.instant(1084) - 1056)
    shift = tclock.Shift({})
    shift.s = Fraction(10)
    shift.feed(fade)
    assert shift.s == fade.instant(1084) - 63 * tc.GRID and shift.waits == 1  # 1083.33 less 1050
    plain = tclock.Shift({})
    plain.feed(fade)  # no shift: the clean call is the reference's, its time ends after its first boundary
    assert plain.s == fade.instant(1084) - 1056 and plain.waits == 0


def test_a_message_typed_at_a_scene_speed_takes_its_glyphs_and_readings_from_the_oracles_text() -> None:
    """Ruling W3-R46: under a scene's speed override (its rich parameters 48, 150) the reference's typing ends by the
    poll model over the oracle's glyph nodes (a ruby reading of two glyphs over the last of four: the last node
    shown at step 331, A-15 section 2.2), its call's pass presenting nothing (first poll 2 ms later): the return at
    1334 is the model's (1300 without the reading), and the clean typing from the same call ends on the same
    boundary."""
    glyphs = Glyphs(4, ((3, 1, 2),))
    prims = (("gfx2.text_out_styled", ()),)
    back = msgpolls.typing_end(1000, False, glyphs, 48, 150)
    msg = tc.Event("main", 0x30, 0x140, 1000, back, 60, 81, (None, 0, 0, 0, 1), None, prims, ((1000, back),))
    shift = tclock.Shift({}, glyphs={("main", 0x30): glyphs})
    speed = tc.Event("main", 0x10, 0x145, 900, 900, 54, 54, (1, 50), None, (("set_rich_params", (48, 150)),),
                     ((900, 900),))  # fmt: skip
    shift.feed(speed)
    shift.feed(msg)
    assert back == 1334 and msgpolls.typing_end(1000, False, Glyphs(4), 48, 150) == 1300
    assert shift.s == Fraction(4000, 3) - Fraction(1_333_334, 1000)  # one boundary: its instant against the clean us
    assert shift.polls == {"typing_True": 1}


def test_a_hand_off_pass_after_a_load_past_its_pending_present_ends_the_clean_pass_at_that_boundary() -> None:
    """Ruling W3-R34 (4): the script presents at a boundary instant (50 ms), then a load of its turn runs past the
    next boundary (50 to 69 ms) and its set-up's free post yields a pass the reference ran at once (69 to 71 ms): the
    reference presented late, without waiting; the clean clock's pass ends at the boundary after the present (66.67 ms
    clean), which the reference's pass end stands for, so the set-up's next present (73 ms) is a frame later on the
    adjusted clock than without the rule; without a pending present the rule does nothing."""

    def ev(token: int, prims: list[tuple[str, tuple[int, ...]]], spans: list[tuple[int, int]], t0: int) -> tc.Event:
        return tc.Event("main", 1, token, t0, spans[-1][1], 0, 0, (0,), None, tuple(prims), tuple(spans))

    msg = ev(0x140, [("gfx0.present", (0,))], [(50, 50)], 50)
    load = ev(0x1A5, [("snd.se_load_ex", (24, 1)), ("snd.se_play", (24,))], [(50, 69), (69, 69)], 50)
    setup = ev(0x302, [("sys.thread_post_n", (16, 2)), ("gfx0.present", (0,))], [(69, 71), (73, 73)], 69)
    shift = tclock.Shift({})
    for e in (msg, load):
        shift.feed(e)
    assert shift.s == 19  # the load taken out
    shift.feed(setup)
    assert shift.s == 71 - tc.GRID * 4  # the free post's pass end is the clean boundary of 66.67 ms
    assert shift.ms["load-latency"] == 19 + (71 - tc.GRID * 4) - 19
    quiet = tclock.Shift({})
    for e in (load, setup):
        quiet.feed(e)
    assert quiet.s == 19


def test_a_waiting_removal_takes_its_record_threads_late_run_on_out(tmp_path: object) -> None:
    """Ruling W3-R36: a waiting removal loops on its record, whose thread fades in the engine's tween and runs on in
    its next pass, at the first boundary at or after the tween's own end; the reference's thread that runs on a
    boundary later (the background lines: its next call after the tween) counts that run past as the removal's
    primitive overrun, another thread's; one that runs on at that boundary costs nothing, nor does a removal that
    did not wait through it."""
    import json
    from pathlib import Path

    from utsusemi.common import JsonObject

    assert isinstance(tmp_path, Path)

    def cmd(seq: int, off: str, t0: int, t1: int) -> JsonObject:
        return {"ev": "cmd", "seq": seq, "file": "Main", "off": off, "token": "0x306", "t0": t0, "t1": t1, "f0": 0,
                "f1": 0, "args": [0, 500, 1], "ops": []}  # fmt: skip

    def op(tid: int, n: str, t: int, a: tuple[int, ...] = ()) -> str:
        return json.dumps({"ev": "op", "tid": tid, "during": 5, "pc": PROGRAMS["fade"], "n": n, "t": t, "a": list(a)})

    tween = (0, 0, 0, 0, 256, 0, 0, 500, 250)  # the fade's arguments: its time is the eighth
    cmds = [cmd(1, "0x10", 0, 534), cmd(2, "0x20", 1000, 1534), cmd(3, "0x30", 2000, 2000)]
    rcv, tw = sides.RECEIVE, sides.TWEEN
    lines = [op(70, rcv, 0), op(70, tw, 0, tween), op(70, "sys.thread_post_n", 517),
             op(71, rcv, 1000), op(71, tw, 1000, tween), op(71, "sys.thread_post_n", 1500)]  # fmt: skip
    (tmp_path / "trace.jsonl").write_text("".join(json.dumps(c) + "\n" for c in cmds))
    head = {"ev": "background", "digest": sides.command_digest(cmds)}
    (tmp_path / sides.BACKGROUND).write_text(json.dumps(head) + "\n" + "\n".join(lines) + "\n")
    late, timely, quick = tc.events(tmp_path / "trace.jsonl")
    assert late.side_fade == ((0, 500, 517),) and timely.side_fade == ((1000, 500, 1500),) and quick.side_fade == ()
    (over,) = late.costs()
    assert (over.adaptation, over.ms, over.at, over.own) == ("primitive-overrun", Fraction(17), Fraction(517), False)
    assert timely.costs() == () and quick.costs() == ()


def test_an_animation_starts_silent_receive_behind_a_queue_is_the_silent_pass() -> None:
    """Ruling W3-R36: an animation start (0x302) behind a transition's queue waits in its receive loop through passes
    of the reference's threads; where the command presented nothing but its own presents, those passes were silent
    whatever boundaries they crossed, and the runtime's hand-off yields take no time there: the receive span is the
    silent pass's; with another present in it, nothing is taken out."""

    def ev(f1: int) -> tc.Event:
        prims = (("gfx0.present", (0,)), ("sys.switch_thread", (16,)), ("sys.thread_recv", ()))
        return tc.Event("main", 1, 0x302, 0, 67, 0, f1, (0,), None, prims, ((2, 2), (2, 17), (17, 67)))

    assert [(c.adaptation, c.ms, c.span) for c in ev(1).costs(skip=True)] == [("silent-pass", Fraction(50), (17, 67))]
    assert ev(2).costs(skip=True) == ()


def test_the_exact_clock_takes_each_logged_time_as_its_instant_and_a_boundary_wait_only_where_it_jumped() -> None:
    """Ruling W3-R39: every logged time the carried shift takes into the clean clock is the instant it stands for. A
    sound load from 34 ms (the clock's jump to 33.33 ms) to 52 ms (a present on the way: its jump to 50 ms, then a
    silent pass) costs 18.67 ms, so the next command's adjusted time is the load's own start (with a half-ms shift
    carried in, both in frame 1), where an exact cost against the whole-ms start (34) put the next command 0.67 ms
    before the load's start, across the boundary at 33.33 ms (the mixed accounting measured in report 97). A call that
    returns at 34 ms reached by silent passes (nothing presented) did not wait for a boundary: no re-sync, and 34
    stands for 34 ms; had its clock jumped there it would have."""
    load = (("snd.se_load_ex", (16,), 34, 52), ("snd.se_play", (16,), 52, 52))
    evs = [_ev(1, 0x1A1, 34, 52, load, jumps=(34, 50)), _ev(2, 0x110, 52, 52, (), jumps=(50,))]
    shift = tclock.Shift({})
    shift.s = Fraction(1, 2)
    steps = [tl.Step("main", k, e.off, "X", k, k, tl.Assets()) for k, e in enumerate(evs)]
    ms, _ = tclock.match(evs, steps, shift=shift)
    assert evs[0].costs()[0].ms == 52 - 2 * tc.GRID and [m.ref_frame for m in ms] == [1, 1]
    assert ms[0].ref_at - ms[0].shift == ms[1].ref_at - ms[1].shift  # the adjusted clock does not run backwards
    wait = (("sys.count_keys", (0,), 0, 34),)
    silent, jumped = tclock.Shift({}), tclock.Shift({})
    silent.feed(_ev(3, 0x110, 0, 34, wait))
    jumped.feed(_ev(3, 0x110, 0, 34, wait, jumps=(34,)))
    assert (silent.waits, jumped.waits) == (0, 1)
    assert silent.end == (34, Fraction(34)) and jumped.end == (34, 2 * tc.GRID)


def test_the_references_rain_redraws_go_to_the_oracles_session_on_the_adjusted_clock() -> None:
    """Ruling W3-R40: the reference's frame driver redraws the rain at every multiple of 50 ms of its clock while the
    rain exists (`tracecheck.rain_redraws`: from its creation to its deletion, each command's up to the next one's
    start, a command a procedure called lending its calls); each redraw goes to the oracle's session on the adjusted
    clock, its instant less the shift in force there (a 10 ms load before it moves it 10 ms earlier), anchored at the
    last matched command that started at or before it, by that command's site and occurrence, as the frames after the
    one the command starts in on the adjusted clock and its offset into its own frame (us, rounded up)."""

    def line(off: str | None, t0: int, t1: int, *calls: tuple[str, int]) -> dict[str, object]:
        return {
            "ev": "cmd",
            "file": off and "a",
            "off": off,
            "t0": t0,
            "t1": t1,
            "ops": [{"n": n, "t": t} for n, t in calls],
        }

    lines = [
        line("0x10", 40, 60, ("ext1.rain_create", 45)),
        line("0x20", 60, 160),
        line(None, 160, 160, ("ext1.rain_delete", 210)),  # logged before the command whose procedure called it
        line("0x30", 160, 230),
    ]
    assert tc.rain_redraws(lines, [0, 1, 3]) == {0: (50,), 1: (100, 150), 3: (200,)}  # type: ignore[arg-type]
    load = (("snd.se_load_ex", (16,), 0, 10), ("snd.se_play", (16,), 10, 10))
    evs = [
        replace(_ev(1, 0x110, 0, 40, load), rain=(20,)),
        replace(_ev(2, 0x110, 40, 100, ()), rain=(50,)),
        replace(_ev(1, 0x110, 100, 120, ()), rain=(100,)),
    ]
    steps = [tl.Step("main", k, e.off, "X", k, k, tl.Assets()) for k, e in enumerate(evs)]
    shift = tclock.Shift({})
    ms, _ = tclock.match(evs, steps, shift=shift)
    assert shift.redraws == [
        (20, Fraction(10)),
        (50, Fraction(40)),
        (100, Fraction(90)),
    ]  # each less the 10 ms the load took before it
    # 10 ms into the first command's frame; 40 ms one frame after the second's (30 ms), 6.67 ms into it; 90 ms in the
    # second run of the first command's site, in its frame (83.33 ms)
    assert traceinputs.dues(evs, ms, shift.redraws) == {
        ("main", 1): {1: ((0, 10_000, 20),), 2: ((0, 6_667, 100),)},
        ("main", 2): {1: ((1, 6_667, 50),)},
    }
    assert shift.fresh().redraws == [] and shift.fresh().sounds is shift.sounds


def test_a_voiced_advance_anchors_on_the_references_own_voice_end_and_the_model_is_checked_against_it() -> None:
    """Ruling W3-R43 B2: the voiced advance's deadline is the reference's own voice end (the typing call's start plus
    its start delay) less the shift in force where the voice started (it plays in real time: the 35 ms load and the
    re-sync after its start are absorbed, booked; the voice's fraction of a ms the reference's whole-ms start delay
    drops added back); the clean advance is due the auto delay after it, at once (ruling W3-R46); the model's voice end
    (the converter's length from the voice's adjusted start) is checked against it within the voice tolerance — a
    length 40 ms too long fails the check and does not move the reference's adjusted advance; the reference's own
    advance past the clean one, its silent passes' 3 ms, is booked, and what no regime reproduces beyond a grain and a
    frame is a finding; a sound's wait likewise past its deadline."""

    def ev(off: int, token: int, t0: int, t1: int, prims: tuple[tuple[str, tuple[int, ...], int, int], ...],
           args: tuple[int | None, ...] = (0,)) -> tc.Event:  # fmt: skip
        return tc.Event("main", off, token, t0, t1, 0, 0, args, None, tuple(p[:2] for p in prims),
                        tuple(p[2:] for p in prims))  # fmt: skip

    voice = ev(1, 0x1A5, 0, 0, (("snd.se_play", (24, 128, 64), 0, 0),))
    load = ev(2, 0x2C0, 10, 45, (("gfx0.bmp_load", (1,), 10, 45),))

    def msg(late: int) -> tc.Event:  # its voice heard at 100 + 900 ms, its return 3 ms past it and 180 ms (+ late)
        t1 = 1000 + 3 + late + 180
        prims = (("gfx0.text_set_start_delay", (1, 900), 100, 100), ("gfx0.text_set_auto_advance", (1, 180), 100, 100),
                 ("gfx0.text_set_cursor_interval", (500,), 100, 100),
                 ("gfx2.text_out_styled", (), 100, t1))  # fmt: skip
        return ev(3, 0x140, 100, t1, prims, (None, 0, 0, 1, 1))

    def fed(length: int | Fraction, late: int = 0) -> tclock.Shift:
        shift = tclock.Shift({("main", 1): Fraction(length)})
        for e in (voice, load, msg(late)):
            shift.feed(e)
        return shift

    exact = fed(1000)
    assert exact.s == 3 and exact.voices == {0: 1} and exact.checks == [] and exact.ms["silent-pass"] == 3
    # the 35 ms load, then the typing's re-sync to its end at 116.67 against the clean one at 66.67 ms, absorbed
    assert exact.ms["load-latency"] == 35 and exact.ms["deadline-absorbed"] == -(
        Fraction(350, 3) - Fraction(66_667, 1000)
    )
    long = fed(1040)  # the converter's length 40 ms too long (the critic's S8)
    assert long.s == 3 and long.checks == [("main", 3, "voice-end", Fraction(40))]
    slow = fed(1000, late=45)  # no regime reproduces it; 48 ms past the clean one, beyond a grain and a frame
    assert slow.s == 48 and slow.checks == [
        ("main", 3, "msg-unreproduced", Fraction(45)),
        ("main", 3, "msg-late", Fraction(48)),
    ]
    assert fed(1000, late=36).checks == [("main", 3, "msg-unreproduced", Fraction(36))]  # within the bound: still none
    # the reference's start delay is whole ms: it heard 1000 ms of a 1000.6 ms voice, the fraction its clock's
    rounded = fed(Fraction(10006, 10))
    assert rounded.voices == {0: 1} and not rounded.checks and rounded.s == Fraction(12, 5)
    # a sound effect's wait whose reference ran 45 ms past its own end (the engine returned 500 ms): beyond its
    # mechanism, the next pass after a silent one or the next boundary (ruling W3-R55 B2); the converter's 530 ms
    # length is beyond a grain of the reference's own (the critic's N6)
    play = replace(ev(4, 0x1A1, 0, 0, (("snd.se_play", (16, 128, 64), 0, 0),)), rets=(500,))
    shift = tclock.Shift({("main", 4): Fraction(530)})
    for e in (play, ev(5, 0x1A3, 100, 545, (("sys.wait_time_key", (400, 1, 113), 100, 545),))):
        shift.feed(e)
    assert shift.s == 45 and shift.late == {45: 1} and shift.sound_ends == {30: 1}
    assert shift.checks == [("main", 4, "sound-end", Fraction(30)), ("main", 5, "deadline-late", Fraction(45))]


def test_a_transitions_free_sweep_is_the_silent_pass_up_to_its_next_call() -> None:
    """Rulings W3-R34, W3-R37, W3-R43: every transition first sweeps the slots' animations free (its procedure posts
    each slot's free to the animation manager and yields until the manager has freed it), a hand-off the runtime's
    `frees` yields; the post and the yield loop after it reach to the procedure's next call, and where those passes
    presented nothing (no boundary crossed) their ms are the silent pass's; a sweep that crossed a boundary presented
    and is the runtime's yield."""

    def sweep(post_end: int, after: int) -> tc.Event:
        prims = (("sys.thread_post_n", (16, 2, 0)), ("sys.file_exists", ()))
        return tc.Event("main", 1, 0x281, 0, 500, 0, 0, (0,), None, prims, ((0, post_end), (after, after)))

    assert [(c.adaptation, c.ms) for c in sweep(0, 2).costs()] == [("silent-pass", Fraction(2))]  # its own end at 0
    assert [(c.adaptation, c.ms) for c in sweep(2, 2).costs()] == [("silent-pass", Fraction(2))]
    assert sweep(0, 20).costs() == ()  # crossed the boundary at 16.7 ms: a present


def test_a_waiting_message_after_one_without_wait_paces_by_the_carried_voice() -> None:
    """The voice-end check takes the voice the message paces by, as the timeline's model does (script.md section 6,
    census a99abe5292620a89:185-188, :271-288): a message without wait carries the voice it took on to the
    next waiting message, which paces by it though a newer voice played meanwhile (the reference's start delay is the
    carried voice's end); checked against the newer one's length it would fail by the difference."""

    def ev(off: int, token: int, t0: int, t1: int, prims: tuple[tuple[str, tuple[int, ...], int, int], ...],
           args: tuple[int | None, ...] = (0,)) -> tc.Event:  # fmt: skip
        return tc.Event("main", off, token, t0, t1, 0, 0, args, None, tuple(p[:2] for p in prims),
                        tuple(p[2:] for p in prims))  # fmt: skip

    def voice(off: int, t: int) -> tc.Event:
        return ev(off, 0x1A5, t, t, (("snd.se_play", (24, 128, 64), t, t),))

    def msg(off: int, t0: int, t1: int, wait: int, delay: int) -> tc.Event:
        prims = (("gfx0.text_set_start_delay", (1, delay), t0, t0), ("gfx0.text_set_auto_advance", (1, 180), t0, t0),
                 ("gfx0.text_set_cursor_interval", (500,), t0, t0), ("gfx2.text_out_styled", (), t0, t1))  # fmt: skip
        return ev(off, 0x140, t0, t1, prims, (None, 0, 0, wait, 1))

    # voice A (900 ms) at 0, taken by a message without wait (typed to 34 ms); voice B (1500 ms) at 100, then a
    # waiting message at 100 whose start delay is A's end: 800 ms, its return 3 ms past it and 180 ms
    shift = tclock.Shift({("main", 1): Fraction(900), ("main", 3): Fraction(1500)})
    for e in (voice(1, 0), msg(2, 0, 34, 0, 900), voice(3, 100), msg(4, 100, 1083, 1, 800)):
        shift.feed(e)
    assert shift.checks == [] and shift.voices == {0: 1}


def test_a_choices_open_passes_are_the_silent_pass_and_its_input_keeps_its_place_in_its_frame() -> None:
    """Ruling W3-R57 (census 8841e50a96ff1b7a:426, :35, :767-775): a choice yields a pass of the threads
    before the snapshot for its save and its engine encodes the save in another; the runtime's open yields are
    hand-off yields, so where those passes presented nothing (no boundary crossed) their ms are the silent pass's, and
    a pass that crossed one presented, the runtime's yield too. The reference's options panel reads the input at a
    pass, inside a frame: the match gives the input's frame and how far into it the input came on the adjusted clock
    (us), which the oracle's session resumes at (`traceinputs.resumes`)."""

    def choice(yield_end: int, encode_end: int) -> tc.Event:
        prims = (
            ("gfx0.bmp_free", (3791,)),
            ("gfx0.snapshot", (3790,)),
            ("sys.dcfs_encode_async", (0,)),
            ("gfx1.spr_panel_start", ()),
            ("gfx0.sub_obj_delete", ()),
        )
        spans = ((0, yield_end), (yield_end, yield_end), (yield_end, encode_end), (400, 423), (423, 423))
        return tc.Event("main", 1, 0x168, 0, 750, 0, 0, (0,), None, prims, spans)

    assert choice(2, 4).handoff_passes() == frozenset({0, 2})
    assert [(c.adaptation, c.ms) for c in choice(2, 4).costs()] == [("silent-pass", Fraction(2))] * 2
    assert [(c.adaptation, c.ms) for c in choice(17, 19).costs()] == [
        ("silent-pass", Fraction(2))
    ]  # the yield presented
    steps = [tl.Step("main", 0, 1, "CHOICE", 0, 45, tl.Assets(), ready=23, chosen=25)]
    ms, _ = tclock.match([choice(2, 4)], steps, shift=tclock.Shift({}))
    assert ms[0].wait == (23, 23, 25, 25, 2_334)  # the open passes' 4 ms out: 419 ms, frame 25 from 416.667 ms
    assert traceinputs.resumes([choice(2, 4)], ms, steps) == {}  # no command after it: nothing to resume


def test_an_object_waits_own_end_is_its_end_step_or_where_its_worker_was_stopped() -> None:
    """Ruling W3-R59 (`sides.ended`): another thread's object wait ends, for T-TRACE's read of a message's advance, at
    its start plus its own time (its end step), or at the first notify of its thread from its start and before that
    (the game's motion manager stopping its worker, census e8937c67f29cb361:35-43); a notify of another
    thread or one after its time changes nothing."""
    waits = [(31, (100, 30_000, False)), (32, (200, 500, False))]
    notified = {31: [50, 12_000, 13_000], 32: [700], 33: [300]}
    assert sides.ended(waits, notified) == [(100, 30_000, False, 12_000), (200, 500, False, 700)]
    assert sides.ended(waits, {}) == [(100, 30_000, False, 30_100), (200, 500, False, 700)]


def test_a_form_feed_resyncs_the_shift_at_its_own_end_condition() -> None:
    """Ruling W3-R60 (the slow-speed trace): a form feed's plain text call is a yield loop to its start plus the form
    feed's time (the game's `text_set_fade`, steps times their length, else the speed table's for the speed in
    force, `traceloops.feed_ms`); where the reference's returned at the first boundary at or after that condition
    the shift re-syncs there, as at the window's fade loop, the clean loop ending at the first boundary at or after
    the condition on the clean clock. A 264 ms feed called at 1002 ms returns at 1267 (the first boundary at or
    after 1266); with 10 ms carried the clean condition 1256 is past the boundary at 1250, so the clean loop ends at
    1266.67 and the shift becomes the boundaries' frames between (0): taken as one presenting pass from the call's
    start it kept the frame the reference's phase gave it (16.67 ms), a frame off the runtime's loop."""
    speed = (("gfx0.text_set_fade", (22, 12), 1000, 1000),)
    feed = (("gfx0.text_out", (0, 0, 0, 0, 0, 1), 1002, 1267),)
    set_up = _ev(1, 0x125, 1000, 1002, speed)
    call = _ev(2, 0x140, 1002, 1267, feed, args=(0, 0, 0, 1, 1), jumps=(1267,))
    assert traceloops.feed_ms(set_up, (240, 150), None) == 264 and traceloops.feed_ms(call, (240, 150), None) == 264
    assert traceloops.feed_ms(call, (48, 150), None) == 84 and traceloops.feed_ms(call, (48, 150), 264) == 264
    assert (
        traceloops.form_feeds(call, 264, False) == [(1002, 1267, 1266)] and traceloops.form_feeds(call, 84, False) == []
    )
    shift = tclock.Shift({})
    shift.feed(set_up)
    shift.s = Fraction(10)
    shift.feed(call)
    assert shift.s == 0 and shift.form_feed == 264
