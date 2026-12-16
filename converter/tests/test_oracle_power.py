# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The power of T-TRACE's oracle against the wave-3 re-check's seeds (record 128, ruling W3-R55), each an error the
oracle let through before with no offset moved: N12 the runtime's cursor interval (a message's advance is booked as
the reference-side read's own overshoot, its inputs the reference's own, and the runtime's leave a remainder, B1), N3a
A-16's level rule dropped (a message the read does not reproduce fails, B1), N6 every sound's length 30 ms off on
both sides (the converter's length against the one the reference's engine returned, the deadline at the reference's
own end, B2), N7 the rain's redraw interval doubled in the session (the reference's redraws against the session's own
grid, M1), N10 a choice's lead and fade 100 ms longer (its options-up time against the reference's input-wait
start, re-anchored at the input only, M2; the reference's choice read through the production `traceclock.match`, ruling
W3-R62 m5) and N13 the runtime's idle sleep 6 ms (a slow speed's drawless typing polls: the clean typing on the
runtime's inputs against the read's, ruling W3-R59); critic 5's SEQEND and SEQRATE (the runtime's own BG_SEQ rule,
which the oracle's session runs and checks the reference's sequences against, ruling W3-R62 B2), STOPW and STOPP (a
runtime ending a stopped motion's wait, or its present requests, at its start plus its time, ruling W3-R62 m1) and the
record-loop family's own wait a frame late at every instance and two at one (what the overrun of builder 49's table
could absorb, ruling W3-R63). Each seeded case fails its check and the unseeded one passes it."""

from __future__ import annotations

import math
from dataclasses import replace
from fractions import Fraction
from functools import partial

import pytest

from utsusemi.bgi import msgpolls
from utsusemi.bgi import tracecheck as tc
from utsusemi.bgi import traceclock as tclock
from utsusemi.bgi import tracecompare as tcmp
from utsusemi.cli import traces
from utsusemi.common import JsonObject
from utsusemi.gen import ops as g
from utsusemi.ir import effects, presents, threads
from utsusemi.ir import model as ir
from utsusemi.ir import timeline as tl
from utsusemi.ir.clock import Factor, Glyphs
from utsusemi.ir.session import ENDLESS, Session
from utsusemi.ir.textpoll import engine_ms
from utsusemi.ir.threads import ThreadsError

REF = tl.Grid(Fraction(1_000_000, 60))  # the oracle's grid: the reference's 1000 / 60 ms frame
PACE = tl.Pacing({}, Fraction(45))
CURSOR, ADVANCE, TYPING = "gfx0.text_set_cursor_interval", "gfx0.text_set_auto_advance", "gfx2.text_out_styled"


def _waiting(t0: int, delay: int, back: int) -> tc.Event:
    """An unvoiced waiting message: its typing call at `t0`, nothing drawn in its pass, the reference's own cursor
    interval 500 ms, its auto delay `delay` ms, its return at `back`."""
    prims = ((CURSOR, (500,)), (ADVANCE, (1, delay)), (TYPING, ()))
    spans = ((t0, t0), (t0, t0), (t0, back))
    return tc.Event("main", t0, 0x140, t0, back, 0, 0, (None, 0, 0, 1, 1), 4, prims, spans)


def test_n12_the_runtimes_cursor_interval_leaves_a_remainder_past_the_reads_overshoot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reference (its own cursor interval, 500 ms): typing ends at 17, its cursor's picture at 517 presents (the
    2 ms pass at 518, then the boundary at 534), the due (617) is found at 618 and the call returns at 620. The clean
    advance on the same inputs returns at the due itself (616.67 ms): the read's own overshoot, booked. With the
    runtime's interval at 300 ms (the critic's N12, in the timeline and the oracle's clean model alike) a picture falls
    on the due, whose pass then presents: the runtime's advance returns a frame later than the read's, a remainder,
    which fails, and the shift still follows the read (so the timeline's moved advance shows in the offsets too)."""
    end = msgpolls.typing_end(0, False, Glyphs(4), 0, 0)
    back = msgpolls.advance(end, None, 600, False, interval=500)
    assert (end, back) == (17, 620)
    clean = tclock.Shift({})
    clean.feed(_waiting(0, 600, back))
    assert clean.polls == {"cursor_True": 1} and not clean.checks
    monkeypatch.setattr(tclock, "CURSOR_US", 300_000)
    seeded = tclock.Shift({})
    seeded.feed(_waiting(0, 600, back))
    assert seeded.checks == [("main", 0, "msg-remainder", Fraction(633_334 - 616_667, 1000))]
    assert seeded.s == clean.s
    doc: JsonObject = {"findings": 0, "checks": {"msg-remainder": {"n": 1, "examples": []}}}
    assert traces.failures("T-TRACE", doc) == [
        "T-TRACE: 1 message typings or advances the runtime's inputs move off the read's own (a remainder)"
    ]


