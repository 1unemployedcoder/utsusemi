# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only (the scenario units of utsusemi.cli.hostrun, numbers).
"""tools/wholegame.py: pass 9's sessions recorded as it runs them, each replayed with its answers, the host run's plan
(test_play.c `hostrun ... plan`: the entry state, the answers, the frames), and a host run's output compared with its
steps as it streams (the own time differences, the divergence, captures, pages, stalls, clip misses, the end), and the
skip check (`slicekit.skip`: each skip key's host run against its auto run, T-SKIP-EQ)."""

from __future__ import annotations

import os
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from utsusemi.cli import hostrun as hr
from utsusemi.common import runner
from utsusemi.gen import ops as g
from utsusemi.ir import model as ir
from utsusemi.ir.timeline import Timeline

from slicekit import ppsspp as pp
from slicekit import skip, synth, whole

ROOT = Path(__file__).resolve().parents[2]
U = "00000000000000aa"  # a unit's hash in the outputs
UNITS = {0: U}


# ---- pass 9's sessions -------------------------------------------------------------------------------------------


def _points(unit: str, n: int) -> list[Any]:
    return [SimpleNamespace(unit=unit, index=i, us=1000 * i) for i in range(n)]


class FakePreload:
    """`cli.preload`'s two functions as the recorder meets them: `_plan` runs sessions and keeps some."""

    def __init__(self, keep: tuple[int, ...]) -> None:
        self.keep = keep

    def _session(self, units: Any, run: Any, name: str, chooser: Any, saved: Any = None) -> list[Any]:
        chooser(name, None, [0, 1])
        chooser(name, None, [3, 4])
        return _points(name, 3 + len(saved or {}))

    def _plan(self) -> tuple[None, list[list[Any]], None, None]:
        runs = [
            self._session(None, None, "a", lambda u, o, offered: offered[0]),
            self._session(None, None, "b", lambda u, o, offered: offered[-1]),
            self._session(None, None, "b", lambda u, o, offered: offered[0], {(4, 2): 7}),
            self._session(None, None, "a", lambda u, o, offered: offered[-1], {(2, 1): 1, (3, 0): 5}),
        ]
        return None, [runs[k] for k in self.keep], None, None


def test_the_recorder_takes_each_session_and_marks_those_the_plan_kept() -> None:
    m = FakePreload(keep=(0, 1, 3))
    plain = m._session
    with whole.Recorder(m) as rec:
        m._plan()
    assert m._session == plain, "the module's function is put back"
    got = [(s.root, s.saved, s.taken, s.kept, s.remainder) for s in rec.sessions]
    assert got == [
        ("a", (), (0, 3), True, False),
        ("b", (), (1, 4), True, False),
        ("b", (((4, 2), 7),), (0, 3), False, True),
        ("a", (((2, 1), 1), ((3, 0), 5)), (1, 4), True, True),
    ]


def test_a_plan_run_again_replaces_the_sessions_of_the_one_before() -> None:
    m = FakePreload(keep=(0,))
    with whole.Recorder(m) as rec:
        m._plan()
        m.keep = (1, 2)
        m._plan()
    assert [s.kept for s in rec.sessions] == [False, True, True, False]


def test_a_kept_session_not_found_among_those_run_fails() -> None:
    s = whole.Session("a", (), (), False, False)
    with pytest.raises(RuntimeError, match="kept 1 sessions, 0 of them found"):
        whole.match([(s, ("a", 2, "a", 0, 0, "a", 1, 1000))], [("", 3, "a", 0, 0, "a", 2, 2000)])


def test_sessions_are_run_once_per_root_state_and_answers() -> None:
    a = whole.Session("a", (), (0,), False, True)
    b = whole.Session("a", (), (0,), True, True)
    c = whole.Session("a", (), (1,), False, True)
    assert whole.unique([a, b, c]) == [whole.Session("a", (), (0,), True, True), c]


def _op(src: int) -> Any:
    return SimpleNamespace(src=src)  # the chooser reads a choice op's site only


