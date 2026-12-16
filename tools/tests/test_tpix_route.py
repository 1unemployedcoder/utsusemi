# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""tools/tpix_route.py, the route a T-PIX reference run plays (docs/design/testing.md section 4), on synthetic run
folders and traces: what the run takes from a playthrough run, a run against its route (the quit, the files, the
choices; files by hash only), what it writes when Main starts, the choice policy printed by hash, a standard trace's
scene against the run, and the player's click at a stalled click wait."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import tpix_route as tr


def _choice(file: str, off: str, chosen: int, seq: int = 1) -> dict[str, Any]:
    return {"ev": "choice", "seq": seq, "file": file, "off": off, "token": "0x168", "ordinal": 1, "visit": 1} | {
        "buttons": [0, 1],
        "rule": "default",
        "want": "rnew",
        "chosen": chosen,
    }


def _route_run(tmp: Path, entered: list[str], choices: list[dict[str, Any]], state: bool = True) -> Path:
    run = tmp / "route"
    run.mkdir(parents=True)
    doc = {"entered": [{"file": n, "first_seq": i, "commands": 1} for i, n in enumerate(entered)], "choose": "rnew"}
    doc["choices"] = [{k: v for k, v in c.items() if k != "ev"} for c in choices]
    (run / "summary.json").write_text(json.dumps(doc), encoding="utf-8")
    (run / "input.txt").write_text("30000 click 285 452\n30600 down CONTROL\n", encoding="utf-8")
    if state:
        (run / "state-in.txt").write_text("160 00\n", encoding="utf-8")
    return run


def _events(files: list[str], choices: list[dict[str, Any]], stop: str | None = "token") -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [{"ev": "cmd", "seq": i + 1, "file": f, "off": "0x10"} for i, f in enumerate(files)]
    out += choices
    return out + ([{"ev": "stop", "reason": stop, "seq": 99, "t": 1, "f": 1}] if stop else [])