def test_n3a_a_level_rule_dropped_leaves_a_message_the_read_does_not_reproduce(monkeypatch: pytest.MonkeyPatch) -> None:
    """A level change of 256 -> 0 over 60 s paired with the reference's own wait (analysis note A-16): its step at
    1 185 presents, so the reference's advance returns at 1 202, as the read reproduces. With A-16's level rule dropped
    (the critic's N3a: a level change requesting a present at every pass, as a path does, in the timeline and on both
    of the oracle's clocks) the read no longer reproduces the return, which fails (ruling W3-R55 B1)."""
    started = tc.Event("main", 0, 0x300, 0, 12, 0, 0, (), None, (), (), waits=((12, 60_000, False, 60_012),))
    level = presents.Request(presents.STEPS, 0, 60_000_000, -256, "", 60_000)

    def fed() -> tclock.Shift:
        shift = tclock.Shift({})
        shift.feed(started, (level,))
        shift.feed(_waiting(1000, 180, 1202))
        return shift

    assert fed().polls == {"cursor_True": 1} and not fed().checks
    requested, step = presents.Request.requested, presents.Request._next_step

    def every_pass(self: presents.Request, lo: int, t: int, end: int, factor: Factor) -> bool:
        return requested(
            replace(self, kind=presents.EVERY) if self.kind == presents.STEPS else self, lo, t, end, factor
        )

    def every_ms(self: presents.Request, c: int, stop: int | None, factor: Factor) -> int | None:
        if self.kind == presents.STEPS:
            return presents._at_ms(engine_ms(self.start) + max(c, 0) + 1)
        return step(self, c, stop, factor)

    monkeypatch.setattr(presents.Request, "requested", every_pass)
    monkeypatch.setattr(presents.Request, "_next_step", every_ms)
    seeded = fed()
    assert seeded.polls == {"cursor_False": 1} and [k for _, _, k, _ in seeded.checks] == ["msg-unreproduced"]


@pytest.mark.parametrize("off", [-30, 30])
def test_n6_a_sounds_length_off_fails_against_the_references_own_and_the_deadline_stays_its_own(off: int) -> None:
    """A sound effect played at 0 whose length the reference's engine returned as 500 ms, then a 35 ms load, then its
    wait from 100 to 501: the deadline is the reference's own end (500), so the shift after the wait is the one before
    the load whatever the converter's length; the reference's own end past it (1 ms) lies within its mechanism. The
    converter's length 30 ms off (the critic's N6-, N6+, on both sides) is beyond a grain of the reference's own and
    fails (ruling W3-R55 B2); the timeline's wait, ending at the converter's length, then moves the offsets too."""

    def ev(off_: int, token: int, t0: int, t1: int, prims: tuple[tuple[str, tuple[int, ...], int, int], ...] = (),
           rets: tuple[int | None, ...] = ()) -> tc.Event:  # fmt: skip
        return tc.Event("main", off_, token, t0, t1, 0, 0, (0,), None, tuple(p[:2] for p in prims),
                        tuple(p[2:] for p in prims), rets=rets)  # fmt: skip

    evs = [
        ev(1, 0x1A1, 0, 0, (("snd.se_play", (16, 128, 64), 0, 0),), rets=(500,)),
        ev(2, 0x2C0, 10, 45, (("gfx0.bmp_load", (1,), 10, 45),)),
        ev(3, 0x1A3, 100, 501, (("sys.wait_time_key", (400, 1, 113), 100, 501),)),
        ev(4, 0x110, 501, 501),
    ]

    def fed(length: int) -> tclock.Shift:
        shift = tclock.Shift({("main", 1): Fraction(length)})
        for e in evs:
            shift.feed(e)
        return shift

    clean, seeded = fed(500), fed(500 + off)
    assert clean.s == seeded.s == 1 and clean.late == seeded.late == {1: 1} and not clean.checks
    assert seeded.checks == [("main", 1, "sound-end", Fraction(off))] and seeded.sound_ends == {off: 1}