def test_the_answers_are_replayed_while_offered_then_the_cycling_choosers() -> None:
    choose, used = whole.replaying((1, 7))
    assert choose("u", _op(4), [0, 1]) == 1
    assert choose("u", _op(8), [0, 1, 2]) == 0, "7 is not offered: the cycling chooser's first"
    assert choose("u", _op(8), [0, 1, 2]) == 1, "past the answers: its second visit, the second"
    assert used == [1, 0, 1]


def test_the_plan_holds_the_state_as_var_words_the_answers_and_the_frames() -> None:
    s = whole.Session("a", (((int(g.ValKind.GFLAG), 5), 1), ((int(g.ValKind.LWORK), 3), -2)), (), False, True)
    text = whole.plan_text(s, [1, -1], 16_680 * 400)
    assert text.splitlines() == [
        f"var {2 << 28 | 5} 1",
        f"var {3 << 28 | 3} -2",
        "answer 1",
        "answer -1",
        f"frames {400 * 5 // 4 + whole.FRAMES_SLACK}",
    ]


# ---- a host run against its steps --------------------------------------------------------------------------------

STEPS = [
    (U, 0x10, "MSG", 0, 1000),
    (U, None, "RAND", 1000, 1000),
    (U, 0x20, "WAIT", 1000, 3000),
    (U, 0x30, "MSG", 3000, 5000),
    (U, 0x40, "SE_PLAY", 5000, 5000),
]


def _compare(lines: list[str], steps: list[tuple[str, int | None, str, int, int]] = STEPS) -> dict[str, Any]:
    c = whole.Compare(7, iter(steps), UNITS)
    for line in lines:
        c.line(line)
    return c.result(0)


def _ops(times: list[tuple[str, int, int]]) -> list[str]:
    return [f"op 0 {4 * k} {n} {s} {e}" for k, (n, s, e) in enumerate(times)]


def test_an_equal_run_compares_equal_and_vm_ops_are_stepped_over() -> None:
    lines = _ops([("MSG", 0, 1000), ("RAND", 1000, 1000), ("WAIT", 1000, 3000), ("MSG", 3000, 5000)])
    lines += _ops([("SE_PLAY", 5000, 5000)])[0:1]
    r = _compare([*lines, "counters 0 0", "hostrun: US_OK"])
    assert r["equal"] and r["paired"] == 4 and r["divergence"] is None and r["time"] == {}


def test_an_ops_own_length_off_is_counted_once_and_the_shift_it_carries_is_not() -> None:
    lines = _ops([("MSG", 0, 1000), ("WAIT", 1000, 3500), ("MSG", 3500, 5500), ("SE_PLAY", 5500, 5500)])
    r = _compare([*lines, "hostrun: US_OK"])
    assert not r["equal"] and r["ops_differing"] == 3
    assert set(r["time"]) == {"WAIT length"}, "the later ops only carry the WAIT's shift"
    t = r["time"]["WAIT length"]
    assert (t["occurrences"], t["worst"], t["first"][0]["site"]) == (1, 500, f"{U}:0x20")


def test_an_ops_own_start_off_is_its_own_class() -> None:
    lines = _ops([("MSG", 0, 1000), ("WAIT", 1000, 3000), ("MSG", 3016, 5016), ("SE_PLAY", 5016, 5016)])
    r = _compare([*lines, "hostrun: US_OK"])
    assert set(r["time"]) == {"MSG start"} and r["time"]["MSG start"]["first"][0]["value"] == 16


def test_a_name_off_ends_the_pairing_with_the_randoms_before_it() -> None:
    lines = _ops([("MSG", 0, 1000), ("WAIT", 1000, 3000), ("SE_PLAY", 3000, 3000)])
    r = _compare([*lines, "hostrun: US_OK"])
    assert r["divergence"] == {
        "index": 2,
        "runtime": "SE_PLAY",
        "timeline": "MSG",
        "site": f"{U}:0x30",
        "rand_before": 1,
        "clock_before": 0,
    }


