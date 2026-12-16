# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (the scenario units of utsusemi.cli.hostrun, numbers, generated pixels).
"""tools/slicekit/gepass.py: the render paths of a session's steps and their first uses, the sessions chosen to cover
them, the GE run's plan, its dumps read back and written as pictures, its verdict and the runs folded."""

from __future__ import annotations

import struct
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
from utsusemi.cli import hostrun as hr
from utsusemi.ir import model as ir
from utsusemi.ir.clock import VBLANK_US

from slicekit import gepass as gp
from slicekit import tpix

SCENE = hr.audio_scene()
UNITS = {u.name: u for u, _ in SCENE.units}
ROOT = SCENE.units[0][0].name


def _op(name: str, nth: int = 0) -> ir.Op:
    item = UNITS[ROOT].body[_index(name, nth)]
    assert isinstance(item, ir.Op)
    return item


def _index(name: str, nth: int = 0) -> int:
    """The body index of the unit's `nth` op called `name`."""
    body = UNITS[ROOT].body
    return [i for i, it in enumerate(body) if isinstance(it, ir.Op) and it.name == name][nth]


def _step(name: str, us: int, end: int, nth: int = 0, unit: str = ROOT) -> Any:
    return SimpleNamespace(unit=unit, index=_index(name, nth), op=name, us=us, us_end=end)


def test_only_drawing_ops_have_paths_and_numbers_count_as_zero_or_not() -> None:
    body = UNITS[ROOT].body
    show = [it for it in body if isinstance(it, ir.Op) and it.name == "WINDOW_SHOW"]
    assert gp.path_key(_op("MUS_PLAY")) is None, "a sound draws nothing"
    keys = {gp.path_key(op) for op in show}
    assert len(show) == 2 and len(keys) == 1, "two windows shown with other times: one path"
    key = keys.pop()
    assert key is not None and key.startswith("WINDOW_SHOW ") and "fade=n" in key


def test_a_sessions_first_uses_are_dumped_after_the_change_or_its_end_never_past_the_session() -> None:
    steps = [
        _step("MUS_PLAY", 0, 0),
        _step("WINDOW_SHOW", 1000, 101_000),
        _step("WINDOW_SHOW", 400_000, 500_000, nth=1),
        _step("MSG", 600_000, 900_000),
        SimpleNamespace(unit="callee", index=0, op="WAIT", us=950_000, us_end=980_000),
    ]
    got = gp.firsts(steps, UNITS, lambda n: n[:4], 1_000_000)
    show = gp.path_key(_op("WINDOW_SHOW"))
    msg = gp.path_key(_op("MSG"))
    assert show is not None and msg is not None
    assert got[(ROOT[:4], gp.ENTRY)] == gp.AFTER_US, "the unit's first frame: its first step's"
    assert got[(ROOT[:4], show)] == 1000 + gp.AFTER_US, "the first window, not the second"
    at_end = gp.draws_at_end("MSG")
    assert got[(ROOT[:4], msg)] == min((900_000 if at_end else 600_000) + gp.AFTER_US, 1_000_000 - VBLANK_US)
    assert got[("call", gp.ENTRY)] == 1_000_000 - VBLANK_US, "clipped to the session's last frame"


def test_the_cover_takes_each_path_once_and_prefers_paths_per_second() -> None:
    sessions = {1: {"a": 10_000_000, "b": 20_000_000}, 2: {"b": 1_000_000}, 3: {"c": 3_600_000_000, "a": 5}}
    chosen = gp.cover(sessions)
    assert [(k, sorted(new)) for k, new in chosen] == [(2, ["b"]), (1, ["a"]), (3, ["c"])]


def test_the_ge_runs_plan_is_the_state_the_answers_the_frames_the_lead_and_the_dumps() -> None:
    text = gp.plan_text(11, "var 5 1\nanswer 0\nframes 99999\n", [(3_000_000, 7), (1_000_000, 2)])
    assert text.splitlines() == [
        "root 11",
        "var 5 1",
        "answer 0",
        f"frames {4_000_000 // VBLANK_US}",
        f"ge_lead {gp.LEAD_US}",
        "dump 1000000 2",
        "dump 3000000 7",
    ]


def _dumps(path: Path, pixels: np.ndarray) -> None:
    head = bytearray(gp.DUMP_HEAD)
    head[:4] = b"USDP"
    struct.pack_into("<II", head, 4, 3, 0)
    struct.pack_into("<I", head, 20, pixels.size)
    struct.pack_into("<I", head, 96, gp.STALE | 1)
    bare = bytearray(gp.DUMP_HEAD)
    bare[:4] = b"USDP"
    struct.pack_into("<I", bare, 4, 4)
    path.write_bytes(bytes(head) + pixels.tobytes() + bytes(bare))