def _rain(src: int, redraw: int) -> ir.Op:
    return ir.op("RAIN", src, on=1, mask=None, color=0, amount=1, stage=16, redraw=redraw, key=46, time=0, flags=0)


@pytest.mark.parametrize("redraw", [100, 25])
def test_n7_the_sessions_rain_grid_is_checked_against_the_references_redraws(redraw: int) -> None:
    """The oracle's session takes the reference's rain redraws (here two in the RAIN's command, at 50 and 100 ms of the
    reference's engine clock) and checks its own rain against them: its RAIN's `redraw` (50 ms) puts a redraw at each
    multiple on the engine clock, one interval apart. Doubled (the critic's N7) or halved, the session's own rule does
    not fit the reference's redraws and the session fails (`ThreadsError`; T-TRACE reports the trace, ruling W3-R55
    M1)."""
    dues = {("main", 1): {1: ((3, 0, 50), (6, 0, 100))}}

    def oracle(interval: int) -> list[tl.Step]:
        body = (_rain(1, interval), ir.op("WAIT", 2, time=200, flags=0), ir.op("END", 99))
        u = ir.Unit("main", "0123456789abcdef", body)
        return list(tl.Timeline({"main": u}, replace(PACE, rain_dues=dues), {}, grid=REF).run("main"))

    assert [st.op for st in oracle(50)] == ["RAIN", "WAIT", "END"]
    with pytest.raises(ThreadsError, match="off this session's rain grid"):
        oracle(redraw)


def _choice_steps(extra: int, hold: int = 120) -> list[tl.Step]:
    """A shown window, the mode that fades it for a choice, a choice (its lead and fade `extra` ms longer: the critic's
    N10; its hold after the input `hold` ms) and a wait after it, on the oracle's grid."""
    body = (
        ir.op("MODE", 1, mode=int(g.Mode.CHOICE_FADES_WINDOW), value=1, hold=1),
        ir.op("WINDOW_SHOW", 2, fade=148, lead=1, tail=1, unfade=150, unfade_lead=5, unfade_tail=5),
        ir.op(
            "CHOICE",
            3,
            dst=ir.Val(g.ValKind.LWORK, 0),
            open_yields=2,
            fade=150 + extra,
            lead=5 + extra,
            tail=5,
            show_fade=148,
            show_lead=0,
            show_tail=2,
            options_fade=150,
            options_lead=5,
            options_tail=5,
            close_hold=hold,
            close_tail=1,
            count=2,
            options=(ir.TextRef("a"), ir.TextRef("b")),
        ),
        ir.op("WAIT", 4, time=100, flags=0),
        ir.op("END", 99),
    )
    return list(tl.Timeline({"main": ir.Unit("main", "0123456789abcdef", body)}, PACE, {}, grid=REF).run("main"))


