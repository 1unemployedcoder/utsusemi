# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The reference's clock (utsusemi.bgi.refclock, ruling W3-R39): its whole-ms clock moves by 2 ms per silent pass and
jumps to the next boundary, rounded up, after a pass that presents; a logged time stands for the instant less the
rounding of the boundary the clock last jumped to, which the present counters of the logged calls locate."""

from __future__ import annotations

from fractions import Fraction

import tracefiles
from utsusemi.bgi import refclock
from utsusemi.bgi import tracecheck as tc

G = refclock.GRID


def test_a_present_jumps_to_the_rounded_boundary_and_the_silent_passes_after_it_keep_its_rounding() -> None:
    """A present at 10 ms ends its pass at 16.67 ms, which the clock logs as 17: 17 stands for 16.67 and 21, two silent
    passes later, for 20.67; before the jump the clock is exact."""
    clock = refclock.infer([(0, 0), (10, 0), (17, 1), (21, 1)])
    assert clock.jumps == ((17, Fraction(1, 3)),) and clock.ambiguous == 0
    assert clock.instant(10) == 10 and clock.instant(17) == G and clock.instant(21) == 21 - Fraction(1, 3)
    assert refclock.boundary(2) == 34 and refclock.rounding(2) == Fraction(2, 3)


def test_a_boundary_instant_reached_by_silent_passes_is_no_jump() -> None:
    """With nothing presented the clock runs on in 2 ms passes: a run from 0 ms reaching 34 ms (the rounded second
    boundary) has not jumped there, so 34 stands for 34 ms, not 33.33, and a command that ends there did not wait for a
    boundary (`Event.jumped`)."""
    clock = refclock.infer([(0, 0), (34, 0)])
    assert clock.jumps == () and clock.instant(34) == 34
    e = tc.Event("main", 1, 0x110, 0, 34, 0, 0, (0,), None, (), (), rounds=clock.window(0, 34))
    assert not e.jumped(34) and e.instant(34) == 34
    jumped = refclock.infer([(0, 0), (20, 0), (34, 1)])
    assert jumped.jumps == ((34, Fraction(2, 3)),) and jumped.instant(34) == 2 * G


def test_the_presents_counted_locate_the_last_jump_and_two_qualifying_boundaries_are_the_traces_ambiguity() -> None:
    """One present between 0 and 50 ms: its pass may have jumped to 50 (the third boundary, exact) or to 34 (the second,
    then eight silent passes): two roundings qualify, the later boundary is taken and the ambiguity counted. Three
    presents need three boundaries up to the last: only 50 qualifies."""
    one = refclock.infer([(0, 0), (50, 1)])
    assert one.jumps == ((50, Fraction(0)),) and one.ambiguous == 1
    three = refclock.infer([(0, 0), (50, 3)])
    assert three.jumps == ((50, Fraction(0)),) and three.ambiguous == 0
    assert three.window(50, 60) == ((50, Fraction(0)),) and refclock.infer([]).window(0, 10) == ()


def test_a_traces_events_carry_the_clock_its_calls_and_its_background_lines_locate(tmp_path: object) -> None:
    """`tracecheck.events` reads the clock from every logged call's time and present counter, the background lines'
    included: a command whose present at 10 ms ends its pass at 17 (the clock's jump to 16.67 ms), then a silent call
    at 21; a second present before its end at 52 may have jumped to 34 or to 50: alone the trace takes the later (52
    stands for 52 ms, the ambiguity counted), and a background call at 34 that has seen it places the jump there (52
    stands for 51.33 ms)."""
    import json
    from pathlib import Path

    from utsusemi.bgi import sides
    from utsusemi.common import JsonObject, JsonValue

    assert isinstance(tmp_path, Path)
    ops: list[JsonValue] = [
        {"n": "gfx0.present", "a": [0], "t": 10, "f": 0},
        {"n": "sys.check_skip", "a": [], "t": 21, "f": 1},
    ]
    line: JsonObject = {"ev": "cmd", "seq": 1, "file": "Main", "off": "0x10", "token": "0x110", "t0": 0, "t1": 52,
                        "f0": 0, "f1": 2, "args": [0], "ops": ops}  # fmt: skip
    trace = tmp_path / "trace.jsonl"
    trace.write_text(json.dumps(line) + "\n", encoding="utf-8")
    tracefiles.write(tmp_path)  # the background file with no lines
    (e,) = tc.events(trace)
    assert e.instant(17) == G and e.instant(21) == 21 - Fraction(1, 3) and e.instant(52) == 52
    bg = {"ev": "op", "tid": 2, "pc": "passer._bp", "n": "sys.msgq_get", "a": [], "t": 34, "f": 2}
    head = {"ev": "background", "digest": sides.command_digest([line])}
    (tmp_path / sides.BACKGROUND).write_text(json.dumps(head) + "\n" + json.dumps(bg) + "\n", encoding="utf-8")
    (e,) = tc.events(trace)
    assert e.jumped(34) and not e.jumped(50) and e.instant(52) == 52 - Fraction(2, 3)
