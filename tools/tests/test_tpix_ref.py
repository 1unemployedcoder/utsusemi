# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""tools/tpix_ref.py, the reference side of T-PIX (docs/design/testing.md section 4), on synthetic IR units: where a
site's changes fall (a window fade only where the window changes, a staged batch at its commit, a wait before the
change, a message ends what the operands give), its points (the middle and a frame after the end, an effect that
does not end, a page), the unit's budget spread over its kinds of site and its pages, the cut a playthrough run names,
the points file's grammar (the reference player's BGI_TRACE_POINTS, patch 0005), an earlier cut's units left out,
and the command line's checks of its inputs and its refusal to write inside the repository."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

import tpix_ref as tp
import tpix_route as tr

F = tp.FRAME_MS
E = tp.END_FRAMES * F  # an end point: a frame after the frame that presents the end state
SPEC = tp.read_spec()
# the grammar of a point line the reference player reads (patch 0005)
LINE = re.compile(r"^[0-9a-f]{16} 0x[0-9a-f]+ [0-9]+ [A-Za-z0-9_.:-]{1,31}$")


def op(name: str, src: int | None, **args: Any) -> dict[str, Any]:
    return {"op": name, "src": src, "args": args}


def sites_of(ops: list[dict[str, Any]], shown: bool = False, tracks: dict[str, Any] | None = None) -> list[tp.Site]:
    return tp.place(ops, SPEC, tracks or {}, {"shown": shown, "batch": []})


def points(ops: list[dict[str, Any]], shown: bool = False) -> list[tuple[int, int, str]]:
    return [(p.src, p.dt, p.label) for s in sites_of(ops, shown) for p in tp.site_points(s)]


def test_a_transition_after_the_window_fade() -> None:
    ops = [
        op("WINDOW_HIDE", 0x10, fade=148, lead=1, tail=1),
        op("BG_SET", 0x10, asset={"asset": "x"}),
        op("COMMIT_RULE", 0x10, lead=5, time=3000),
        op("PAUSE", 0x10, yields=0, time=5, flags=1),
    ]
    start = 2 * F + 148 + F + 5  # the hide, the commit's frame, its lead
    assert points(ops, shown=True) == [
        (0x10, start + 1500, "mid:COMMIT_RULE"),
        (0x10, start + 3000 + E, "end:COMMIT_RULE"),
    ]
    # a hidden window: the hide takes no time
    assert points(ops, shown=False)[1] == (0x10, F + 5 + 3000 + E, "end:COMMIT_RULE")


def test_a_staged_change_runs_at_its_commit() -> None:
    ops = [
        op("OBJ_XFADE", 0x20, obj=0, time=500, flags=1),
        op("COMMIT_NOW", 0x20, flags=3, tail=1),
        op("BG_SET", 0x30, asset={"asset": "x"}),  # staged (always), committed at another site
        op("OBJ_SET", 0x40, obj=1, fade=0, flags=1),
        op("COMMIT_FADE", 0x50, lead=0, time=1000),
    ]
    assert points(ops) == [
        (0x20, 250, "mid:OBJ_XFADE"),
        (0x20, 500 + E, "end:OBJ_XFADE"),
        (0x50, F + 500, "mid:COMMIT_FADE"),
        (0x50, F + 1000 + E, "end:COMMIT_FADE"),
    ]


def test_waits_before_a_change_and_effects_that_do_not_end() -> None:
    ops = [
        op("WAIT", 0x60, time=1000, flags=0),
        op("QUAKE", 0x60, cycles=2, frames=4, step=50),
        op("WAIT_FX", 0x60, target=0x103, flags=2),
        op("OBJ_SCROLL", 0x70, obj=2, speed=16),
        op("OBJ_SET", 0x80, obj=3, fade=0, flags=0),  # no time: one point, a frame after
    ]
    assert points(ops) == [
        (0x60, 1200, "mid:QUAKE"),
        (0x60, 1400 + E, "end:QUAKE"),
        (0x70, tp.RUN_MS, "run:OBJ_SCROLL"),
        (0x80, E, "end:OBJ_SET"),
    ]


def test_a_message_is_a_page_and_ends_what_the_operands_give() -> None:
    ops = [
        op("WINDOW_SHOW", 0x90, fade=148, lead=0, tail=2),
        op("VOICE_PLAY", 0x90, ch=0),
        op("MSG", 0x90, flags=1),
        op("OBJ_SET", 0x90, obj=1, fade=300, flags=0),  # after the reader's time: not placed
        op("MSG", 0xA0, flags=0),  # no wait: no page, but its typing cuts the site
        op("OBJ_SET", 0xA0, obj=1, fade=300, flags=0),
    ]
    sites = sites_of(ops)
    assert [(s.src, s.pages, s.cut, len(s.changes)) for s in sites] == [
        (0x90, [2 * F + 148], True, 0),
        (0xA0, [], True, 0),
    ]
    pts, facts = tp.unit_points(sites)
    assert [(p.src, p.dt, p.label) for p in pts] == [(0x90, 2 * F + 148 + tp.PAGE_MS, "page:MSG")]
    assert facts["sites_cut_short"] == 2