def _trace(steps: list[tl.Step], tokens: dict[str, int] | None = None) -> list[tc.Event]:
    """The reference's commands made from a session's steps (an unseeded session's frames as the reference's): per
    site its first step's start to its last step's end, in whole ms rounded up (each in the frame its step is in); a
    choice with its options panel's input wait from the frame its options went up in to the frame its input came in
    (`tracecheck.choice_wait`); `tokens`: a token per op name (0x110 else)."""
    out: list[tc.Event] = []
    for st in steps:
        if out and out[-1].off == st.src:
            out[-1] = replace(out[-1], t1=math.ceil(st.us_end / 1000))
            continue
        token = (tokens or {}).get(st.op, 0x168 if st.op == "CHOICE" else 0x110)
        e = tc.Event("main", st.src or 0, token, math.ceil(st.us / 1000), math.ceil(st.us_end / 1000), 0, 0, (0,),
                     None, (), ())  # fmt: skip
        if st.ready is not None and st.chosen is not None:
            up, got = (math.ceil(REF.time(f) / 1000) for f in (st.ready, st.chosen))
            e = replace(e, prims=((tc.CHOICE_PANEL, ()), (tc.CHOICE_TAKEN, ())), prim_ms=((up, up), (got, got)))
        out.append(e)
    return out


def _compared(ours: list[tl.Step], ref: list[tl.Step]) -> list[tcmp.Interval]:
    """T-TRACE's intervals of a session (`ours`) against the reference's commands made from another (`_trace`),
    matched by the production `traceclock.match` (its choices' `Match.wait` included)."""
    ms, _ = tclock.match(_trace(ref), ours, shift=tclock.Shift({}))
    return tcmp.anchored(ms, partial(traces.why_trace, frozenset()))


def test_n10_a_choices_longer_lead_and_fade_fail_its_options_up_time() -> None:
    """The reference's commands are the unseeded session's; its choice's wait for the player (`Match.wait`, built by
    `traceclock.match` from the reference's options panel's input wait, `tracecheck.choice_wait`, at the shift in
    force, `Shift.in_force`, and the input's place in its frame, ruling W3-R62 m5: the frame its options are up in on
    our clock, the frame the reference's input wait starts in, then the input's frames) is compared from the last
    re-anchor and re-anchors at the input only (ruling W3-R55 M2). With the choice's lead and fade 100 ms longer (the
    critic's N10) the options go up 12 frames later than the reference's input wait starts: a finding, which the resume
    after the player's wait hid before (the command after the input is compared from the input and lies at offset
    zero)."""
    ref = _choice_steps(0)
    assert not tcmp.failing(_compared(ref, ref), 1)
    ivs = _compared(_choice_steps(100), ref)
    choice = next(iv for iv in ivs if iv.opens.ops == ("CHOICE",))
    assert choice.opens.wait == (43, ref[2].ready, 44, ref[2].chosen, 667)  # the input 0.667 ms into its frame
    assert choice.ready == 12 and choice.skipped is None and choice.offset == 0
    assert tcmp.failing(ivs, 1) == [choice]
    # the options window after the input is the game's (ruling W3-R57): a hold 100 ms shorter puts the command after
    # the input 6 frames early from the input's re-anchor, a finding
    ivs = _compared(_choice_steps(0, 20), ref)
    choice = next(iv for iv in ivs if iv.opens.ops == ("CHOICE",))
    assert (choice.ready, choice.offset) == (0, -6) and choice in tcmp.failing(ivs, 1)