def test_a_run_that_ends_early_and_its_error_are_reported() -> None:
    r = _compare([*_ops([("MSG", 0, 1000)]), "hostrun: US_E_VM_STACK"])
    assert r["divergence"]["runtime"] == "(end)" and r["end"] == "US_E_VM_STACK" and not r["equal"]
    doc = whole.summary([r], {7: {}})
    assert doc["ends"]["US_E_VM_STACK"]["first"][0]["site"] == f"{U}:0x10"


def test_captures_pages_stalls_and_misses_are_counted_with_their_sites() -> None:
    big = whole.CAPTURE_BYTES
    lines = [
        *_ops([("MSG", 0, 1000)]),
        "capture 1 100 200 300 US_OK",
        f"capture 0 {big} 1 0 US_E_SAVE_FULL",
        "page 0 3 0 40 2 3 0 0",
        "page 0 4 0 40 0 0 1 2",
        "stall 0 0 MSG block",
        "stall 0 99 MSG head",
        "miss 0 0 VOICE_PLAY",
        "counted 0 0 MSG",
        "hostrun: US_OK",
    ]
    r = _compare(lines)
    c = r["captures"]
    assert (c["taken"], c["over"], c["largest"], c["refused"]) == (2, 1, big + 1, {"US_E_SAVE_FULL": 1})
    assert c["over_sites"] == [f"{U}:0x10"]
    p = r["pages"]
    assert (p["outside"], p["outside_px"], p["plates_outside"], p["plate_px"]) == (1, 3, 1, 2)
    assert r["stalls"]["MSG block"]["first"][0]["site"] == f"{U}:0x10", "the stall's op paired: its site"
    assert r["stalls"]["MSG head"]["first"][0]["site"] == f"{U}:w99", "an op not paired: its word"
    assert r["clip_misses"]["VOICE_PLAY"]["occurrences"] == 1
    assert r["counted_stalls"]["MSG"]["first"][0]["site"] == f"{U}:0x10"


def test_the_pools_peak_is_the_most_blocks_any_session_held() -> None:
    """The pool's most blocks held at once (`pool <held> <blocks>` as it grows: what pass 9's working set bounds,
    INV-MEM-3), per session and over every session (brief 354's game-wide pool peak)."""
    a = _compare([*_ops([("MSG", 0, 1000)]), "pool 12 469", "pool 40 469", "hostrun: US_OK"])
    b = {**_compare([*_ops([("MSG", 0, 1000)]), "pool 31 469", "hostrun: US_OK"]), "k": 8}
    assert (a["pool_peak"], b["pool_peak"]) == ([40, 469], [31, 469]), "the session's pool peak is not reported"
    assert whole.summary([a, b], {7: {}, 8: {}})["pool_peak"] == {"blocks": 40, "of": 469, "session": 7}


def test_the_summary_folds_classes_over_sessions_by_distinct_sites() -> None:
    lines = _ops([("MSG", 0, 1000), ("WAIT", 1000, 3500), ("MSG", 3500, 5500), ("SE_PLAY", 5500, 5500)])
    a = _compare([*lines, "hostrun: US_OK"])
    b = {**a, "k": 8}
    doc = whole.summary([a, b], {7: {}, 8: {}})
    t = doc["time"]["WAIT length"]
    assert (t["occurrences"], t["sites"]) == (2, 1)
    assert doc["run"] == 2 and doc["equal"] == 0


# ---- the planned host run (test_play.c `hostrun ... plan`) on a synthetic package --------------------------------


@pytest.fixture
def short_dir() -> Iterator[Path]:
    """A folder whose files' paths fit the runtime's path limit (io.h US_IO_PATH_BYTES)."""
    with tempfile.TemporaryDirectory(prefix="us-") as d:
        yield Path(d)


