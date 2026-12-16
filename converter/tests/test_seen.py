# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The seen state (ruling W3-R31): every original command and command-less statement marked where it runs by the
specialiser and kept by the lowering with the body item it runs before; the timeline's frame yield where a flag read
differs from the one read before (script.md section 5); T-TRACE following a trace's hand-offs through the statements
between its commands (`bgi.seen`) and taking their phase out of the reference's clock; the global database a trace
starts with, decoded by the format documentation (`bgi.database`)."""

from __future__ import annotations

import struct
from collections.abc import Mapping
from fractions import Fraction
from pathlib import Path

import pytest

from test_lower import ADDR, EQ, JCC, JMP, LOAD, LOCAL, STORE, Asm, lower_one, parse, spec
from utsusemi.bgi import database, program, refclock, seen, specialize
from utsusemi.bgi import tracecheck as tc
from utsusemi.bgi import traceclock as tclock
from utsusemi.common import name_hash
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import timeline as tl


def _loop() -> Asm:
    """A command, a branch (command-less) that leaves the loop, a command, a store and a jump back (command-less),
    then a command after the loop."""
    a = Asm()
    a.call(0x111)
    a.label("chk").line().t(LOCAL, 4).t(LOAD, 2).push(1).t(EQ).t(ADDR, ("label", "out")).t(JCC, 0)
    a.call(0x111)
    a.line().t(LOCAL, 4).push(1).t(STORE, 2)
    a.line().t(ADDR, ("label", "chk")).t(JMP)
    a.label("out").call(0x111)
    return a


def test_the_specialiser_marks_every_command_and_command_less_statement_where_it_runs() -> None:
    """A read command in a branch is marked before the branch's op, a call after the reads of its arguments and just
    before it, a store, a jump and a branch of the base machine where the walk runs them (ruling W3-R31): their
    sites are the program's statements' and reads' offsets, in the order the original runs them."""
    a = Asm()
    a.line().push(5).t(0x0E7).push(0).t(EQ).t(ADDR, ("label", "skip")).t(JCC, 0)
    a.call(0x111)
    a.label("skip").line().t(LOCAL, 4).push(7).t(STORE, 2)
    a.call(0x111)
    p = parse(a)
    branch, call1, store, call2 = p.statements[:4]
    assert isinstance(branch, program.Branch) and not program.commandless(branch)
    assert program.commandless(store) and not program.commandless(call1)
    (read,) = program.reads(branch.cond)
    items = spec(a)
    kinds = [
        ("mark", it.offset) if isinstance(it, specialize.Mark) else ("call", it.offset)
        for it in items
        if isinstance(it, specialize.Mark | specialize.SCall)
    ]
    assert kinds[:3] == [("mark", read.offset), ("mark", call1.offset), ("call", call1.offset)]
    ret = p.statements[-1]
    assert ("mark", store.offset) in kinds
    assert kinds[-3:] == [("mark", call2.offset), ("call", call2.offset), ("mark", ret.offset)]
    jif = next(k for k, it in enumerate(items) if isinstance(it, ir.Op) and it.name == "JUMP_IF")
    assert items[jif - 1] == specialize.Mark(read.offset)


def test_the_lowering_keeps_each_seen_read_with_the_body_item_it_runs_before() -> None:
    """Every mark becomes a seen read (site, the index of the body item it runs before), a folded command's too:
    the reads of a command's flag sit before its first op; the timeline reads them there (ruling W3-R31)."""
    a = Asm()
    a.call(0x111)
    a.call(0x141)
    a.call(0x111)
    p = parse(a)
    lw = lower_one(a)
    assert [s for s, _ in lw.seen] == [st.offset for st in p.statements]
    first, page, second = (dict(lw.seen)[st.offset] for st in p.statements[:3])
    ops = [(k, it) for k, it in enumerate(lw.unit.body) if isinstance(it, ir.Op)]
    srcs = {k: o.src for k, o in ops}
    assert srcs[first] == p.statements[0].offset
    assert page == second and srcs[second] == p.statements[2].offset  # the folded one runs before it


