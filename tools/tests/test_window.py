# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""tools/window.py's session windows on synthetic sessions and channel folders (slicekit.window, slicekit.windowcheck):
the selection takes the costliest sites first, each in the session that reaches it soonest, a run already chosen
when that costs less, the risk classes after them, never a site past its session's first MENU or RAND, and stops at
the minutes; a frame's classes from its stack; the direct session's pad script in the build's own format; two runs
compared op for op and dump for dump (each difference a seed); the frames put to the sites the model draws at, a row's
GE time its predecessor's frame's, and the verdicts against the model's price (each class a seed)."""

from __future__ import annotations

import json
import re
import threading
import time
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from utsusemi.gen import params as gp

from slicekit import hw
from slicekit import window as wn
from slicekit import windowcheck as wc
from slicekit.expect import hashed

ROOT = Path(__file__).resolve().parents[2]
B = wn.BIT


def session(k: int, sites: list[list[Any]], menu: int | None = None, rand: int | None = None) -> dict[str, Any]:
    return {"k": k, "root": f"{k:016x}", "vars": [], "end_us": 10**10, "menu_us": menu, "rand_us": rand,
            "steps": 1, "error": "", "sites": sites}  # fmt: skip


def row(site: str, first_s: float, ge: float, flags: int = 0) -> list[Any]:
    us = int(first_s * 1e6)
    return [site, us, us + 1_000_000, 10, ge, 0.0, flags]


def test_the_costliest_sites_go_first_each_where_it_is_reached_soonest() -> None:
    sessions = [
        session(0, [row("aa:0x10", 600, 13.0), row("bb:0x20", 30, 9.0)]),
        session(1, [row("aa:0x10", 60, 12.0), row("cc:0x30", 20, 13.5)]),
    ]
    runs, facts = wn.select(sessions, minutes=10, top=2, per_class=0)
    assert [(r.session, [w.site for w in r.windows]) for r in runs] == [(1, ["cc:0x30", "aa:0x10"])]
    assert runs[0].end_us == 61_000_000 + wn.DWELL_US and facts["windows"] == 2 and not facts["not_placed"]
    # the model's price of a site is its costliest frame over every session that reaches it
    assert runs[0].windows[1].why == "top 2" and facts["top_ge_ms"] == [13.5, 13.0]


def test_a_run_already_chosen_takes_a_site_when_that_costs_less() -> None:
    sessions = [
        session(0, [row("aa:0x10", 100, 14.0), row("bb:0x20", 105, 11.0)]),
        session(1, [row("bb:0x20", 50, 11.0)]),
    ]
    runs, _ = wn.select(sessions, minutes=10, top=2, per_class=0)
    assert [(r.session, [w.site for w in r.windows]) for r in runs] == [(0, ["aa:0x10", "bb:0x20"])]


def test_the_risk_classes_follow_and_the_minutes_bound_the_batch() -> None:
    sessions = [session(0, [row("aa:0x10", 10, 13.0), row("bb:0x20", 20, 5.0, B["masked"]),
                            row("cc:0x30", 30, 4.0, B["sway"]), row("dd:0x40", 3000, 6.0, B["sway"])])]  # fmt: skip
    runs, facts = wn.select(sessions, minutes=5, top=1, per_class=2)
    whys = {w.site: w.why for w in runs[0].windows}
    assert whys == {"aa:0x10": "top 1", "bb:0x20": "masked", "cc:0x30": "sway"}
    assert facts["not_placed"] == [{"site": "dd:0x40", "why": "sway", "ge_ms": 6.0}]  # 50 minutes in: past the budget


def test_no_window_past_its_sessions_first_menu_or_rand() -> None:
    sessions = [
        session(0, [row("aa:0x10", 10, 13.0)], menu=5_000_000),
        session(1, [row("aa:0x10", 400, 12.0)], rand=3_000_000),
        session(2, [row("aa:0x10", 900, 11.0)]),
    ]
    runs, _ = wn.select(sessions, minutes=30, top=1, per_class=0)
    assert [r.session for r in runs] == [2]
    assert wn.windows_by_site(sessions[:2]) == {}  # the seeds: a MENU, a RAND before the site


def test_a_frames_classes_come_from_its_stack() -> None:
    fade = SimpleNamespace()
    pricing = SimpleNamespace(factors={("u", 3)}, method=lambda f: 1)
    st = SimpleNamespace(masked=(1,), blur_w=9, blur_at=("u", 3), fades=(fade,), passes=(("blur wide", 2.0),
                         ("composite", 1.0), ("window", 1.8)), lights=0, streaks=4)  # fmt: skip
    got = wn.frame_flags(st, False, pricing, 14.0, 15.0, B["sway"])
    assert set(wn.names(got)) == {"over", "masked", "blur", "blur_factor", "fade_c", "transition", "rain", "sway"}
    chain = {"p": (Fraction(1), Fraction(1, 2))}

    def level(c: tuple[Fraction, ...], hi: Fraction) -> int:
        return 1 if c[1] >= hi else 0

    def flags(scale: Fraction) -> int:
        return wn.minify_flags([SimpleNamespace(picture="p", px=10, scale=scale)], chain.__getitem__, level)

    assert flags(Fraction(1, 4)) == B["minified"] | B["minified_2"]  # the half variant drawn at a quarter: step 2
    assert flags(Fraction(1, 3)) == B["minified"] and flags(Fraction(1, 2)) == 0 and flags(Fraction(2)) == 0


def test_the_direct_sessions_pad_script_is_the_builds_format() -> None:
    text = wc.session_script(11, [(0x40000003, -4), (0x20000001, 1)], 1234, 5000)
    lines = [x for x in text.splitlines() if x and not x.startswith("#")]
    assert lines == ["utsusemi-pad/1", "boot first", "session 11", f"var {0x40000003} -4", f"var {0x20000001} 1",
                     "session 0 L", "wait 0 CONFIRM", "session 1234 QUIT", "frame 5000 QUIT"]  # fmt: skip
    head = (ROOT / "engine" / "tests" / "us_test_hwlink.h").read_text(encoding="utf-8")
    assert "`session <root>`" in head and "`var <word> <value>`" in head  # the format the build documents


def channel(folder: Path, ops: list[str], dumps: dict[int, bytes], session_frames: range) -> Path:
    (folder / "hwlink").mkdir(parents=True)
    rows = ["utsusemi-hwlink/2"]
    for n in range(max(session_frames.stop, max(dumps, default=0) + 1)):
        flags = 0x05 if n in session_frames else 0
        rows.append(f"frame {n} 1 {n * 16683} 0 0 0 0 0 0 10 0 200 {flags} 0 190 1 1 1 1 1 1 1 1 1")
    rows += ops + [f"dump {n}" for n in dumps]
    (folder / hw.TELEMETRY).write_text("\n".join(rows) + "\n", encoding="utf-8")
    for n, data in dumps.items():
        (folder / "hwlink" / f"dump_{n}.bmp").write_bytes(data)
    return folder


