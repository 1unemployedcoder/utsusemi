# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Scenario containers, token decoding, the census simulation and the
decompiled-source reader, on hand-built token streams (no game data)."""

from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from utsusemi.bgi import census, openbgi, scenario
from utsusemi.bgi.openbgi import Command, parse_scan
from utsusemi.common import REPO_ROOT, DataRuleError, outside_repo

PUSH, STR, LINE, ARGS = 0x00, 0x03, 0x7F, 0x3F


def strings_table(*items: str) -> tuple[bytes, list[int]]:
    blob, offs = bytearray(), []
    for s in items:
        offs.append(len(blob))
        blob += s.encode("cp932") + b"\0"
    return bytes(blob), offs


def make_file(
    words_fn: Callable[[list[int]], list[int]],
    strings: list[str],
    imports: Sequence[str] = (),
    exports: Sequence[tuple[str, int]] = (("main", 0),),
) -> bytes:
    """Build a scenario whose string operands are resolved after the code length is known."""
    blob, offs = strings_table(*strings)
    probe = words_fn([0] * len(offs))
    code_len = 4 * len(probe)
    words = words_fn([code_len + o for o in offs])
    return scenario.build(list(imports), list(exports), words, blob)


TABLE = {
    0x00: Command(0x00, "coremod", "ctrl_000", 0, 1, 0x801, ()),
    0x03: Command(0x03, "coremod", "ctrl_003", 0, 1, 0x802, ()),
    0x1B: Command(0x1B, "coremod", "ctrl_01b", 0, 0, 0x803, ()),
    0x20: Command(0x20, "coremod", "ctrl_020", 2, 1, 0x804, ()),
    0xE1: Command(0xE1, "coremod", "lwork", 1, 1, 0x805, ()),
    0xF0: Command(0xF0, "coremod", "call_scenario", 1, 0, 0x806, ()),
    0x140: Command(0x140, "msgmod", "msg", 3, 0, 0x900, ("text", "name")),
    0x141: Command(0x141, "msgmod", "msg_141", 0, 1, 0x901, ()),
    0x200: Command(0x200, "scrgrp", "short_pop", 1, 0, 0x902, ()),
}


def test_container_and_token_offsets() -> None:
    def words(s: list[int]) -> list[int]:
        return [LINE, s[0], 1, STR, s[1], PUSH, 7, PUSH, 9, 0x140, 0x1B]

    data = make_file(words, ["src.bss", "hello"], imports=["Lib"], exports=[("main", 0), ("other", 4 * 3)])
    f = scenario.parse(data)
    assert f.imports == ("Lib",) and f.exports == (("main", 0), ("other", 12))
    assert f.base % 16 == 0
    assert [(t.offset, t.token, t.operands) for t in f.tokens][:3] == [
        (0, LINE, (44, 1)),
        (12, STR, (52,)),
        (20, PUSH, (7,)),
    ]
    assert f.string_at(f.tokens[1].operands[0]) == "hello"
    assert f.string_at(f.tokens[0].operands[0]) == "src.bss"
    assert len(f.code) == 44


def test_stream_must_end_where_strings_begin() -> None:
    blob, _ = strings_table("abc", "def")
    good = scenario.build([], [("main", 0)], [STR, 12, 0x1B], blob)
    assert scenario.parse(good).string_at(12) == "abc"
    # the lowest string reference (14) falls inside a token: the stream cannot end there
    bad = scenario.build([], [("main", 0)], [STR, 14, 0x1B], blob)
    with pytest.raises(scenario.ScenarioError, match="strings begin"):
        scenario.parse(bad)


def test_header_errors() -> None:
    with pytest.raises(scenario.ScenarioError):
        scenario.parse(b"not a scenario")
    data = bytearray(scenario.build([], [("main", 0)], [0x1B], b"\0"))
    data[0x1C] = 7  # header size not aligned
    with pytest.raises(scenario.ScenarioError, match="header size"):
        scenario.parse(bytes(data))


def test_operand_counts() -> None:
    assert [scenario.operand_count(t) for t in (0x00, 0x03, 0x19, 0x3F, 0x7F, 0x7B, 0x1B, 0x140)] == [
        1,
        1,
        1,
        1,
        2,
        3,
        0,
        0,
    ]


def test_simulation_counts_arguments_results_and_compensation() -> None:
    def words(s: list[int]) -> list[int]:
        return [
            LINE,
            s[0],
            1,  # msg("t", "n", 1): exact
            PUSH,
            1,
            STR,
            s[2],
            STR,
            s[1],
            0x140,
            LINE,
            s[0],
            2,  # msg_141(); a result left on the stack is not an argument
            0x141,
            LINE,
            s[0],
            3,  # short_pop(5, 6): the handler pops 1, the 6 is left -> 2 arguments
            PUSH,
            6,
            PUSH,
            5,
            0x200,
            LINE,
            s[0],
            4,  # msg(lwork(3) + 1, ...): nested call, result consumed by add
            PUSH,
            0,
            STR,
            s[2],
            PUSH,
            1,
            PUSH,
            3,
            0xE1,
            0x20,
            0x140,
            LINE,
            s[0],
            5,  # call_scenario("next")
            STR,
            s[3],
            0xF0,
            LINE,
            s[0],
            6,  # args 2 gives the count explicitly
            PUSH,
            1,
            PUSH,
            2,
            ARGS,
            2,
            0x200,
            0x1B,
        ]

    f = scenario.parse(make_file(words, ["f.bss", "t", "n", "next"]))
    r = census.simulate(f, TABLE, "arc/f")
    got = [(TABLE[s.token].name, s.argc, s.compensated, s.explicit) for s in r.sites]
    assert got == [
        ("msg", 3, 0, False),
        ("msg_141", 0, 0, False),
        ("short_pop", 2, 1, False),
        ("lwork", 1, 0, False),
        ("msg", 3, 0, False),
        ("call_scenario", 1, 0, False),
        ("short_pop", 2, 0, True),
    ]
    assert r.scenario_calls == ((0xF0, "next", r.sites[5].offset),)
    assert not r.anomalies


def test_token_missing_from_table_is_an_anomaly() -> None:
    f = scenario.parse(scenario.build([], [("main", 0)], [0x333, 0x1B], b""))
    r = census.simulate(f, TABLE, "x")
    assert r.anomalies["token_not_in_table_0x333"] == 1


def test_text_calls_reads_decompiled_source() -> None:
    src = """#style library
