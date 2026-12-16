# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""T-TRACE's reading of a message (ruling W3-R46, `bgi.traceclock.Shift._message`, `bgi.msgpolls`): the reference's
typing end and advance by the poll model on its whole-ms clock, the clean ones by the runtime's from the adjusted
call, the shift re-synced at the typing's end and booked at the advance (the silent passes' ms, the silent-pass
adaptation; every pass presenting: on the boundaries, nothing taken out), the model's check on the traces, the running
changes paired with the reference's own waits (a commit's with its bust-shot controller's, whose present after the
change's end step counts); and the timeline's advance while another source presents every pass."""

from __future__ import annotations

import json
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import tracefiles
from utsusemi.bgi import msgpolls
from utsusemi.bgi import tracecheck as tc
from utsusemi.bgi import traceclock as tclock
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import presents, textpoll
from utsusemi.ir import timeline as tl
from utsusemi.ir.clock import Glyphs

ADVANCE, TYPING = "gfx0.text_set_auto_advance", "gfx2.text_out_styled"
CURSOR = ("gfx0.text_set_cursor_interval", (500,))  # the reference's own cursor interval, logged before each typing


def _msg(t0: int, back: int, voice: int | None = None, rounds: tuple[tuple[int, Fraction], ...] = ()) -> tc.Event:
    """An unvoiced (or voiced: its start delay) waiting message whose typing call starts at `t0` and returns at
    `back`, its auto delay 180 ms, nothing drawn in its call's pass."""
    prims: tuple[tuple[str, tuple[int, ...]], ...] = (CURSOR, (ADVANCE, (1, 180)), (TYPING, ()))
    spans: tuple[tuple[int, int], ...] = ((t0, t0), (t0, t0), (t0, back))
    if voice is not None:
        prims, spans = (("gfx0.text_set_start_delay", (1, voice)), *prims), ((t0, t0), *spans)
    return tc.Event("main", t0, 0x140, t0, back, 0, 0, (None, 0, 0, 1, 1), 4, prims, spans, rounds=rounds)


def test_an_unvoiced_advance_with_silent_passes_books_their_ms_as_the_silent_pass() -> None:
    """The reference: the call's pass presented nothing, so its first poll comes 2 ms later and the typing ends at
    17; the cursor's first picture there presents (next pass 34), then 2 ms passes find the due (197) at 198 and the
    call returns at 200. The clean one: typing end 16.67 ms (first poll at once), advance due and returned at once at
    196.67 ms; the shift re-syncs at the typing's end, on the same boundary on both clocks (its instant, not its logged
    ms), and the advance's 3 1/3 ms are the read's own overshoot: its silent passes' and the rounding of its boundary
    at 34, which the trace does not show (a logged time stands for its ms less the rounding of the last jump the trace
    shows, `refclock`)."""
    assert msgpolls.read(_msg(0, 200), False, Glyphs(4), 0, 0) == msgpolls.Polls(False, 17, False, True)
    shift = tclock.Shift({})
    shift.feed(_msg(0, 200))
    assert shift.s == 200 - Fraction(196_667, 1000)  # the clean clock's times in whole us
    assert shift.ms["silent-pass"] == 200 - Fraction(196_667, 1000) - (Fraction(50, 3) - Fraction(16_667, 1000))
    assert shift.polls == {"cursor_True": 1} and not shift.checks


def test_an_advance_every_pass_presenting_ends_on_the_boundaries_and_takes_nothing_out() -> None:
    """Every pass presenting: T_x 17, the due found at the first boundary at or after 197 (200) and the return at the
    next (217, where the clock jumped); the clean polls on the oracle's vblanks reach the same frames, so the shift
    ends whole (0: the reference's 1/3 ms rounding there is its clock's)."""
    every = _msg(0, 217, rounds=((217, Fraction(1, 3)),))
    assert msgpolls.read(every, False, Glyphs(4), 0, 0).every is True
    shift = tclock.Shift({})
    shift.feed(every)
    assert shift.s == 216 + Fraction(2, 3) - Fraction(216_667, 1000)  # whole frames, less the us rounding
    assert shift.polls == {"every_True": 1} and "silent-pass" not in shift.ms