def test_two_runs_compare_op_for_op_and_dump_for_dump(tmp_path: Path) -> None:
    ops = ["op 3 0 BG_SET 0 0", "op 3 4 MSG 0 500000"]
    a = channel(tmp_path / "a", ops, {0: b"boot", 12: b"x"}, range(10, 20))  # the dump at frame 0: not a session's
    b = channel(tmp_path / "b", ops, {4: b"x"}, range(2, 12))
    got = wc.same(a, b)
    assert got["equal"] and got["dumps"] == [1, 1] and got["ops"] == [2, 2]
    c = channel(tmp_path / "c", ["op 3 0 BG_SET 0 0", "op 3 4 MSG 0 516683"], {4: b"x"}, range(2, 12))
    d = channel(tmp_path / "d", ops, {4: b"y"}, range(2, 12))
    e = channel(tmp_path / "e", ops, {}, range(2, 12))
    assert wc.same(a, c)["first_difference"]["index"] == 1 and not wc.same(a, c)["equal"]  # a time off
    assert wc.same(a, d)["dumps_differing"] == [0] and not wc.same(a, d)["equal"]  # a frame off
    assert not wc.same(a, e)["equal"]  # no dump to compare


# a perf.txt as the build writes it: its channel's counters clean, the planned pool (ruling LR-301)
PERF_OK = f"hwlink_bad_lines=0\nhwlink_dropped=0\nhwlink_main_io=0\npool_blocks={gp.BUDGET_POOL_BLOCKS}\n"


def frame_row(n: int, scene_us: int, ge_lines: int = 0, cpu_lines: int = 200) -> str:
    """A session frame row: the CPU at the fence `cpu_lines` after the hand-over; with `ge_lines` the fence returned
    that late (the GE the longer side)."""
    done = max(ge_lines, cpu_lines)
    return f"frame {n} 1 {scene_us} 0 0 0 0 0 0 0 0 {done} 5 0 {cpu_lines} 1 1 1 1 1 1 1 1 1"


def test_the_frames_go_to_the_sites_the_model_draws_at() -> None:
    v = wc.LINE_US / 1000.0
    t = hw.parse(["utsusemi-hwlink/2", frame_row(0, 0), frame_row(1, 16683, ge_lines=240),
                  frame_row(2, 33366), frame_row(3, 50049, ge_lines=100, cpu_lines=50)])  # fmt: skip
    starts = [(0, "aa:0x10"), (16683, "aa:0x14"), (20000, "aa:0x18")]  # 0x14 draws nothing in the model
    got = wc.by_site(t, starts, {"aa:0x10", "aa:0x18"})
    # two drawing ops at one virtual time: the later in the trace draws the frames, whatever the sites' names
    tied = wc.by_site(t, [(0, "zz:0x10"), (0, "aa:0x18")], {"zz:0x10", "aa:0x18"})
    assert set(tied) == {"aa:0x18"} and tied["aa:0x18"].frames == 4
    assert got["aa:0x10"].frames == 2 and got["aa:0x18"].frames == 2
    # row 1's GE is frame 0's (aa:0x10), row 3's frame 2's (aa:0x18); rows 0 and 2 had the CPU the longer side
    assert got["aa:0x10"].ge == pytest.approx([240 * v]) and got["aa:0x18"].ge == pytest.approx([100 * v])
    assert max(got["aa:0x10"].cpu) == pytest.approx(200 * v)
    # the GE's bound per frame: its measured time, else the next frame's CPU time (lane COSTFIT's rule)
    assert got["aa:0x10"].bound == pytest.approx([240 * v, 200 * v]) and got["aa:0x18"].bound == pytest.approx(
        [100 * v]
    )


def test_a_miss_goes_to_the_frame_whose_work_overran() -> None:
    """Lane COSTLOOP (record 470): a row over its vblank with the GE the longer side is the miss of the frame whose
    list the GE drew (the row before), one with the CPU the longer side its own frame's; the GE's misses carry its time
    (the seeds: each miss on the other frame's site)."""
    v = wc.LINE_US / 1000.0
    t = hw.parse(["utsusemi-hwlink/2", frame_row(0, 0), frame_row(1, 16683), frame_row(2, 33366),
                  frame_row(3, 66732, ge_lines=300).replace("frame 3 1 ", "frame 3 2 "),
                  frame_row(4, 83415, cpu_lines=320).replace("frame 4 1 ", "frame 4 2 "),
                  frame_row(5, 116781)])  # fmt: skip
    got = wc.by_site(t, [(0, "aa:0x10"), (40000, "aa:0x18")], {"aa:0x10", "aa:0x18"})
    # frame 2 (scene 33 366, aa:0x10) drew the list whose GE held row 3 past its vblank; frame 4 (aa:0x18) its own CPU
    assert got["aa:0x10"].missed == 1 and got["aa:0x10"].ge_missed == pytest.approx([300 * v])
    assert (got["aa:0x18"].missed, got["aa:0x18"].ge_missed) == (1, [])


def test_the_verdicts_against_the_models_price() -> None:
    m = wc.Measured(frames=4, ge=[10.0, 10.2], bound=[10.0, 10.2, 3.0, 3.0], cpu=[3.0] * 4)
    assert wc.verdict(10.0, m) == "agrees"
    assert wc.verdict(8.0, m) == "model under-prices"  # the seeds: one per class
    assert wc.verdict(13.0, m) == "model over-prices"
    assert wc.verdict(13.0, wc.Measured(frames=4, bound=[5.0] * 4)) == "model over-prices (bound)"
    assert wc.verdict(4.0, wc.Measured(frames=4, bound=[5.0] * 4)) == "unmeasured (CPU-bound)"
    assert wc.verdict(4.0, None) == "not reached" and wc.verdict(4.0, None, paired=True) == "no frame of its own"
    doc = wc.check({"aa:0x10": {"ge_ms": 8.0, "why": "top 1"}, "bb:0x20": {"ge_ms": 3.0}}, {"aa:0x10": m}, 10.1)
    assert doc["verdicts"] == {"model under-prices": 1, "not reached": 1} and doc["over_budget"] == ["aa:0x10"]
    assert [w["site"] for w in doc["windows"]] == ["aa:0x10"]


