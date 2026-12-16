# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""The name plate's bits (utsusemi.bgi.plates, ruling W3-R59): the original's rule along the whole-game replay's
paths decides each message site; a site whose visits all present takes `plate`, one met both ways `plate_open` where
the runtime's own backlog line decides each visit alike, else the conversion fails; the English plate's cases are
counted."""

from __future__ import annotations

import pytest

from utsusemi.bgi import plates
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir import replay

LW = g.ValKind.LWORK


def msg(at: int) -> ir.Op:
    return ir.op("MSG", at, reveal_end=ir.imm(0), voice=None, auto_bytes=0, flags=int(g.MsgFlags.WAIT), pages=1)


def forked() -> ir.Unit:
    """A shown window, then one of two messages (a RAND forks the replay), then the message at 7 on both paths."""
    return ir.Unit(
        "main",
        "0123456789abcdef",
        (
            ir.op("WINDOW_SHOW", 1, fade=0, lead=0, tail=0, unfade=150, unfade_lead=5, unfade_tail=5),
            ir.op("RAND", 2, dst=ir.Val(LW, 1), n=ir.imm(2)),
            ir.op("JUMP_IF", 3, a=ir.Val(LW, 1), cmp=int(g.Cmp.EQ), b=ir.imm(1), target=ir.LabelRef("B")),
            msg(4),
            ir.op("JUMP", 5, target=ir.LabelRef("J")),
            ir.Label("B"),
            msg(6),
            ir.Label("J"),
            msg(7),
            ir.op("END", 8),
        ),
    )


def observe(
    speakers: dict[int, tuple[str, bool]], line_ends: dict[int, bool], english: dict[int, str] | None = None
) -> plates.Plates:
    u = forked()
    obs = plates.Plates(
        {"main": u.body},
        {("main", k): v for k, v in speakers.items()},
        {},
        {("main", k): v for k, v in line_ends.items()},
        {("main", k): v for k, v in (english or {}).items()},
    )
    replay.explore({"main": u}, ["main"], {}, obs)
    return obs


def test_a_nameless_message_met_both_ways_takes_plate_open_where_the_runtimes_line_decides_alike() -> None:
    """The message at 7 has no speaker: after the message at 4, which ends its line, it opens its backlog line and
    presents its plate; after the one at 6, which does not, it joins the line and does not. The runtime's line ends
    follow the same messages: `plate_open`, its own line deciding each visit alike; the messages at 4 and 6 open a line
    on every visit: `plate`. Where the runtime's text drops the line end at 4 (a continuation mark), the runtime's line
    would not open at 7 where the original's does: no bit can say it, the conversion fails."""
    speakers = {4: ("", True), 6: ("", False), 7: ("", False)}
    obs = observe(speakers, {4: True, 6: False, 7: False})
    assert obs.met[("main", 7)] == {(True, True), (False, False)}
    got, counts = plates.bits(obs.met)
    assert got == {("main", 4): plates.PLATE, ("main", 6): plates.PLATE, ("main", 7): plates.PLATE_OPEN}
    assert counts == {"plate": 2, "plate_open": 1}
    with pytest.raises(plates.PlatesError):
        plates.bits(observe(speakers, {4: False, 6: False, 7: False}).met)


def test_a_named_message_presents_where_its_speaker_differs_and_the_english_plates_cases_are_counted() -> None:
    """The message at 7 speaks as the one at 4 (the plate already shows that speaker: no plate) and not as the one at
    6 (another speaker: the plate): met both ways, but the runtime's line (neither ends a line: joined on both paths)
    does not decide it: the conversion fails. Its English names: where the original presents no plate but the English
    name changes (one original speaker, two English names) the new name is drawn with the message's first present
    ("renamed"); where it presents its plate over the same English name (two speakers, one English name) the frame
    presents unchanged ("unchanged")."""
    speakers = {4: ("a", False), 6: ("b", False), 7: ("a", False)}
    obs = observe(speakers, {}, {4: "A", 6: "A", 7: "A2"})
    assert obs.met[("main", 7)] == {(False, False), (True, False)}
    assert obs.drawn[("main", 7)] == {"renamed"}
    with pytest.raises(plates.PlatesError):
        plates.bits(obs.met)
    same = observe({4: ("a", False), 6: ("b", False), 7: ("b", False)}, {}, {4: "A", 6: "A", 7: "A"})
    assert same.drawn[("main", 7)] == {"unchanged"}