def test_the_budget_spreads_over_kinds_and_pages() -> None:
    ops: list[dict[str, Any]] = []
    for k in range(300):  # 280 bust-shot changes, 15 transitions, 5 shakes
        src = 0x1000 + 16 * k
        if k % 20 == 7:
            ops.append(op("COMMIT_FADE", src, lead=0, time=1000))
        elif k % 60 == 13:
            ops.append(op("SHAKE", src, count=2, segment={"n": 3, "val": "imm"}, tick=16))
        else:
            ops += [op("OBJ_XFADE", src, time=500, flags=1), op("COMMIT_NOW", src, flags=0, tail=1)]
    ops += [op("MSG", 0x9000 + k, flags=1) for k in range(100)]
    pts, facts = tp.unit_points(sites_of(ops))
    assert len(pts) == tp.BUDGET == 200
    assert facts["pages_chosen"] == tp.BUDGET - int(tp.BUDGET * tp.VISUAL_SHARE) == 50
    kinds = {p.label.split(":")[1] for p in pts}
    assert kinds == {"OBJ_XFADE", "COMMIT_FADE", "SHAKE", "MSG"}
    xfades = sorted(p.src for p in pts if p.label == "end:OBJ_XFADE")
    assert xfades[0] < 0x1000 + 16 * 40 and xfades[-1] > 0x1000 + 16 * 260  # spread over the unit
    # all of a small unit's points fit
    small, f2 = tp.unit_points(sites_of([*ops[:6], op("MSG", 0x9000, flags=1)]))
    assert f2["visual_sites_chosen"] == f2["visual_sites"] and f2["pages_chosen"] == 1 and len(small) == f2["points"]


def test_spread_orders_every_index_once() -> None:
    for n in (1, 2, 3, 7, 64, 100):
        order = tp.spread(n)
        assert sorted(order) == list(range(n))
    assert tp.spread(8)[:4] == [0, 4, 2, 6]


def _unit(name: str, ops: list[dict[str, Any]]) -> dict[str, Any]:
    return {"unit": {"file_hash": tr.fnv1a64(name), "name": name, "body": ops}, "tracks": {}}