@pytest.fixture(scope="module")
def test_play(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("engine-check")
    cmd = [
        str(runner.resolve("gmake")),
        "-s",
        f"-j{os.cpu_count() or 1}",  # the engine's sources side by side
        "-f",
        str(ROOT / "tools" / "engine-check.mk"),
        f"OUT={out}",
        f"{out}/host/test_play",
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return out / "host" / "test_play"


def _package(scene: hr.Scene, folder: Path) -> int:
    return synth.package(scene, folder)


def _run(
    test_play: Path, folder: Path, root: int, plan: str | None, pump: int = 1
) -> tuple[list[tuple[str, int, int]], list[str]]:
    args = [str(test_play), "hostrun", str(folder), str(root), "auto", str(pump)]
    if plan is not None:
        (folder / "plan.txt").write_text(plan, encoding="utf-8")
        args += ["plan", str(folder / "plan.txt")]
    r = subprocess.run(args, capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stdout[-3000:]
    lines = [x.split() for x in r.stdout.splitlines()]
    ops = [(x[3], int(x[4]), int(x[5])) for x in lines if x[0] == "op" and x[3] not in hr.VM_OPS]
    return ops, [" ".join(x) for x in lines if x[0] in ("state", "answers", "answer", "counters")]


def _timeline(scene: hr.Scene, chooser: Any, saved: dict[tuple[int, int], int]) -> list[tuple[str, int, int]]:
    units = {u.name: u for u, _ in scene.units}
    tl = Timeline(units, hr.pacing(scene), scene.menus, seen=hr.seen_reads(scene))
    run = tl.run(scene.units[0][0].name, chooser, saved=saved)
    return [(st.op, st.us, st.us_end) for st in run if st.op not in hr.VM_OPS]


def test_a_plan_answering_the_oracles_answers_runs_the_oracles_trace(test_play: Path, short_dir: Path) -> None:
    """The answers through the choice_take hook come at the oracle's vblank: the same trace as no plan."""
    root = _package(hr.audio_scene(), short_dir)
    plain, _ = _run(test_play, short_dir, root, None)
    planned, notes = _run(test_play, short_dir, root, "answer 0\nanswer -1\n")
    assert planned == plain
    assert "answers 2 2" in notes


def test_a_plan_gives_the_state_and_the_answers_and_the_timeline_agrees(test_play: Path, short_dir: Path) -> None:
    """The entry state set as the session starts (the menu's second button enabled by its flag, a work word the
    session never stores) and the answers taken (the choice's second option, the menu's back): the trace is the
    timeline's with the same state and answers, and the session ends holding them."""
    scene = hr.audio_scene()
    root = _package(scene, short_dir)
    state = {(int(g.ValKind.GFLAG), 2): 1, (int(g.ValKind.LWORK), 5): 9}
    choose, used = whole.replaying((1, -1))
    want = _timeline(scene, choose, state)
    assert used == [1, -1]
    s = whole.Session("audio", tuple(sorted(state.items())), (1, -1), True, True)
    got, notes = _run(test_play, short_dir, root, whole.plan_text(s, used, want[-1][2]))
    assert got == want
    assert any(n.startswith("state end") and {"w1=1", "w2=-1", "w5=9"} <= set(n.split()) for n in notes), notes
    _, plain = _run(test_play, short_dir, root, None)
    assert not any("w1=1" in n.split() for n in plain), "without the plan the choice takes its first option"


def test_past_its_answers_a_plan_takes_the_oracles(test_play: Path, short_dir: Path) -> None:
    root = _package(hr.audio_scene(), short_dir)
    plain, _ = _run(test_play, short_dir, root, None)
    got, notes = _run(test_play, short_dir, root, "frames 0\n")
    assert got == plain
    assert notes.count("answer none") == 2 and "answers 2 0" in notes


# ---- the PPSSPP run against the host run (slicekit.ppsspp) -------------------------------------------------------

HOST = [
    "op 0 0 MSG 0 1000",
    "capture 1 100 200 300 US_OK",
    "cap 0badf00d 100 200 300",
    "text 1 0 9 0 0",
    "op 0 4 RAND 1000 1000",
    "cap 0badf00d 100 200 300",
    "text 1 0 9 0 0",
    "op 0 8 WAIT 1000 3000",
    "op 0 12 MSG 3000 5000",
    "capture 1 100 200 300 US_OK",
    "cap 12345678 100 200 300",
    "text 1 1 9 0 0",
    "op 0 16 SE_PLAY 5000 5000",
]


def _site(u: int, w: int) -> str:
    return f"{UNITS.get(u, '?')}:w{w}"


def _vs(emu: list[str], host: list[str] = HOST) -> dict[str, Any]:
    return pp.compare(7, iter(host), iter(emu), _site)


def test_equal_traces_pair_to_their_ends_with_every_crc_equal() -> None:
    noise = ["page 0 3 0 40 0 0 0 0", "state choice w1=1", "counters 0 0", "hostrun: US_OK"]
    r = _vs(HOST, [*HOST[:4], *noise, *HOST[4:]])
    assert (r["paired"], r["divergence"], r["classes"]) == (5, None, {}), "lines no run compares are skipped"
    assert (r["caps"], r["caps_equal"]) == (3, 3)


def test_a_seeded_crc_difference_is_its_ops_class_with_its_site() -> None:
    emu = [*HOST[:10], "cap 12345679 100 200 300", *HOST[11:]]
    r = _vs(emu)
    assert set(r["classes"]) == {"cap MSG"} and r["divergence"] is None
    assert r["classes"]["cap MSG"]["first"][0]["site"] == f"{U}:w12"
    assert (r["caps"], r["caps_equal"]) == (3, 2)


def test_a_missing_capture_and_a_text_off_are_their_ops_classes() -> None:
    emu = [HOST[0], *HOST[2:7], "op 0 8 WAIT 1000 3000", *HOST[8:11], "text 1 2 9 0 0", HOST[12]]
    assert set(_vs(emu)["classes"]) == {"capture MSG", "text MSG"}


def test_an_ops_own_length_off_is_counted_once_and_its_carried_shift_is_not() -> None:
    emu = [*HOST[:7], "op 0 8 WAIT 1000 3500", "op 0 12 MSG 3500 5500", *HOST[9:12], "op 0 16 SE_PLAY 5500 5500"]
    r = _vs(emu)
    assert set(r["classes"]) == {"WAIT length"} and r["classes"]["WAIT length"]["worst"] == 500


def test_a_name_off_ends_the_pairing_at_its_site() -> None:
    emu = [*HOST[:7], "op 0 8 SE_PLAY 1000 1000", *HOST[8:]]
    r = _vs(emu)
    assert r["divergence"] == {"index": 2, "host": "WAIT", "emu": "SE_PLAY", "site": f"{U}:w8"} and r["paired"] == 2


def test_a_trace_that_ends_early_diverges_at_the_last_ops_site() -> None:
    r = _vs(HOST[:8])
    assert r["divergence"] == {"index": 3, "host": "MSG", "emu": "(end)", "site": f"{U}:w8"}


def _host_result(end: str = "US_OK", counters: list[int] | None = None) -> dict[str, Any]:
    return {"end": end, "counters": counters or [0, 0], "answers": [2, 2]}


RES = {"done": "1", "error": "US_OK", "plan": "pass", "stalls": "0", "clip_misses": "0", "underruns": "0",
       "answers_taken": "2", "frames_out": "0", "frames": "900"}  # fmt: skip


def test_an_equal_run_that_ends_as_the_host_runs_is_equal() -> None:
    v = pp.verdict(7, _vs(HOST), RES, _host_result(), 0, False)
    assert v["equal"] and v["ends"] == {} and v["frames"] == 900


def test_the_emulators_end_and_counters_are_findings_against_the_host_runs() -> None:
    cmp = _vs(HOST)
    assert set(pp.verdict(7, cmp, {}, _host_result(), 0, True)["ends"]) == {"timeout"}
    assert set(pp.verdict(7, cmp, {}, _host_result(), 0, False)["ends"]) == {"crash (exit 0)"}
    got = pp.verdict(
        7, cmp, {**RES, "error": "US_E_PACK_ASSET", "panic": "x.c:1 US_E_ASSERT"}, _host_result(), 0, False
    )
    assert set(got["ends"]) == {"error US_E_PACK_ASSET", "panic x.c:1 US_E_ASSERT"} and not got["equal"]
    got = pp.verdict(7, cmp, {**RES, "stalls": "3", "underruns": "1"}, _host_result(counters=[1, 0]), 0, False)
    assert got["ends"]["stalls"]["worst"] == 2 and got["ends"]["underruns"]["first"][0]["site"] == f"{U}:w16"
    assert set(pp.verdict(7, cmp, {**RES, "frames_out": "1"}, _host_result(), 0, False)["ends"]) == {"frames run out"}
    assert pp.verdict(7, cmp, {**RES, "frames_out": "1"}, _host_result("US_E_WATCHDOG"), 0, False)["equal"]


def test_the_summary_folds_the_sessions_crcs_and_classes() -> None:
    a = pp.verdict(7, _vs(HOST), RES, _host_result(), 0, False)
    b = pp.verdict(8, _vs([*HOST[:10], "cap 0 100 200 300", *HOST[11:]]), RES, _host_result(), 0, False)
    doc = pp.summary([a, b], 9)
    assert (doc["sessions"], doc["run"], doc["equal"], doc["frames"]) == (9, 2, 1, 1800)
    assert (doc["caps_compared"], doc["caps_equal"], doc["caps_equal_share"]) == (6, 5, round(5 / 6, 6))
    assert doc["classes"]["cap MSG"]["occurrences"] == 1


def test_the_emulators_plan_is_the_root_then_the_host_runs_plan() -> None:
    assert pp.plan_text(11, "var 5 1\nanswer 0\nframes 9\n") == "root 11\nvar 5 1\nanswer 0\nframes 9\n"
    assert pp.plan_text(11, "frames 9\n", "first") == "root 11\nframes 9\nmode first\n"  # the skip check's key
    assert pp.timeout_s("frames 9\n") == pp.TIMEOUT_MIN_S
    assert pp.timeout_s(f"answer 1\nframes {pp.FRAMES_PER_S_FLOOR * 1000}\n") == 1000


def test_the_chapters_units_are_found_in_the_sessions_that_enter_them() -> None:
    """The fan translation's chapter by its units' hashes: the sessions that enter each (rooted there or called in),
    its ops paired, the runs' verdicts and ends, its pages outside their areas."""
    k = "00000000000000bb"
    units = {0: U, 1: k}
    pages = {"outside_list": [f"{k}:3", f"{U}:1"], "plate_list": []}
    rows = [
        {"root": U, "host": {"equal": True, "end": "US_OK", "pages": pages}, "emu": {"equal": True,
         "paired_by_unit": {"0": 5, "1": 7}}},
        {"root": k, "host": {"equal": True, "end": "US_OK", "pages": pages}, "emu": {"equal": False,
         "paired_by_unit": {"1": 2}}},
        {"root": U, "host": {"equal": False, "end": "US_E_VM_STACK", "pages": pages}, "emu": {"equal": True,
         "paired_by_unit": {"0": 4}}},
    ]  # fmt: skip
    got = pp.chapter(rows, units, [k])[k]
    assert (got["sessions"], got["rooted"], got["ops_paired"], got["host_equal"], got["emu_equal"]) == (2, 1, 9, 2, 1)
    assert got["host_ends"] == ["US_OK"] and got["pages_outside"] == [f"{k}:3"] and got["plates_outside"] == []


def test_a_host_session_past_its_bound_is_killed_and_ends_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Finding 4's seed: a host test program that never ends (here its child sleeps, holding its output) is killed
    with its child at its plan's bound and its session's end is TIMEOUT, a finding; the run goes on."""
    import time

    import wholegame

    stub = tmp_path / "test_play"
    stub.write_text("#!/bin/sh\nsleep 60\n", encoding="utf-8")
    stub.chmod(0o755)
    (tmp_path / "plan.txt").write_text("frames 0\n", encoding="utf-8")
    (tmp_path / "steps.txt").write_text("0000000000000000 0 WAIT 0 1000\n", encoding="utf-8")
    monkeypatch.setattr(pp, "TIMEOUT_MIN_S", 1)
    plan, steps = str(tmp_path / "plan.txt"), str(tmp_path / "steps.txt")
    job: wholegame.Job = (3, str(stub), str(tmp_path), 0, plan, steps, {}, wholegame.AUTO)
    t0 = time.monotonic()
    row = wholegame.run_one(job)
    assert time.monotonic() - t0 < 10
    assert row["end"] == "TIMEOUT" and not row["equal"]
    assert set(whole.summary([row], {3: {"k": 3}})["ends"]) == {"TIMEOUT"}


# ---- the skip check (slicekit.skip) ------------------------------------------------------------------------------


def test_a_skip_runs_panic_end_and_states_are_its_findings() -> None:
    """A skip run's findings against its auto run (seeded): a panic and the end it leaves, a state that differs at a
    choice or at the end, states that differ in number, no auto run to compare with."""
    auto = {"k": 3, "states": ["a", "b"]}
    run = {"k": 3, "panic": "", "end": "US_OK", "states": ["a", "b"]}
    assert skip.verdict(run, auto) == {"k": 3, "ok": True, "findings": [], "states": 2}
    panicked = {**run, "panic": "play_clock.c:333 US_E_ASSERT", "end": "", "states": ["a"]}
    assert skip.verdict(panicked, auto)["findings"] == [
        "panic play_clock.c:333 US_E_ASSERT",
        "end (none)",
        "states 1 of 2",
    ]
    assert skip.verdict({**run, "states": ["x", "b"]}, auto)["findings"] == ["state differs at a choice"]
    assert skip.verdict({**run, "states": ["a", "x"]}, auto)["findings"] == ["state differs at the end"]
    assert skip.verdict({**run, "end": "US_E_WATCHDOG"}, auto)["findings"] == ["end US_E_WATCHDOG"]
    assert skip.verdict(run, None)["findings"] == ["no auto run"]


def test_the_skip_summary_folds_findings_by_class_with_the_last_ops_site() -> None:
    caps = {"taken": 2, "refused": {"US_E_SAVE_FAILED": 1}}
    base = {"runtime_ops": 10, "captures": caps, "last_op": f"{U}:w4"}
    rows = [
        {**base, "k": 0, "skip": {"ok": True, "findings": [], "states": 2}},
        {**base, "k": 1, "skip": {"ok": False, "findings": ["panic play_clock.c:333 US_E_ASSERT"], "states": 0}},
    ]
    doc = skip.summary(rows, 5)
    assert (doc["sessions"], doc["run"], doc["ok"], doc["ops"], doc["states"]) == (5, 2, 1, 20, 2)
    assert doc["findings"]["panic play_clock.c:333 US_E_ASSERT"]["first"] == [
        {"session": 1, "site": f"{U}:w4", "value": 0}
    ]
    assert doc["captures"] == {"taken": 4, "refused": {"US_E_SAVE_FAILED": 2}}


def _result(test_play: Path, folder: Path, root: int, mode: str, plan: str) -> tuple[dict[str, Any], int]:
    """A planned host run in `mode` read as the whole game's runs read it (`whole.Compare` over no steps), and the
    virtual end of its last op."""
    (folder / "plan.txt").write_text(plan, encoding="utf-8")
    args = [str(test_play), "hostrun", str(folder), str(root), mode, "1", "plan", str(folder / "plan.txt")]
    r = subprocess.run(args, capture_output=True, text=True, check=False)
    cmp = whole.Compare(0, iter(()), UNITS)
    for line in r.stdout.splitlines():
        cmp.line(line)
    ends = [int(x.split()[5]) for x in r.stdout.splitlines() if x.startswith("op ")]
    return cmp.result(r.returncode), ends[-1]


@pytest.mark.parametrize("mode", skip.MODES)
def test_each_skip_key_reaches_the_auto_runs_states_sooner(test_play: Path, short_dir: Path, mode: str) -> None:
    """T-SKIP-EQ through the skip check (INV-SCR-2): the synthetic session entered with its state and given its
    answers (the choice's second option, the menu's back) runs with each skip key to the states of its auto run, at
    the choice and at the end, and ends sooner: the key skipped its waits."""
    root = _package(hr.audio_scene(), short_dir)
    state = (((int(g.ValKind.GFLAG), 2), 1), ((int(g.ValKind.LWORK), 5), 9))
    plan = whole.plan_text(whole.Session("audio", state, (1, -1), True, True), [1, -1], 10**9)
    auto, auto_end = _result(test_play, short_dir, root, "auto", plan)
    got, end = _result(test_play, short_dir, root, mode, plan)
    v = skip.verdict(got, auto)
    assert v["ok"] and v["states"] == len(auto["states"]) >= 2, (mode, v)
    assert end < auto_end, f"{mode}: the skip run ends at {end} us, the auto run at {auto_end} us"


def _latch_scene() -> hr.Scene:
    """Skip stopped by MODE's pulse right before a CALL whose block, read ahead, arrives in time when the loader reads
    every frame and late when it reads every ninth; the callee takes the player's control around a wait (the opening's
    shape: the device's crash of 2026-12-12)."""
    s = hr.Scene([])
    a = hr.Body()
    a("PRELOAD", asset=ir.AssetRef(ir.unit_block("callee")), deadline=0, flags=0)
    a("WAIT", time=100, flags=0)
    a("MODE", mode=int(g.Mode.STOP_SKIP), value=1, hold=0)
    a("CALL", unit=ir.UnitRef("callee"))
    a("WAIT", time=300, flags=0)
    a("END")
    c = hr.Body()
    c.src = 0x600
    c("MODE", mode=int(g.Mode.PLAYER_CONTROL), value=0, hold=0)
    c("WAIT", time=500, flags=0)
    c("MODE", mode=int(g.Mode.PLAYER_CONTROL), value=1, hold=0)
    c("WAIT", time=400, flags=0)
    c("RET")
    s.units.extend([(a.unit("latch"), hr.pages()), (c.unit("callee"), ())])
    return s


@pytest.mark.parametrize("mode", skip.MODES)
def test_a_skip_keys_trace_holds_through_residency_stalls(test_play: Path, short_dir: Path, mode: str) -> None:
    """The skip key follows the session's vblanks, not its frames (us_test_skip.h): with the loader reading only every
    ninth frame, so that blocks and pictures arrive late and frames are held, the run with the key is the run without
    those stalls, op for op (T-STALL, INV-SCR-9; the EBOOT's loader is not the host's). Seeded by the latch scene: a key
    released and pressed again within held frames would skip the callee's wait in the slow loader's run alone."""
    for scene in (hr.audio_scene(), hr.frees_scene(), _latch_scene()):
        root = _package(scene, short_dir)
        args = [str(test_play), "hostrun", str(short_dir), str(root), mode]
        runs = [subprocess.run([*args, pump], capture_output=True, text=True, check=False) for pump in ("1", "9")]
        ops = [[x for x in r.stdout.splitlines() if x.startswith("op ")] for r in runs]
        assert all(r.returncode == 0 for r in runs) and ops[0] == ops[1], mode


def test_the_emulators_residency_counters_are_not_compared_in_skip_mode() -> None:
    """In skip mode reading falls behind the loader by design (resources.md section 6): the EBOOT's stalls and clip
    misses follow its own loader, its other ends are compared as in auto mode."""
    res = {**RES, "stalls": "3", "clip_misses": "2", "underruns": "1"}
    assert set(pp.verdict(7, _vs(HOST), res, _host_result(), 0, False)["ends"]) == {
        "stalls",
        "clip misses",
        "underruns",
    }
    assert set(pp.verdict(7, _vs(HOST), res, _host_result(), 0, False, residency=False)["ends"]) == {"underruns"}
