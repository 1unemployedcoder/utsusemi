# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work; synthetic data only.
"""tools/sitetimes.py (rulings LR-193, LR-198; lane COSTLOOP, record 470): a hardware run's GE times by site for pass
10, its frames put to sites by the run judge's own attribution (`slicekit.windowcheck.sites`: the run's clock, the
sites the model draws at; a sixth of the acceptance run's misses went elsewhere by a second one), per site the p99, the
GE's own p99 apart and the site's misses with the GE's over the budget apart (its p99 hides them); the run's package's
pairs in class X and factored blurs carried over; inputs missing or of another format refused. The two defects record
470 found are each a seed below (red on the tree before lane COSTLOOP)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sitetimes
from slicekit import hw
from slicekit import package as pkg
from slicekit import windowcheck as wc

# ---- the acceptance run's two defects on a synthetic run (lane COSTLOOP; record 470) -------------------------------

AA = "00000000000000aa"
UNITS = {3: AA}
DRAWN = {f"{AA}:0x10", f"{AA}:0x20"}  # the sites the model draws frames at (site_prices.json)
VBL = 16683
FADE = 15  # the cross-fade's frames
READ = 400  # the reading frames after it at the same site


def frame(n: int, elapsed: int, scene_us: int, ge: int, cpu: int, kick: int = 0) -> str:
    """A utsusemi-hwlink/2 session frame row (drawn): the GE `ge` lines from the hand-over at line `kick`, the CPU at
    the fence `cpu` lines after it; the fence returns at the later of the two."""
    done = kick + max(ge, cpu) if ge > cpu else cpu
    vbl, line = divmod(done, 286)
    end_vbl, end = divmod(cpu, 286)
    v = [n, elapsed, scene_us, 0, 3, 0, 0, 0, 0, kick, vbl, line, 0x05, end_vbl, end] + [0] * 9
    return "frame " + " ".join(str(x) for x in v)


def opening() -> tuple[list[str], list[dict[str, Any]]]:
    """A run whose player pressed a frame after the timeline's (every op from the click on a frame later on the run's
    clock), an op that draws nothing between the background and the cross-fade (its unit's next, unpriced), and a
    cross-fade whose two costliest frames missed their vblank on the GE among READ cheap reading frames at its site
    (its p99 within the budget); one reading frame missed with its GE within the budget (a late hand-over) and one with
    its CPU over the period. The telemetry and the timeline's steps."""
    steps: list[dict[str, Any]] = [
        {"u": AA, "src": 0x10, "op": "BG_SET", "us": 0, "end": 0},
        {"u": AA, "src": 0x14, "op": "WAIT_CLICK", "us": 0, "end": 3 * VBL},
        {"u": AA, "src": 0x18, "op": "SE_PLAY", "us": 3 * VBL, "end": 3 * VBL},
        {"u": AA, "src": 0x20, "op": "OBJ_XFADE", "us": 6 * VBL, "end": (6 + FADE) * VBL},
        {"u": AA, "src": None, "op": "WAIT", "us": (6 + FADE) * VBL, "end": (6 + FADE + READ) * VBL},  # no offset
    ]
    late = VBL  # the run's press a frame after the timeline's
    rows = ["utsusemi-hwlink/2"]
    rows += [f"op 3 {k} {s['op']} {s['us'] + (late if k > 1 else 0)} {s['end'] + (late if k else 0)}"
             for k, s in enumerate(steps)]  # fmt: skip
    n_all = 7 + FADE + READ
    ge = [100] * n_all  # the GE's lines of each frame's list (5.8 ms)
    for k in range(7, 7 + FADE):
        ge[k] = 210  # the cross-fade's frames (12.2 ms)
    ge[9] = ge[10] = 300  # its two costliest (17.5 ms): over the vblank
    misses = {10, 11}  # the rows whose fence the GE's draws of frames 9 and 10 held past the vblank
    scene = 0
    for n in range(n_all + 1):
        prev = ge[n - 1] if n else 0
        cpu, kick, g = 120, 0, prev
        if n == 300:
            kick, g, cpu = 200, 171, 50  # a late hand-over: the GE within the budget, past the vblank
        if n == 350:
            cpu, g = 320, 100  # the CPU over the period
        elapsed = 2 if n in misses or n in (300, 350) else 1
        rows.append(frame(n, elapsed if n else 1, scene, g, cpu, kick))
        scene += elapsed * VBL
    return [*rows, "end 0"], steps


COST = {
    "moved_to_x": [{"unit_hash": AA, "old": "o", "new": "n"}],
    "blur_factors": [{"blur": {"file_hash": AA, "src": "0x20"}}],
}


def doc_of(tele: list[str], steps: list[dict[str, Any]], perf: dict[str, str] | None = None) -> dict[str, Any]:
    return sitetimes.run_doc(tele, steps, None, UNITS, COST, DRAWN, "r", perf or {})


def test_red_sitetimes_puts_each_frame_where_the_run_judge_does() -> None:
    """Record 470 (2): the run's frames go to the site the run judge puts them at (`slicekit.windowcheck.sites`: the
    run's own clock, the drawn sites alone), not to the timeline's step at the frame's time nor to an op that draws
    nothing (the seed: the steps' own clock and every step's site, which put frames on the click and the sound)."""
    tele, steps = opening()
    doc = doc_of(tele, steps)
    got = {f"{s['file_hash']}:{s['src']:#x}": s["frames"] for s in doc["sites"]}
    # rows 0-6 show the background until the run's cross-fade at its 7th vblank; rows 7-418 the cross-fade's site up to
    # the run's last op's end (its scene clock 4 vblanks ahead of its rows by the 4 misses)
    assert got == {f"{AA}:0x10": 7, f"{AA}:0x20": 412}, "sitetimes: the judge's attribution"
    t = hw.parse(tele)
    _, judge = wc.sites(t, wc.paired(t, steps, None), UNITS, DRAWN, {})
    assert got == {site: m.frames for site, m in judge.items()}, "sitetimes: the judge's own function"
    assert doc["paired"] == [5, 5] and doc["misses"] == [4, 4], "every op paired, every miss put to a site"
    assert doc["moved"] == [[AA, "o", "n"]] and doc["factors"] == [[AA, 0x20]], "the run's configuration"


def test_red_the_measured_file_carries_each_sites_misses_beside_its_p99() -> None:
    """Record 470 (1): a site whose costliest frames missed their vblank on the GE among many cheap ones has a p99
    within the budget; its misses go into the file beside it (each miss to the frame whose work overran: the GE's to
    the frame whose list it drew, the CPU's to its own; the GE's over the budget apart)."""
    tele, steps = opening()
    row = next(s for s in doc_of(tele, steps)["sites"] if s["src"] == 0x20)
    assert row["p99_ms"] == round(210 * wc.LINE_US / 1000, 3) <= 14.0, "the site's p99 hides its misses"
    assert (row.get("missed"), row.get("ge_missed")) == (4, 2), "sitetimes: the site's misses, the GE's over the budget"
    assert row["ge_missed_ms"] == round(300 * wc.LINE_US / 1000, 3), "the GE misses' median time (the target's)"
    assert row["ge_frames"] == 16 and row["ge_p99_ms"] == round(300 * wc.LINE_US / 1000, 3), "the GE's own apart"


def test_the_frames_a_channel_write_overlapped_are_no_sites() -> None:
    """Ruling LR-276 (lane CPUFRAME): a build whose channel wrote beside the GE inflated the GE's times around each
    write: the frames from the write's frame less the vblanks it took and one more to the frame after it are left out
    of every site's times and misses; a build that writes in the GE's idle tail (perf.txt's `hwlink_forced`) loses
    none (the seed)."""
    tele, steps = opening()
    io = "io 11 16384 20000"  # the write before frame 11 took 20 ms (two vblanks): frames 8 to 12 left out
    row = next(s for s in doc_of([*tele, io], steps)["sites"] if s["src"] == 0x20)
    assert (row["frames"], row["missed"], row["ge_missed"]) == (407, 2, 0), "the fade's two GE misses left out"
    assert doc_of([*tele, io], steps)["write_frames"] == 5
    kept = next(s for s in doc_of([*tele, io], steps, {"hwlink_forced": "0"})["sites"] if s["src"] == 0x20)
    assert (kept["frames"], kept["missed"], kept["ge_missed"]) == (412, 4, 2), "written in the idle tail: all kept"


def test_a_run_without_offsets_takes_them_by_unit_and_word_from_a_sourced_run() -> None:
    """Ruling LR-297: window.py's held and skip runs build their steps from their host run, without source offsets, so
    no frame of theirs was any site's; each op takes its offset by its unit and word from a sourced run of a package
    whose unit code is the same, and past an op none met no frame is put to a site (the seed: the cross-fade's word
    unknown, its frames go to no site, not to the background's)."""
    tele, steps = opening()
    host = [(3, k, w["op"], w["us"], w["end"]) for k, w in enumerate(steps)]
    bare = [{**w, "src": None} for w in steps]
    known = {(3, k): w["src"] for k, w in enumerate(steps)}
    rows, unknown = wc.filled(bare, host, known)
    assert rows == steps and unknown == 0, "every op's offset by its unit and word"
    assert doc_of(tele, rows)["sites"] == doc_of(tele, steps)["sites"], "attributed as the sourced run's"
    rows, unknown = wc.filled(bare, host, {k: v for k, v in known.items() if k != (3, 3)})
    got = {s["src"]: s["frames"] for s in doc_of(tele, rows)["sites"]}
    assert unknown == 1 and got == {0x10: 7}, "past the unknown op no frame is a site's"


def files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path, Path]:
    """A run's channel folder, its steps, its package (its script pack's directory stubbed: unit 3) and site prices."""
    tele, steps = opening()
    ch = tmp_path / "20261212-000000" / "hwlink" / "telemetry.txt"
    ch.parent.mkdir(parents=True)
    ch.write_text("\n".join(tele) + "\n")
    st = tmp_path / "steps.jsonl"
    st.write_text("".join(json.dumps(x) + "\n" for x in steps))
    package = tmp_path / "pkg"
    (package / "ir").mkdir(parents=True)
    (package / pkg.SCRIPT_PACK).write_bytes(b"")
    (package / "ir" / "cost.json").write_text(json.dumps(COST))
    stub = pkg.Directory({int(AA, 16): 3}, (0,) * 4, None)  # type: ignore[arg-type]
    monkeypatch.setattr(pkg, "directory", lambda _: stub)
    prices = tmp_path / "site_prices.json"
    row: dict[str, Any] = {"file_hash": AA, "class": "xfade", "model_ms": 18.0, "pairs": [], "blur": None}
    sites = [{**row, "src": src} for src in ("0x10", "0x20")]
    prices.write_text(json.dumps({"format": sitetimes.PRICES_FORMAT, "sites": sites}))
    return ch, st, package, prices