def _units(seen_at: Mapping[int, tuple[int, ...]]) -> tl.Timeline:
    v = ir.Val(g.ValKind.LWORK, 1)
    body = (
        ir.Label("top"),
        ir.op("WAIT", 0x10, time=0, flags=0),
        ir.op("CALC", 0x20, dst=v, op_=g.Calc.ADD, a=v, b=ir.imm(1)),
        ir.op("JUMP_IF", 0x30, a=v, cmp=int(g.Cmp.LT), b=ir.imm(2), target=ir.LabelRef("top")),
        ir.op("WAIT", 0x40, time=0, flags=0),
        ir.op("END", 0x50),
    )
    u = ir.Unit("main", "0123456789abcdef", body)
    return tl.Timeline({"main": u}, tl.Pacing({}, Fraction(45)), {}, seen={"main": seen_at})


def test_a_seen_flag_that_differs_from_the_one_read_before_holds_a_frame_yield() -> None:
    """script.md section 5 (ruling W3-R31): the second pass of a loop reads flags set by the first (a command is marked
    when the next one is read), so the scenario loop hands off once going in and once coming out onto code not yet
    run: each a frame yield; reads at a label run only where the script falls through to it. A session that starts
    with the first command seen in its system save hands off before it."""
    reads = {1: (0x10,), 2: (0x20,), 3: (0x30,), 4: (0x40,), 5: (0x50,)}
    steps = list(_units(reads).run("main"))
    assert [(st.src, st.us) for st in steps] == [
        (0x10, 0),
        (0x20, 0),
        (0x30, 0),
        (0x10, tl.VBLANK_US),  # into code already run
        (0x20, tl.VBLANK_US),
        (0x30, tl.VBLANK_US),
        (0x40, 2 * tl.VBLANK_US),  # out of it
        (0x50, 2 * tl.VBLANK_US),
    ]
    again = list(_units(reads).run("main", seen=frozenset({("main", 0x10)})))
    assert again[0].us == tl.VBLANK_US and again[1].us == 2 * tl.VBLANK_US  # seen, then not
    none = list(_units({}).run("main"))
    assert {st.us for st in none} == {0}
    # each step carries the units read since the step before it: the session's way (ruling W3-R38)
    assert [st.reads for st in steps[:4]] == [
        (("main", 0x10),),
        (("main", 0x20),),
        (("main", 0x30),),
        (("main", 0x10),),
    ]


def test_reads_follow_a_trace_through_the_statements_between_its_commands() -> None:
    """`seen.Reads` (ruling W3-R31): between two commands of a trace the original ran the command-less statements the
    file's flow leads through; a jump back onto a branch already run, then a command not yet run, makes two
    hand-offs although both commands are unseen (the reference's two frames with no flag of a command changed)."""
    p = parse(_loop())
    f = seen.flow(p)
    c1, branch, c2, store, jump, c3 = (s.offset for s in p.statements[:6])
    assert f.commandless == (False, True, False, True, True, False, True)
    r = seen.Reads({"syn": f})
    assert [r.feed("syn", c, 0x111) for c in (c1, c2)] == [0, 0]
    assert r.feed("syn", c3, 0x111) == 2  # store, jump (unseen), branch (seen), the command after the loop (unseen)
    assert ("syn", branch) in r.seen and ("syn", store) in r.seen and ("syn", jump) in r.seen
    again = seen.Reads({"syn": f})
    assert [again.feed("syn", c, 0x111) for c in (c1, c2, c2)] == [0, 0, 1]  # the second pass of the loop's command
    alone = seen.Reads({})
    assert [alone.feed("other", 4, 0x111) for _ in range(2)] == [0, 1]  # a file without a flow: a unit of its own