def test_a_voiced_advance_counts_from_the_references_own_voice_end_and_bounds_what_no_regime_explains() -> None:
    """With a start delay of 1000 ms (no voice start in the trace: its end as the reference measured it, anchored at
    the call's shift), the reference's 2 ms passes reach the voice's end at 1001, the due (1181) at 1181 and return at
    1183: 3 ms past the clean one (1180), the silent passes'. A return 40 ms past the voice's end and the delay that
    neither regime reproduces is a finding (the read leaves it unexplained, ruling W3-R55 B1), and booked the same way
    beyond a grain and a frame, a finding too."""
    shift = tclock.Shift({})
    shift.feed(_msg(0, 1183, voice=1000))
    assert shift.s == 3 and shift.ms["silent-pass"] == 3 and shift.polls == {"cursor_True": 1}
    slow = tclock.Shift({})
    slow.feed(_msg(0, 1220, voice=1000))
    assert slow.s == 40 and slow.polls == {"cursor_False": 1}
    assert slow.checks == [("main", 0, "msg-unreproduced", Fraction(37)), ("main", 0, "msg-late", Fraction(40))]


def test_a_draw_that_machinery_split_from_the_call_still_presents_the_clean_call() -> None:
    """A message without wait that returns at 2 ms after the previous one's return at 0 drew (the reference's voice
    load ran between them, its silent passes) types one frame from its own call in the reference; on the adjusted
    clock the load is taken out, the draw and the call share their step, so the clean typing's first poll waits for
    the vblank: the shift re-syncs to the reference's end against the clean end two frames after the draw."""
    first = tc.Event("main", 1, 0x140, 0, 33, 0, 0, (None, 0, 0, 0, 0), 4, ((TYPING, ()),), ((0, 33),))
    load = (("snd.se_load_ex", (24,)), ("snd.se_play", (24,)))
    voice = tc.Event("main", 2, 0x1A5, 33, 35, 0, 0, (None,), None, load, ((33, 35), (35, 35)))
    second = tc.Event("main", 3, 0x140, 35, 50, 0, 0, (None, 0, 0, 0, 0), 4, ((TYPING, ()),), ((35, 50),))
    shift = tclock.Shift({})
    for e in (first, voice, second):
        shift.feed(e)
    # the reference's second typing ends at 50 (first poll at 37); the clean one at the vblank after 33.33 + 16.67
    assert shift.s == 50 - Fraction(50_000, 1000) and shift.ms["load-latency"] == 2


def test_a_call_the_scripts_load_ran_up_to_presents_as_the_pass_the_load_began_in() -> None:
    """A message typed right after the script's voice load (taken out of the clock: the load latency): the reference's
    call came in the pass the load ended in, which another thread presented (its typing ends a boundary after its
    first poll's), but the clean call is in the pass the load began in, which presented only where the load's command
    ran one pass that presented, or presented in every pass (`Event.load_tail`): two passes and one present, silent."""
    load = (("snd.se_load_ex", (24,)), ("snd.se_play", (24,)))
    msg = tc.Event("main", 2, 0x140, 17, 50, 1, 3, (None, 0, 0, 0, 0), 4, ((TYPING, ()),), ((17, 50),))

    def shift(passes: int) -> Fraction:
        voice = tc.Event("main", 1, 0x1A5, 0, 17, 0, 1, (None,), None, load, ((0, 17), (17, 17)), passes=passes)
        assert voice.load_tail == (17, passes == 1)
        fed = tclock.Shift({})
        for e in (voice, msg):
            fed.feed(e)
        return fed.s

    # the clean call at 0 (the load's 17 ms out): silent, its typing ends at the first vblank; presented, the second
    assert shift(2) == 50 - Fraction(16_667, 1000)
    assert shift(1) == 50 - Fraction(33_334, 1000)