def test_n13_the_runtimes_idle_sleep_leaves_a_remainder_in_a_slow_speeds_typing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """At a slow speed (the player's speed 30 the game applied: glyph interval 240 ms over a fade of 150, census
    1e8e670b4402f093:9-34) a message's typing polls draw nothing between one glyph's end and the next's
    start and come the idle sleep apart (analysis note A-15 section 4): the reference's 2 ms, the read's. The clean
    typing on the runtime's idle sleep is checked against the clean typing on the read's own: equal at the runtime's 2
    ms; at 6 ms (the critic's N13, in the timeline and the oracle's clean model alike) its steps fall otherwise and the
    typing ends elsewhere, a remainder, which fails (the shift follows the read's, so the timeline's moved typing shows
    in the offsets too)."""
    rich = ("gfx1.set_rich_params", (240, 150, 0, 34, 0, 1))
    speed = tc.Event("main", 1, 0x145, 0, 0, 0, 0, (0, 30), None, (rich,), ((0, 0),))
    end = msgpolls.typing_end(100, False, Glyphs(3), 240, 150)
    msg = tc.Event("main", 2, 0x140, 100, end, 0, 0, (None, 0, 0, 0, 1), 3, ((TYPING, ()),), ((100, end),), typed=3)

    def fed() -> tclock.Shift:
        shift = tclock.Shift({})
        shift.feed(speed)
        shift.feed(msg)
        return shift

    clean = fed()
    assert clean.polls == {"typing_True": 1} and not clean.checks
    from utsusemi.ir import textpoll

    monkeypatch.setattr(tclock, "CLEAN", textpoll.Cadence(tclock.ORACLE, 6000))
    seeded = fed()
    assert [k for _, _, k, _ in seeded.checks] == ["msg-remainder"] and seeded.s == clean.s


def _put(src: int, stop: int = 0) -> ir.Op:
    return ir.op(
        "OBJ_SET", src, obj=9, asset=ir.AssetRef("src:p/a:0"), x=0, y=0, scale=0x10000, angle=0, origin_x=0,
        origin_y=0, opacity=256, key=16, blend=0, fade=0, flags=0, stop=stop, stop_new=stop, free=0, start=0,
    )  # fmt: skip


def _tween(src: int, props: int, time: int, stop: int = 0) -> ir.Op:
    return ir.op(
        "OBJ_TWEEN", src, obj=9, props=props, x=10, y=0, scale=0, angle=0, opacity=256, time=ir.imm(time),
        curve_move=ir.CurveRef("c"), curve_rot=ir.CurveRef("c"), flags=0, stop=stop, stop_new=stop,
    )  # fmt: skip


def _stopped() -> list[tl.Step]:
    """Object 9's 5 s move (a path: it requests a present at every pass while it runs), stopped 100 ms in by an op on
    the object that sets its opacity at once, then a wait on the object's effects, four hand-off yields and a command
    after them."""
    body = (
        _put(1),
        _tween(2, int(g.TweenProps.X), 5000),
        ir.op("WAIT", 3, time=100, flags=0),
        _tween(4, int(g.TweenProps.OPACITY), 0, stop=1),
        ir.op("WAIT_FX", 5, target=9, flags=0),
        ir.op("PAUSE", 6, yields=4, time=0, flags=int(g.PauseFlags.HANDOFF)),
        ir.op("WAIT", 7, time=0, flags=0),
        ir.op("END", 99),
    )
    return list(tl.Timeline({"main": ir.Unit("main", "0123456789abcdef", body)}, PACE, {}, grid=REF).run("main"))


@pytest.mark.parametrize("seed", ["STOPW", "STOPP"])
def test_m1_a_runtime_ending_a_stopped_motion_at_its_start_plus_its_time_fails(
    monkeypatch: pytest.MonkeyPatch, seed: str
) -> None:
    """Ruling W3-R62 m1 (`sides.ended`: the reference's own end of a stopped worker's wait, where the game's motion
    manager stopped it): the reference is the unseeded session, the move ended where the op stopped it. Critic 5's
    STOPW (the runtime ends the stopped motion's wait and its requests at its start plus its time) holds the wait on the
    object to the move's natural end; STOPP (its requests only) makes each hand-off yield's pass present, a vblank each:
    the command after them lies beyond the tolerance either way, a finding."""
    ref = _stopped()
    assert not tcmp.failing(_compared(ref, ref), 1)
    stop = effects.Effects.stop_motion

    def natural(self: effects.Effects, s: Session, o: ir.Op) -> int:
        waits, ends = dict(s.effects), dict(s.ends)
        held = stop(self, s, o)
        for k, e in ends.items():
            if e != ENDLESS and s.ends.get(k) != e:
                s.ends[k] = e  # its present requests run to the change's natural end
                if seed == "STOPW":
                    s.effects[k] = waits[k]  # and its wait
        return held

    monkeypatch.setattr(effects.Effects, "stop_motion", natural)
    ivs = _compared(_stopped(), ref)
    late = tcmp.failing(ivs, 1)
    assert late and late[0].closes.off == (7 if seed == "STOPP" else 6)
    assert max(iv.offset or 0 for iv in ivs) == (3 if seed == "STOPP" else 293)  # 3 hand-off yields; to 5 s