def test_a_run_is_the_playthrough_runs_route(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # the start-up and the title by the hashes of synthetic names (the profile holds the game's: ruling LR-77)
    monkeypatch.setattr(tr, "SKIPS_MAIN", (tr.fnv1a64("boot"), tr.fnv1a64("main")))
    files = ["boot", "Main", "s_one", "s_two"]
    picks = [_choice("s_one", "0xb174", 1, seq=7)]
    route = tr.read_route(_route_run(tmp_path, files, picks))
    assert (route.start, route.choose, route.cut) == ("30000 click 285 452", "rnew", ("s_one", "s_two"))
    assert route.state_in is not None and route.choices == (("s_one", "0xb174", 1, 1, 1, (0, 1)),)
    # the same route in another run: other sequence numbers, the files in another case
    assert tr.route_problems(route, _events([f.upper() for f in files], [_choice("s_one", "0xb174", 1, seq=70)])) == []
    # seeds: the run ended before the quit; another file; another button; a choice fewer
    assert tr.route_problems(route, _events(files, picks, stop=None)) == [
        "the run did not stop at the game's quit (stop: none)"
    ]
    other = tr.route_problems(route, _events([*files[:3], "s_three"], picks))
    assert other == [
        f"the run entered 4 files, the playthrough run 4; at position 4: {tr.fnv1a64('s_three')}, "
        f"there {tr.fnv1a64('s_two')}"
    ]
    assert "s_t" not in other[0]  # files by hash only
    button = tr.route_problems(route, _events(files, [_choice("s_one", "0xb174", 0)]))
    assert button == [
        "the run answered 1 choices, the playthrough run 1; at position 1: "
        f"{tr.fnv1a64('s_one')}:0xb174 button 0, there {tr.fnv1a64('s_one')}:0xb174 button 1"
    ]
    assert tr.route_problems(route, _events(files, []))[0].startswith("the run answered 0 choices")
    # what the run writes when Main starts: the lasting state and AUTO's config word; the policy printed by hash
    assert tr.auto_state(route) == {160: b"\x00", 36: b"\x01\x00"}
    assert tr.auto_state(tr.read_route(_route_run(tmp_path / "d", files, [], state=False))) == {36: b"\x01\x00"}
    h = tr.fnv1a64
    assert tr.hashed_policy("rnew;s_menu@0x100=last;list:1,0;s_one@0x2128=0,1") == (
        f"rnew;{h('s_menu')}@0x100=last;list:1,0;{h('s_one')}@0x2128=0,1"
    )
    # a run folder without Main, or whose first input is not a click
    with pytest.raises(tr.UsageError):
        tr.read_route(_route_run(tmp_path / "b", ["boot", "s_one"], []))
    bad = _route_run(tmp_path / "c", files, [], state=False)
    assert tr.read_route(bad).state_in is None
    (bad / "input.txt").write_text("30600 down CONTROL\n", encoding="utf-8")
    with pytest.raises(tr.UsageError):
        tr.read_route(bad)


def test_a_standard_scene_against_the_run() -> None:
    def cmd(off: int, t0: int, t1: int, f0: int, f1: int) -> dict[str, Any]:
        return {"ev": "cmd", "token": "0x140", "off": hex(off), "t0": t0, "t1": t1, "f0": f0, "f1": f1}

    std = [cmd(0x10, 100, 150, 6, 9), cmd(0x20, 150, 400, 9, 24), cmd(0x30, 400, 400, 24, 24)]
    shifted = [cmd(0x10, 1100, 1150, 66, 69), cmd(0x20, 1150, 1400, 69, 84), cmd(0x30, 1400, 1400, 84, 84)]
    same = tr.compare_scene(std, shifted)  # the same scene entered later: equal from its first command
    assert same == {
        "commands": 3,
        "sites_equal": 3,
        "timing_equal": 3,
        "start_drift_ms_max": 0,
        "first_difference": None,
    }
    late = [*shifted[:1], cmd(0x20, 1167, 1417, 70, 85), cmd(0x30, 1417, 1417, 85, 85)]  # a frame later from the second
    d = tr.compare_scene(std, late)
    assert (d["sites_equal"], d["timing_equal"], d["start_drift_ms_max"]) == (3, 1, 17)
    assert d["first_difference"] == {
        "index": 1,
        "what": "start, ms, frames",
        "standard": [50, 250, 15],
        "run": [67, 250, 15],
    }
    branch = tr.compare_scene(std, [*shifted[:2], cmd(0x40, 1400, 1400, 84, 84)])
    assert (branch["sites_equal"], branch["first_difference"]["what"]) == (2, "site")
    short = tr.compare_scene([*std, {**cmd(0x50, 400, 0, 24, 0), "unterminated": True}], shifted[:2])
    assert short["commands"] == 3 and short["first_difference"] == {
        "index": 2,
        "what": "the run has no more commands of the file",
    }


def test_a_stalled_click_wait_gets_the_players_click(tmp_path: Path) -> None:
    spec = tmp_path / "coverage.toml"
    spec.write_text(
        '[[command]]\ntoken = "0x111"\nops = ["WAIT_CLICK"]\n\n[[command]]\ntoken = "0x112"\nops = ["WAIT"]\n',
        encoding="utf-8",
    )
    tokens = tr.click_tokens(spec)
    assert tokens == {"0x111"} and "0x111" in tr.click_tokens()  # the repository's spec lowers it so too
    stalled = [
        {"ev": "cmd", "seq": 4, "token": "0x110", "t0": 32_992_034, "t1": 32_993_034},
        {"ev": "cmd", "seq": 5, "token": "0x111", "t0": 32_993_050, "unterminated": True},
        {"ev": "stop", "reason": "stall", "seq": 5, "t": 33_593_053},
    ]
    assert tr.click_wait(stalled, tokens) == 32_993_050
    assert tr.click_line(32_993_050) == f"{32_993_050 + tr.CLICK_MS} click 640 480"
    # seeds: a stall on another command (a choice nobody answers); a run that stopped at the quit
    assert tr.click_wait([*stalled[:2], {**stalled[2], "seq": 4}], tokens) is None
    assert tr.click_wait([*stalled[:2], {**stalled[2], "reason": "token"}], tokens) is None