def test_the_start_row_is_read_and_a_direct_run_needs_it(tmp_path: Path) -> None:
    t = hw.parse(["start 1 11 3"])
    assert t.started == (1, 11, 3) and t.bad == 0
    folder = tmp_path / "run"
    (folder / "hwlink").mkdir(parents=True)
    rows = ["utsusemi-hwlink/2", "system 1 0", "start 1 11 0", "press 2 1024 1", "op 11 0 MSG 0 1"]
    rows += ["quiet 3 900 2 1 0 0", "end 3"]  # the exit path's row before the end (INV-SYS-10)
    rows += [frame_row(n, n * 16683) for n in range(4)]
    (folder / hw.TELEMETRY).write_text("\n".join(rows) + "\n", encoding="utf-8")
    (folder / "perf.txt").write_text(PERF_OK, encoding="utf-8")
    assert hw.mechanics(folder, 1, 0, direct=11) == []
    assert re.search(r"no start row of unit 12", "\n".join(hw.mechanics(folder, 1, 0, direct=12)))  # the seed


def test_matching_pairs_what_compare_compares() -> None:
    units = {3: "00000000000000aa"}
    want = [{"u": "00000000000000aa", "src": 1, "op": n, "us": 0, "end": 0} for n in ("BG_SET", "MSG", "WAIT")]
    got: list[hw.Op] = [(3, 0, "BG_SET", 0, 0), (3, 1, "SE_PLAY", 0, 0), (3, 2, "MSG", 0, 0), (3, 3, "WAIT", 0, 0)]
    assert hw.matching(got, want, units) == [(0, 0), (2, 1), (3, 2)]


def test_what_a_run_decides_of_a_site_the_model_could_not() -> None:
    assert wc.decided(wc.Measured(frames=2, ge=[9.0], bound=[9.0, 12.0]), 14.0) == "within budget"
    assert wc.decided(wc.Measured(frames=2, ge=[15.0], bound=[15.0, 3.0]), 14.0) == "over budget"
    assert wc.decided(wc.Measured(frames=2, bound=[15.0, 3.0]), 14.0) == "undecided"  # a CPU bound only
    assert (
        wc.decided(wc.Measured(frames=2, ge=[9.0], bound=[9.0]), 14.0, (13.0, 15.0)) == "within budget, below its band"
    )
    assert wc.decided(wc.Measured(frames=1, ge=[14.5], bound=[14.5]), 14.0, (13.0, 14.2)).endswith("above its band")
    assert wc.decided(wc.Measured(frames=1, ge=[13.5], bound=[13.5]), 14.0, (13.0, 15.0)).endswith("inside its band")
    assert wc.decided(None, 14.0) == "not reached"
    # lane COSTLOOP (record 470): a site whose p99 is within the budget but whose GE missed the vblank over it is over
    # it, as the cost pass reads the run (the seed: the same frames without the miss are within it)
    hidden = wc.Measured(frames=200, ge=[9.0] * 199 + [17.0], bound=[9.0] * 199 + [17.0], missed=1, ge_missed=[17.0])
    assert wc.decided(hidden, 14.0) == "over budget" and hidden.ge_over(14.0) == 1
    assert wc.decided(wc.Measured(frames=200, ge=[9.0] * 199 + [17.0], bound=[9.0] * 199 + [17.0]), 14.0) == (
        "within budget"
    )
    assert wc.Measured(ge_missed=[17.0, 25.0, 16.0, 9.0]).ge_over_ms(14.0) == 17.0, "the GE misses' median over it"
    late = wc.Measured(frames=200, ge=[9.0] * 200, bound=[9.0] * 200, missed=1, ge_missed=[9.0])  # a late hand-over
    assert wc.decided(late, 14.0) == "within budget" and late.ge_over(14.0) == 0


def test_a_to_measure_list_is_read_in_either_form() -> None:
    first = {"file_hash": "aa", "src": 16, "root": "r1", "model_ms": 13.9, "band": [12.5, 15.0]}
    rest = [{"file_hash": "bb", "src": "0x20"}, {"site": "cc:48", "band_lo": 1, "band_hi": 2}]
    got = wn.requests({"sites": [first, *rest]})
    assert got == [wn.Request("aa:0x10", "r1", 13.9, (12.5, 15.0)), wn.Request("bb:0x20"),
                   wn.Request("cc:0x30", band=(1.0, 2.0))]  # fmt: skip
    assert wn.requests([{"site": "dd:0x4"}]) == [wn.Request("dd:0x4")]


def test_the_asked_sites_are_grouped_into_the_fewest_minutes() -> None:
    sessions = [
        session(0, [row("aa:0x10", 300, 13.0), row("bb:0x20", 310, 13.0), row("cc:0x30", 320, 13.0)]),
        session(1, [row("aa:0x10", 20, 13.0)]),
        session(2, [row("bb:0x20", 25, 13.0)]),
        session(3, [row("dd:0x40", 10, 9.0)], menu=1_000_000),
    ]
    asked = [wn.Request(x) for x in ("aa:0x10", "bb:0x20", "cc:0x30", "dd:0x40", "ee:0x50")]
    runs, facts = wn.cover(sessions, asked, minutes=30)
    # one run of session 0 takes all three (366 s) rather than two short runs and still session 0 for the third
    assert [(r.session, sorted(w.site for w in r.windows)) for r in runs] == [(0, ["aa:0x10", "bb:0x20", "cc:0x30"])]
    assert facts["unreachable"] == ["dd:0x40", "ee:0x50"] and facts["placed"] == 3 and not facts["not_placed"]
    # the asker's root is preferred where a session of it reaches the site; the minutes bound the batch
    runs, facts = wn.cover(sessions, [wn.Request("aa:0x10", root=f"{1:016x}")], minutes=30)
    assert [r.session for r in runs] == [1] and not facts["other_root"]
    runs, facts = wn.cover(sessions, [wn.Request("aa:0x10", root=f"{2:016x}")], minutes=30)
    assert facts["other_root"] == ["aa:0x10"]
    runs, facts = wn.cover(sessions, asked[:3], minutes=1)
    assert facts["placed"] == 1 and facts["not_placed"] == ["bb:0x20", "cc:0x30"]


STEPS = [
    {"u": "00000000000000aa", "src": 16, "op": "BG_SET", "us": 0, "end": 0},
    {"u": "00000000000000aa", "src": 20, "op": "SET", "us": 0, "end": 0},
    {"u": "00000000000000aa", "src": 24, "op": "MSG", "us": 0, "end": 50049},
    {"u": "00000000000000aa", "src": 28, "op": "WAIT", "us": 50049, "end": 100098},
]