main() {
    msg("a, (b)", lwork(2), 0);   // a comment with msg(1, 2)
    msg_141();
    short_pop!(1, (2 + 3));
    if (msg_141() == 1) { }
    __asm {
        push 1
        short_pop
    }
}
"""
    counts, dist = census.text_calls(src, {"msg", "msg_141", "short_pop", "lwork"})
    assert counts == {"msg": 1, "msg_141": 2, "short_pop": 2, "lwork": 1}
    assert dist["msg"] == {"3": 1}
    assert dist["msg_141"] == {"0": 2}
    assert dist["short_pop"] == {"2": 1, "asm": 1}
    assert dist["lwork"] == {"1": 1}


def test_parse_scan_table() -> None:
    text = """; dispatch table at 0x122fc, 3 commands
; token  module    name                 args result handler  parameters
  0x000  coremod   ctrl_000                0      1  0x0801
  0x0e0  coremod   set_lwork               2      0  0x1abc   number
  0x140  msgmod    msg                     5      0  0x2000   a|b c|d
"""
    t = parse_scan(text)
    assert sorted(t) == [0x000, 0x0E0, 0x140]
    assert t[0x140].args == 5 and t[0x140].params == ("a", "b c", "d") and t[0x140].module == "msgmod"
    assert t[0x000].params == ()
    with pytest.raises(openbgi.OpenBgiError):
        parse_scan("  0xzz garbage\n")


def test_program_header() -> None:
    import struct

    prog = struct.pack("<IIII", 0x10, 8, 0, 0) + b"\x01" * 8 + b"tail"
    assert scenario.parse_program(prog) == {"code_size": 8, "trailing_bytes": 4}
    with pytest.raises(scenario.ScenarioError):
        scenario.parse_program(struct.pack("<IIII", 0x20, 8, 0, 0))


def test_outputs_inside_the_repository_are_refused(tmp_path: Path) -> None:
    with pytest.raises(DataRuleError):
        outside_repo(REPO_ROOT / "out" / "x")
    with pytest.raises(DataRuleError):
        outside_repo(REPO_ROOT)
    assert outside_repo(tmp_path) == tmp_path.resolve()