def test_the_poll_model_check_counts_what_it_reproduces(tmp_path: Path) -> None:
    """`msgpolls.check` over a synthetic auto trace: a message typed at speed 50 (D = 48, F = 150, four glyphs from a
    pass that presented nothing: first poll at 2 ms) ends at the poll after step 295; one that does not end there is
    a failure of the model's own guard."""

    def cmd(t0: int, end: int, off: int) -> str:
        ops = [
            {"n": "gfx1.set_rich_params", "a": [48, 150], "t": t0},
            {"n": TYPING, "a": [0, {"s": "abcd"}], "t": t0},
            {"n": "gfx1.ruby_parse", "a": [], "t": t0 + end},
        ]
        e = {"ev": "cmd", "file": "Main", "off": f"{off:#x}", "token": "0x140", "t0": t0, "t1": t0 + end, "f0": 0,
             "f1": 0, "args": [{"s": "abcd"}, 0, 0, 0, 1], "ops": ops}  # fmt: skip
        return json.dumps(e) + "\n"

    speed = {"ev": "cmd", "file": "Main", "off": "0x8", "token": "0x145", "t0": 0, "t1": 0, "f0": 0, "f1": 0,
             "args": [1, 50], "ops": []}  # fmt: skip
    end = msgpolls.typing_end(10_000, False, Glyphs(4), 48, 150) - 10_000
    trace = tmp_path / "trace.jsonl"
    trace.write_text(json.dumps(speed) + "\n" + cmd(10_000, end, 0x10) + cmd(20_000, end + 17, 0x20))
    tracefiles.write(tmp_path)
    doc, bad = msgpolls.check([trace], {})
    assert doc == {"poll_model": {"nowait_speed_exact": 1, "nowait_speed_not": 1}}
    assert bad == ["T-TRACE: the poll model does not reproduce 1 nowait messages typed at a speed"]


def test_the_timeline_advance_polls_on_the_vblanks_while_another_source_presents() -> None:
    """While an endless shake runs (the motion manager presents every pass) a waiting message's due is found at the
    first vblank at or after it and the call returns at the next; without it, at once."""
    msg = ir.op("MSG", 3, reveal_end=ir.imm(1), voice=None, auto_bytes=10, flags=int(g.MsgFlags.WAIT), pages=1)
    shake = ir.op(
        "SHAKE", 2, target=0, amplitude=4, segment=ir.imm(0), tick=16, decay=0, angle=0, spread=0, count=0, unit=1,
        distance=0, seed=0, flags=0,
    )  # fmt: skip
    obj = ir.op(
        "OBJ_SET", 1, obj=0, asset=ir.AssetRef("src:p/a:0"), x=0, y=0, scale=0x10000, angle=0, origin_x=0,
        origin_y=0, opacity=256, key=16, blend=0, fade=0, flags=0, stop=0, stop_new=0, free=0, start=0,
    )  # fmt: skip
    pace = tl.Pacing({}, Fraction(45))
    grid = tl.PSP

    def run(*body: ir.Item) -> list[tl.Step]:
        u = ir.Unit("main", "0123456789abcdef", (*body, ir.op("END", 99)))
        return list(tl.Timeline({"main": u}, pace, {}, grid=grid).run("main"))

    quiet = run(msg)[0]
    assert quiet.us_end == grid.time(1) + 450_000
    busy = next(st for st in run(obj, shake, msg) if st.op == "MSG")
    typed = grid.yields(grid.yields(busy.us))  # its step presents (the set, the shake): first poll at the vblank
    assert busy.us_end == grid.yields(grid.at(typed + 450_000))


def test_the_managers_reply_reaches_a_message_past_commands_of_no_time() -> None:
    """The animation manager's reply to a flipbook's start (its first pattern, which the picture load put in the reply's
    pass, the runtime presents in the start's own pass: the load-latency adaptation) is kept until the next one, so a
    message whose call shares the reply's pass finds it though a command of no time was logged between them (the
    residue of report 115: a zero-time command after the start took it, and the clean call counted the pattern as a
    present, a frame each time); the shift after the message is the one without that command."""
    recv = (("sys.thread_post_n", (16, 2, 0)), ("sys.switch_thread", ()), ("sys.thread_recv", ()))
    start = tc.Event("main", 1, 0x302, 90, 100, 0, 0, (0,), None, recv, ((90, 90), (90, 100), (100, 100)))
    between = tc.Event("main", 2, 0x14C, 100, 100, 0, 0, (0,), None, (), ())
    msg = tc.Event(
        "main", 3, 0x140, 100, 134, 0, 0, (None, 0, 0, 0, 1), 4, ((TYPING, ()),), ((100, 134),),
        rounds=((117, Fraction(1, 3)), (134, Fraction(2, 3))),
    )  # fmt: skip

    def fed(*evs: tc.Event) -> tclock.Shift:
        shift = tclock.Shift({})
        for e in evs:
            shift.feed(e)
        return shift

    assert fed(start, between).replied == 100
    assert fed(start, between, msg).s == fed(start, msg).s