def run_folder(out: Path) -> Path:
    """A selected run (RUN/runs/0: run.json, steps, the model's prices, its host run and pad script) and RUN/sites.json,
    as `select` and `host` leave them."""
    f = out / "runs" / "0"
    f.mkdir(parents=True)
    meta = {"k": 0, "root": "00000000000000aa", "root_index": 3, "units": {"3": "00000000000000aa"}, "vars": [],
            "end_us": 100098, "minutes": 0.5, "windows": []}  # fmt: skip
    (f / "run.json").write_text(json.dumps(meta), encoding="utf-8")
    (f / "steps.jsonl").write_text("".join(json.dumps(x) + "\n" for x in STEPS), encoding="utf-8")
    predicted = {"00000000000000aa:0x10": {"ge_ms": 10.0, "why": "top 1", "classes": []}}
    (f / "predicted.json").write_text(json.dumps(predicted), encoding="utf-8")
    host = ["op 3 0 BG_SET 0 0", "op 3 1 SET 0 0", "op 3 2 MSG 0 50049", "op 3 3 WAIT 50049 100098", "hostrun: US_OK"]
    (f / "hostrun.txt").write_text("\n".join(host) + "\n", encoding="utf-8")
    (f / "pad.txt").write_text(wc.session_script(3, [], 4, 4000), encoding="utf-8")
    (out / "sites.json").write_text(json.dumps({"budget_ms": 14.0, "classes": [], "sites": []}), encoding="utf-8")
    return f


def channel_rows(system: int = 0, start: bool = True, ops: list[str] | None = None) -> str:
    """The telemetry of `run_folder`'s run: a first boot, the direct start at unit 3, its ops, frames, its end."""
    rows = ["utsusemi-hwlink/2", f"system 1 {system}"] + (["start 0 3 0"] if start else [])
    rows += ops if ops is not None else ["op 3 0 BG_SET 0 0", "op 3 1 SET 0 0", "op 3 2 MSG 0 50049"]
    rows += ["op 3 3 WAIT 50049 100098", "press 2 1024 7"]
    rows += [frame_row(n, max(0, n - 1) * 16683, ge_lines=240 if n == 2 else 0) for n in range(8)] + ["end 7"]
    return "\n".join(rows) + "\n"


def link_channel(folder: Path, system: int = 0, start: bool = True, ops: list[str] | None = None) -> None:
    (folder / "hwlink").mkdir(parents=True)
    (folder / hw.TELEMETRY).write_text(channel_rows(system, start, ops), encoding="utf-8")
    (folder / "perf.txt").write_text(PERF_OK, encoding="utf-8")


def test_the_driver_judges_collected_runs_against_their_steps_and_the_model(tmp_path: Path) -> None:
    import window

    out, pkgdir = tmp_path / "run", tmp_path / "pkg"
    (pkgdir / "ir").mkdir(parents=True)
    (pkgdir / "ir" / "cost.json").write_text('{"accepted_by_owner": [], "owner_pending": []}')  # nothing accepted
    run_folder(out)

    made: list[int] = []

    def judged(**kw: Any) -> dict[str, Any]:
        made.append(1)
        ch = tmp_path / f"ch{len(made)}"
        link_channel(ch / "0", **kw)
        assert window.main(["hw", "--package", str(pkgdir), "--out", str(out), "--channels", str(ch), "--json"]) in (
            0,
            1,
        )
        doc = json.loads((out / "hw.json").read_text(encoding="utf-8"))["results"][0]
        assert isinstance(doc, dict)
        return doc

    good = judged()
    assert (
        good["ok"] and good["started_as_expected"] and good["trace"]["equal"] and good["trace"]["aligned_by"] == "word"
    )
    f = good["frames"]  # Stage 3's closure (LR-318): nothing accepted; the classes sum to the misses
    assert f["missed"] == sum(f[k] for k in ("missed_still", "missed_unaccepted", "missed_unattributed"))
    w = good["model"]["windows"][0]
    assert w["site"] == "00000000000000aa:0x10" and w["frames"] > 0 and w["verdict"] == "model under-prices"
    measured = json.loads((out / "hw.json").read_text(encoding="utf-8"))["measured"]
    assert measured["format"] == "utsusemi-measured/4" and measured["runs"] == 1
    assert measured["command"][measured["command"].index("--run") + 2].endswith("steps.jsonl")
    # the seeds: the card's system record read, no direct start, an op the run lost
    assert not judged(system=1)["ok"]
    assert not judged(start=False)["ok"]
    lost = judged(ops=["op 3 0 BG_SET 0 0", "op 3 1 SET 0 0"])  # its MSG (SET is the VM's own: stepped over)
    assert not lost["ok"] and lost["trace"]["divergences"] == 1


class FakeObserver:
    """Pass 10's observer as `price_session` uses it: units of plain body items, a step that draws one frame at every
    BG_SET's item, the stack of a frame's key, the chains, the budget."""

    def __init__(self) -> None:
        self.units = {"u": SimpleNamespace(body=[object()] * 8)}
        self.costs = SimpleNamespace(budget_ms=14.0)
        self.sizes = SimpleNamespace(chain=lambda p: (Fraction(1),))
        self.draws: set[int] = set()

    def step(self, state: Any, unit: str, index: int) -> tuple[Any, list[Any]]:
        fx = SimpleNamespace(zoom=1)
        return state, [((unit, 16 * index), (None, fx, unit, ()), (None, None))] if index in self.draws else []

    def stack_of(self, key: Any) -> Any:
        layer = SimpleNamespace(picture="p", px=10, scale=Fraction(1), obj=1)
        return SimpleNamespace(layers=(layer,), fades=(), passes=(), masked=(), blur_w=0, blur_at=None, lights=0,
                               streaks=0)  # fmt: skip


def test_a_sessions_walk_stops_where_no_window_can_lie() -> None:
    pricing = SimpleNamespace(price=lambda st, site: SimpleNamespace(ge=15.0, effects_cpu=0.0), factors=set())

    def walk(ops: list[str], horizon: int | None = None) -> wn.Priced:
        obs = FakeObserver()
        obs.draws = {i for i, op in enumerate(ops) if op == "BG_SET"}
        steps = [SimpleNamespace(unit="u", index=i, op=op, us=i * 1_000_000, us_end=i * 1_000_000 + 5)
                 for i, op in enumerate(ops)]  # fmt: skip
        return wn.price_session(obs, pricing, steps, horizon)

    whole = walk(["MSG", "BG_SET", "WAIT", "BG_SET"])
    assert whole.cut == "end" and whole.steps == 4 and len(whole.sites) == 2
    row = whole.sites[(hashed("u"), 16)]
    assert (row.first_us, row.ge_ms, wn.names(row.flags)) == (1_000_000, 15.0, ["over"])
    rand = walk(["MSG", "BG_SET", "RAND", "BG_SET"])  # the seeds: each stop leaves the later site out
    assert rand.cut == "rand" and rand.rand_us == 2_000_000 and len(rand.sites) == 1 and rand.steps == 2
    menu = walk(["BG_SET", "MENU", "BG_SET"])
    assert menu.cut == "menu" and menu.menu_us == 1_000_000 and len(menu.sites) == 1
    far = walk(["BG_SET", "WAIT", "BG_SET"], horizon=1_500_000)
    assert far.cut == "horizon" and len(far.sites) == 1 and far.end_us == 1_000_005