def _filters() -> list[tl.Step]:
    """Two filter commands of the record-loop family (0x390, 200 ms; the lowering's FILTER and WAIT_FX), a command after
    each."""
    body: list[ir.Item] = []
    for k in (1, 3):
        body += [
            ir.op("FILTER", k, kind=0, color=0, strength=256, time=200, curve=ir.CurveRef("c")),
            ir.op("WAIT_FX", k, target=int(g.Target.FILTER), flags=0),
            ir.op("WAIT", k + 1, time=0, flags=0),
        ]
    u = ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 99)))
    return list(tl.Timeline({"main": u}, PACE, {}, grid=REF).run("main"))


def test_w3r63_a_record_loop_commands_own_wait_late_fails_past_the_overrun_taken_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ruling W3-R63: the reference's filter command (0x390) loops on its motion record until the manager's worker
    clears it, returning 19 ms past its 200 ms (its tween's end step at the boundary, its return a frame later, a silent
    pass): `tracecheck.OVERRUN` takes that run out of the reference's clock (`_past`, decided on the clean clock), so
    the reference's next command lies where the runtime's wait ends, at offset zero. A runtime whose own wait of such a
    command ends a frame late at every instance moves the offset a frame per instance (the second instance beyond the
    tolerance), and two frames late at one instance beyond it at once: the overrun taken out absorbs neither."""
    ours = _filters()
    evs: list[tc.Event] = []
    for e in _trace(ours, {"FILTER": 0x390}):
        if e.token != 0x390:  # its next command after the reference's run past the filter's time
            back = evs[-1].t1 if evs else e.t0
            evs.append(replace(e, t0=back, t1=back))
            continue
        start = evs[-1].t1 if evs else e.t0
        step = math.ceil(tc.first_boundary(start + 200) * tc.GRID)  # its tween's end step, the boundary after
        back = math.ceil((tc.frame_of(step) + 1) * tc.GRID) + 2  # its return a frame later, then a silent pass
        jumps = (
            (step, step - tc.first_boundary(start + 200) * tc.GRID),
            (back - 2, back - 2 - (tc.frame_of(back - 2)) * tc.GRID),
        )
        evs.append(replace(e, t0=start, t1=back, args=(200, 1), prims=(("gfx0.filter_show", (1, 1)),),
                           prim_ms=((start, back),), rounds=jumps))  # fmt: skip
    ms, _ = tclock.match(evs, ours, shift=tclock.Shift({}))
    why = partial(traces.why_trace, frozenset())
    assert [iv.offset for iv in tcmp.anchored(ms, why)] == [0, 0, 0, 0]
    wait_fx = tl.Timeline.op

    def late(n: int, first: int) -> list[int | None]:
        def op(self: tl.Timeline, s: Session, f: object, o: ir.Op, chooser: object) -> int:
            end = wait_fx(self, s, f, o, chooser)  # type: ignore[arg-type]
            if o.name != "WAIT_FX":
                return end
            k = n + first * (o.src == 1)
            return self.grid.yields(end, k)

        monkeypatch.setattr(tl.Timeline, "op", op)
        steps = _filters()
        monkeypatch.undo()
        return [iv.offset for iv in tcmp.anchored(tclock.match(evs, steps, shift=tclock.Shift({}))[0], why)]

    assert late(1, 0) == [1, 1, 2, 2]  # a frame late at both instances: the second beyond the tolerance
    assert late(0, 2)[0] == 2  # two frames late at the first: beyond it at once
    monkeypatch.setattr(tc, "OVERRUN", {k: v for k, v in tc.OVERRUN.items() if k != 0x390})
    kept = [iv.offset for iv in tcmp.anchored(tclock.match(evs, ours, shift=tclock.Shift({}))[0], why)]
    assert kept[-1] is not None and kept[-1] < 0  # the run past the filter's time left in the reference's clock


def _sequence_then_messages() -> list[tl.Step]:
    """A background frame sequence at 20 frames per second, a transition at once (it ends the sequence at its start),
    four waiting messages in auto mode and a command after them."""
    seq = ir.AssetRef("frames::src:p/s:0")
    pace = replace(PACE, sequences={seq.identity: 20})
    flags = int(g.MsgFlags.WAIT | g.MsgFlags.LINE_END)
    msgs = tuple(
        ir.op("MSG", 3 + k, reveal_end=ir.imm(3), voice=None, auto_bytes=13, flags=flags, pages=1) for k in range(4)
    )
    body = (
        ir.op("BG_SEQ", 1, asset=seq, time=0, lead=0),
        ir.op("COMMIT_FADE", 2, time=0, curve=ir.CurveRef("c"), clear_below=48, frees=0, lead=0),
        *msgs,
        ir.op("WAIT", 7, time=0, flags=0),
        ir.op("END", 99),
    )
    return list(tl.Timeline({"main": ir.Unit("main", "0123456789abcdef", body)}, pace, {}, grid=REF).run("main"))


def test_seqend_a_runtime_that_never_ends_a_frame_sequence_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ruling W3-R62 B2: the oracle's session runs the runtime's own BG_SEQ rule (no reference frames are given to
    it, `clock.Pacing` has none), so the rule's error shows. The reference is the unseeded session (the transition
    ended the sequence); with critic 5's SEQEND (the runtime never ends a frame sequence) its frames keep the passes
    of each message's auto advance presenting, a frame later each: the fourth message lies beyond the tolerance."""
    ref = _sequence_then_messages()
    assert not tcmp.failing(_compared(ref, ref), 1)
    monkeypatch.setattr(threads.Threads, "seq_end", staticmethod(lambda s, t: None))
    ivs = _compared(_sequence_then_messages(), ref)
    assert [iv.offset for iv in ivs][3:] == [1, 2, 3, 3] and tcmp.failing(ivs, 1)