def test_reads_take_the_sessions_way_where_a_branchs_two_ways_reach_the_next_command() -> None:
    """`seen.Reads` with the session's way (ruling W3-R38): where a branch's two ways both reach the next command
    without a command, the trace does not show the original's; the way the timeline's session took between the two
    matched commands decides it (here through a store seen before, two hand-offs), the flows' shortest way (past
    the store, none) only where the session gives none or its way runs another command; `traceclock.match` hands the
    shift the reads of the steps from the previous command's to this one's."""
    a = Asm()
    a.call(0x111)
    a.line().t(LOCAL, 4).t(LOAD, 2).push(1).t(EQ).t(ADDR, ("label", "over")).t(JCC, 0)
    a.line().t(LOCAL, 4).push(1).t(STORE, 2)
    a.label("over").call(0x111)
    p = parse(a)
    c1, branch, store, c2 = (s.offset for s in p.statements[:4])
    f = seen.flow(p)
    assert f.path(0, 3) == (1,)  # the shortest way passes the store by
    way = (("syn", branch), ("syn", store), ("syn", c2))
    r = seen.Reads({"syn": f}, frozenset({("syn", store)}))
    assert [r.feed("syn", c1, 0x111), r.feed("syn", c2, 0x111, way)] == [0, 2] and r.ways == 1
    short = seen.Reads({"syn": f}, frozenset({("syn", store)}))
    assert [short.feed("syn", c1, 0x111), short.feed("syn", c2, 0x111)] == [0, 0] and short.ways == 0
    other = seen.Reads({"syn": f}, frozenset({("syn", store)}))
    assert [other.feed("syn", c1, 0x111), other.feed("syn", c2, 0x111, (("syn", c1), *way))] == [0, 0]
    # the matching: the reads of the steps after the previous command's up to this one's
    sites = ((c1, (("syn", c1),)), (0, ()), (c2, way))
    steps = [tl.Step("syn", k, src, "WAIT", k, k, tl.Assets(), reads=rd) for k, (src, rd) in enumerate(sites)]
    evs = [tc.Event("syn", c, 0x111, t, t, 0, 0, (0,), None, (), ()) for c, t in ((c1, 0), (c2, 40))]
    reads = seen.Reads({"syn": f}, frozenset({("syn", store)}))
    tclock.match(evs, steps, shift=tclock.Shift({}, reads=reads))
    assert reads.handoffs == 2 and reads.ways == 1


class _Reads(seen.Reads):
    def __init__(self, n: list[int]) -> None:
        super().__init__({})
        self.n = n

    def feed(self, file: str, off: int, token: int, way: tuple[tuple[str, int], ...] | None = None) -> int:
        return self.n.pop(0)


def test_the_seen_hand_offs_take_the_gap_and_their_phase_out_of_the_references_clock() -> None:
    """T-TRACE (rulings W3-R23, W3-R31): the hand-offs before a command take the time since the previous command's
    end; each is one frame yield of the runtime, the frames beyond them the hand-off phase (taken out, carried), and
    the last ends at a boundary, where the shift re-syncs (a pass that presented ended there: the reference's clock
    jumped to the rounded boundary, ruling W3-R39). Ruling W3-R43 M1: only between two matched commands, and at most
    one frame of phase per hand-off: the frames beyond stay in the reference's clock, counted and flagged."""

    def ev(t0: int, t1: int) -> tc.Event:
        rounds = tuple((ms, refclock.rounding(tc.frame_of(ms))) for ms in (67, 84, 134, 184) if ms <= t0)
        return tc.Event("syn", t0, 0x111, t0, t1, 0, 0, (0,), None, (), (), rounds=rounds)

    shift = tclock.Shift({}, reads=_Reads([0, 2, 1, 1, 1]))
    shift.gap(ev(0, 20), matched=True)
    shift.feed(ev(0, 20))
    shift.gap(ev(67, 70), matched=True)  # two hand-offs from 20 ms over three boundaries (33, 50, 67): one beyond
    assert shift.ms["hand-off-phase"] == tc.GRID and shift.s == tc.GRID
    shift.feed(ev(67, 70))
    shift.gap(ev(84, 90), matched=True)  # one from 70 ms to the next boundary: none beyond; the shift re-syncs there
    assert shift.ms["hand-off-phase"] == tc.GRID and shift.s == tc.GRID and shift.waits == 2
    shift.feed(ev(84, 90))
    shift.gap(ev(134, 140), matched=True)  # one from 90 ms over three boundaries (100, 117, 134): one frame of phase
    assert shift.ms["hand-off-phase"] == 2 * tc.GRID and shift.gaps["beyond_cap_frames"] == 1
    assert shift.checks == [("syn", 134, "seen-gap", tc.GRID)]
    shift.feed(ev(134, 140))
    before = shift.s
    shift.gap(ev(184, 190))  # a command not matched (or after one): no phase taken, counted
    assert shift.s == before and shift.ms["hand-off-phase"] == 2 * tc.GRID and shift.gaps["not_between_matched"] == 1