def test_dumps_read_back_and_a_drawn_one_is_written_as_its_colour(tmp_path: Path) -> None:
    w, h = gp.SCREEN
    rgba = np.zeros((h, w, 4), np.uint8)
    rgba[..., 0] = np.arange(w, dtype=np.uint8)[None, :]
    rgba[..., 1] = np.arange(h, dtype=np.uint8)[:, None]
    rgba[..., 2] = 77
    rgba[..., 3] = 5  # the alpha byte the GE left: not the picture
    _dumps(tmp_path / "dumps.bin", rgba)
    recs = list(gp.records(tmp_path / "dumps.bin"))
    assert [(r.id, r.drawn, r.change & gp.STALE) for r in recs] == [(3, True, gp.STALE), (4, False, 0)]
    gp.png(tmp_path / "3.png", tmp_path / "dumps.bin", recs[0])
    assert (tpix.read_png(tmp_path / "3.png") == rgba[..., :3]).all()


R = [gp.Record(1, True, 0, 0), gp.Record(2, True, gp.STALE, 0), gp.Record(3, False, 0, 0)]
RES = {"done": "1", "error": "US_OK", "plan": "pass", "frames": "600", "frames_out": "1"}
END = {"divergence": {"timeline": "MSG", "runtime": "(end)", "site": "u:0x10"}, "time": {}, "last_site": "u:0x10"}


def test_a_ge_run_that_drew_its_dumps_and_stopped_at_its_frames_has_no_finding() -> None:
    v = gp.verdict(7, [1, 2], R, RES, END, 0, False)
    assert v["ok"] and v["ends"] == {} and v["drawn"] == [1, 2] and v["stale"] == [2], v


def test_a_ge_runs_findings_are_its_end_its_dumps_not_drawn_and_its_trace() -> None:
    assert gp.verdict(7, [1, 2], R, {}, {}, 0, True)["ends"] == {"timeout": "-"}
    v = gp.verdict(7, [1, 3], R, RES, END, 0, False)
    assert not v["ok"] and v["missed"] == [3], "a dump the GE did not draw: not covered"
    v = gp.verdict(7, [1], R, {**RES, "frames_out": "0"}, END, 0, False)
    assert set(v["ends"]) == {"divergence MSG -> (end)"}, "ended before its frames: the trace diverges"
    t = {**END, "time": {"MSG start": {"first": [{"site": "u:0x20"}]}}}
    assert gp.verdict(7, [1], R, RES, t, 0, False)["ends"] == {"time MSG start": "u:0x20"}
    assert set(gp.verdict(7, [1], R, {**RES, "error": "US_E_GPU_LIST"}, END, 0, False)["ends"]) == {
        "error US_E_GPU_LIST"
    }


def test_the_runs_fold_into_paths_covered_and_findings() -> None:
    paths = [["u", gp.ENTRY], ["u", "BG_SET x=n"], ["v", gp.ENTRY], ["v", "BLUR y=0"]]
    a = gp.verdict(1, [0, 1], [gp.Record(0, True, 0, 0), gp.Record(1, True, 0, 0)], RES, END, 0, False)
    b = gp.verdict(2, [2, 3], [gp.Record(2, True, 0, 0)], RES, END, 0, True)
    doc = gp.summary([a, b], paths, 2)
    assert (doc["paths"], doc["paths_covered"], doc["render_paths"], doc["render_paths_covered"]) == (4, 3, 2, 1)
    assert (doc["unit_first_frames"], doc["unit_first_frames_covered"]) == (2, 2)
    assert doc["missing_first"] == [["v", "BLUR y=0"]] and doc["findings"]["timeout"]["sessions"] == 1


def test_a_scale_and_a_level_are_paths_by_the_way_the_ge_draws_them() -> None:
    from utsusemi.gen import ops as g

    scale = g.Operand("scale", "plain", False, type="scale")
    level = g.Operand("opacity", "range", False, lo=0, hi=256, type="level")
    assert [gp._part(scale, v) for v in (0x8000, 0x10000, 0x18000)] == ["lt1", "1", "gt1"]
    assert [gp._part(level, v) for v in (0, 128, 256)] == ["0", "part", "full"]


def test_a_batched_commits_path_is_the_commit_the_step_names() -> None:
    """A commit with its staged camera is one body item (ir.Batch) whose ops step at its index: the commit's step has
    the commit's path (a seed: reading only plain ops drops every batched commit)."""
    commits = [
        it for u, _ in hr.scene_scene().units for it in u.body if isinstance(it, ir.Op) and it.name in ir.COMMITS
    ]
    assert commits, "the scenario commits"
    batch = ir.Batch(commits[0])
    units = {"u": SimpleNamespace(body=(batch,))}
    steps = [SimpleNamespace(unit="u", index=0, op=o.name, us=0, us_end=0) for o in batch.ops()]
    got = gp.firsts(steps, units, lambda n: n, 10_000_000)
    key = gp.path_key(batch.commit)
    assert key is not None and ("u", key) in got