def _playthrough(tmp: Path, entered: list[str], ran: tuple[tuple[str, int], ...] = ()) -> Path:
    """A playthrough run's folder: the files it entered (its summary) and the sites its trace ran a command at."""
    run = tmp / "run"
    run.mkdir(parents=True)
    doc = {"entered": [{"file": n, "first_seq": i, "commands": 1} for i, n in enumerate(entered)], "choose": "new"}
    (run / "summary.json").write_text(json.dumps(doc), encoding="utf-8")
    cmds = [{"ev": "cmd", "seq": i + 1, "file": f, "off": hex(o), "t0": 0, "t1": 0} for i, (f, o) in enumerate(ran)]
    lines = [json.dumps({"ev": "start"}), *(json.dumps(c, separators=(",", ":")) for c in cmds)]
    (run / "trace.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return run


def _ir(tmp: Path, units: dict[str, list[dict[str, Any]]]) -> Path:
    ir = tmp / "ir"
    (ir / "units").mkdir(parents=True)
    for name, ops in units.items():
        (ir / "units" / f"{name}.json").write_text(json.dumps(_unit(name, ops)), encoding="utf-8")
    return ir


def test_the_cut_is_what_the_run_entered_after_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # the start-up and the title by the hashes of synthetic names (the profile holds the game's: ruling LR-77)
    monkeypatch.setattr(tr, "SKIPS_MAIN", (tr.fnv1a64("boot"), tr.fnv1a64("main")))
    run = _playthrough(tmp_path / "a", ["boot", "Main", "s_one", "s_two", "Main"])
    assert tp.cut_units(run) == [tr.fnv1a64("s_one"), tr.fnv1a64("s_two")]
    with pytest.raises(tr.UsageError):
        tp.cut_units(_playthrough(tmp_path / "b", ["boot", "s_one"]))


def test_the_points_file_and_the_command_line(tmp_path: Path) -> None:
    ir = _ir(
        tmp_path,
        {
            "s_one": [
                op("BG_SET", 0x10),
                op("COMMIT_FADE", 0x10, lead=0, time=600),
                op("MSG", 0x20, flags=1),
                op("OBJ_SET", 0x30, obj=0, fade=400, flags=0),  # a branch the run's choices never take
            ],
            "s_two": [op("OBJ_SET", 0x8, obj=0, fade=400, flags=0)],
        },
    )
    run = _playthrough(tmp_path / "a", ["Main", "s_one", "s_two"], (("s_one", 0x10), ("s_one", 0x20), ("S_TWO", 0x8)))
    out = tmp_path / "out" / "points.txt"
    assert tp.main(["points", "--ir", str(ir), "--run", str(run), "--out", str(out), "--json"]) == 0
    lines = out.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("#") and all(LINE.match(x) for x in lines[1:])
    h1, h2 = tr.fnv1a64("s_one"), tr.fnv1a64("s_two")
    assert lines[1:] == [
        f"{h1} 0x10 {F + 300} mid:COMMIT_FADE",
        f"{h1} 0x10 {F + 600 + E} end:COMMIT_FADE",
        f"{h1} 0x20 {tp.PAGE_MS} page:MSG",
        f"{h2} 0x8 200 mid:OBJ_SET",
        f"{h2} 0x8 {400 + E} end:OBJ_SET",
    ]
    facts = json.loads((out.parent / "points.json").read_text(encoding="utf-8"))
    assert [u["unit"] for u in facts["cut"]] == [h1, h2] and facts["points"] == 5
    assert [u["sites_not_on_the_path"] for u in facts["cut"]] == [1, 0]
    # a unit the IR lacks; an output inside the repository; no IR
    lacking = _playthrough(tmp_path / "c", ["Main", "s_three"])
    assert tp.main(["points", "--ir", str(ir), "--run", str(lacking), "--out", str(out)]) == 2
    inside = tp.ROOT / "build" / "tpix-points.txt"
    assert tp.main(["points", "--ir", str(ir), "--run", str(run), "--out", str(inside)]) == 2
    assert not inside.exists()
    assert tp.main(["points", "--ir", str(tmp_path / "none"), "--run", str(run), "--out", str(out)]) == 3


def test_an_earlier_cuts_units_get_no_points_but_carry_the_window(tmp_path: Path) -> None:
    hide = op("WINDOW_HIDE", 0x4, fade=148, lead=1, tail=1)  # the window changes only if s_one showed it
    ir = _ir(
        tmp_path,
        {
            "s_one": [op("WINDOW_SHOW", 0x4, fade=148, lead=0, tail=0), op("OBJ_SET", 0x8, obj=0, fade=400, flags=0)],
            "s_two": [hide, op("OBJ_SET", 0x4, obj=0, fade=0, flags=0)],
        },
    )
    run = _playthrough(tmp_path / "a", ["Main", "s_one", "s_two"], (("s_one", 0x4), ("s_one", 0x8), ("s_two", 0x4)))
    earlier = tmp_path / "earlier.txt"
    earlier.write_text(f"# a comment\n{tr.fnv1a64('s_one')} 0x8 200 mid:OBJ_SET\n", encoding="utf-8")
    assert tp.covered_units([earlier]) == {tr.fnv1a64("s_one")}
    text, facts = tp.make_points(tmp_path / "ir", run, SPEC, tp.covered_units([earlier]))
    h2 = tr.fnv1a64("s_two")
    assert text.splitlines()[1:] == [f"{h2} 0x4 {2 * F + 148 + E} end:OBJ_SET"]  # after the hide s_one's show allows
    assert facts["cut"][0] == {"unit": tr.fnv1a64("s_one"), "covered": True} and facts["points"] == 1
    out = tmp_path / "out" / "p.txt"
    args = ["points", "--ir", str(ir), "--run", str(run), "--out", str(out), "--covered", str(earlier)]
    assert tp.main(args) == 0 and out.read_text(encoding="utf-8") == text
    assert tp.main([*args[:-1], str(tmp_path / "none.txt")]) == 3


def test_the_reference_runs_inputs_are_checked(tmp_path: Path) -> None:
    run = _playthrough(tmp_path, ["Main", "s_one"])
    (run / "input.txt").write_text("30000 click 285 452\n", encoding="utf-8")
    pts = tmp_path / "p.txt"
    pts.write_text("# none\n", encoding="utf-8")
    base = ["ref", "--game", str(tmp_path), "--run", str(run), "--points", str(pts), "--inventory", str(pts)]
    out = ["--out", str(tmp_path / "o")]
    assert tp.main([*base[:2], str(tmp_path / "none"), *base[3:], *out]) == 3
    assert tp.main([*base[:-1], str(tmp_path / "none.csv"), *out]) == 3
    assert tp.main([*base, "--traces", str(tmp_path / "none"), *out]) == 3
    assert tp.main([*base, "--out", str(tp.ROOT / "build" / "tpix-ref")]) == 2
    assert not (tp.ROOT / "build" / "tpix-ref").exists()
