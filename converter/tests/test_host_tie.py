# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The host-pass tie (testing.md T-TRACE; rulings W3-R30, W3-R52, W3-R65): where the reference's host ran the script on
without the frame the runtime's wait takes, the clean clock's wait to its next boundary is taken out of the carried
shift (`traceloops.host_tie`). On a skip trace the general per-event rule (W3-R65): a command in which the script
waited (its host ran passes: the trace line's own count of the system thread's one call per pass) and a present was
requested (its own present call, or another thread's while it waited), that ended at the ms and present counter it
started at: one tie, the frame its runtime wait takes (a message, W3-R30's case; a skip WAIT; a zero-time path move's
record wait); none where its host's pass advanced, nor without a pass or a present. On an auto trace a plain text call
that returned at its own ms (W3-R52). Its power (W3-R65 P1, P2, on the skip check's criterion): a runtime whose
skip-mode wait takes a frame more at the tied commands fails (the tie absorbs exactly the frame the runtime's wait
takes), and so does one that takes no frame at the skip WAITs whose host's pass advanced."""

from __future__ import annotations

from dataclasses import replace
from fractions import Fraction

from utsusemi.bgi import refclock, skipcheck, traceloops
from utsusemi.bgi import tracecheck as tc
from utsusemi.bgi import traceclock as tclock
from utsusemi.bgi import tracecompare as tcmp
from utsusemi.common import JsonObject
from utsusemi.gen import tests as gt
from utsusemi.ir import timeline as tl
from utsusemi.ir.clock import Assets

REF = tl.Grid(Fraction(1_000_000, 60))  # the oracle's grid: the reference's 1000 / 60 ms frame
WAIT_TIME_KEY = "sys.wait_time_key"


def _ev(
    off: int,
    token: int,
    t0: int,
    t1: int,
    prims: tuple[tuple[str, tuple[int, ...], int, int], ...] = (),
    frames: tuple[int, int] = (0, 0),
    jumps: tuple[int, ...] = (),
    host: tuple[int, int] = (0, 0),
) -> tc.Event:
    """A command; `jumps`: the boundary instants its clock jumped to (a pass that presented ended there, `refclock`);
    `host`: the passes its host ran while the script was in it and the other threads' present requests in them."""
    rounds = tuple((ms, refclock.rounding(tc.frame_of(ms))) for ms in jumps)
    return tc.Event("main", off, token, t0, t1, *frames, (0,), None, tuple(p[:2] for p in prims),
                    tuple(p[2:] for p in prims), rounds=rounds, host=host)  # fmt: skip


def test_the_host_counts_are_the_trace_lines_own_background_counts() -> None:
    """A command line's `bg` counts the other threads' calls while the script was in it, by call name: the system
    thread's per-pass call gives the passes the host ran, `gfx0.present` the present requests; none without them."""
    line: JsonObject = {"bg": {"sys.msgq_get": 2, "gfx0.present": 3, "sys.yield": 9}}
    assert tc.host_counts(line) == (2, 3) and tc.host_counts({}) == (0, 0) and tc.host_counts({"bg": {}}) == (0, 0)


def test_a_skip_command_whose_passes_ran_at_its_starts_instant_is_one_host_pass_tie() -> None:
    """Ruling W3-R65 (the general form of W3-R30's skip message): a message whose own present and yield took no time
    and no frame, a skip WAIT whose host's pass ran other threads' presents at its start's instant (the skip trace's
    zero-ms WAIT at (fd29ee12a979cb69, 0x1804)), and a zero-time path move's record wait whose two passes (its record
    thread's present, the manager's clear) both ran there (Fix A's 0x308) each give the clean clock's wait to its next
    boundary back once: a whole frame at the boundary instant 1000 ms, the host-pass-tie adaptation's. Not a tie: a
    command in which the script did not wait (no pass), one whose pass requested no present, one whose host's pass
    advanced to the next boundary (its own boundary wait instead), and any of them on an auto trace."""
    msg = replace(_ev(1, 0x140, 1000, 1000, (("gfx0.present", (0,), 1000, 1000),), (60, 60), host=(1, 0)),
                  args=(None, 0, 0, 1))  # fmt: skip
    wait = _ev(2, 0x110, 1000, 1000, ((WAIT_TIME_KEY, (1000,), 1000, 1000),), (60, 60), host=(1, 6))
    move = _ev(3, 0x308, 1000, 1000, (("gfx0.obj_set_progress", (0,), 1000, 1000),), (60, 60), host=(2, 3))
    for e in (msg, wait, move):
        assert traceloops.host_tie(e, True) == 1000
        skip = tclock.Shift({}, skip=True)
        skip.feed(e)
        assert skip.s == -tc.GRID and skip.ms["host-pass-tie"] == -tc.GRID  # one frame, whatever its passes
        auto = tclock.Shift({})
        auto.feed(e)
        assert auto.s == 0 and not auto.ms
    advanced = _ev(2, 0x110, 1000, 1017, ((WAIT_TIME_KEY, (1000,), 1000, 1017),), (60, 61), (1017,), (1, 6))
    for e in (replace(wait, host=(0, 0)), replace(wait, host=(1, 0)), advanced):
        assert traceloops.host_tie(e, True) is None
    shift = tclock.Shift({}, skip=True)
    shift.feed(advanced)
    assert shift.s == 0 and shift.waits == 1 and not shift.ms


def test_an_auto_trace_plain_text_call_returned_at_its_own_ms_is_the_host_pass_tie() -> None:
    """Ruling W3-R52: on an auto trace a plain text call (a line end's form feed, `gfx0.text_out`) that returned at the
    ms it was called, no pass of the reference's host between (2 of 9 810 line ends in the auto traces), gives the clean
    clock's wait to its next boundary back where the runtime's form feed yields to the next vblank: from 1006 (its
    clean time with no shift) to the boundary at 1016.67; one that took its pass (to the boundary at 1017) is the
    script's own wait and re-syncs there; and the plain call never ties on a skip trace."""
    tie = _ev(1, 0x143, 1000, 1006, (("gfx0.text_out", (0,), 1006, 1006),), (60, 60))
    assert traceloops.host_tie(tie, False) == 1006 and traceloops.host_tie(tie, True) is None
    shift = tclock.Shift({})
    shift.feed(tie)
    assert shift.s == 1006 - Fraction(3050, 3) and shift.ms["host-pass-tie"] == shift.s
    took = _ev(1, 0x143, 1000, 1017, (("gfx0.text_out", (0,), 1006, 1017),), (60, 61), jumps=(1017,))
    assert traceloops.host_tie(took, False) is None
    skip = tclock.Shift({}, skip=True)
    skip.feed(tie)
    assert skip.s == 0 and not skip.ms


def _skip_trace(host: tuple[int, int] = (1, 2)) -> list[tc.Event]:
    """A skip trace: a WAIT whose host's pass advanced to the boundary at 1017 ms, then a WAIT and a zero-time path
    move whose passes ran at that instant without a frame (`host`: their passes and present requests), then a WAIT
    that advanced to 1034 ms, then a command at once."""
    return [
        _ev(0x10, 0x110, 1000, 1017, ((WAIT_TIME_KEY, (1000,), 1000, 1017),), (60, 61), (1017,), (1, 2)),
        _ev(0x20, 0x110, 1017, 1017, ((WAIT_TIME_KEY, (1000,), 1017, 1017),), (61, 61), (1017,), host),
        _ev(0x30, 0x308, 1017, 1017, (), (61, 61), (1017,), (host[0] + 1, host[1])),
        _ev(0x40, 0x110, 1017, 1034, ((WAIT_TIME_KEY, (1000,), 1017, 1034),), (61, 62), (1017, 1034), (1, 2)),
        _ev(0x50, 0x2C8, 1034, 1034, (), (62, 62), (1034,)),
    ]


def _session(frames: tuple[int, ...]) -> list[tl.Step]:
    """The runtime's skip-mode session of the trace's sites: per command its wait's frames from frame 60 on."""
    ops = (("WAIT",), ("WAIT",), ("OBJ_TWEEN", "WAIT_FX"), ("WAIT",), ("OBJ_REMOVE",))
    out: list[tl.Step] = []
    at = 60
    for k, (names, n) in enumerate(zip(ops, (*frames, 0), strict=True)):
        for name in names:
            end = at + n if name == names[-1] else at
            out.append(
                tl.Step("main", k, 0x10 * (k + 1), name, at, end, Assets(), us=REF.time(at), us_end=REF.time(end))
            )
        at += n
    return out


def _compared(evs: list[tc.Event], frames: tuple[int, ...]) -> list[tcmp.Interval]:
    """The skip check's intervals of the session against the trace (`skipcheck.intervals`, the production
    comparison)."""
    ms, _ = tclock.match(evs, _session(frames), shift=tclock.Shift({}, skip=True))
    return skipcheck.intervals(ms, [])


def test_p1_p2_the_skip_check_fails_a_runtime_off_by_a_frame_at_the_tied_or_the_advanced_presents() -> None:
    """Ruling W3-R65 P1 and P2: the trace's two tied commands (the WAIT and the path move at 1017 ms) each take the
    runtime one frame, as every wait in the trace does: offsets zero, the check passes. Without the tie's evidence (no
    pass logged in them) the same runtime lies a frame later at each, beyond the tolerance: the tie is decided per event
    from the trace. P1: a runtime whose wait takes a frame more at every tied command (two frames each) fails; the tie
    absorbs exactly the frame the runtime's wait takes. P2: a runtime that takes no frame at the skip WAITs whose host's
    pass advanced fails, and so does one that drops every skip WAIT's yield."""
    evs, tol = _skip_trace(), gt.CHECK_T_TRACE_TIME_TOLERANCE_FRAMES
    cases = {
        "runtime": (evs, (1, 1, 1, 1), [0, 0, 0, 0]),
        "no tie evidence": (_skip_trace((0, 0)), (1, 1, 1, 1), [0, 1, 2, 2]),
        "P1": (evs, (1, 2, 2, 1), [0, 1, 2, 2]),
        "P2": (evs, (0, 1, 1, 0), [-1, -1, -1, -2]),
        "P2, every skip WAIT": (evs, (0, 0, 1, 0), [-1, -2, -2, -3]),
    }
    for name, (trace, frames, offsets) in cases.items():
        ivs = _compared(trace, frames)
        assert [iv.offset for iv in ivs] == offsets, name
        assert bool(tcmp.failing(ivs, tol)) == (name != "runtime"), name