def test_a_folded_command_read_on_the_sessions_way_is_between_commands_on_it() -> None:
    """`seen.ways` (rulings W3-R38, W3-R53): a command the lowering folds has no step, but the session reads its flag
    where it runs (the original reads each statement's flag before it runs, at a jump the target's: the reference's
    instruction trace): the way to it ends at that read and the next command's starts after it, so the hand-offs
    before either are between two commands on the session's way, their phase taken out (ruling W3-R43 M1); a command
    neither matched nor read on the way (another file's) leaves the next way's start unknown."""
    reads = ((("syn", 0),), (("syn", 30), ("syn", 40), ("syn", 50)), (("syn", 60),))
    sites = [("syn", 0), ("syn", 40), ("syn", 50), ("other", 9), ("syn", 60)]
    assert seen.ways(sites, [0, None, 1, None, 2], reads) == [
        (None, False),
        ((("syn", 30), ("syn", 40)), True),
        ((("syn", 50),), True),
        (None, False),
        (None, False),
    ]

    def ev(off: int, t0: int, t1: int) -> tc.Event:
        rounds = tuple((ms, refclock.rounding(tc.frame_of(ms))) for ms in (67, 84) if ms <= t0)
        return tc.Event("syn", off, 0x111, t0, t1, 0, 0, (0,), None, (), (), rounds=rounds)

    steps = [tl.Step("syn", k, src, "WAIT", k, k, tl.Assets(), reads=reads[k]) for k, src in enumerate((0, 50, 60))]
    shift = tclock.Shift({}, reads=_Reads([0, 2, 0]))  # two hand-offs before the folded command, from 20 ms to 67
    ms, unmatched = tclock.match([ev(0, 0, 20), ev(40, 67, 67), ev(50, 67, 70)], steps, shift=shift)
    assert unmatched == 1 and [m.off for m in ms] == [0, 50]
    assert shift.gaps["taken"] == 1 and shift.gaps["not_between_matched"] == 0
    assert shift.ms["hand-off-phase"] == tc.GRID  # three boundaries crossed by two hand-offs: one frame of phase


def _sdc(data: bytes, key: int = 0x1234) -> bytes:
    """An SDC file of two literal bytes and a back reference that copies them twice over (format documentation)."""
    lz = bytes([1]) + data[:2] + bytes([0x80 | (len(data) - 2 - 2) << 3, 0])  # copy len - 2 bytes from 2 back
    gen = database.generator(key)
    payload = bytes((b + next(gen)) & 0xFF for b in lz)
    x = 0
    for b in payload:
        x ^= b
    head = database.MAGIC + struct.pack("<III", key, len(payload), len(data)) + struct.pack("<HH", sum(payload), x)
    return head + payload


def test_the_database_decodes_by_the_format_documentation_and_gives_a_files_seen_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`bgi.database` (ruling W3-R31): the SDC layer as the format documentation states it (the generator subtracted,
    literal runs and back references, the sizes, sum and xor checked); a scenario file's flag group (its name, its
    bits, one per byte offset, the first in a byte's top bit) gives the units whose sites it sets; a group whose size
    is not the file's is refused; no database or no group means none seen."""
    data = b"BUBUBU"  # two literal bytes, then a copy of them, twice over
    assert database.decode(_sdc(data)) == data
    bad = bytearray(_sdc(data))
    bad[-1] ^= 1
    with pytest.raises(database.DatabaseError):
        database.decode(bytes(bad))
    files = {"main": (12, [0, 4, 8]), "other": (8, [0])}
    assert database.seen_at_start(tmp_path, files) == frozenset()
    group = b"Main\0" + struct.pack("<I", 12) + bytes([0x88, 0x00])  # offsets 0 and 4 seen, 8 not
    body = database.LAYOUT + b"\0" * 8 + b"logo\0" + struct.pack("<I", 1) + group
    monkeypatch.setattr(database, "FILE", name_hash("global.db"))  # a synthetic name (the profile's: LR-77)
    (tmp_path / "global.db").write_bytes(_literal_sdc(body))
    assert database.seen_at_start(tmp_path, files) == frozenset({("main", 0), ("main", 4)})
    with pytest.raises(database.DatabaseError):
        database.seen_at_start(tmp_path, {"main": (16, [0])})


def _literal_sdc(data: bytes, key: int = 7) -> bytes:
    """An SDC file of `data` in literal runs only."""
    lz = b"".join(bytes([len(c) - 1]) + c for c in (data[k : k + 128] for k in range(0, len(data), 128)))
    gen = database.generator(key)
    payload = bytes((b + next(gen)) & 0xFF for b in lz)
    x = 0
    for b in payload:
        x ^= b
    head = database.MAGIC + struct.pack("<III", key, len(payload), len(data)) + struct.pack("<HH", sum(payload), x)
    return head + payload
