# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The reference player's driver: the parts that need no player and no game (targets, input,
stub, trace comparison, coverage against a hand-built scenario)."""

import json
from pathlib import Path

import pytest

from utsusemi.bgi import player, scenario
from utsusemi.bgi.openbgi import Command
from utsusemi.common import JsonObject, jsonout

# a synthetic sound program; its census file is named from it, never as a literal (G-DATA-2's census form)
PROG = "sndprog"
TARGETS = """\
1000 panel 0,0 1280x960 at 640,480 owner 5 -1/-1 layer 0x07930002 anywhere hover
29500 button 73,503 425x60 at 285,533 owner 5 0/1 layer 0x07938002
29500 button 73,422 425x60 at 285,452 owner 5 0/0 layer 0x07938002
29500 button 876,902 113x40 at -1,-1 owner 11 0/3 layer 0x07938004 disabled covered
30000 button 73,422 425x60 at 285,452 owner 5 0/0 layer 0x07938002
"""


def test_targets_and_title_start() -> None:
    t = player.parse_targets(TARGETS)
    assert len(t) == 5
    assert (t[1].t, t[1].kind, t[1].x, t[1].y, t[1].owner, t[1].group) == (29500, "button", 285, 533, "5", "0/1")
    assert t[3].x == -1 and "disabled" in t[3].flags
    assert player.title_start(t) == (29500, 285, 452)
    with pytest.raises(player.PlayerError):
        player.title_start([x for x in t if x.kind != "button"])


def test_input_script_and_stub() -> None:
    assert player.input_script((29500, 285, 452)) == "30000 click 285 452\n"
    assert player.input_script((29500, 285, 452), (61000, 814, 922)) == "30000 click 285 452\n61000 click 814 922\n"
    src = player.stub_source("9-9_9999_Test")
    assert 'call_scenario("9-9_9999_Test");' in src and "quit();" in src and src.startswith("#style library")
    with pytest.raises(player.PlayerError):
        player.stub_source('x"); quit(); ("')


def test_traces_compared_without_the_clock() -> None:
    a: list[JsonObject] = [
        {
            "ev": "cmd",
            "seq": 1,
            "t0": 5,
            "f0": 1,
            "t1": 9,
            "f1": 2,
            "ops": [{"n": "sys.yield", "a": [], "t": 6, "f": 1}],
        }
    ]
    b: list[JsonObject] = [
        {
            "ev": "cmd",
            "seq": 1,
            "t0": 7,
            "f0": 3,
            "t1": 8,
            "f1": 3,
            "ops": [{"n": "sys.yield", "a": [], "t": 7, "f": 3}],
        }
    ]
    assert player.compare_traces(a, b) == {"equal": True, "first_difference_line": None, "lines": [1, 1]}
    c: list[JsonObject] = [{**b[0], "ops": [{"n": "sys.yield", "a": [1], "t": 7, "f": 3}]}]
    assert player.compare_traces(a, c)["first_difference_line"] == 1
    assert player.compare_traces(a, a + a) == {"equal": False, "first_difference_line": 2, "lines": [1, 2]}


TABLE = {
    0x00: Command(0x00, "coremod", "ctrl_000", 0, 1, 0x801, ()),
    0x1B: Command(0x1B, "coremod", "ctrl_01b", 0, 0, 0x803, ()),
    0x140: Command(0x140, "msgmod", "msg", 2, 0, 0x900, ()),
    0x200: Command(0x200, "scrgrp", "one_arg", 1, 0, 0x902, ()),
}


def test_coverage_against_the_file() -> None:
    words = [0x00, 1, 0x00, 2, 0x140, 0x00, 5, 0x200, 0x00, 6, 0x200, 0x1B]
    f = scenario.parse(scenario.build([], [("main", 0)], words, b""))
    # executed: the msg at 0x10 and the first one_arg at 0x1c; one with a wrong token, one with a wrong count
    ev: list[JsonObject] = [
        {"ev": "cmd", "file": "Scene", "off": "0x10", "token": "0x140", "argc": 2},
        {"ev": "cmd", "file": "SCENE", "off": "0x1c", "token": "0x200", "argc": 1},
        {"ev": "cmd", "file": "other", "off": "0x28", "token": "0x200", "argc": 1},
    ]
    c = player.coverage(ev, "scene", f, TABLE)
    assert (c["commands_executed"], c["static_command_sites"], c["sites_executed"]) == (2, 3, 2)
    assert (
        c["sites_not_executed"] == ["0x28"] and not c["offsets_with_another_token"] and not c["argc_unlike_simulation"]
    )
    bad: list[JsonObject] = [dict(ev[0], token="0x200"), dict(ev[1], argc=3)]
    c = player.coverage(bad, "scene", f, TABLE)
    assert c["offsets_with_another_token"] == ["0x10"] and c["argc_unlike_simulation"] == ["0x1c"]


def test_evidence_sums_up_executions(tmp_path: Path) -> None:
    from utsusemi.bgi import evidence

    census: JsonObject = {
        "commands": [
            {
                "token": "0x1a5",
                "name": "voice",
                "module": "selmod",
                "count": 9,
                "files": 2,
                "table_args": 1,
                "result": 0,
                "params": [],
            },
            {
                "token": "0x2c6",
                "name": "unseen",
                "module": "scnmod1",
                "count": 5,
                "files": 1,
                "table_args": 4,
                "result": 0,
                "params": ["slot"],
            },
        ]
    }
    ops = [
        {"pc": "sndprog._bp", "n": "sys.check_skip", "a": [], "r": 0, "t": 1, "f": 0},
        {"pc": "sndprog._bp", "n": "snd.se_load_ex", "a": [24, {"v": 7, "s": "x_000001"}, 1], "t": 1, "f": 0},
        {"pc": "sndprog._bp", "n": "snd.se_play", "a": [24, 128, 64], "r": 1735, "t": 1, "f": 0},
        {"pc": "sndprog._bp", "n": "snd.se_play", "a": [25, 128, 64], "r": 10, "t": 2, "f": 0},
        {
            "cyc": [
                {"pc": "sndprog._bp", "n": "gfx0.sub_obj_pop_event", "a": [1, 8], "r": 1, "t": 3, "f": 0},
                {"pc": "sndprog._bp", "n": "gfx0.sub_obj_get_cursor", "a": [2, 8], "r": 1, "t": 3, "f": 0},
            ],
            "x": 7,
            "t": 3,
            "f": 0,
            "t1": 9,
            "f1": 1,
        },
    ]
    ev = [
        {
            "ev": "cmd",
            "seq": 1,
            "from": "driver._bp",
            "file": "S",
            "off": "0x10",
            "token": "0x1a5",
            "argc": 1,
            "args": [{"v": 7, "s": "x_000001"}],
            "ret": 3,
            "ops": ops,
            "t0": 1,
            "t1": 35,
            "f0": 0,
            "f1": 2,
            "bg": {"sys.yield": 3, "gfx0.bg_show": 1},
        },
        {
            "ev": "cmd",
            "seq": 2,
            "from": "scnprog._bp",
            "file": None,
            "off": None,
            "token": "0x2c6",
            "argc": 0,
            "args": [],
            "ops": [],
            "t0": 1,
            "t1": 1,
            "f0": 0,
            "f1": 0,
            "bg": {},
        },
        {"ev": "op", "tid": 9, "during": 1, "pc": "ctl._bp", "n": "gfx0.bmp_load", "a": [3], "t": 4, "f": 0},
    ]
    run = tmp_path / "auto"
    run.mkdir()
    (run / "trace.jsonl").write_text("\n".join(json.dumps(e) for e in ev) + "\n")
    (run / "summary.json").write_text(json.dumps({"pace": "auto"}))
    prog = tmp_path / "programs"
    prog.mkdir()
    (prog / f"{PROG}.bpsrc").write_text(
        "main() {\n    *(int*)(0x122fc + (421 << 2)) = sub_0010;\n}\n\n"
        "sub_0010() {\n    snd.se_play(24, 128, 64);\n    sub_0020();\n}\n\n"
        "sub_0020() {\n    sys.file_exists(1, 2);\n}\n"
    )
    rows = evidence.gather([run / "trace.jsonl"], census, root=tmp_path, programs=prog)
    md = evidence.render(rows, ["auto/trace.jsonl"])
    voice, unseen = rows
    assert voice["executions"] == 1 and voice["executions_by_pace"] == {"auto": 1}
    assert unseen["executions"] == 0  # not dispatched by sysmod
    assert jsonout.objs(voice["args"])[0]["strings"] == 1 and voice["results"] == {"3": 1}
    assert voice["polling"] == {"sys.check_skip": 1, "gfx0.sub_obj_pop_event": 7}
    assert voice["other_threads_auto"] == {"gfx0.bg_show": 1}
    ex = jsonout.obj(jsonout.objs(voice["sequences"])[0]["example"])
    prims = jsonout.items(ex["primitives"])
    assert (ex["trace"], ex["line"]) == ("auto/trace.jsonl", 1)
    assert prims[:2] == ['snd.se_load_ex(24, "x_000001", 1)', "snd.se_play(24, 128, 64) -> 1735 x2"]
    assert prims[2] == "cycle x7 { gfx0.sub_obj_get_cursor(2, 8) -> 1 }"
    assert ex["other_threads"] == ["T9 gfx0.bmp_load(3)"]
    h = jsonout.obj(voice["handler"])
    assert (h["program"], h["function"], h["line"]) == (f"programs/{PROG}.bpsrc", "sub_0010", 5)
    assert h["primitives"] == ["snd.se_play"] and h["reachable_primitives"] == ["snd.se_play", "sys.file_exists"]
    assert "not executed in these traces" in md and f"`programs/{PROG}.bpsrc:5`" in md


def test_input_script_in_skip_mode() -> None:
    assert player.input_script((29500, 285, 452), skip=True, until=90000) == (
        "30000 click 285 452\n30600 down CONTROL\n31600-90000/1000 up CONTROL\n31640-90000/1000 down CONTROL\n"
    )


def test_states_and_the_lasting_part() -> None:
    gflags = bytearray(32)
    gflags[230 >> 3] |= 1 << (230 & 7)
    gflags[0] |= 1
    gwork = bytearray(256)
    gwork[61 * 4 : 61 * 4 + 4] = (3).to_bytes(4, "little")
    local = bytes(range(16))
    text = f"{player.GLOBAL_REGION[0]} {(bytes(gflags) + bytes(gwork)).hex()}\n{player.LOCAL_REGION[0]} {local.hex()}\n"
    st = player.parse_state(text)
    assert player.format_state(st) == text
    assert player.global_flags(st) == [0, 230] and player.global_work(st) == {61: 3}
    assert list(player.lasting(st)) == [player.GLOBAL_REGION[0]]  # the local part is not carried over
    assert player.state_name("9-1_0102_alpha") == "9-1_0102_alpha.state"


def test_choice_rules_as_the_engine_reads_them() -> None:
    assert player.choose_rules("new;main@0x100=last;list:0,1,new") == ["new", "main@0x100=last", "list:0,1,new"]
    assert player.choose_rules("9-1_0101@0x2128=0,1,3,4,5,6,2") == ["9-1_0101@0x2128=0,1,3,4,5,6,2"]
    for bad in ("second", "main@100=1", "list:", "main@0x100="):
        with pytest.raises(player.PlayerError):
            player.choose_rules(bad)


def test_files_entered_and_choices_taken() -> None:
    ev: list[JsonObject] = [
        {"ev": "cmd", "seq": 1, "file": "Main", "token": "0x122"},
        {"ev": "cmd", "seq": 2, "file": "9-1_0103_bravo", "token": "0x140"},
        {
            "ev": "choice",
            "seq": 3,
            "file": "9-1_0104_delta",
            "off": "0x10",
            "token": "0x168",
            "ordinal": 1,
            "visit": 1,
            "buttons": [0, 1],
            "rule": "default",
            "want": "new",
            "chosen": 0,
            "t": 5,
            "f": 1,
        },
        {"ev": "choice", "seq": 3, "chosen": 0, "retry": 1, "t": 9, "f": 2},
        {"ev": "cmd", "seq": 3, "file": "9-1_0103_bravo", "token": "0x168"},
    ]
    assert player.entered_files(ev) == [
        {"file": "Main", "first_seq": 1, "commands": 1},
        {"file": "9-1_0103_bravo", "first_seq": 2, "commands": 2},
    ]
    ch = player.choices(ev)
    assert len(ch) == 1 and ch[0]["chosen"] == 0 and "t" not in ch[0]


def test_evidence_copies_no_script_text() -> None:
    from utsusemi.bgi import evidence

    assert evidence.shown("vq_000001") == "vq_000001" and evidence.shown("mask01.bmp") == "mask01.bmp"
    assert evidence.shown("\u3000\u30c6\u30b9\u30c8") == "<text 12 bytes>"  # text: a placeholder with its size only
    assert evidence.shown("two words") == "<text 9 bytes>"


def _scene(words: list[int]) -> bytes:
    return scenario.build([], [("main", 0)], words, b"")


def test_a_duplicate_scenario_name_resolves_to_the_first_archive(tmp_path: Path) -> None:
    """Wave-1 record 16, Bi-6 (profiles/subahibi/archives.py): the first archive by name holds the scenario the
    engine loads, and inside one archive the first entry of a name; later copies are shadowed and never read."""
    from utsusemi.bgi import census
    from utsusemi.bgi.arc import build_archive

    first, second, third = _scene([0x00, 1, 0x1B]), _scene([0x00, 2, 0x1B]), _scene([0x00, 3, 0x1B])
    (tmp_path / "data01001.arc").write_bytes(build_archive([("scene_a", second)]))
    (tmp_path / "data01001.arc").write_bytes(
        build_archive([("scene_a", first), ("scene_a", third), ("scene_b", third)])
    )
    entries = census.scenario_entries(tmp_path)
    assert [(a.name, n, p) for a, n, p in entries] == [
        ("data01001.arc", "scene_a", first),
        ("data01001.arc", "scene_b", third),
    ]
    files = player._scenario_files(tmp_path)
    assert sorted(files) == ["scene_a", "scene_b"] and files["scene_a"].tokens[0].operands == (1,)


def test_the_default_budget_covers_the_scene(tmp_path: Path) -> None:
    """Ruling N-14: the trace's game clock is derived from the scene (voices it names, its strings' bytes at the
    slowest auto delay), not a fixed hour; an explicit budget is kept."""
    strings = b"v001\0" + b"x" * 100 + b"\0"
    f = scenario.parse(scenario.build([], [("main", 0)], [0x03, 20, 0x03, 25, 0x1B], strings))  # the code: 20 bytes
    assert [f.string_at(t.operands[0]) for t in f.tokens if t.token == 0x03] == ["v001", "x" * 100]
    want = 2 * (90000 + player.AUTO_MS_PER_BYTE_MAX * 104) + player.BUDGET_FLOOR_MS
    assert player.scene_budget_ms(f, {"v001": 90000}) == want
    inv = tmp_path / "entries.csv"
    inv.write_text("archive,name,category,duration_s\nd.arc,V001,voice,90.0\nd.arc,bg1,background,\n", encoding="utf-8")
    assert player.voice_lengths(inv) == {"v001": 90000}
    o = player.budget(player.TraceOptions(inventory=inv), f)
    assert o.max_ms == want and o.timeout == max(player.WALL_TIMEOUT_MIN_S, want // 1000)
    assert player.budget(player.TraceOptions(max_ms=5, timeout=9), f).max_ms == 5
    with pytest.raises(player.PlayerError, match="no budget"):
        player.budget(player.TraceOptions(), f)