def test_a_running_level_change_presents_on_its_steps_on_both_clocks() -> None:
    """Ruling W3-R49 (analysis note A-16): a level change the timeline started (here 256 -> 0 over 60 s, a step at 1 173
    ms after its start) is paired with the reference's own wait of the same time in the trace's background lines, and
    its steps present the passes at or after them on both clocks. The reference's wait starts at 12 ms: its step at
    1 185 presents the 2 ms pass at 1 186, so the advance's due is found at the next boundary (1 200) and the call
    returns at 1 202; the clean polls take the step at 1 184.001 ms, find the due at 1 200 and return there: the shift
    is the one silent pass (2 ms). Without the pairing the reference's return is not the cursor's regime's and the clean
    return comes at the due itself."""
    started = tc.Event("main", 0, 0x300, 0, 12, 0, 0, (), None, (), (), waits=((12, 60_000, False, 60_012),))
    level = presents.Request(presents.STEPS, 0, 60_000_000, -256, "", 60_000)
    assert msgpolls.read(_msg(1000, 1202), False, Glyphs(4), 0, 0, [1185]) == msgpolls.Polls(False, 1017, False, True)
    paired = tclock.Shift({})
    paired.feed(started, (level,))
    paired.feed(_msg(1000, 1202))
    assert paired.changes.paired and paired.polls == {"cursor_True": 1} and paired.s == 2
    alone = tclock.Shift({})
    alone.feed(started)
    alone.feed(_msg(1000, 1202))
    assert alone.polls == {"cursor_False": 1} and alone.s == 1202 - Fraction(1_196_667, 1000)


def test_a_commits_change_pairs_with_its_controllers_wait_and_presents_after_its_end_step() -> None:
    """Ruling W3-R52: a commit's change (300 ms, the bust-shot controller's path from 2 ms, every pass presenting
    through its end step at the boundary 317) pairs only with a controller's path wait, and its controller presents in
    the pass after the end step's (the boundary 334). A message typed from 100 in a presenting pass ends its typing at
    134,
    its advance (190 ms) falls due at 324, is found at 334, which presents, and returns at the next boundary, 350, on
    both clocks: the reference's poll model reproduces it and the shift stays as it was. Paired with another thread's
    wait of the same time, or without the controller's present, the reference's return is not the model's."""
    level = presents.Request(presents.EVERY, 0, 300_000, total=300, staged=True, after=True)
    msg = replace(_msg(100, 350), prims=(CURSOR, (ADVANCE, (1, 190)), (TYPING, ())))

    def fed(controller: bool, req: presents.Request = level) -> tclock.Shift:
        commit = tc.Event("main", 0, 0x2DC, 0, 2, 0, 0, (0,), None, (), (), waits=((2, 300, controller, 302),))
        shift = tclock.Shift({})
        shift.feed(commit, (req,))
        shift.feed(msg)
        return shift

    paired = fed(True)
    assert paired.polls == {"cursor_True": 1} and paired.s == 0
    assert fed(False).polls == {"cursor_False": 1}
    assert fed(True, replace(level, after=False)).polls == {"cursor_False": 1}


def test_the_regime_the_trace_shows_comes_first() -> None:
    """Analysis note A-15 section 3.3: a message whose passes exceed its presents by at most three presented every
    pass, so its advance is read in that regime first, though level steps at 185 and 199 would make the cursor's
    regime end at the same 217; without the passes in the trace the cursor's regime is tried first."""
    every = replace(_msg(0, 217, rounds=((217, Fraction(1, 3)),)), f1=12, passes=13)
    assert msgpolls.read(every, False, Glyphs(4), 0, 0, [185, 199]).every is True
    assert msgpolls.read(replace(every, passes=None), False, Glyphs(4), 0, 0, [185, 199]).every is False