def test_the_recorder_wraps_the_finish_pass_10_calls_and_passes_every_argument_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`prices` records pass 10 where `cli.cost.run` calls it: `ir.pricing.finish` (the cost model's pricing split), on
    the replay's prices with the measured times and the error shares by keyword, then on the session clock's
    positionally; every argument reaches the pass and the last call's are kept."""
    from utsusemi.ir import pricing

    got: list[tuple[Any, ...]] = []

    def finish(cost: Any, pixels: Any = None, measured: Any = None, shares: Any = None) -> int:
        got.append((cost, pixels, measured, shares))
        return len(got)

    monkeypatch.setattr(pricing, "finish", finish)
    module: Any = pricing  # called through the module, as `cli.cost.run` calls it
    with wn.CostRecorder() as rec:
        assert module.finish("obs", measured="m", shares={"k": 0.1}) == 1
        assert module.finish("obs", "clock", "m", {"k": 0.1}) == 2
    assert module.finish is finish and got == [("obs", None, "m", {"k": 0.1}), ("obs", "clock", "m", {"k": 0.1})]
    assert (rec.observer, rec.pixels, rec.shares, rec.result) == ("obs", "clock", {"k": 0.1}, 2)


def test_a_step_with_no_runs_fails_loudly(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A RUN folder without RUN/runs (prices' files copied, no select or entry) and runs `--only` names that are not
    there: host, hw and ppsspp refuse with a missing input (exit 3) and say why, instead of running nothing."""
    import window

    out, pkgdir, ch = tmp_path / "run", tmp_path / "pkg", tmp_path / "ch"
    for d in (out, pkgdir, ch):
        d.mkdir()
    (out / "sites.json").write_text(json.dumps({"budget_ms": 14.0, "classes": [], "sites": []}), encoding="utf-8")
    assert window.main(["hw", "--package", str(pkgdir), "--out", str(out), "--channels", str(ch), "--json"]) == 3
    assert "no runs" in capsys.readouterr().err
    run_folder(out)
    assert window.main(["hw", "--package", str(pkgdir), "--out", str(out), "--channels", str(ch), "--only", "7"]) == 3
    err = capsys.readouterr().err
    assert "runs 7 not in" in err


def test_a_run_is_carried_onto_another_package_where_only_untimed_ops_differ() -> None:
    units = {3: "00000000000000aa"}
    source = [
        {"u": "00000000000000aa", "src": 16, "op": "BG_SET", "us": 0, "end": 0},
        {"u": "00000000000000aa", "src": 18, "op": "PRELOAD_FOR", "us": 0, "end": 0},  # the newer package's alone
        {"u": "00000000000000aa", "src": 20, "op": "SET", "us": 0, "end": 0},
        {"u": "00000000000000aa", "src": 24, "op": "MSG", "us": 0, "end": 50049},
    ]
    host: list[hw.Op] = [(3, 0, "BG_SET", 0, 0), (3, 1, "PRELOAD", 0, 0), (3, 2, "SET", 0, 0), (3, 3, "MSG", 0, 50049),
                         (3, 4, "WAIT", 50049, 100098)]  # fmt: skip  # its own PRELOAD; the WAIT past the cut
    rows, facts = wc.rebase_steps(host, source, units)
    assert [(r["op"], r["src"]) for r in rows] == [("BG_SET", 16), ("PRELOAD", 16), ("SET", 16), ("MSG", 24)]
    assert facts["differences"] == 0 and facts["paired"] == 2 and facts["host_only_untimed"] == {"PRELOAD": 1}
    assert facts["source_only_untimed"] == {"PRELOAD_FOR": 1}
    # the seeds: a timed op whose time moved, a timed op one side alone has
    late = [o if o[2] != "MSG" else (3, 3, "MSG", 0, 66732) for o in host]
    assert wc.rebase_steps(late, source, units)[1]["differences"] == 1
    lost = [o for o in host if o[2] != "MSG"]
    assert wc.rebase_steps(lost, source, units)[1]["differences"] == 1


def link_batch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runs: int) -> tuple[Path, Path, Path]:
    """`runs` copies of `run_folder`'s run in RUN, the link root a folder of the test's, a program to stage."""
    import shutil

    from pspkit import link as lk

    link, out, pkgdir = tmp_path / "link", tmp_path / "run", tmp_path / "pkg"
    link.mkdir()
    pkgdir.mkdir()
    monkeypatch.setattr(lk, "LINK_ROOT", link)  # the link's lock and runs: never the owner's link folder
    first = run_folder(out)
    for k in range(1, runs):
        shutil.copytree(first, out / "runs" / str(k))
    prx = tmp_path / "perf.prx"
    prx.write_bytes(b"\x7fELF" + bytes(60))
    return link, out, prx


def test_a_batch_loads_each_run_once_the_run_before_has_unloaded_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The frame-counter build ends a link run as a link run ends (ruling LR-257): after its end row it gives everything
    back, says so and unloads itself; never an exit, which PSPLink would turn into its reset (ruling LR-256). Each run's
    end is its unload's line and its module gone from PSPLink's list; the next run loads at once, and every run of the
    batch starts, ends unloaded and is judged, no hand-over missed."""
    import window
    from pspkit import link as lk
    from tests.linkstub import Stub

    link, out, prx = link_batch(tmp_path, monkeypatch, 2)
    stub = Stub(root=link, rows=channel_rows())
    stub.mods = []  # PSPLink's list: the program's module from its `ld` to its unload
    stub.end_line = (0.3, lk.HWLINK_UNLOADED)
    try:
        argv = ["hw", "--package", str(tmp_path / "pkg"), "--out", str(out), "--eboot", str(prx), "--on-card",
                "ms0:/PSP/GAME/utsusemi/", "--port", str(stub.port), "--wait", "10", "--json"]  # fmt: skip
        code = window.main(argv)
    finally:
        stub.close()
    doc = json.loads((out / "hw.json").read_text(encoding="utf-8"))
    assert [r["run"] for r in doc["results"]] == ["0", "1"]
    assert [r["ok"] for r in doc["results"]] == [True, True], [r.get("error") for r in doc["results"]]
    assert code == 0 and [r["ended"] for r in doc["results"]] == ["unloaded", "unloaded"]
    assert [r["unloaded"] for r in doc["results"]] == [True, True] and doc["handovers"] == []
    # one run again alone: its result replaces its own, the other's stays
    first = doc["results"][0]
    monkeypatch.setattr(lk, "LIVE_S", 0.0)  # the guard's quiet time after a run: not this test's subject
    stub = Stub(root=link, rows=channel_rows())
    stub.mods, stub.end_line = [], (0.3, lk.HWLINK_UNLOADED)
    try:
        argv[argv.index("--port") + 1] = str(stub.port)
        assert window.main([*argv, "--only", "1"]) == 0
    finally:
        stub.close()
    again = json.loads((out / "hw.json").read_text(encoding="utf-8"))["results"]
    assert [r["run"] for r in again] == ["0", "1"] and again[0] == first and again[1]["channel"] != first["channel"]


def test_a_run_that_never_starts_is_reported_with_why(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A loaded program that writes no telemetry: PSPLink's prompt right after the load (a restart took it away) or
    nothing at all within the start's wait; each run says so (started false, the reason) and the batch goes on."""
    import window
    from pspkit import link as lk
    from tests.linkstub import Stub

    link, out, prx = link_batch(tmp_path, monkeypatch, 2)
    stub = Stub(root=link)  # no rows: no program writes a telemetry
    loads: list[int] = []

    def prompt() -> None:
        stub.clients[lk.SHELL].sendall(stub.frame("host0:/>", lk.CWD) + stub.done())

    def restart() -> None:  # the first load: PSPLink restarts just after its reply (its prompt), the second: silence
        loads.append(1)
        if len(loads) == 1:
            threading.Timer(0.2, prompt).start()

    stub.on_ld = restart
    try:
        argv = ["hw", "--package", str(tmp_path / "pkg"), "--out", str(out), "--eboot", str(prx), "--on-card",
                "ms0:/PSP/GAME/utsusemi/", "--port", str(stub.port), "--wait", "1", "--start-wait", "1"]  # fmt: skip
        assert window.main([*argv, "--json"]) == 1
    finally:
        stub.close()
    rows = json.loads((out / "hw.json").read_text(encoding="utf-8"))["results"]
    assert [(r["run"], r["started"], r["ok"]) for r in rows] == [("0", False, False), ("1", False, False)]
    assert rows[0]["error"].startswith("PSPLink restarted after the load")
    assert rows[1]["error"] == "no telemetry 1 s after the load: the program did not start"


def test_a_to_measure_list_of_costfit_and_its_batches() -> None:
    """utsusemi-to-measure/1's rows (low_ms and high_ms the band, its class); the asked sites in batches of the
    minutes, weighted by tier: the riskiest (masked, blur, or a site whose frames sway: cc's transition) before the
    cross-fades before the rest; a batch whose riskiest site needs a longer run takes its length (long); a site no
    session reaches usably is never placed."""
    one = {"class": "xfade", "file_hash": "aa", "src": "0x10", "root": "r", "model_ms": 7.5, "low_ms": 6.0}
    got = wn.requests({"format": "utsusemi-to-measure/1", "sites": [one | {"high_ms": 15.0}]})
    assert got == [wn.Request("aa:0x10", "r", 7.5, (6.0, 15.0), "xfade")]
    sessions = [
        session(0, [row("aa:0x10", 10, 9.0), row("bb:0x20", 20, 9.0), row("ff:0x60", 30, 9.0)]),
        session(1, [row("cc:0x30", 300, 9.0, B["sway"])]),
        session(2, [row("dd:0x40", 50, 9.0)]),
    ]
    asked = [wn.Request("dd:0x40", cls="plain"), wn.Request("aa:0x10", cls="xfade"), wn.Request("bb:0x20", cls="xfade"),
             wn.Request("ff:0x60", cls="xfade"), wn.Request("cc:0x30", cls="transition"),
             wn.Request("ee:0x50", cls="masked")]  # fmt: skip
    made = wn.batches(sessions, asked, minutes=1.2)  # 72 s: session 0's three cross-fades take 66 s
    got_batches = [(f["long"], f["tiers"], sorted(w.site for r in runs for w in r.windows)) for runs, f in made]
    assert got_batches == [
        (True, [1, 0, 0], ["cc:0x30"]),  # the sway first, in a batch of its own run's length (336 s)
        (False, [0, 3, 0], ["aa:0x10", "bb:0x20", "ff:0x60"]),  # then the cross-fades that fit a batch
        (True, [0, 0, 1], ["dd:0x40"]),  # then the rest; ee:0x50 is reached by no session
    ]
    # a session's riskiest sites past a batch's length go into one long run, not one batch each
    deep = [session(0, [row("mm:0x10", 100, 9.0, B["masked"]), row("mm:0x20", 110, 9.0, B["masked"])])]
    masked = wn.batches(deep, [wn.Request("mm:0x10", cls="masked"), wn.Request("mm:0x20", cls="masked")], minutes=1)
    assert [(f["long"], f["tiers"]) for _, f in masked] == [(True, [2, 0, 0])]


def test_a_batch_names_its_runs(tmp_path: Path) -> None:
    import window

    out = tmp_path / "run"
    first = run_folder(out)
    meta = json.loads((first / "run.json").read_text(encoding="utf-8"))
    for name, b in (("1.0", 1), ("1.10", 1), ("1.2", 1), ("2.0", 2)):
        f = out / "runs" / name
        f.mkdir(parents=True)
        (f / "run.json").write_text(json.dumps(meta | {"batch": b}), encoding="utf-8")
    assert [p.name for p in window._todo(out, None, 1)] == ["1.0", "1.2", "1.10"]
    assert [p.name for p in window._todo(out, None)] == ["0", "1.0", "1.2", "1.10", "2.0"]
    assert [p.name for p in window._todo(out, None, 2)] == ["2.0"]


def test_the_skip_run_from_new_game(tmp_path: Path) -> None:
    """The skip run's pad script (ruling LR-248): a first boot, New game from the title, auto mode, the skip check's
    key, each wait confirmed, QUIT at its session frame; a run from New game is judged with no direct start (a start
    row there is the seed)."""
    import window

    lines = [x for x in wc.skip_script("onoff", 10800, 15000).splitlines() if x and not x.startswith("#")]
    assert lines == ["utsusemi-pad/1", "boot first", "title 60 CONFIRM", "session 0 L", "skip onoff", "wait 0 CONFIRM",
                     "session 10800 QUIT", "frame 15000 QUIT"]  # fmt: skip
    head = (ROOT / "engine" / "tests" / "us_test_hwlink.h").read_text(encoding="utf-8")
    assert "`skip <held|first|onoff>`" in head
    out, pkgdir = tmp_path / "run", tmp_path / "pkg"
    pkgdir.mkdir()
    folder = run_folder(out)
    meta = json.loads((folder / "run.json").read_text(encoding="utf-8")) | {"from_title": True}
    (folder / "run.json").write_text(json.dumps(meta), encoding="utf-8")
    for name, start, ok in (("ch1", False, True), ("ch2", True, False)):
        link_channel(tmp_path / name / "0", start=start)
        argv = ["hw", "--package", str(pkgdir), "--out", str(out), "--channels", str(tmp_path / name), "--json"]
        window.main(argv)
        got = json.loads((out / "hw.json").read_text(encoding="utf-8"))["results"][0]
        assert got["ok"] is ok and got["started_as_expected"] is ok


def test_ops_past_a_runs_quit_are_not_compared(tmp_path: Path) -> None:
    """A run that reached its QUIT (its end row) before its steps' last ops (its held frames put its clock behind the
    frame count: the skip run of 2026-12-12) is compared on the ops it ran, the rest reported apart; the seed: the same
    run stopped by a fatal error is a divergence."""
    import window

    out, pkgdir = tmp_path / "run", tmp_path / "pkg"
    pkgdir.mkdir()
    run_folder(out)
    early = ["op 3 0 BG_SET 0 0", "op 3 1 SET 0 0", "op 3 2 MSG 0 50049"]  # the WAIT not reached: no `op 3 3` row

    def judged(name: str, extra: list[str]) -> dict[str, Any]:
        ch = tmp_path / name / "0"
        (ch / "hwlink").mkdir(parents=True)
        rows = [x for x in channel_rows(ops=early).splitlines() if not x.startswith("op 3 3 ")] + extra
        (ch / hw.TELEMETRY).write_text("\n".join(rows) + "\n", encoding="utf-8")
        (ch / "perf.txt").write_text(PERF_OK, encoding="utf-8")
        window.main(["hw", "--package", str(pkgdir), "--out", str(out), "--channels", str(tmp_path / name), "--json"])
        doc = json.loads((out / "hw.json").read_text(encoding="utf-8"))["results"][0]
        assert isinstance(doc, dict)
        return doc

    quit_early = judged("a", [])
    assert quit_early["ok"] and quit_early["trace"]["not_reached_after_quit"] == 1
    assert not judged("b", ["stop US_E_ASSERT engine/src/play/play.c:1"])["ok"]


def test_a_run_that_does_not_hand_the_psp_back_is_reported_and_its_module_refuses_the_next(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run exact to its end whose program parks instead of unloading (a thread of it could still run): the run is ok,
    the missed hand-over reported with it and in the batch's summary, its own file saying the same as the batch's
    result; the next run's load is refused while its module is still in PSPLink's list (only `tools/psp.sh reset` frees
    it), and the batch stops there. A program that exits (a build before ruling LR-257, whose exit PSPLink turns into
    its reset) is reported the same way."""
    import window
    from pspkit import link as lk
    from tests.linkstub import Stub

    link, out, prx = link_batch(tmp_path, monkeypatch, 2)
    monkeypatch.setattr(lk, "module_name", lambda _prx: "Utsusemi")  # the build's module, as its PRX names it
    stub = Stub(root=link, rows=channel_rows())
    stub.mods, stub.end_line = [], (0.2, lk.HWLINK_PARKED)
    try:
        argv = ["hw", "--package", str(tmp_path / "pkg"), "--out", str(out), "--eboot", str(prx), "--on-card",
                "ms0:/PSP/GAME/utsusemi/", "--port", str(stub.port), "--wait", "2", "--json"]  # fmt: skip
        code = window.main(argv)
    finally:
        stub.close()
    doc = json.loads((out / "hw.json").read_text(encoding="utf-8"))
    row, refused = doc["results"]
    assert code == 0 and row["ok"] and row["ended"] == "parked" and row["unloaded"] is None  # judged as runs are
    assert row["handover"].startswith("the program did not unload itself within 2 s") and doc["handovers"] == ["0"]
    assert json.loads((out / "runs" / "0" / "hw.json").read_text(encoding="utf-8"))["ok"] == row["ok"]
    assert not refused["ran"] and "is still loaded (it parked or hung)" in refused["error"] and doc["failed"] == ["1"]
    time.sleep(1.1)  # the run folders are named by the second
    stub = Stub(root=link, rows=channel_rows())
    stub.mods = []  # after the owner's reset: nothing of the parked run left
    stub.exit_restart = (0.2, 0.2)  # a build that exits: PSPLink's prompt after its reset, no unload's line
    try:
        argv[argv.index("--port") + 1] = str(stub.port)
        monkeypatch.setattr(lk, "LIVE_S", 0.0)
        window.main([*argv, "--only", "0"])
    finally:
        stub.close()
    again = json.loads((out / "hw.json").read_text(encoding="utf-8"))["results"][0]
    assert again["ended"] == "exit" and again["handover"].endswith("(exit)")


def test_a_rebased_folder_carries_the_budget_its_runs_are_judged_by(tmp_path: Path) -> None:
    """`hw` and `ppsspp` judge a RUN folder's frames by RUN/sites.json's budget: a rebase carries its source's (its
    prices with it), a folder with no source gets the spec's with nothing priced, and one already there stays (the
    seed: a rebased folder without it stopped `hw` before anything reached the PSP, lane CPUFRAME)."""
    from utsusemi.gen import cost as gc

    source, out, bare = tmp_path / "source", tmp_path / "out", tmp_path / "bare"
    for d in (source, out, bare):
        d.mkdir()
    (source / "sites.json").write_text(json.dumps({"budget_ms": 12.5, "classes": [], "sites": [["a:0x1", 1.0]]}))
    wn.sites_budget(out, source)
    assert json.loads((out / "sites.json").read_text())["budget_ms"] == 12.5
    wn.sites_budget(bare, None)
    assert json.loads((bare / "sites.json").read_text()) == {
        "budget_ms": gc.BUDGET_GE_FRAME_P99_MS,
        "classes": [],
        "sites": [],
    }
    (source / "sites.json").write_text(json.dumps({"budget_ms": 9.0, "classes": [], "sites": []}))
    wn.sites_budget(out, source)
    assert json.loads((out / "sites.json").read_text())["budget_ms"] == 12.5


def test_a_held_readings_pad_script() -> None:
    from slicekit import windowruns as wr

    lines = [x for x in wr.hold_script(20, 2115, 2155, 3600, 2190, 9000).splitlines() if not x.startswith("#")]
    assert lines == ["utsusemi-pad/1", "boot first", "session 20", "skip held 2115", "wait 0 CONFIRM",
                     "hold 2155 3600", "op 2190 QUIT", "frame 9000 QUIT"]  # fmt: skip
    head = (ROOT / "engine" / "tests" / "us_test_hwlink.h").read_text(encoding="utf-8")
    assert "`hold <ops> <frames>`" in head and "`skip <mode> [<ops>]`" in head


def test_a_held_reading_on_the_host(tmp_path: Path) -> None:
    """The held reading on a synthetic package (ruling LR-281): skipped to a margin before the target op, each line
    held its frames from the target on, QUIT at the last held line's end; its steps the host run's ops; a target no
    run reaches is refused (the seed)."""
    import os
    import subprocess
    import tempfile

    from utsusemi.cli import hostrun as uhr
    from utsusemi.common import runner
    from utsusemi.gen import cost as gc

    from slicekit import hostrun as hr
    from slicekit import package as spk
    from slicekit import synth
    from slicekit import windowruns as wr

    out = tmp_path / "engine"
    mk = [str(runner.resolve("gmake")), "-s", f"-j{os.cpu_count() or 1}", "-f", str(ROOT / "tools" / "engine-check.mk")]
    subprocess.run([*mk, f"OUT={out}", f"{out}/host/test_play"], check=True, capture_output=True, text=True)
    with tempfile.TemporaryDirectory(prefix="us-") as d:
        pkgdir = Path(d)
        root = synth.package(uhr.text_scene(), pkgdir)
        host = wr.Host(out / "host" / "test_play", pkgdir)
        auto = wr.host_run(host, root, "auto", 20000, tmp_path / "auto.txt")
        waiting = [k for k, o in enumerate(auto.ops) if o[2] == "MSG"][1]  # the scene's first waiting message
        unit, word = auto.ops[waiting - 1][0], auto.ops[waiting - 1][1]  # the op before it: the target
        name = wr.units_of(spk.directory(pkgdir))[str(unit)]
        doc = wr.hold(host, tmp_path / "run", wr.Hold("held", name, word, 1, 30, 1, 20000))
        assert doc["ok"] and doc["held_lines"] >= 1 and doc["held_s"][0] >= 29 / 60, doc
        budget = json.loads((tmp_path / "run" / "sites.json").read_text(encoding="utf-8"))
        assert budget == {"budget_ms": gc.BUDGET_GE_FRAME_P99_MS, "classes": [], "sites": []}  # wn.sites_budget's
        folder = tmp_path / "run" / "runs" / "held"
        steps = [json.loads(x) for x in (folder / "steps.jsonl").read_text(encoding="utf-8").splitlines()]
        run = hr.parse((folder / "hostrun.txt").read_text(encoding="utf-8").splitlines())
        assert len(steps) == doc["quit_ops"] and [s["op"] for s in steps] == [o[2] for o in run.ops[: len(steps)]]
        assert f"hold {doc['hold_from']} 30" in (folder / "pad.txt").read_text(encoding="utf-8")
        bad = wr.hold(host, tmp_path / "run", wr.Hold("never", name, 1 << 20, 1, 30, 1, 20000))
        assert not bad["ok"] and bad["error"] == "the auto run never reaches the target op"


def test_a_held_readings_lines_end_at_the_players_press(tmp_path: Path) -> None:
    """A held reading reads without auto mode: each MSG ends at a key (the skip key, the pad's press), which counts
    frames, so a vblank dropped while a line waits moves its end and every op after it in the scene's time (the lights
    window of 2026-12-12, ruling LR-290); its MSGs are re-anchored as the player's. The seeds: the same run read in auto
    mode (its MSG ended by time) and an op after the press off by a microsecond both fail."""
    import window

    out, pkgdir = tmp_path / "run", tmp_path / "pkg"
    pkgdir.mkdir()
    folder = run_folder(out)
    meta = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    late = ["op 3 0 BG_SET 0 0", "op 3 1 SET 0 0", "op 3 2 MSG 0 83415"]  # two vblanks dropped while it waited
    held = {"hold": {"skip_until": 0, "hold_from": 1, "frames": 3, "quit_ops": 4}}

    def ok(name: str, hold: bool, wait: str) -> bool:
        (folder / "run.json").write_text(json.dumps(meta | (held if hold else {})), encoding="utf-8")
        ch = tmp_path / name / "0"
        (ch / "hwlink").mkdir(parents=True)
        rows = [x for x in channel_rows(ops=[*late, wait]).splitlines() if x != "op 3 3 WAIT 50049 100098"]
        (ch / hw.TELEMETRY).write_text("\n".join(rows) + "\n", encoding="utf-8")
        (ch / "perf.txt").write_text(PERF_OK, encoding="utf-8")
        window.main(["hw", "--package", str(pkgdir), "--out", str(out), "--channels", str(tmp_path / name), "--json"])
        doc = json.loads((out / "hw.json").read_text(encoding="utf-8"))["results"][0]
        return bool(doc["ok"])

    assert ok("held", True, "op 3 3 WAIT 83415 133464")
    assert not ok("auto", False, "op 3 3 WAIT 83415 133464")
    assert not ok("off", True, "op 3 3 WAIT 83415 133465")


def test_the_ppsspp_pad_is_the_runs_own_unless_from_new_game() -> None:
    """A run's PPSSPP pad is its own pad script, whatever its QUIT (a held reading's is an op's); `--from-title` makes
    New game's twin of a run that QUITs at a session frame and refuses one that does not."""
    import window

    held = "utsusemi-pad/1\nboot first\nsession 20\nhold 2155 3600\nop 2200 QUIT\nframe 9000 QUIT\n"
    assert window._ppsspp_pad(held, False) == held
    timed = "utsusemi-pad/1\nboot first\nsession 3\nsession 0 L\nwait 0 CONFIRM\nsession 600 QUIT\nframe 4800 QUIT\n"
    assert "session 600 QUIT" in window._ppsspp_pad(timed, True) and "title 60 CONFIRM" in window._ppsspp_pad(
        timed, True
    )
    with pytest.raises(window.UsageError):
        window._ppsspp_pad(held, True)
