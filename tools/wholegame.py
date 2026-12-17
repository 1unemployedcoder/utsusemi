# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The host runtime over every path of the real package: every session the converter's pass 9 runs (its
minimum-reading sessions from every unit with the covering choosers, then the remainder's from the whole-game
replay's entry states) run by the host runtime and compared with `ir.timeline` (T-HOSTRUN on the whole game).

    wholegame.py sessions --game JP [--en-game EN] --data DATA_OUT --package PKG --out RUN [--fresh] [--json]
    wholegame.py run --package PKG --out RUN [--mode M] [--workers N] [--only K,K...] [--json]
    wholegame.py ppsspp --package PKG --out RUN [--mode M] [--workers N] [--only K,K...] [--eboot EBOOT.PBP] [--json]
    wholegame.py smoke --out RUN [--eboot EBOOT.PBP] [--json]
    wholegame.py gepaths --package PKG --out RUN [--json]
    wholegame.py gepass --package PKG --out RUN [--workers N] [--only K,K...] [--eboot EBOOT.PBP] [--json]

`sessions` runs `convert`'s middle again over the copies (data-check's inputs under DATA_OUT, as tools/slice.py's
`expect`) with pass 9's sessions recorded (`slicekit.whole.Recorder`; the middle and the sessions are kept in
RUN/middle.pkl and reused unless `--fresh`), then each distinct session on the package's units at the planning pacing
(`slicekit.whole.expected`): RUN/steps/<k>.txt, RUN/plans/<k>.txt (test_play.c `hostrun ... plan`), RUN/sessions.jsonl.
`run` builds the host test program (tools/engine-check.mk) and runs every session's plan on the package in PKG
(auto mode, the loader every frame), `--workers` at a time, each compared with its steps as its output streams
(`slicekit.whole.Compare`): RUN/results.jsonl (a row per session) and RUN/whole.json (the classes of difference with
counts and first sites, `slicekit.whole.summary`).
`ppsspp` does what `run` does and runs each session again, at the same time, in PPSSPPHeadless: the whole game's test
EBOOT (engine/tests/psp/whole, built here: the runtime on the PSP's CPU, firmware and threads, no list given to the
GE) on an emulated card of each worker's own under RUN/ppsspp (the package's files hard-linked, a first boot's card
for every session), with the session's plan; its trace and capture CRCs are compared with the host run's
(`slicekit.ppsspp`), its end and counters with the host run's: RUN/ppsspp.jsonl (a row per session: the host run's
result against the timeline and the EBOOT's against the host run) and RUN/ppsspp.json (both folded, the CRC-equal
share, the frames, the time). A differing session keeps both traces (RUN/traces/<k>.host.txt and <k>.emu.txt); at most
PPSSPP_WORKERS_MAX emulators run at once; `--eboot` names a built EBOOT instead.
`--mode` (`run`, `ppsspp`) runs every session with a skip key instead of the timeline's auto mode (the skip check,
`slicekit.skip`: `held`, `first`, `onoff` of engine/tests/us_test_skip.h, skip unread on): the host runs have no
timeline to pair with; a panic, an end other than US_OK, or a state at a CHOICE or at the end other than the same
session's auto run's (RUN/results.jsonl, `run` without `--mode`: T-SKIP-EQ) is a finding: RUN/results-<mode>.jsonl and
RUN/skip-<mode>.json; with `ppsspp` the EBOOT runs the same key (its plan's `mode` line) and its trace is compared with
the host run's as in auto mode, but for the residency counters (in skip mode reading falls behind the loader by design,
each run's loader its own): RUN/ppsspp-<mode>.jsonl and RUN/ppsspp-<mode>.json.
`smoke` is `ppsspp` on a synthetic session (the gate's, engine/tests/psp/whole `smoke`): the converter's synthetic audio
scenario (sounds, a message, a choice, a menu, a call, a movie) packaged into RUN/pkg with its save points, one session
of it entered with a state (a work word the start clears, the flag that offers the menu's second button) and two answers
(the choice's second option, the menu's back) in RUN (`slicekit.synth`); ok when the host run equals the timeline and
the EBOOT's run equals the host run, captures compared among them; then the same session with the skip check's key
(SMOKE_SKIP, `--mode`), ok when neither run has a finding and the EBOOT's equals the host run; then the GE pass on that
session (below), ok when every path's frame was drawn by the GE without a finding.
`gepaths` runs pass 9's sessions (RUN/middle.pkl) on the timeline again and writes each one's first use of every render
path and every unit's first frame (`slicekit.gepass`): RUN/ge/paths.json, RUN/ge/firsts.jsonl. `gepass` chooses the
sessions that cover every path (`slicekit.gepass.cover`) and runs each in PPSSPPHeadless with the GE off but within a
second before each dump (a path's first use, a unit's first frame), its trace against the timeline: RUN/ge/runs.jsonl,
RUN/ge/gepass.json (the paths covered, the findings, the frames, the time), the dumps the GE drew as pictures in
RUN/snapshots/k<session>/<path>.png (game frames: outside the repository, for the owner).

Everything written lies outside the repository; nothing printed names game data (units by hash, counts only).
Exit 0 ok, 1 failed, 2 usage, 3 a missing input."""

from __future__ import annotations

import argparse
import json
import os
import pickle
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from multiprocessing.managers import SyncManager

from utsusemi import common
from utsusemi.common import lifetime, runner

from slicekit import expect as ex
from slicekit import gepass as gp
from slicekit import hostrun as hr
from slicekit import package as pkg
from slicekit import ppsspp as pp
from slicekit import skip, whole

ROOT = Path(__file__).resolve().parents[1]
FONTS = ROOT / ".tools" / "fonts"
HEADLESS = ROOT / ".tools" / "ppsspp" / "PPSSPPHeadless"
MIDDLE = "middle.pkl"
PPSSPP_WORKERS_MAX = 8  # emulators at once: the Mac stays usable beside the other lanes' work (brief 425)
NICE = 10  # the ppsspp workers' niceness: the same end
SMOKE_SKIP = "onoff"  # the smoke's skip key (`slicekit.skip`): skip turned on and off within the session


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


def _log(text: str) -> None:
    print(f"wholegame: {text}", file=sys.stderr, flush=True)


def _middle(c: ex.Copies, out: Path, fresh: bool) -> tuple[Any, ...]:
    """`convert`'s middle with pass 9's sessions recorded, kept in RUN/middle.pkl (reused unless `fresh`)."""
    from utsusemi.cli import preload

    path = out / MIDDLE
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 100_000))  # the IR's nesting, pickled
    if path.is_file() and not fresh:
        with path.open("rb") as f:
            return tuple(pickle.load(f))  # our own file, written below
    (out / "ir").mkdir(exist_ok=True)
    with whole.Recorder(preload) as rec:
        game, layouts, resolver, planned = ex.middle(c, out / "ir")
    got = (game, layouts, resolver, planned, rec.sessions)
    with path.open("wb") as f:
        pickle.dump(got, f, protocol=pickle.HIGHEST_PROTOCOL)
    return got


def cmd_sessions(a: argparse.Namespace) -> dict[str, Any]:
    from utsusemi.cli import timeline
    from utsusemi.ir import timeline as tl

    out = _out(a.out)
    c = ex.Copies(
        _existing(a.game, "JP copy", True),
        _existing(a.en_game or a.game, "EN copy", True),  # none: the Steam mode, the EN copy alone
        _existing(a.data, "DATA_OUT", True),
        _existing(a.fonts, "fonts", True),
    )
    t0 = time.monotonic()
    game, layouts, resolver, planned, recorded = _middle(c, out, a.fresh)
    t1 = time.monotonic()
    d = pkg.directory(_existing(a.package, "package", True))  # after the middle, kept for a run once it exists
    units, seen = ex.packaged(planned, d)
    clock = tl.Timeline(units, timeline.planning_pacing(game, resolver, layouts), game.menus, seen=seen)
    sessions = whole.unique(recorded)
    roots = {s.root: d.units[common.fnv1a64(s.root.encode("utf-8"))] for s in sessions}
    rows = whole.expected(sessions, clock, roots, out, _log)
    with (out / "sessions.jsonl").open("w", encoding="utf-8") as f:
        f.writelines(json.dumps(r) + "\n" for r in rows)
    doc: dict[str, Any] = {
        "recorded": len(recorded),
        "kept": sum(1 for s in recorded if s.kept),
        "remainder": sum(1 for s in recorded if s.remainder),
        "sessions": len(rows),
        "roots": len(roots),
        "steps": sum(r["steps"] for r in rows),
        "ops": sum(r["ops"] for r in rows),
        "virtual_hours": round(sum(r["end_us"] for r in rows) / 3.6e9, 1),
        "longest_hours": round(max((r["end_us"] for r in rows), default=0) / 3.6e9, 2),
        "answers_disagree": sum(1 for r in rows if not r["answers_agree"]),
        "timeline_errors": sum(1 for r in rows if r["timeline_error"]),
        "seconds": {"middle": round(t1 - t0), "timelines": round(time.monotonic() - t1)},
    }
    (out / "sessions.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return doc


def _test_play(build: Path) -> Path:
    exe = build / "host" / "test_play"
    cmd = [str(runner.resolve("gmake")), "-s", "-f", str(ROOT / "tools" / "engine-check.mk"), f"OUT={build}", str(exe)]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return exe


# number, test_play, package, root, plan, steps, units, mode (AUTO: the timeline's auto mode; else a skip key of
# `slicekit.skip.MODES`)
Job = tuple[int, str, str, int, str, str, dict[int, str], str]
AUTO = "auto"


def _host(job: Job, tee: Path | None = None) -> tuple[whole.Compare, int]:
    """Session `job`'s host run (test_play `hostrun <package> <root> <mode> 1 plan <plan>`) compared with its steps as
    its output streams (in auto mode; with a skip key, with none), its lines both runs print
    (`slicekit.ppsspp.comparable`) written to `tee`; the comparison and the exit code. The run is killed past its plan's
    bound (`slicekit.ppsspp.timeout_s`): its end is then TIMEOUT, a finding; and with whatever stops this process."""
    k, exe, package, root, plan, steps, units, mode = job
    cmp = whole.Compare(k, whole.read_steps(Path(steps)) if mode == AUTO else iter(()), units)
    cmd = [exe, "hostrun", package, str(root), mode, "1", "plan", plan]
    fired = threading.Event()
    with (
        subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1 << 20, start_new_session=True
        ) as p,
        (tee if tee is not None else Path(os.devnull)).open("w", encoding="utf-8") as f,
    ):

        def stop() -> None:
            fired.set()
            hr.kill(p)

        bound = threading.Timer(pp.timeout_s(Path(plan).read_text(encoding="utf-8")), stop)
        bound.start()
        try:
            assert p.stdout is not None
            for line in p.stdout:
                cmp.line(line)
                if tee is not None and pp.comparable(line):
                    f.write(line)
            code = p.wait()
        except BaseException:
            hr.kill(p)
            raise
        finally:
            bound.cancel()
    if fired.is_set():
        cmp.end = hr.TIMEOUT
    return cmp, code


def run_one(job: Job) -> dict[str, Any]:
    """One session's host run compared with its steps as its output streams."""
    t0 = time.monotonic()
    cmp, code = _host(job)
    return {**cmp.result(code), "seconds": round(time.monotonic() - t0, 1)}


_WORKER: dict[str, pp.Card] = {}  # a ppsspp worker's emulated card (`_card_init`)


def _manager() -> SyncManager:
    """The workers' shared queue's server, started: its process ends with this one (`lifetime.worker`)."""
    m = SyncManager()
    m.start(lifetime.worker)
    return m


def _card_init(cards: Any, eboot: str, package: str) -> None:
    """A ppsspp worker's start: its card (a folder from the queue `cards`) staged with the EBOOT and the package; the
    worker and the runs it starts yield the CPU to the Mac's other work (nice NICE)."""
    os.nice(NICE)
    card = pp.Card(Path(cards.get()))
    card.stage(Path(eboot), Path(package))
    _WORKER["card"] = card


def ppsspp_one(job: tuple[Job, str]) -> dict[str, Any]:
    """One session run by the host (against its steps) and, at the same time, by the EBOOT in PPSSPPHeadless on the
    worker's card (a first boot's, the session's plan beside the EBOOT); the EBOOT's trace compared with the host
    run's (`slicekit.ppsspp`). A differing session's two traces stay in RUN/traces."""
    (k, exe, package, root, plan, steps, units, mode), traces = job
    card = _WORKER["card"]
    host_plan = Path(plan).read_text(encoding="utf-8")
    card.fresh(pp.plan_text(root, host_plan, None if mode == AUTO else mode))
    t0 = time.monotonic()
    log = card.home / "headless.log"
    cmd = [str(HEADLESS), "--graphics=software", f"--timeout={pp.timeout_s(host_plan)}", str(card.game / "EBOOT.PBP")]
    host_trace = Path(traces) / f"{k}.host.txt"
    with log.open("w", encoding="utf-8") as out:
        emu = subprocess.Popen(cmd, env={"HOME": str(card.home)}, stdout=out, stderr=subprocess.STDOUT)
        try:
            cmp, code = _host((k, exe, package, root, plan, steps, units, mode), host_trace)
            host = {**cmp.result(code), "seconds": round(time.monotonic() - t0, 1)}
        finally:
            emu_code = emu.wait()
    timed_out = any(x.startswith("TIMEOUT") for x in log.read_text(encoding="utf-8", errors="replace").splitlines())
    emu_trace = card.game / pp.TRACE
    emu_trace.touch()
    with host_trace.open(encoding="utf-8") as h, emu_trace.open(encoding="utf-8") as e:
        c = pp.compare(k, h, e, lambda u, w: cmp.where.get((u, w), f"{units.get(u, '?')}:w{w}"))
    row = pp.verdict(k, c, pp.results(card.game / pp.RESULTS), host, emu_code, timed_out, residency=mode == AUTO)
    if row["equal"]:
        host_trace.unlink()
    else:
        shutil.copyfile(emu_trace, Path(traces) / f"{k}.emu.txt")
    seconds = round(time.monotonic() - t0, 1)
    return {"k": k, "root": units.get(root, "?"), "host": host, "emu": {**row, "seconds": seconds}}


def _jobs(a: argparse.Namespace, out: Path, package: Path) -> tuple[list[dict[str, Any]], list[Job]]:
    """The sessions (RUN/sessions.jsonl) and the jobs of those to run (`--only`; none whose timeline failed), the
    longest first, with the host test program built."""
    d = pkg.directory(package)
    units = {i: f"{h:016x}" for h, i in d.units.items()}
    rows = [
        json.loads(x)
        for x in _existing(str(out / "sessions.jsonl"), "the sessions (wholegame.py sessions)").read_text().splitlines()
    ]
    only = {int(x) for x in a.only.split(",")} if a.only else None
    todo = [r for r in rows if not r["timeline_error"] and (only is None or r["k"] in only)]
    exe = _test_play(ROOT / "build" / "wholegame-host")
    jobs = [
        (
            r["k"],
            str(exe),
            str(package),
            r["root_index"],
            str(out / "plans" / f"{r['k']}.txt"),
            str(out / "steps" / f"{r['k']}.txt"),
            units,
            a.mode,
        )
        for r in sorted(todo, key=lambda r: -int(r["end_us"]))
    ]
    return rows, jobs


def _auto_rows(out: Path) -> dict[int, dict[str, Any]]:
    """The auto runs' host results by session, their states (T-SKIP-EQ): RUN/results.jsonl (`run` without `--mode`),
    else the host runs of RUN/ppsspp.jsonl (`ppsspp` without it)."""
    if (out / "results.jsonl").is_file():
        rows = [json.loads(x) for x in (out / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    else:
        path = _existing(str(out / "ppsspp.jsonl"), "the auto runs (wholegame.py run or ppsspp without --mode)")
        rows = [json.loads(x)["host"] for x in path.read_text(encoding="utf-8").splitlines()]
    return {int(r["k"]): r for r in rows}


def _judged(row: dict[str, Any], auto: Mapping[int, Mapping[str, Any]]) -> dict[str, Any]:
    """A skip run's host result with its verdict against the session's auto run (`slicekit.skip.verdict`)."""
    return {**row, "skip": skip.verdict(row, auto.get(int(row["k"])))}


def cmd_run(a: argparse.Namespace) -> dict[str, Any]:
    from multiprocessing import Pool

    out = _out(a.out)
    package = _existing(a.package, "package", True)
    auto = _auto_rows(out) if a.mode != AUTO else {}
    rows, jobs = _jobs(a, out, package)
    results = []
    name = "results.jsonl" if a.mode == AUTO else f"results-{a.mode}.jsonl"
    with (out / name).open("w", encoding="utf-8") as f, Pool(a.workers, lifetime.worker) as pool:
        for n, got in enumerate(pool.imap_unordered(run_one, jobs), start=1):
            res = got if a.mode == AUTO else _judged(got, auto)
            f.write(json.dumps(res) + "\n")
            f.flush()
            results.append(res)
            good = sum(1 for r in results if (r["equal"] if a.mode == AUTO else r["skip"]["ok"]))
            _log(f"{n}/{len(jobs)} sessions run ({good} {'equal' if a.mode == AUTO else 'without a finding'})")
    if a.mode != AUTO:
        doc = {"mode": a.mode, **skip.summary(results, len(rows))}
        doc["ok"] = doc["ok"] == doc["run"] == len(rows)
        (out / f"skip-{a.mode}.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
        return doc
    doc = whole.summary(results, {int(r["k"]): r for r in rows})
    doc["ok"] = doc["equal"] == doc["run"] == len(rows)
    (out / "whole.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return doc


def _whole_eboot(build: Path) -> Path:
    """The whole game's test EBOOT (engine/tests/psp/whole) built into `build`."""
    cmd = [str(runner.resolve("gmake")), "-s", "-C", str(ROOT / "engine" / "tests" / "psp" / "whole"), f"OUT={build}"]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return build / "EBOOT.PBP"


def cmd_ppsspp(a: argparse.Namespace) -> dict[str, Any]:
    from multiprocessing import Pool

    if not 1 <= a.workers <= PPSSPP_WORKERS_MAX:
        raise UsageError(f"--workers: 1 to {PPSSPP_WORKERS_MAX} emulators at once")
    out = _out(a.out)
    package = _existing(a.package, "package", True)
    _existing(str(HEADLESS), "PPSSPPHeadless (tools/build-ppsspp-headless.sh)")
    t0 = time.monotonic()
    auto = _auto_rows(out) if a.mode != AUTO else {}
    rows, jobs = _jobs(a, out, package)
    eboot = _existing(a.eboot, "the EBOOT") if a.eboot else _whole_eboot(ROOT / "build" / "wholegame-ppsspp")
    traces = out / "traces"
    shutil.rmtree(traces, ignore_errors=True)
    traces.mkdir()
    results: list[dict[str, Any]] = []
    with _manager() as m:
        cards = m.Queue()
        for i in range(a.workers):
            cards.put(str(out / "ppsspp" / f"w{i}"))
        name = "ppsspp.jsonl" if a.mode == AUTO else f"ppsspp-{a.mode}.jsonl"
        with (
            (out / name).open("w", encoding="utf-8") as f,
            Pool(a.workers, lifetime.worker, (_card_init, (cards, str(eboot), str(package)))) as pool,
        ):
            for n, got in enumerate(pool.imap_unordered(ppsspp_one, [(j, str(traces)) for j in jobs]), start=1):
                res = got if a.mode == AUTO else {**got, "host": _judged(got["host"], auto)}
                f.write(json.dumps(res) + "\n")
                f.flush()
                results.append(res)
                emu_equal = sum(1 for r in results if r["emu"]["equal"])
                _log(f"{n}/{len(jobs)} sessions run (host {sum(1 for r in results if r['host']['equal'])} equal to "
                     f"the timeline, PPSSPP {emu_equal} equal to the host)")  # fmt: skip
    emu = pp.summary([r["emu"] for r in results], len(rows))
    if a.mode != AUTO:
        host = skip.summary([r["host"] for r in results], len(rows))
        doc = {"mode": a.mode, "host": host, "ppsspp": emu, "seconds": round(time.monotonic() - t0)}
        doc["ok"] = host["ok"] == host["run"] == emu["equal"] == emu["run"] == len(rows)
        (out / f"ppsspp-{a.mode}.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
        return doc
    host = whole.summary([r["host"] for r in results], {int(r["k"]): r for r in rows})
    doc = {"host": host, "ppsspp": emu, "kohd": _kohd(results, jobs), "seconds": 0}
    doc["seconds"] = round(time.monotonic() - t0)
    doc["ok"] = host["equal"] == host["run"] == emu["equal"] == emu["run"] == len(rows)
    (out / "ppsspp.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return doc


def _kohd(results: list[dict[str, Any]], jobs: list[Job]) -> dict[str, Any]:
    """The fan translation's chapter (the game profile's KoHD files, by their names' hashes, which are their units'):
    its alignment's counts as the profile holds them and its units in the sessions run (`slicekit.ppsspp.chapter`)."""
    from utsusemi.bgi import profile

    summary = json.loads((profile.PROFILE_DIR / "alignment" / "summary.json").read_text(encoding="utf-8"))
    kohd = summary.get("kohd") or {}
    files = {str(kohd["file"]): kohd.get("counts", {})} if "file" in kohd else {}
    hashes = (k for k, v in kohd.items() if isinstance(v, dict) and len(k) == 16 and set(k) <= set("0123456789abcdef"))
    files.update({k: kohd[k].get("counts", {}) for k in hashes})  # the files the chapter's lines also fill
    units = jobs[0][6] if jobs else {}
    return {"alignment": files, "units": pp.chapter(results, units, files)}


def ge_firsts(clock: Any, units: Mapping[str, Any], sessions: Sequence[whole.Session], out: Path) -> dict[str, Any]:
    """Each session's first use of every render path and unit's first frame on the timeline `clock` (its units by name
    `units`; RUN/sessions.jsonl's rows give each session's end): RUN/ge/paths.json and RUN/ge/firsts.jsonl."""
    rows = [json.loads(x) for x in (out / "sessions.jsonl").read_text(encoding="utf-8").splitlines()]
    (out / "ge").mkdir(exist_ok=True)
    ids: dict[tuple[str, str], int] = {}
    with (out / "ge" / "firsts.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            if r["timeline_error"]:
                continue
            s = sessions[int(r["k"])]
            choose, _ = whole.replaying(s.taken)
            got = gp.firsts(clock.run(s.root, choose, saved=dict(s.saved)), units, ex.hashed, int(r["end_us"]))
            firsts = [[ids.setdefault(p, len(ids)), t] for p, t in sorted(got.items(), key=lambda kv: (kv[1], kv[0]))]
            f.write(json.dumps({"k": r["k"], "firsts": firsts}) + "\n")
    paths = [list(p) for p in ids]
    (out / "ge" / "paths.json").write_text(json.dumps({"paths": paths}), encoding="utf-8")
    keys = {key for _, key in ids}
    return {"sessions": len(rows), "paths": len(ids), "units": len({u for u, _ in ids}), "keys": len(keys) - 1}


def cmd_gepaths(a: argparse.Namespace) -> dict[str, Any]:
    from utsusemi.cli import timeline
    from utsusemi.ir import timeline as tl

    out = _out(a.out)
    d = pkg.directory(_existing(a.package, "package", True))
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 100_000))  # the IR's nesting, pickled
    with _existing(str(out / MIDDLE), "the middle (wholegame.py sessions)").open("rb") as f:
        game, layouts, resolver, planned, recorded = pickle.load(f)  # our own file (wholegame.py sessions)
    units, seen = ex.packaged(planned, d)
    clock = tl.Timeline(units, timeline.planning_pacing(game, resolver, layouts), game.menus, seen=seen)
    return ge_firsts(clock, units, whole.unique(recorded), out)


def gepass_one(job: tuple[int, str, list[int], str, dict[int, str], str]) -> dict[str, Any]:
    """One GE run on the worker's card: the plan's session to its last dump, the GE on within a second before each;
    its trace against the timeline's steps, its dumps the GE drew as pictures."""
    k, plan, planned, steps, units, snaps = job
    card = _WORKER["card"]
    card.fresh(plan)
    t0 = time.monotonic()
    times = [int(x.split()[1]) for x in plan.splitlines() if x.startswith("dump ")]
    log = card.home / "headless.log"
    cmd = [str(HEADLESS), "--graphics=software", f"--timeout={gp.timeout_s(times)}", str(card.game / "EBOOT.PBP")]
    with log.open("w", encoding="utf-8") as out:
        code = subprocess.run(cmd, env={"HOME": str(card.home)}, stdout=out, stderr=subprocess.STDOUT, check=False)
    timed_out = any(x.startswith("TIMEOUT") for x in log.read_text(encoding="utf-8", errors="replace").splitlines())
    cmp = whole.Compare(k, whole.read_steps(Path(steps)), units)
    trace = card.game / pp.TRACE
    if trace.is_file():
        with trace.open(encoding="utf-8") as f:
            for line in f:
                cmp.line(line)
    dumps = list(gp.records(card.game / pp.DUMPS))
    folder = Path(snaps) / f"k{k}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    for r in dumps:
        if r.drawn:
            gp.png(folder / f"{r.id}.png", card.game / pp.DUMPS, r)
    res = pp.results(card.game / pp.RESULTS)
    row = gp.verdict(k, planned, dumps, res, cmp.result(code.returncode), code.returncode, timed_out)
    return {**row, "seconds": round(time.monotonic() - t0, 1)}


def cmd_gepass(a: argparse.Namespace) -> dict[str, Any]:
    from multiprocessing import Pool

    if not 1 <= a.workers <= PPSSPP_WORKERS_MAX:
        raise UsageError(f"--workers: 1 to {PPSSPP_WORKERS_MAX} emulators at once")
    out = _out(a.out)
    package = _existing(a.package, "package", True)
    _existing(str(HEADLESS), "PPSSPPHeadless (tools/build-ppsspp-headless.sh)")
    t0 = time.monotonic()
    paths = json.loads(_existing(str(out / "ge" / "paths.json"), "the paths (wholegame.py gepaths)").read_text())
    firsts = [json.loads(x) for x in (out / "ge" / "firsts.jsonl").read_text(encoding="utf-8").splitlines()]
    chosen = gp.cover({int(r["k"]): {int(i): int(t) for i, t in r["firsts"]} for r in firsts})
    only = {int(x) for x in a.only.split(",")} if a.only else None
    rows = {int(r["k"]): r for r in map(json.loads, (out / "sessions.jsonl").read_text().splitlines())}
    units = {i: f"{h:016x}" for h, i in pkg.directory(package).units.items()}
    eboot = _existing(a.eboot, "the EBOOT") if a.eboot else _whole_eboot(ROOT / "build" / "wholegame-ppsspp")
    jobs = []
    for k, new in chosen:
        if only is not None and k not in only:
            continue
        host_plan = (out / "plans" / f"{k}.txt").read_text(encoding="utf-8")
        plan = gp.plan_text(rows[k]["root_index"], host_plan, [(t, i) for i, t in new.items()])
        jobs.append((k, plan, sorted(new), str(out / "steps" / f"{k}.txt"), units, str(out / "snapshots")))
    jobs.sort(key=lambda j: -gp.cost_s([int(x.split()[1]) for x in j[1].splitlines() if x.startswith("dump ")]))
    if only is None:
        shutil.rmtree(out / "snapshots", ignore_errors=True)  # the pass's pictures are those of this pass
    results: list[dict[str, Any]] = []
    with _manager() as m:
        cards = m.Queue()
        for i in range(a.workers):
            cards.put(str(out / "ppsspp" / f"w{i}"))
        with (
            (out / "ge" / "runs.jsonl").open("w", encoding="utf-8") as f,
            Pool(a.workers, lifetime.worker, (_card_init, (cards, str(eboot), str(package)))) as pool,
        ):
            for n, res in enumerate(pool.imap_unordered(gepass_one, jobs), start=1):
                f.write(json.dumps(res) + "\n")
                f.flush()
                results.append(res)
                _log(f"{n}/{len(jobs)} GE runs ({sum(1 for r in results if r['ok'])} without a finding)")
    doc = gp.summary(results, paths["paths"], len(chosen))
    doc["estimate_s"] = round(sum(gp.cost_s(list(new.values())) for _, new in chosen) / a.workers)
    doc["seconds"] = round(time.monotonic() - t0)
    doc["ok"] = only is None and doc["paths_covered"] == doc["paths"] and not doc["findings"]
    (out / "ge" / "gepass.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return doc


def cmd_smoke(a: argparse.Namespace) -> dict[str, Any]:
    from utsusemi.cli import hostrun as hr
    from utsusemi.gen import ops as g
    from utsusemi.gen import params

    from slicekit import synth

    out = _out(a.out)
    shutil.rmtree(out / "pkg", ignore_errors=True)
    (out / "pkg").mkdir()
    scene = hr.audio_scene()
    root = synth.package(scene, out / "pkg", params.BUDGET_POOL_BLOCKS)  # a pool floor the product's app boots with
    state = (((int(g.ValKind.GFLAG), 2), 1), ((int(g.ValKind.LWORK), 5), 9))
    session = whole.Session(scene.units[0][0].name, state, (1, -1), True, True)
    synth.run_folder(scene, root, session, out, _log)
    run = argparse.Namespace(package=str(out / "pkg"), out=str(out), only=None, workers=1, eboot=a.eboot, mode=AUTO)
    doc = cmd_ppsspp(run)
    doc["ok"] = bool(doc["ok"]) and int(doc["ppsspp"]["caps_compared"]) > 0
    doc["skip"] = cmd_ppsspp(argparse.Namespace(**{**vars(run), "mode": SMOKE_SKIP}))  # the skip check's key, both runs
    doc["ok"] = doc["ok"] and bool(doc["skip"]["ok"]) and int(doc["skip"]["host"]["states"]) > 0
    doc["gepaths"] = ge_firsts(synth.clock(scene), {u.name: u for u, _ in scene.units}, [session], out)
    doc["gepass"] = cmd_gepass(run)
    doc["ok"] = doc["ok"] and bool(doc["gepass"]["ok"]) and int(doc["gepass"]["render_paths"]) > 0
    return doc


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="wholegame.py", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sessions", help="pass 9's sessions and their timelines")
    for name in ("--game", "--data", "--package", "--out"):
        s.add_argument(name, required=True)
    s.add_argument("--en-game", help="the EN copy (none: the Steam mode, --game the EN copy alone)")
    s.add_argument("--fonts", default=str(FONTS))
    s.add_argument("--fresh", action="store_true", help="run the middle again even when RUN/middle.pkl exists")
    r = sub.add_parser("run", help="the host runs of the sessions against their timelines")
    e = sub.add_parser("ppsspp", help="the host runs and the EBOOT's in PPSSPPHeadless, against each other")
    for x in (r, e):
        x.add_argument("--package", required=True)
        x.add_argument("--out", required=True)
        x.add_argument("--only", help="the sessions to run, by number (comma-separated)")
        x.add_argument("--mode", choices=(AUTO, *skip.MODES), default=AUTO, help="auto, or the skip check's key")
    r.add_argument("--workers", type=int, default=4)
    e.add_argument("--workers", type=int, default=PPSSPP_WORKERS_MAX, help="emulators at once")
    m = sub.add_parser("smoke", help="ppsspp and the GE pass on a synthetic session (the gate's)")
    m.add_argument("--out", required=True)
    gpa = sub.add_parser("gepaths", help="each session's first use of every render path on the timeline")
    gps = sub.add_parser("gepass", help="the sessions covering every render path, the GE on before each first use")
    for x in (gpa, gps):
        x.add_argument("--package", required=True)
        x.add_argument("--out", required=True)
    gps.add_argument("--workers", type=int, default=PPSSPP_WORKERS_MAX, help="emulators at once")
    gps.add_argument("--only", help="of the sessions chosen, those to run (comma-separated)")
    for x in (e, m, gps):
        x.add_argument("--eboot", help="the whole game's test EBOOT (engine/tests/psp/whole); else built")
    for x in (s, r, e, m, gpa, gps):
        x.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    try:
        cmds = {"sessions": cmd_sessions, "run": cmd_run, "ppsspp": cmd_ppsspp, "smoke": cmd_smoke}
        with lifetime.sigterm_exits():  # a stopped run stops its pool and the runs it started
            doc = {**cmds, "gepaths": cmd_gepaths, "gepass": cmd_gepass}[a.cmd](a)
    except UsageError as err:
        print(f"wholegame.py: {err}", file=sys.stderr)
        return 2
    except (MissingError, pkg.PackageError) as err:
        print(f"wholegame.py: {err}", file=sys.stderr)
        return 3
    print(json.dumps(doc, indent=None if a.json else 1))
    return 0 if doc.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