def test_the_read_takes_the_other_threads_own_presents_as_sources() -> None:
    """Ruling W3-R57: an unvoiced waiting message whose passes the reference ran silent but for its cursor's pictures
    and another thread's own present call (the background movie manager's frame, a removal's delete: in the
    background lines, `Event.presents`): that present ends its pass at the next boundary and re-phases the 2 ms passes
    after it, so the advance's due is found and the call returns at other ms than without it; the read reproduces
    the return only with the present as a source."""

    def ev(presents: tuple[int, ...], back: int) -> tc.Event:
        prims = (("gfx0.text_set_cursor_interval", (500,)), ("gfx0.text_set_auto_advance", (1, 600)), (TYPING, ()))
        spans = ((0, 0), (0, 0), (0, back))
        return tc.Event("main", 0, 0x140, 0, back, 0, 0, (None, 0, 0, 1, 1), 4, prims, spans, presents=presents)

    end = msgpolls.typing_end(0, False, Glyphs(4), 0, 0)
    plain = msgpolls.advance(end, None, 600, False, interval=500)
    moved = msgpolls.advance(end, None, 600, False, (601,), interval=500)
    assert plain != moved
    assert msgpolls.read(ev((), plain), False, Glyphs(4), 0, 0).exact
    assert msgpolls.read(ev((601,), moved), False, Glyphs(4), 0, 0).exact
    assert not msgpolls.read(ev((), moved), False, Glyphs(4), 0, 0).exact


def test_an_every_pass_change_presents_through_the_references_own_end_of_its_wait() -> None:
    """Ruling W3-R59: a change the timeline started that presents every pass (a sprite's 30 s move, `presents.EVERY`)
    is paired with the reference's own object wait of the same time and presents every pass on both clocks, up to the
    reference's own end of that wait: its end step, or where the game's motion manager stopped its worker
    (`sides.ended`). Running through a message's call, the reference's 2 ms passes present and the return is at 1 217;
    without the pairing the read would put it at 1 200 and does not reproduce it. Stopped at 900, before the call, the
    passes are silent and the return is at 1 200; read through the wait's natural end the read does not reproduce it."""
    move = presents.Request(presents.EVERY, 0, 30_000_000, total=30_000)

    def fed(end: int, back: int, paired: bool = True) -> tclock.Shift:
        started = tc.Event("main", 0, 0x308, 0, 12, 0, 0, (), None, (), (), waits=((12, 30_000, False, end),))
        shift = tclock.Shift({})
        shift.feed(started, (move,) if paired else ())
        shift.feed(_msg(1000, back))
        return shift

    assert fed(30_012, 1217).polls == {"cursor_True": 1}
    assert fed(30_012, 1217, paired=False).polls == {"cursor_False": 1}
    assert fed(900, 1200).polls == {"cursor_True": 1}
    assert fed(30_012, 1200).polls == {"cursor_False": 1}  # the stop dropped: every pass would present


def test_the_guard_takes_the_bust_shot_controllers_changes_as_present_sources() -> None:
    """Ruling W3-R60 (the slow-speed trace's (4da46bf73c82de74, 0x7110)): a bust-shot commit's change, which its
    controller runs in a path wait (`Event.waits`, the controller's), requests a present in every pass from its first
    step through its end step and in the pass after (analysis note A-16 section 2.1, ruling W3-R52): at a glyph interval
    beyond the fade a typing's drawless polls then wait for the next boundary, so the guard reads its spans (start,
    end + 1]; the other threads' waits are not the controllers' and give none."""
    from utsusemi.bgi import msgpolls as mp
    from utsusemi.bgi import tracecheck as tc

    e = tc.Event(
        "main",
        1,
        0x2DC,
        1000,
        1000,
        0,
        0,
        (0,),
        None,
        (),
        (),
        waits=((1017, 300, True, 1317), (1017, 300, False, 1317)),
    )
    assert mp.controller_spans(e) == [(1017, 1318)]


