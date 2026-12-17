# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The vertical slice on the real package (PLAN.md Stage 3: chapter 1's opening): the converter's timeline of the
opening's session, the host run against it (T-HOSTRUN on the real data), the runtime EBOOT's run in PPSSPPHeadless
(T-SMOKE on the real data, with the pixel oracle's dumps) and the pixel comparison (T-PIX, testing.md section 4).

    slice.py expect --game JP [--en-game EN] --data DATA_OUT --package PKG --out RUN [--json]
    slice.py hostrun --package PKG --out RUN [--ref REF_RUN] [--json]
    slice.py smoke --eboot EBOOT.PBP --package PKG --out RUN [--timeout S] [--json]
    slice.py tpix --ref REF_RUN --out RUN --failures DIR [--workers N] [--json]
    slice.py minified --ref REF_RUN --out RUN --model MODEL.json [--workers N] [--json]
    slice.py guide --package PKG --out RUN [--json]
    slice.py hw --package PKG --out RUN (--eboot EBOOT.PBP [--on-card PSP_PATH] [--seconds S] | --channel DIR |
                --stage DIR) [--json]
    slice.py hwcheck --channel DIR --presses N --dumps N [--direct ROOT] [--link] [--json]

`expect` runs `convert`'s middle again over the copies (data-check's inputs under DATA_OUT) and writes the session's
steps (RUN/steps.jsonl: per op its unit's file hash, source offset, name, virtual start and end).
`hostrun` builds the host test program (tools/engine-check.mk), runs the session on the package in PKG (the unit its
header's entry names, the new-game root: Main's, which `expect` checked, ruling LR-134; auto mode, ended once Main's
first MENU has ended; its frames drawn by the real render, as the product draws them: ruling LR-87), keeps its output
(RUN/hostrun.txt: unit indices and numbers only) and compares it with RUN/steps.jsonl (`slicekit.hostrun`); with the
reference's run (tools/tpix_ref.py's folder: its points.txt, manifest and trace) it writes the dump times on our run's
clock (RUN/dumps.txt: `<us> <line> <visit>`, each visit's site start in the host run + DT, ruling LR-60, or a first
visit's anchor's start + the reference's time from it, when a timed change an earlier site started runs there:
`expect.schedule`); the run is killed past its bound (the steps' frames at the floor rate of
`slicekit.ppsspp.frames_timeout_s`; its end then TIMEOUT, a failure). `smoke` stages the slice's test EBOOT
(engine/tests/psp/slice) with the package's files (hard links) and its plan (the header's entry, the run ended by Main's
first MENU, RUN/dumps.txt's frames) in PPSSPPHeadless's emulated Memory Stick under RUN/ppsspp (its own HOME: the
owner's PPSSPP data is never touched; a first boot's card, no earlier run's save data), runs it in the software renderer
(bounded: --timeout, else the steps' frames at SMOKE_FRAMES_PER_S_FLOOR; a run that reaches it is a failure,
`timed_out`), and compares its trace with RUN/steps.jsonl and with the host run's (the dumps' times are the host run's,
which INV-SCR-4 makes the EBOOT's: a difference is reported); the
frames it dumped stay in RUN/ppsspp (dumps.bin) for `tpix`. `tpix` compares each dumped frame with the reference run's
frame at the same point (`slicekit.tpix`; REF_RUN: tools/tpix_ref.py's run folder) and writes the verdicts
(RUN/tpix.jsonl) and the failures' side-by-sides (DIR, for the owner) outside the repository. `minified` measures, on
the run's compared static frames that drew minified layers (T-PIX's minified class, ruling LR-67), the variant chain's
model against the reference (`slicekit.tpix.minified_errors`) and writes the largest mean and p99 to MODEL.json, the
measured input of spec/tests.toml `check.T-PIX.minified_static_mean_max`. `guide` reads the host run (RUN/hostrun.txt)
with the package's units and writes the owner's guide facts for Check 3 (RUN/guide.json, `slicekit.guide`, ruling
LR-106): the times from New game of the unit entries, the choices, the luminance filter, the first quake, shake and
sway, the rule transitions, the camera-moved transitions and the stretches with most minified frames, and the perf.txt
counters the PSP should write at the slice's end (the stalls by class with their sites); it fails when the host run's
trace differs from the timeline (RUN/hostrun.json). `hw` is T-HOSTRUN on the PSP (`slicekit.hw`): the frame-counter
build (engine/tests/psp/perf) runs the opening from the title, driven by its pad script (a first boot, the card's
system record unread: the timeline's start; New game, which starts the header's entry, auto mode, each choice's top
option, the oracle's answers, QUIT at the host run's op count, RUN/hostrun.txt's, else the timeline's), and its
telemetry is compared with RUN/steps.jsonl past every divergence (`slicekit.hw.compare`: each divergence and each
shift of the run's times listed with its site, the equal share). With --eboot it runs through PSPLink (tools/psp.sh's
link: the build's program staged in a run folder of psp3000-data/out/psp/link, the package --on-card, a PSP path such
as ms0:/PSP/GAME/<folder>/, else PKG read over USB), collecting the op rows as they arrive, printing the first
divergence and a fatal stop at once; --stage writes the pad script into a card folder instead (DIR/pad.txt: the owner
starts the build from the XMB, `tools/psp.sh logs` fetches its folder) and --channel reads such a finished folder. It
writes RUN/hw.json, with the run's start state, perf.txt's counters and end record (why the run ended, its error, its
last op's unit and word); ok when the run started from a first boot, the re-anchored trace equals the timeline's, the
run reached its QUIT and no fatal error stopped it. `hwcheck` checks the channel's own working in a finished folder
(`slicekit.hw.mechanics`; the gate's PPSSPP run of the build, engine/tests/psp/perf/smoke.sh).

Everything written lies outside the repository; nothing printed names game data (units by hash, counts only).
Exit 0 ok, 1 failed, 2 usage, 3 a missing input.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from utsusemi import common
from utsusemi.common import lifetime, runner
from utsusemi.gen import ops as g
from utsusemi.gen import tests as gt
from utsusemi.ir.clock import VBLANK_US

from pspkit import link as lk
from pspkit import ops
from slicekit import expect as ex
from slicekit import guide as gd
from slicekit import hostrun as hr
from slicekit import hw
from slicekit import package as pkg
from slicekit import ppsspp as pp
from slicekit import windowcheck as wc

ROOT = Path(__file__).resolve().parents[1]
FONTS = ROOT / ".tools" / "fonts"


class UsageError(Exception):
    pass


class MissingError(Exception):
    pass


def _existing(p: str, what: str, folder: bool = False) -> Path:
    path = Path(p)
    if not (path.is_dir() if folder else path.is_file()):
        raise MissingError(f"{what}: {path} is missing")
    return path


def _out(p: str) -> Path:
    try:
        out = common.outside_repo(p)
    except Exception as e:
        raise UsageError(str(e)) from e
    out.mkdir(parents=True, exist_ok=True)
    return out


def cmd_expect(a: argparse.Namespace) -> dict[str, Any]:
    out = _out(a.out)
    c = ex.Copies(
        _existing(a.game, "JP copy", True),
        _existing(a.en_game or a.game, "EN copy", True),  # none: the Steam mode, the EN copy alone
        _existing(a.data, "DATA_OUT", True),
        _existing(a.fonts, "fonts", True),
    )
    d = pkg.directory(_existing(a.package, "package", True))
    (out / "ir").mkdir(exist_ok=True)
    game, layouts, resolver, planned = ex.middle(c, out / "ir")
    return ex.write_expect(out, c, d, (game, layouts, resolver, planned))


def _test_play(build: Path) -> Path:
    exe = build / "host" / "test_play"
    cmd = [str(runner.resolve("gmake")), "-s", "-f", str(ROOT / "tools" / "engine-check.mk"), f"OUT={build}", str(exe)]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return exe


def cmd_hostrun(a: argparse.Namespace) -> dict[str, Any]:
    out = _out(a.out)
    package = _existing(a.package, "package", True)
    steps = ex.read_steps(_existing(str(out / "steps.jsonl"), "the expected steps (slice.py expect)"))
    d = pkg.directory(package)
    units = {i: f"{h:016x}" for h, i in d.units.items()}
    exe = _test_play(ROOT / "build" / "slice-host")
    root = d.header.entry  # a new game's unit as the package names it: a wrong entry runs another session (LR-134)
    path = out / "hostrun.txt"
    bound = pp.frames_timeout_s(_frames(steps))  # the session's frames: past them, a finding
    with path.open("w", encoding="utf-8") as f:
        rc, timed_out = hr.bounded([str(exe), "hostrun", str(package), str(root), "auto", "1", "menu"], bound, f, None)
    run = hr.parse(path.read_text(encoding="utf-8").splitlines())
    doc: dict[str, Any] = {
        "exit": rc,
        "root_unit": root,
        "end": hr.TIMEOUT if timed_out else run.end,
        "panic": run.panic,
        "trace": hr.compare(run.ops, steps, units),
        "captures": hr.captures(run.captures),
        "pages": hr.pages(run.pages, units),
        "stalls": run.stalls,
        "clip_misses": run.clip_misses,
        "pool_peak": [run.pool_peak, run.pool_blocks],
    }
    if a.ref:  # the dumps at our run's site starts (ruling LR-60), anchored where a running change asks
        ref = _existing(a.ref, "the reference run", True)
        points = ex.read_points(_existing(str(ref / "points.txt"), "points"))
        dumps, missed, anchors = ex.schedule(ex.own_steps(steps, run.ops), points, ex.read_reference(ref))
        with (out / "dumps.txt").open("w", encoding="utf-8") as f:
            f.writelines(f"{t} {line} {v}\n" for t, line, v in dumps)
        doc["dumps"] = len(dumps)
        doc["points_not_reached"] = missed
        doc["anchors"] = anchors
    trace = doc["trace"]
    assert isinstance(trace, dict)
    doc["ok"] = rc == 0 and not timed_out and trace["equal"] and run.stalls == 0 and run.clip_misses == 0
    (out / "hostrun.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return doc


def _frames(steps: list[dict[str, Any]]) -> int:
    """The frames of the session `steps` (its last step's end, us)."""
    return int(steps[-1]["end"]) // VBLANK_US if steps else 0


# the slice EBOOT's run in PPSSPPHeadless, frames a second, at the least: a tenth of the rate measured on the opening
# (r54's fast package: 1 331 271 frames in 1 820 s, 731 a second), its dumps included
SMOKE_FRAMES_PER_S_FLOOR = 73


def _plan(out: Path, root: int) -> str:
    """The run's plan (engine/tests/us_test_slice.h): the package's entry, the stop at its first MENU, the dumps."""
    dumps = out / "dumps.txt"
    lines = [f"root {root}", "stop MENU 1"]
    if dumps.is_file():
        rows = (x.split() for x in dumps.read_text(encoding="utf-8").splitlines())
        lines += [f"dump {t} {line}" for t, line, visit in rows if visit == "1"]  # the reference took visit 1
    return "\n".join(lines) + "\n"


def _results(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    pairs = (x.split("=", 1) for x in path.read_text(encoding="utf-8").splitlines() if "=" in x)
    return {k.removeprefix("slice."): v for k, v in pairs}


def fresh_card(home: Path) -> Path:
    """The emulated Memory Stick under `home` as a first boot finds it, the slice's game folder emptied (its path
    returned): no save data and no save state of an earlier run (the system record a run leaves holds the seen flags
    and the global variables, which change the next session's trace: a new game is a first boot)."""
    psp = home / ".ppsspp" / "PSP"
    for folder in ("SAVEDATA", "PPSSPP_STATE"):
        shutil.rmtree(psp / folder, ignore_errors=True)
    game = psp / "GAME" / "utsusemi_slice"
    game.mkdir(parents=True, exist_ok=True)
    for f in sorted(game.iterdir()):
        f.unlink()
    return game


def cmd_smoke(a: argparse.Namespace) -> dict[str, Any]:
    out = _out(a.out)
    package = _existing(a.package, "package", True)
    eboot = _existing(a.eboot, "the slice's test EBOOT (engine/tests/psp/slice)")
    headless = _existing(str(ROOT / ".tools" / "ppsspp" / "PPSSPPHeadless"), "PPSSPPHeadless")
    steps = ex.read_steps(_existing(str(out / "steps.jsonl"), "the expected steps (slice.py expect)"))
    d = pkg.directory(package)
    work = out / "ppsspp"
    game = fresh_card(work / "home")
    (game / "EBOOT.PBP").write_bytes(eboot.read_bytes())
    for f in sorted(package.iterdir()):
        if f.suffix == ".usp" or f.name == "manifest.json":
            (game / f.name).hardlink_to(f)
    (game / "slice-plan.txt").write_text(_plan(out, d.header.entry), encoding="utf-8")
    bound = a.timeout or pp.frames_timeout_s(_frames(steps), SMOKE_FRAMES_PER_S_FLOOR)
    cmd = [str(headless), "--graphics=software", f"--timeout={bound}", str(game / "EBOOT.PBP")]
    with (work / "headless.log").open("w", encoding="utf-8") as log:
        rc = subprocess.run(cmd, env={"HOME": str(work / "home")}, stdout=log, stderr=log, check=False)
    timed_out = any(x.startswith("TIMEOUT") for x in (work / "headless.log").read_text(errors="replace").splitlines())
    res = _results(game / "slice.txt")
    trace = game / "trace.txt"
    run = hr.parse(trace.read_text(encoding="utf-8").splitlines() if trace.is_file() else [])
    units = {i: f"{h:016x}" for h, i in d.units.items()}
    doc: dict[str, Any] = {"exit": rc.returncode, "timed_out": timed_out, "results": res}
    doc["trace"] = hr.compare(run.ops, steps, units)
    host = out / "hostrun.txt"
    if host.is_file():  # the dumps' clock: the host run's ops, which the EBOOT's must equal (INV-SCR-4)
        doc["host"] = hr.same_run(run.ops, hr.parse(host.read_text(encoding="utf-8").splitlines()).ops)
    t = doc["trace"]
    assert isinstance(t, dict)
    doc["ok"] = (
        rc.returncode == 0
        and not timed_out
        and res.get("done") == "1"
        and res.get("error") == "US_OK"
        and t["equal"]
        and doc.get("host", {}).get("equal", True)
        and res.get("stalls") == "0"
        and res.get("clip_misses") == "0"
        and res.get("underruns") == "0"
    )
    (out / "smoke.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return doc


def _site_of(points: dict[int, ex.Point], line: int) -> str:
    p = points.get(line)
    return f"{p.file}:{p.off:#x}" if p is not None else "?"


def _tpix_summary(verdicts: list[Any], points: dict[int, ex.Point]) -> dict[str, Any]:
    """The verdicts' counts: excluded by name, compared and passed by kind of point and by unit, the failing kinds'
    median numbers, the worst failing frames by site."""
    from collections import Counter
    from statistics import median

    def kind(v: Any) -> str:
        return points[v.line].label.split(":")[0]

    def cls(v: Any) -> str:
        return "transition" if v.transition else "static-minified" if v.minified else "static"

    compared = [v for v in verdicts if v.cls == "compared"]
    fails = [v for v in compared if not v.passed]
    by_kind: dict[str, Counter[str]] = {"pass": Counter(), "fail": Counter()}
    by_unit: dict[str, Counter[str]] = {"pass": Counter(), "fail": Counter()}
    by_class: dict[str, Counter[str]] = {"pass": Counter(), "fail": Counter()}
    for v in compared:
        by_kind["pass" if v.passed else "fail"][kind(v)] += 1
        by_unit["pass" if v.passed else "fail"][points[v.line].file] += 1
        by_class["pass" if v.passed else "fail"][cls(v)] += 1
    numbers = {
        k: {
            "mean_median": median(v.mean for v in fails if kind(v) == k),
            "p99_median": median(v.p99 for v in fails if kind(v) == k),
            "off_median": median(v.off for v in fails if kind(v) == k),
        }
        for k in sorted({kind(v) for v in fails})
    }
    worst = sorted(fails, key=lambda v: -v.mean)[:15]
    return {
        "excluded": dict(Counter(v.cls for v in verdicts if v.cls != "compared")),
        "compared": len(compared),
        "passed": len(compared) - len(fails),
        "by_kind": {k: dict(c) for k, c in by_kind.items()},
        "by_class": {k: dict(c) for k, c in by_class.items()},
        "by_unit": {k: dict(c) for k, c in by_unit.items()},
        "failing_numbers": numbers,
        "worst": [
            {"site": _site_of(points, v.line), "label": kind(v), "mean": v.mean, "p99": v.p99, "off": v.off}
            for v in worst
        ],
    }


def cmd_tpix(a: argparse.Namespace) -> dict[str, Any]:
    from multiprocessing import Pool

    from slicekit import tpix

    out = _out(a.out)
    ref = _existing(a.ref, "the reference run", True)
    dumps = _existing(
        str(out / "ppsspp" / "home" / ".ppsspp" / "PSP" / "GAME" / "utsusemi_slice" / "dumps.bin"), "dumps"
    )
    points = {p.line: p for p in ex.read_points(_existing(str(ref / "points.txt"), "points"))}
    shots = tpix.manifest(_existing(str(ref / "frames" / "manifest.jsonl"), "the reference's manifest"))
    pics = [
        x.split() for x in _existing(str(out / "pictures.txt"), "pictures").read_text(encoding="utf-8").splitlines()
    ]
    en = frozenset(int(x[0]) for x in pics if x[2] == "1")
    no_alpha = frozenset(int(x[0]) for x in pics if x[3] == "0")
    failures = _out(a.failures)
    jobs, missing = [], 0
    records: dict[int, list[int]] = {}
    for line, at in tpix.dump_offsets(dumps):  # a point's records: its own, between its neighbours when dumped
        records.setdefault(line, []).append(at)
    for line, ats in records.items():
        shot = shots.get(line)
        if shot is None or line not in points:
            missing += 1
            continue
        own = ats[len(ats) // 2]
        mid = points[line].label.startswith("mid")
        others = tuple(a for a in ats if a != own)
        jobs.append(tpix.Job(dumps, own, ref / "frames" / str(shot["png"]), mid, failures, en, no_alpha, others))
    with Pool(a.workers, lifetime.worker) as pool:
        verdicts = pool.map(tpix.judge, jobs, chunksize=4)
    with (out / "tpix.jsonl").open("w", encoding="utf-8") as f:
        for v in verdicts:
            f.write(json.dumps({**v.__dict__, "site": _site_of(points, v.line), "label": points[v.line].label}) + "\n")
    doc = _tpix_summary(verdicts, points)
    doc["dumps"], doc["without_reference"], doc["failures_dir"] = len(jobs) + missing, missing, str(failures)
    doc["ok"] = doc["compared"] > 0 and doc["passed"] == doc["compared"]
    (out / "tpix.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return doc


def _minified_job(job: tuple[Path, int, Path]) -> tuple[int, float, float]:
    from slicekit import tpix

    d = tpix.read_dump(job[0], job[1])
    return (d.line, *tpix.minified_errors(d, tpix.read_png(job[2])))


def cmd_minified(a: argparse.Namespace) -> dict[str, Any]:
    from multiprocessing import Pool

    from slicekit import tpix

    out = _out(a.out)
    ref = _existing(a.ref, "the reference run", True)
    model = Path(a.model)
    _out(str(model.parent))
    dumps = _existing(
        str(out / "ppsspp" / "home" / ".ppsspp" / "PSP" / "GAME" / "utsusemi_slice" / "dumps.bin"), "dumps"
    )
    shots = tpix.manifest(_existing(str(ref / "frames" / "manifest.jsonl"), "the reference's manifest"))
    rows = [json.loads(x) for x in _existing(str(out / "tpix.jsonl"), "tpix.jsonl").read_text().splitlines()]
    lines = {r["line"] for r in rows if r["cls"] == "compared" and r["minified"] and not r["transition"]}
    records: dict[int, list[int]] = {}
    for line, at in tpix.dump_offsets(dumps):
        records.setdefault(line, []).append(at)
    own = {line: ats[len(ats) // 2] for line, ats in records.items()}  # a point's own record, between its neighbours
    jobs = [(dumps, own[line], ref / "frames" / str(shots[line]["png"])) for line in sorted(lines)]
    with Pool(a.workers, lifetime.worker) as pool:
        found = pool.map(_minified_job, jobs, chunksize=2)
    doc: dict[str, Any] = {
        "frames": len(found),
        "model_mean_max": round(max((m for _, m, _ in found), default=0.0), 3),
        "model_p99_max": round(max((p for _, _, p in found), default=0.0), 1),
        "frames_over_static_mean": sum(1 for _, m, _ in found if m > gt.CHECK_T_PIX_STATIC_MEAN_MAX),
    }
    model.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    with (out / "minified.jsonl").open("w", encoding="utf-8") as f:
        f.writelines(json.dumps({"line": n, "model_mean": round(m, 3), "model_p99": p}) + "\n" for n, m, p in found)
    return doc


def cmd_guide(a: argparse.Namespace) -> dict[str, Any]:
    out = _out(a.out)
    package = _existing(a.package, "package", True)
    run = gd.parse(_existing(str(out / "hostrun.txt"), "the host run (slice.py hostrun)").read_text().splitlines())
    host = json.loads(_existing(str(out / "hostrun.json"), "the host run's report (slice.py hostrun)").read_text())
    steps = ex.read_steps(_existing(str(out / "steps.jsonl"), "the expected steps (slice.py expect)"))
    d = pkg.directory(package)
    units = {i: f"{h:016x}" for h, i in d.units.items()}
    code = gd.codes(package)
    where = gd.sites(run, steps, units)
    doc = gd.facts(
        run, units, lambda u, w: g.decode(code[u], w)[0], lambda u, w: where.get((u, w), f"{units.get(u, '?')}:w{w}")
    )
    doc["ok"] = bool(host["trace"]["equal"])  # the host run's times are the timeline's
    (out / "guide.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return doc


def closure(
    t: hw.Telemetry, judged: tuple[list[dict[str, Any]], list[hw.Op] | None, dict[int, str]], package: Path, perf: Any
) -> tuple[frozenset[str], dict[int, str]] | None:
    """What the judge's closure reads (ruling LR-318, `slicekit.hw.judged_frames`): the sites the package's cost.json
    accepts and each missed row's site by the one attribution (`slicekit.windowcheck.sites`, over the sites the
    package's site_prices.json draws at: `slicekit.windowcheck.context`); None where the package accepts nothing."""
    ctx = wc.context(package)
    if ctx.accepted is None:
        return None
    steps, host_ops, units = judged
    _, measured = wc.sites(t, wc.paired(t, steps, host_ops), units, set(ctx.drawn), perf)
    return ctx.accepted, wc.miss_sites(measured)


def _hw_verdict(
    out: Path,
    t: hw.Telemetry,
    stream: hw.Stream,
    channel: Path,
    host: tuple[hr.Run | None, Path, tuple[list[dict[str, Any]], list[hw.Op] | None, dict[int, str]]],
    end: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The run judged (`host`: the host run, the package, the steps with the host ops and units the attribution
    pairs)."""
    trace = stream.result()
    doc: dict[str, Any] = {"channel": str(channel), "format": t.format_ok, "start": hw.start(t), "trace": trace}
    doc |= end or {}  # a followed link run's end: "ended", "unloaded" (its hand-over: no run's failure)
    host_run, package, judged = host
    perf = hw.perf_record(channel)
    # window.py's judge's frames: a still miss classed by the host run (LR-296), Stage 3's closure (LR-318)
    doc |= hw.judged_frames(t, host_run, closure(t, judged, package, perf))
    doc["perf"] = perf  # the end record says why a run stopped (lane HWRUN2)
    first = doc["start"] == "first boot"  # the timeline's start (lane HWRUN3)
    doc["ok"] = t.format_ok and first and bool(trace["reanchored_equal"]) and t.end is not None and not t.stops
    (out / "hw.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return doc


def cmd_hw(a: argparse.Namespace) -> dict[str, Any]:
    out = _out(a.out)
    steps = ex.read_steps(_existing(str(out / "steps.jsonl"), "the expected steps (slice.py expect)"))
    d = pkg.directory(_existing(a.package, "package", True))
    units = {i: f"{h:016x}" for h, i in d.units.items()}
    host = out / "hostrun.txt"
    host_run = hr.parse(host.read_text(encoding="utf-8").splitlines()) if host.is_file() else None
    host_ops = host_run.ops if host_run is not None else None
    stop_ops = len(host_ops) if host_ops is not None else len(steps)
    limit = (steps[-1]["end"] if steps else 0) // VBLANK_US + 3600  # the timeline's end and a minute
    script = hw.opening_script(stop_ops, limit)
    stream = hw.Stream(steps, units, host_ops)  # the host run gives the steps their words (the alignment's keys)
    if a.stage:
        folder = _existing(a.stage, "the card folder", True)
        (folder / "pad.txt").write_text(script, encoding="utf-8")
        return {"staged": str(folder / "pad.txt"), "stop_ops": stop_ops, "limit_frames": limit}
    if a.channel:
        channel = _existing(a.channel, "the channel folder", True)
        t = hw.parse(_existing(str(channel / hw.TELEMETRY), "the telemetry").read_text(encoding="utf-8").splitlines())
        for op in t.ops:
            stream.feed(op)
        return _hw_verdict(out, t, stream, channel, (host_run, Path(a.package), (steps, host_ops, units)))
    if not a.eboot:
        raise UsageError("hw needs --eboot (PSPLink), --channel or --stage")
    eboot = _existing(a.eboot, "the frame-counter build's EBOOT (engine/tests/psp/perf)")
    root = lk.LINK_ROOT
    with lk.hold(root, "slice.py hw", a.port) as held:  # the link's lock for the run (tools/psp.sh's guard)
        if not lk.listening(a.port):
            lk.server_start(root, a.port)
        if lk.answers(a.port) is None:
            raise MissingError("PSPLink does not answer (start it on the PSP and connect the USB cable)")
        run = lk.stage(eboot, root, a.on_card or str(Path(a.package).resolve()))
        held.note(run=str(run.folder))
        (run.folder / "pad.txt").write_text(script, encoding="utf-8")
        outs = [lk._connect(a.port + lk.STDOUT), lk._connect(a.port + lk.STDERR)]  # before the start: all of it
        sh = lk.Shell(a.port)
        try:
            followed, end = _hw_follow(a, (sh, outs), run, stream)
        finally:
            sh.close()
            for s in outs:
                if s is not None:
                    s.close()
        if followed is None:
            return {"ok": False, "run": str(run.folder), **end}
    return _hw_verdict(out, followed, stream, run.folder, (host_run, Path(a.package), (steps, host_ops, units)), end)


# how long a link run's end may take after its end row: the giving back and the unload (ruling LR-257)
END_WAIT_S = 90.0


def _hw_follow(
    a: argparse.Namespace, conn: tuple[lk.Shell, list[Any]], run: lk.Run, stream: hw.Stream
) -> tuple[hw.Telemetry | None, dict[str, Any]]:
    """The build loaded on the held shell (refused while a previous run of it is still loaded: it parked or hung), its
    telemetry followed to its end row (or `--seconds`), then its end as a link run ends: its unload's line and its
    module gone from PSPLink's list (pspkit.ops.end_of). The telemetry, None when it never loaded, and the end's facts
    (or why it did not load)."""
    sh, outs = conn
    module = run.doc["module"]
    if ops.still_loaded(sh, module):
        return None, {"error": f"a previous run of {module} is still loaded (it parked or hung): `tools/psp.sh reset`"}
    reply = sh.command(["ld", run.prx, *run.args])
    if not reply.ok or reply.text.startswith("Failed"):
        return None, {"error": reply.text.strip()}
    t = hw.Telemetry()
    for line in hw.tail(run.folder / hw.TELEMETRY, a.seconds):
        t.add(line)
        if line.startswith("op ") and t.ops:
            said = stream.feed(t.ops[-1])
            if said:
                print(f"slice.py hw: {said}", file=sys.stderr)
        elif line.startswith("stop "):
            print(f"slice.py hw: stopped: {line[5:]}", file=sys.stderr)
    if t.end is None:
        return t, {}  # followed for --seconds, or it stopped: its end is not awaited
    seen, gone = ops.end_of(sh, a.port, outs, run.folder / "output.log", END_WAIT_S, ops.module_uid(reply.text))
    return t, {"ended": seen.ended, "unloaded": gone}


def cmd_hwcheck(a: argparse.Namespace) -> dict[str, Any]:
    problems = hw.mechanics(_existing(a.channel, "the channel folder", True), a.presses, a.dumps, a.direct, a.link)
    return {"channel": a.channel, "problems": problems, "ok": not problems}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="slice.py", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("expect", help="the converter's timeline of the opening's session and the dump times")
    for name in ("--game", "--data", "--package", "--out"):
        e.add_argument(name, required=True)
    e.add_argument("--en-game", help="the EN copy (none: the Steam mode, --game the EN copy alone)")
    e.add_argument("--fonts", default=str(FONTS))
    h = sub.add_parser("hostrun", help="the host run on the package against the expected steps")
    h.add_argument("--package", required=True)
    h.add_argument("--out", required=True)
    h.add_argument("--ref", help="the reference run's folder (tools/tpix_ref.py): the dumps on our run's clock")
    m = sub.add_parser("smoke", help="the test EBOOT in PPSSPPHeadless on the package")
    for name in ("--eboot", "--package", "--out"):
        m.add_argument(name, required=True)
    m.add_argument("--timeout", type=int, help="PPSSPPHeadless's timeout in seconds (default: from the steps' frames)")
    t = sub.add_parser("tpix", help="the dumped frames against the reference's (T-PIX)")
    for name in ("--ref", "--out", "--failures"):
        t.add_argument(name, required=True)
    t.add_argument("--workers", type=int, default=6)
    n = sub.add_parser("minified", help="the variant chain's model against the reference (T-PIX's minified class)")
    for name in ("--ref", "--out", "--model"):
        n.add_argument(name, required=True)
    n.add_argument("--workers", type=int, default=6)
    gu = sub.add_parser("guide", help="the owner's guide facts for Check 3 from the host run and the package")
    gu.add_argument("--package", required=True)
    gu.add_argument("--out", required=True)
    hwp = sub.add_parser("hw", help="the opening on the PSP: the frame-counter build's telemetry against the timeline")
    hwp.add_argument("--package", required=True)
    hwp.add_argument("--out", required=True)
    hwp.add_argument("--eboot", help="the frame-counter build's EBOOT.PBP: run it through PSPLink")
    hwp.add_argument("--on-card", help="the package's folder on the PSP (ms0:/PSP/GAME/<folder>/); else PKG over USB")
    hwp.add_argument("--seconds", type=float, default=0.0, help="how long to follow the run (0: to its QUIT)")
    hwp.add_argument("--port", type=int, default=lk.BASE_PORT, help="usbhostfs_pc's base port")
    hwp.add_argument("--channel", help="a finished channel folder (the card's title folder, fetched)")
    hwp.add_argument("--stage", help="write the pad script into this card folder")
    hc = sub.add_parser("hwcheck", help="the channel's own working in a finished channel folder")
    hc.add_argument("--channel", required=True)
    hc.add_argument("--presses", type=int, required=True)
    hc.add_argument("--dumps", type=int, required=True)
    hc.add_argument("--direct", type=int, help="the unit the pad script's session started at directly")
    hc.add_argument("--link", action="store_true", help="a link run: its end gave everything back and unloaded itself")
    for s in (e, h, m, t, n, gu, hwp, hc):
        s.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    try:
        cmds = {
            "expect": cmd_expect,
            "hostrun": cmd_hostrun,
            "smoke": cmd_smoke,
            "tpix": cmd_tpix,
            "minified": cmd_minified,
            "guide": cmd_guide,
            "hw": cmd_hw,
            "hwcheck": cmd_hwcheck,
        }
        with lifetime.sigterm_exits():  # a stopped run stops its pool and the runs it started
            doc = cmds[a.cmd](a)
    except UsageError as err:
        print(f"slice.py: {err}", file=sys.stderr)
        return 2
    except (MissingError, pkg.PackageError, lk.LinkError) as err:
        print(f"slice.py: {err}", file=sys.stderr)
        return 3
    except ex.EntryError as err:
        print(f"slice.py: {err}", file=sys.stderr)
        return 1
    print(json.dumps(doc, indent=None if a.json else 1))
    return 0 if doc.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