def test_seqrate_a_runtime_whose_frame_dues_run_at_another_rate_fails_the_rate_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ruling W3-R62 B2: the reference's frame sequence its BG_SEQ's command started (anchor 100 ms, decodes at 433 and
    766 ms, presents 2 ms after: 3 frames per second) is checked against the session's own dues (`threads.seq_next`
    from the reference's anchor), so critic 5's SEQRATE (the runtime's dues at half the sequence's rate) fails the
    trace (`ThreadsError`, which T-TRACE reports) where the session's presents alone moved no compared command on the
    traces."""
    seq = ir.AssetRef("frames::src:p/s:0")
    anchors = {("main", 1): {1: (100, (433, 766), (435, 768))}}
    pace = replace(PACE, sequences={seq.identity: 3}, seq_anchors=anchors)
    body = (ir.op("BG_SEQ", 1, asset=seq, time=0, lead=0), ir.op("WAIT", 2, time=10, flags=0), ir.op("END", 99))

    def run() -> list[tl.Step]:
        return list(tl.Timeline({"main": ir.Unit("main", "0123456789abcdef", body)}, pace, {}, grid=REF).run("main"))

    assert [st.op for st in run()] == ["BG_SEQ", "WAIT", "END"]
    due, nxt = threads.seq_due, threads.seq_next
    monkeypatch.setattr(threads, "seq_due", lambda q, t: due((q[0], max(q[1] // 2, 1), q[2]), t))
    monkeypatch.setattr(threads, "seq_next", lambda q, t: nxt((q[0], max(q[1] // 2, 1), q[2]), t))
    with pytest.raises(ThreadsError, match="off its rate's due"):
        run()