SLOW = ("gfx1.set_rich_params", (240, 150))  # a slow speed: the glyph interval beyond the fade, drawless typing polls


def test_a_change_started_in_a_typing_call_presents_in_the_clean_typing_too() -> None:
    """Ruling W3-R60 (builder 48's D; the slow-speed trace's +3 segment): a commit's change whose bust-shot controller
    starts its path wait in the first pass of a slow-speed typing call (the wait comes with the message's own command)
    presents every pass of the reference's typing, whose drawless polls then wait for the boundaries; the clean typing
    places it before it types (`tracelevels.Changes.place` with `before`), so its polls wait alike and the shift
    re-syncs at the typing's end to the us rounding. Placed only after the typing, the clean drawless polls come 2 ms
    apart through the change and the clean typing ends two frames sooner: the shift would carry 33 1/3 ms on."""
    change = presents.Request(presents.EVERY, 0, 300_000, total=300, staged=True, after=True)
    span = (1002, 1302)  # the controller's wait, from the call's first pass (2 ms after a pass that presented nothing)
    pres, _ = msgpolls.sources([], False, [msgpolls.REF.yields(msgpolls.REF.at(span[1]))], [span], msgpolls.REF, 1)
    back = textpoll.typing_end(1000, False, Glyphs(4), 240, 150, msgpolls.CLOCK, pres)
    assert back == 1817 and textpoll.typing_end(1000, False, Glyphs(4), 240, 150, msgpolls.CLOCK) == 1784
    commit = tc.Event("main", 0, 0x2DC, 990, 990, 0, 0, (0,), None, (), ())
    msg = tc.Event(
        "main", 1, 0x140, 1000, back, 0, 0, (None, 0, 0, 0, 1), None, (SLOW, (TYPING, ())),
        ((1000, 1000), (1000, back)), waits=((span[0], 300, True, span[1]),), typed=4,
    )  # fmt: skip
    shift = tclock.Shift({})
    shift.feed(commit, (change,))
    shift.feed(msg)
    assert shift.changes.paired[0].at == 1_002_000 and shift.polls == {"typing_True": 1}
    assert shift.s == -Fraction(1, 3000) and not shift.checks


def test_a_voiced_advance_is_booked_from_each_clocks_arming_point() -> None:
    """Ruling W3-R60 (builder 48's E; the slow-speed trace's msg-late at (4da46bf73c82de74, 0x313c)): each clock arms a
    waiting message's advance at its typing's end or its voice's end, the later. A slow-speed message called with 1 ms
    carried types one frame longer on the reference's clock (to 1817) than on the clean one (to 1800 adjusted, the
    call's phase), and its voice ends between them (1809, 1808 adjusted): the reference arms at its typing's end, the
    clean clock at the voice's end, and the shift between the two arming points (8 2/3 ms) is the deadline's, so only
    the read's own overshoot, the cursor regime's silent passes and its rounding (3 1/3 ms), is booked as the silent
    pass. From the voice's anchor alone (the voice bound on the clean clock only) the reference's typing past the
    voice's end would count as the read's overshoot (11 ms), and a longer one as a msg-late finding."""
    end = msgpolls.typing_end(1019, False, Glyphs(4), 240, 150)
    back = msgpolls.advance(end, 1809, 180, False, interval=500)
    assert (end, back) == (1817, 2000)
    prims = (("gfx0.text_set_start_delay", (1, 790)), CURSOR, (ADVANCE, (1, 180)), SLOW, (TYPING, ()))
    msg = tc.Event(
        "main", 1, 0x140, 1019, back, 0, 0, (None, 0, 0, 1, 1), None, prims, ((1019, 1019),) * 4 + ((1019, back),),
        typed=4,
    )  # fmt: skip
    shift = tclock.Shift({})
    shift.s = Fraction(1)
    shift.feed(msg)
    assert shift.s == 12 and shift.polls == {"cursor_True": 1} and not shift.checks
    assert shift.ms == {"deadline-absorbed": -8, "silent-pass": Fraction(10, 3)}