def test_the_runs_and_the_model_bands_go_into_one_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ch, st, package, prices = files(tmp_path, monkeypatch)
    bands, out = tmp_path / "b.json", tmp_path / "m.json"
    bands.write_text(json.dumps({"xfade": [-0.05, 0.2]}))
    run = ["--run", str(ch), str(st), str(package)]
    assert sitetimes.main([*run, "--prices", str(prices), "--bands", str(bands), "--out", str(out)]) == 0
    doc = json.loads(out.read_text())
    assert doc["format"] == "utsusemi-measured/4" and doc["runs"][0]["run"] == "20261212-000000"
    assert doc["bands"] == {"xfade": [-0.05, 0.2]}, "the bands beside the runs"
    row = next(s for s in doc["runs"][0]["sites"] if s["src"] == 0x20)
    assert (row["missed"], row["ge_missed"]) == (4, 2), "the misses in the file"


def test_a_missing_input_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ch, st, package, prices = files(tmp_path, monkeypatch)
    out = ["--out", str(tmp_path / "m.json")]
    assert sitetimes.main(["--run", str(tmp_path / "t.txt"), str(st), str(package), "--prices", str(prices), *out]) == 3
    assert sitetimes.main(["--run", str(ch), str(st), str(tmp_path), "--prices", str(prices), *out]) == 3, "no package"
    prices.write_text(json.dumps({"format": "other"}))
    assert sitetimes.main(["--run", str(ch), str(st), str(package), "--prices", str(prices), *out]) == 3
    assert sitetimes.main(["--bogus"]) == 2


def test_a_frame_dumps_hold_is_no_miss() -> None:
    """Lane PERFIO (ruling LR-299): main holds a dump's frame while the channel's writer makes the picture from it (a
    build before it wrote the picture there itself), so the next row carries the hold's vblanks and CPU time and
    measures the dump frame's GE: both frames are left out of every site's times and misses, of the session's misses
    and of the frames' counts (`slicekit.hw.dump_held`); the seed: the same run without the dump row keeps them."""
    tele, steps = opening()
    dumped = [*tele, "dump 349"]  # the frame before the CPU's overrun at 350: its hold
    row = next(s for s in doc_of(dumped, steps)["sites"] if s["src"] == 0x20)
    assert (row["frames"], row["missed"]) == (410, 3) and doc_of(dumped, steps)["misses"] == [3, 3]
    frames = hw.frames(hw.parse(dumped))
    assert (frames["missed"], frames["dump_held"], frames["session_frames"]) == (3, 2, 7 + FADE + READ + 1)
    row = next(s for s in doc_of(tele, steps)["sites"] if s["src"] == 0x20)
    assert (row["frames"], row["missed"]) == (412, 4) and hw.frames(hw.parse(tele))["missed"] == 4, "the seed"
