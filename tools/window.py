# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Session windows on the PSP (ruling LR-199): the cost model's prices of every frame of every session the PSP can run,
the riskiest windows chosen into a batch of PSP minutes, each run's host run, and the runs on the PSP (or in
PPSSPPHeadless) checked against the host's steps and the model's prediction.

    window.py prices --game JP --en-game EN --data DATA_OUT --package PKG --out RUN [--json]
    window.py select --package PKG --out RUN [--minutes M] [--top K] [--per-class N] [--sites FILE [--batches N]]
                     [--json]
    window.py entry --package PKG --out RUN [--minutes M] [--json]
    window.py host --package PKG --out RUN [--workers N] [--only K,... | --batch B] [--json]
    window.py hw --package PKG --out RUN (--eboot EBOOT.PBP [--on-card PSP_PATH] [--port P] | --channels DIR)
                 [--only K,... | --batch B] [--prices PRICES] [--json]
    window.py ppsspp --package PKG --out RUN --eboot EBOOT.PBP [--only K,... | --batch B] [--from-title] [--json]
    window.py rebase --source RUN0 --package PKG --out RUN [--only K,...] [--json]
    window.py skip --package PKG --out RUN --mode held|first|onoff [--minutes M] [--json]
    window.py hold --package PKG --out RUN --root HASH --word W [--margin N] [--frames F] [--lines K] [--json]
    window.py same --a DIR --b DIR [--json]

`prices` runs `convert`'s middle again over the copies (data-check's inputs under DATA_OUT, as tools/wholegame.py's
`sessions`) with pass 9's sessions and pass 10's observer recorded (`slicekit.window`), keeps the middle and the
sessions in RUN/middle.pkl (tools/wholegame.py's form), writes each site's costliest frame over the whole-game replay
(RUN/sites.json) and every session the PSP can run, by root and entry state with the pad's chooser, priced frame by
frame on the planning pacing (RUN/sessions.jsonl: per site its first and last frame, the model's most GE and CPU, its
classes). `select` takes the riskiest windows into runs that fit M PSP minutes (with `--sites`, exactly the sites of a
to-measure list, lane COSTFIT's to_measure.json, in as many batches of M minutes as it takes, the riskiest classes
first: masked composites, blur and sways, then the cross-fades the owner's 5 % rule keeps original, then the rest;
runs named <batch>.<k>, a step's --batch takes one batch;
RUN/windows.json: per batch its runs, per run its
session, its end, its windows with the model's prediction) and writes each run's files (RUN/runs/<k>/: steps.jsonl,
the packaged timeline of the session's ops that end two seconds before the run's end; plan.txt, the host run's;
run.json; predicted.json, the model's price per site the run reaches); `entry` writes the run `entry`, New game's
session from its start. `host` runs each run's session on the host (test_play `hostrun ... plan`) against its steps
and writes its pad script (pad.txt: a first boot, `session <root>` with its `var` lines, auto mode, each wait
confirmed, QUIT at the session frame of the run's end). `hw` runs the runs back to back on the PSP over PSPLink (or
reads collected channel folders, DIR/<k>/): each loaded and followed on one shell connection held for the run, its
start awaited (a run that never starts is reported with why), and the next loaded only once PSPLink's prompt after
the restart a program's exit makes has come (a load before it is lost: the PSP's run 1 of 2026-12-11); each compared
with its steps past every divergence and its frames with the model's prices by site (`slicekit.windowcheck`); a run
run again replaces its own result in RUN/hw.json; their times by site written with tools/sitetimes.py, by the judge's
own attribution, where it is in the tree (RUN/measured.json, utsusemi-measured/4; else its command in hw.json).
`ppsspp` runs them in PPSSPPHeadless, `--from-title` the entry's session from New game instead; `same` compares two
runs' channel folders (the op rows and the frame dumps): a session started directly against the same session reached
from New game. `skip` writes the run skip-<mode>: New game's session from the title with the whole game's skip
check's key (`--mode`; its host run with the same key must pass, its ops the steps; ruling LR-248). `hold` writes a
held reading (ruling LR-281): a session skipped to a target op, then each line held `--frames` frames
(`slicekit.windowruns`). `rebase` carries
another RUN folder's runs onto this package of the same game (`--source`; its roots by hash, the host run of each plan
here, its steps rebuilt from that run's ops with the source's offsets: equal when every timed op pairs, only untimed
PRELOADs on one side alone; `slicekit.windowcheck.rebase_steps`), with their pad scripts.

Everything written lies outside the repository; nothing printed names game data (units by hash, counts only).
Exit 0 ok, 1 failed, 2 usage, 3 a missing input."""

from __future__ import annotations

import argparse
import json
import pickle
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from utsusemi import common
from utsusemi.common import ConverterError, lifetime, runner

from slicekit import expect as ex
from slicekit import hostrun as hr
from slicekit import hw, whole
from slicekit import package as pkg
from slicekit import ppsspp as pp
from slicekit import window as wn
from slicekit import windowcheck as wc
from slicekit import windowlink as wl
from slicekit import windowruns as wr

ROOT = Path(__file__).resolve().parents[1]
FONTS = ROOT / ".tools" / "fonts"
MIDDLE = "middle.pkl"
# The steps a run is compared on end this long before its QUIT (a run QUITs at its session frame: the players' presses,
# a frame or two each after the oracle's, and a held frame put its virtual time behind the frame count)
COMPARE_MARGIN_US = 2_000_000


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
    print(f"window: {text}", file=sys.stderr, flush=True)


def _where(e: BaseException) -> str:
    """An error by its type and the code's lines it passed (no message: it may name a unit)."""
    frames = traceback.extract_tb(e.__traceback__)[-4:]
    return type(e).__name__ + " at " + " < ".join(f"{Path(f.filename).name}:{f.lineno}" for f in reversed(frames))


def cmd_prices(a: argparse.Namespace) -> dict[str, Any]:
    from utsusemi.cli import preload, timeline
    from utsusemi.ir import clock
    from utsusemi.ir import timeline as tl

    out = _out(a.out)
    c = ex.Copies(
        _existing(a.game, "JP copy", True),
        _existing(a.en_game, "EN copy", True),
        _existing(a.data, "DATA_OUT", True),
        _existing(a.fonts, "fonts", True),
    )
    _existing(a.package, "package", True)
    t0 = time.monotonic()
    (out / "ir").mkdir(exist_ok=True)
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 100_000))  # the IR's nesting, pickled
    with whole.Recorder(preload) as rec, wn.CostRecorder() as crec:
        game, layouts, resolver, planned = ex.middle(c, out / "ir")
    with (out / MIDDLE).open("wb") as f:  # tools/wholegame.py's middle, reusable by its `sessions`
        pickle.dump((game, layouts, resolver, planned, rec.sessions), f, protocol=pickle.HIGHEST_PROTOCOL)
    t1 = time.monotonic()
    _log(f"middle done in {round(t1 - t0)} s; {len(rec.sessions)} sessions recorded")
    observer, res = crec.observer, crec.result
    if observer is None or res is None:
        raise MissingError("pass 10 did not run (the middle stopped before it)")
    pricing = wn.final_pricing(crec.m, observer, crec.pixels, res, crec.shares)
    budget = float(observer.costs.budget_ms)
    rows = []
    for (u, src), (p, st) in sorted(res.worst.items(), key=lambda kv: (-kv[1][0].ge, ex.hashed(kv[0][0]), kv[0][1])):
        flags = wn.frame_flags(st, False, pricing, budget, p.ge, 0)
        rows.append([f"{ex.hashed(u)}:{src:#x}", round(p.ge, 3), round(p.effects_cpu, 3), flags])
    (out / "sites.json").write_text(
        json.dumps({"budget_ms": budget, "classes": list(wn.CLASSES), "sites": rows}), encoding="utf-8"
    )
    pacing = timeline.planning_pacing(game, resolver, layouts)
    clk = tl.Timeline(observer.units, pacing, game.menus, seen=timeline.seen_reads(game, layouts))
    cands = wn.candidates(rec.sessions)
    errors = 0
    cut: list[str] = []
    with (out / "sessions.jsonl").open("w", encoding="utf-8") as f:
        for k, cand in enumerate(cands):
            try:
                steps = clk.run(cand.root, clock.first_offered, dict(cand.saved))
                priced = wn.price_session(observer, pricing, steps, int(a.horizon_minutes * 60e6))
                doc = wn.priced_doc(k, cand, priced)
            except ConverterError as e:  # one session's failure is that session's finding, not the batch's
                errors += 1
                doc = wn.priced_doc(k, cand, wn.Priced(), _where(e))
            cut.append(str(doc["cut"]))
            f.write(json.dumps(doc) + "\n")
            f.flush()
            if k % 10 == 0:
                _log(f"session {k + 1}/{len(cands)} priced ({round(time.monotonic() - t1)} s)")
    doc = {
        "recorded": len(rec.sessions),
        "candidates": len(cands),
        "errors": errors,
        "cuts": {c: sum(1 for x in cut if x == c) for c in ("end", "menu", "rand", "horizon")},
        "sites": len(rows),
        "over_budget_sites": sum(1 for r in rows if r[1] > budget),
        "seconds": {"middle": round(t1 - t0), "prices": round(time.monotonic() - t1)},
    }
    (out / "prices.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return doc


def _middle(out: Path) -> tuple[Any, ...]:
    path = _existing(str(out / MIDDLE), "the middle (window.py prices)")
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 100_000))
    with path.open("rb") as f:
        return tuple(pickle.load(f))  # our own file, written by `prices`


def _jsonl(path: Path, what: str) -> list[dict[str, Any]]:
    return [json.loads(x) for x in _existing(str(path), what).read_text(encoding="utf-8").splitlines() if x]


def _session_steps(m: tuple[Any, ...], d: pkg.Directory, root: str, saved: wn.State, end_us: int) -> tuple[Any, ...]:
    """A session's steps on the package's units (`slicekit.expect.packaged`) at the planning pacing with the pad's
    chooser (a choice's top option), up to its run's end: the steps.jsonl rows, the answers it took."""
    from utsusemi.cli import timeline
    from utsusemi.ir import timeline as tl

    game, layouts, resolver, planned = m[:4]
    units, seen = ex.packaged(planned, d)
    clock = tl.Timeline(units, timeline.planning_pacing(game, resolver, layouts), game.menus, seen=seen)
    answers: list[int] = []

    def choose(unit: str, o: Any, offered: list[int]) -> int:
        answers.append(offered[0])
        return offered[0]

    rows = []
    for st in clock.run(root, choose, saved=dict(saved)):
        if st.us_end > end_us - COMPARE_MARGIN_US:  # the ops that end before the run's end, less the margin
            break
        rows.append(ex.step_doc(st))
    return rows, answers


def _write_run(folder: Path, rows: list[dict[str, Any]], answers: list[int], meta: dict[str, Any]) -> None:
    """A run's files (see the module text): its steps, its host plan (the entry state, the answers, the frames to its
    end and ten seconds), run.json (its root, entry state, end and windows) and predicted.json (the model's price per
    site the run reaches)."""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "steps.jsonl").open("w", encoding="utf-8") as f:
        f.writelines(json.dumps(r) + "\n" for r in rows)
    lines = [f"var {w} {v}" for w, v in meta["vars"]] + [f"answer {x}" for x in answers]
    lines.append(f"frames {int(meta['end_us']) // wn.VBLANK_US + 600}")
    (folder / "plan.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    predicted = meta.pop("predicted")
    (folder / "run.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    (folder / "predicted.json").write_text(json.dumps(predicted, indent=1), encoding="utf-8")


def _predicted(s: dict[str, Any], end_us: int) -> dict[str, dict[str, Any]]:
    return {
        r[0]: {"ge_ms": r[4], "cpu_ms": r[5], "classes": wn.names(int(r[6])), "first_us": r[1]}
        for r in s["sites"]
        if int(r[1]) <= end_us
    }


def _units(d: pkg.Directory) -> dict[str, str]:
    """The package's units, index -> the hash of the unit's name (run.json's: the runs are judged without the
    package)."""
    return {str(i): f"{h:016x}" for h, i in sorted(d.units.items(), key=lambda kv: kv[1])}


def _names(m: tuple[Any, ...]) -> dict[str, str]:
    return {ex.hashed(n): n for n in m[1]}  # the units by their hash (in memory only)


def cmd_select(a: argparse.Namespace) -> dict[str, Any]:
    out = _out(a.out)
    d = pkg.directory(_existing(a.package, "package", True))
    sessions = _jsonl(out / "sessions.jsonl", "the priced sessions (window.py prices)")
    asked: dict[str, wn.Request] = {}
    if a.sites:  # exactly the sites asked (lane COSTFIT's to_measure.json): batches of the minutes, riskiest first
        listed = json.loads(_existing(a.sites, "the sites to measure").read_text(encoding="utf-8"))
        asked = {r.site: r for r in wn.requests(listed)}
        made = wn.batches(sessions, list(asked.values()), a.minutes, a.batches)
    else:
        made = [wn.select(sessions, a.minutes, a.top, a.per_class)]
    m = _middle(out)
    names = _names(m)
    by_k = {int(s["k"]): s for s in sessions}
    shutil.rmtree(out / "runs", ignore_errors=True)  # the selection's runs alone: none of an earlier one left
    groups: list[dict[str, Any]] = []
    for b, (runs, facts) in enumerate(made, start=1):
        docs = []
        for k, run in enumerate(runs):
            name = f"{b}.{k}" if a.sites else str(k)
            docs.append(_select_run(out / "runs" / name, run, by_k[run.session], (m, names, d, asked), (b, name)))
        groups.append({"batch": b, "facts": facts, "runs": docs})
    placed = {w["site"] for g in groups for r in g["runs"] for w in r["windows"]}
    doc: dict[str, Any] = {"batches": groups, "asked": len(asked), "placed": len(placed)}
    if asked:
        doc["unplaced"] = sorted(set(asked) - placed)
    (out / "windows.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    summary = [
        {"batch": g["batch"], "runs": len(g["runs"]), "windows": sum(len(r["windows"]) for r in g["runs"]),
         "minutes": round(sum(float(r["minutes"]) for r in g["runs"]), 1), "long": bool(g["facts"].get("long")),
         "tiers": g["facts"].get("tiers")}
        for g in groups
    ]  # fmt: skip
    outside = sum(1 for g in groups for r in g["runs"] for w in r["windows"] if not w["in_steps"])
    return {"batches": summary, "asked": len(asked), "placed": len(placed), "windows_outside_steps": outside}


def _select_run(
    folder: Path, run: wn.Run, s: dict[str, Any], ctx: tuple[Any, ...], label: tuple[int, str]
) -> dict[str, Any]:
    """One selected run's files (`_write_run`): its session's steps to its end, the model's prices, its windows (the
    asker's price and band ruling a to-measure site's check, this session's price kept beside); its row of
    windows.json."""
    m, names, d, asked = ctx
    saved = tuple(((int(x[0]), int(x[1])), int(x[2])) for x in s["vars"])
    rows, answers = _session_steps(m, d, names[s["root"]], saved, run.end_us)
    predicted = _predicted(s, run.end_us)
    reached = {f"{r['u']}:{int(r['src']):#x}" for r in rows if r["src"] is not None}
    windows = []
    for w in run.windows:
        p = predicted[w.site]
        p["why"] = w.why
        r = asked.get(w.site)
        if r is not None:
            p["ge_ms_session"] = p["ge_ms"]
            p["ge_ms"] = r.ge_ms if r.ge_ms is not None else p["ge_ms"]
            p["asked_class"] = r.cls
            if r.band is not None:
                p["band"] = list(r.band)
        first_s = round(w.first_us / 1e6, 1)
        windows.append({"site": w.site, "why": w.why, "first_s": first_s, "ge_ms": p["ge_ms"], "cpu_ms": w.cpu_ms,
                        "classes": wn.names(w.flags), "in_steps": w.site in reached})  # fmt: skip
    meta = {
        "k": label[1],
        "batch": label[0],
        "session": run.session,
        "root": s["root"],
        "root_index": d.units[int(s["root"], 16)],
        "units": _units(d),
        "vars": [[whole.var_word(x), v] for x, v in saved],
        "end_us": run.end_us,
        "minutes": round(run.seconds / 60.0, 2),
        "steps": len(rows),
        "windows": windows,
        "predicted": predicted,
    }
    _write_run(folder, rows, answers, meta)
    return {x: meta[x] for x in ("k", "batch", "session", "root", "root_index", "end_us", "minutes", "windows")}


def cmd_entry(a: argparse.Namespace) -> dict[str, Any]:
    """The header's entry session (New game's) from its start for `--minutes`: the run `entry`."""
    out = _out(a.out)
    d = pkg.directory(_existing(a.package, "package", True))
    m = _middle(out)
    by_index = {i: f"{h:016x}" for h, i in d.units.items()}
    root = by_index[d.header.entry]
    end_us = int(a.minutes * 60e6)
    rows, answers = _session_steps(m, d, _names(m)[root], (), end_us)
    sessions = _jsonl(out / "sessions.jsonl", "the priced sessions (window.py prices)")
    s = next((x for x in sessions if x["root"] == root and not x["vars"]), None)
    meta: dict[str, Any] = {
        "k": "entry",
        "session": s["k"] if s else None,
        "root": root,
        "root_index": d.header.entry,
        "units": _units(d),
        "vars": [],
        "end_us": end_us,
        "minutes": round(end_us / 6e7 + wn.BOOT_S / 60.0, 2),
        "steps": len(rows),
        "windows": [],
        "predicted": _predicted(s, end_us) if s else {},
    }
    _write_run(out / "runs" / "entry", rows, answers, meta)
    return {"run": "entry", "root_index": d.header.entry, "steps": len(rows), "end_us": end_us}


def _todo(out: Path, only: str | None, batch: int | None = None) -> list[Path]:
    """The runs a step takes (RUN/runs/<name>/run.json, `only` those named, `batch` those of that batch); none is a
    missing input, never an empty step: `select`, `entry` or `rebase` writes them."""
    folders = [p for p in sorted((out / "runs").glob("*")) if (p / "run.json").is_file()]
    if batch is not None:
        folders = [p for p in folders if json.loads((p / "run.json").read_text(encoding="utf-8")).get("batch") == batch]
    if not folders:
        raise MissingError(f"no runs in {out / 'runs'} (window.py select, entry or rebase writes them)")
    want = set(only.split(",")) if only else None
    missing = sorted(want - {p.name for p in folders}) if want else []
    if missing:
        raise MissingError(f"runs {','.join(missing)} not in {out / 'runs'}")
    return sorted((p for p in folders if want is None or p.name in want), key=_run_order)


def _run_order(p: Path) -> tuple[int, ...]:
    """Runs in order: by batch and run number (`1.0` < `1.2` < `1.10` < `2.0`; `entry` last)."""
    parts = p.name.split(".")
    return tuple(int(x) for x in parts) if all(x.isdigit() for x in parts) else (1 << 30,)


def _host_one(job: tuple[str, str, str]) -> dict[str, Any]:
    """One run's host run (test_play `hostrun <package> <root> auto 1 plan <plan>`) against its steps: equal when the
    runtime's ops pair with every step (the run's end cuts the host run, which goes on to the plan's frames)."""
    exe, package, folder_s = job
    folder = Path(folder_s)
    meta = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    steps = ex.read_steps(folder / "steps.jsonl")
    d = pkg.directory(Path(package))
    units = {i: f"{h:016x}" for h, i in d.units.items()}
    cmd = [exe, "hostrun", package, str(meta["root_index"]), "auto", "1", "plan", str(folder / "plan.txt")]
    with (folder / "hostrun.txt").open("w", encoding="utf-8") as f:  # bounded by its plan: past it, a finding
        rc, timed_out = hr.bounded(cmd, pp.timeout_s((folder / "plan.txt").read_text(encoding="utf-8")), f)
    run = hr.parse((folder / "hostrun.txt").read_text(encoding="utf-8").splitlines())
    want = sum(1 for w in steps if w["op"] not in ex.VM_OPS)
    cut, seen = len(run.ops), 0
    for i, o in enumerate(run.ops):
        seen += o[2] not in ex.VM_OPS
        if seen == want:
            cut = i + 1
            break
    trace = hr.compare(run.ops[:cut], steps, units)
    quit_frames = -(-int(meta["end_us"]) // wn.VBLANK_US)
    limit = quit_frames + 3600 + 600  # its end, a minute, the boot's ten seconds
    pad = wc.session_script(int(meta["root_index"]), [(int(w), int(v)) for w, v in meta["vars"]], quit_frames, limit)
    (folder / "pad.txt").write_text(pad, encoding="utf-8")
    doc = {"run": folder.name, "exit": rc, "end": hr.TIMEOUT if timed_out else run.end, "panic": run.panic,
           "stop_ops": cut, "trace": trace, "stalls": run.stalls, "clip_misses": run.clip_misses}  # fmt: skip
    doc["ok"] = bool(trace["equal"]) and not run.panic and doc["end"] in ("US_OK", "US_E_WATCHDOG")
    (folder / "host.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return doc


def _test_play() -> Path:
    exe = ROOT / "build" / "window-host" / "host" / "test_play"
    mk = [str(runner.resolve("gmake")), "-s", "-f", str(ROOT / "tools" / "engine-check.mk")]
    subprocess.run([*mk, f"OUT={exe.parents[1]}", str(exe)], check=True, capture_output=True, text=True)
    return exe


def _rebase_one(job: tuple[str, str, str, str]) -> dict[str, Any]:
    """One run carried onto another package of the same game (`slicekit.windowcheck.rebase_steps`): its root by its
    hash in that package, the host run of its plan there, its steps rebuilt from that run's ops with the source's
    offsets, its pad script; equal when every timed op pairs."""
    import shutil

    exe, package, src_s, dst_s = job
    src, dst = Path(src_s), Path(dst_s)
    dst.mkdir(parents=True, exist_ok=True)
    meta = json.loads((src / "run.json").read_text(encoding="utf-8"))
    d = pkg.directory(Path(package))
    meta |= {"root_index": d.units[int(meta["root"], 16)], "units": _units(d), "rebased_from": str(src)}
    for name in ("plan.txt", "predicted.json"):
        shutil.copyfile(src / name, dst / name)
    shutil.copyfile(src / "steps.jsonl", dst / "steps-source.jsonl")
    cmd = [exe, "hostrun", package, str(meta["root_index"]), "auto", "1", "plan", str(dst / "plan.txt")]
    with (dst / "hostrun.txt").open("w", encoding="utf-8") as f:  # bounded by its plan: past it, a finding
        rc, timed_out = hr.bounded(cmd, pp.timeout_s((dst / "plan.txt").read_text(encoding="utf-8")), f)
    run = hr.parse((dst / "hostrun.txt").read_text(encoding="utf-8").splitlines())
    units = {int(i): h for i, h in meta["units"].items()}
    rows, facts = wc.rebase_steps(run.ops, ex.read_steps(src / "steps.jsonl"), units)
    with (dst / "steps.jsonl").open("w", encoding="utf-8") as f:
        f.writelines(json.dumps(r) + "\n" for r in rows)
    meta["steps"] = len(rows)
    (dst / "run.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    quit_frames = -(-int(meta["end_us"]) // wn.VBLANK_US)
    vars_ = [(int(w), int(v)) for w, v in meta["vars"]]
    (dst / "pad.txt").write_text(wc.session_script(int(meta["root_index"]), vars_, quit_frames, quit_frames + 4200))
    doc = {"run": dst.name, "rebased_from": str(src), "root_index": meta["root_index"], "exit": rc,
           "end": hr.TIMEOUT if timed_out else run.end, "panic": run.panic, "stalls": run.stalls,
           "clip_misses": run.clip_misses, "align": facts}  # fmt: skip
    doc["ok"] = bool(rows) and not facts["differences"] and not run.panic and doc["end"] in ("US_OK", "US_E_WATCHDOG")
    doc["ok"] = doc["ok"] and facts["paired"] == facts["source_ops"] - sum(facts["source_only_untimed"].values())
    (dst / "host.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return doc


def cmd_rebase(a: argparse.Namespace) -> dict[str, Any]:
    """The runs of another RUN folder (`--source`) made runnable on this package (see `_rebase_one`): RUN/runs/<name>,
    RUN/windows.json with each run's root index on this package, and RUN/sites.json (`wn.sites_budget`)."""
    from multiprocessing import Pool

    out = _out(a.out)
    package = _existing(a.package, "package", True)
    source = _existing(a.source, "the source RUN folder", True)
    todo = _todo(source, a.only)
    exe = _test_play()
    jobs = [(str(exe), str(package), str(f), str(out / "runs" / f.name)) for f in todo]
    with Pool(a.workers, lifetime.worker) as pool:
        rows = list(pool.imap(_rebase_one, jobs))
    windows = source / "windows.json"
    if windows.is_file():
        doc = json.loads(windows.read_text(encoding="utf-8"))
        index = {r["run"]: r["root_index"] for r in rows}
        for r in doc.get("runs", []):
            r["root_index"] = index.get(str(r["k"]), r["root_index"])
        doc["rebased_from"] = str(source)
        (out / "windows.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    wn.sites_budget(out, source)
    doc = {"runs": len(rows), "equal": sum(1 for r in rows if r["ok"]), "results": rows}
    doc["ok"] = doc["equal"] == len(rows) > 0
    (out / "host.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return {k: v for k, v in doc.items() if k != "results"} | {"failed": [r["run"] for r in rows if not r["ok"]]}


def _host(a: argparse.Namespace) -> wr.Host:
    return wr.Host(_test_play(), _existing(a.package, "package", True))


def cmd_skip(a: argparse.Namespace) -> dict[str, Any]:
    """A skip run (ruling LR-248; `slicekit.windowruns.skip`)."""
    return wr.skip(_host(a), _out(a.out), a.mode, a.minutes, COMPARE_MARGIN_US)


def cmd_hold(a: argparse.Namespace) -> dict[str, Any]:
    """A held reading (ruling LR-281; `slicekit.windowruns.hold`)."""
    spec = wr.Hold(a.name, a.root, a.word, a.margin, a.frames, a.lines, int(a.cap_minutes * 3600))
    return wr.hold(_host(a), _out(a.out), spec)


def cmd_host(a: argparse.Namespace) -> dict[str, Any]:
    from multiprocessing import Pool

    out = _out(a.out)
    package = _existing(a.package, "package", True)
    todo = _todo(out, a.only, a.batch)
    exe = _test_play()
    jobs = [(str(exe), str(package), str(f)) for f in todo]
    with Pool(a.workers, lifetime.worker) as pool:
        rows = list(pool.imap(_host_one, jobs))
    doc = {"runs": len(rows), "equal": sum(1 for r in rows if r["ok"]), "results": rows}
    doc["ok"] = doc["equal"] == len(rows) > 0
    (out / "host.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return {k: v for k, v in doc.items() if k != "results"} | {"failed": [r["run"] for r in rows if not r["ok"]]}


def _judge(
    folder: Path,
    channel: Path,
    t: hw.Telemetry,
    budget: float,
    tag: str,
    direct: bool = True,
    extra: dict[str, Any] | None = None,
    ctx: wc.Context = wc.NO_CONTEXT,
) -> dict[str, Any]:
    """A run's channel against its steps and the model (`slicekit.windowcheck`): the start (`direct`: the session
    started directly at the run's root; else from New game, no start row), the trace past every divergence (the host
    run's words aligning them; a run that reached its QUIT before the steps' last ops on the ops it ran, the rest
    counted apart; a held reading's MSGs re-anchored as the player's: its pad presses through them, a press counts
    frames and a dropped vblank moves it in the scene's time), the frames (a missed one whose screen did not move, by
    the host run's model of each frame's picture, in its own class `still`: ruling LR-296), the sites' verdicts; into
    RUN/runs/<run>/<tag>.json."""
    meta = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    host = folder / "hostrun.txt"
    host_run = hr.parse(host.read_text(encoding="utf-8").splitlines()) if host.is_file() else None
    host_ops = host_run.ops if host_run is not None else None
    steps = ex.read_steps(folder / "steps.jsonl")  # a held or skip run's offsets from a sourced run (LR-319)
    p = wc.paired(t, wc.with_offsets(steps, host_ops, ctx.package, ctx.sources)[0] if ctx.package else steps, host_ops)
    units = {int(i): h for i, h in meta["units"].items()}
    players = hw.PRESSED_OPS if "hold" in meta else hw.PLAYER_OPS  # a held reading's lines end at a key
    trace = hw.compare(p.got, p.want, units, p.host, players)
    trace["not_reached_after_quit"] = p.tail
    predicted = json.loads((folder / "predicted.json").read_text(encoding="utf-8"))
    perf = hw.perf_record(channel)
    starts, measured = wc.sites(t, p, units, set(predicted) | ctx.drawn, perf)  # the one attribution (sitetimes.py)
    direct = direct and not meta.get("from_title", False)  # a run from New game starts no session directly
    started = t.started is not None and t.started[1] == int(meta["root_index"]) if direct else t.started is None
    doc: dict[str, Any] = {
        "run": folder.name,
        "channel": str(channel),
        "start": hw.start(t),
        "started_as_expected": started,
    }
    # a still miss classed apart (LR-296); with the package's acceptances Stage 3's closure (LR-318)
    closure = (ctx.accepted, wc.miss_sites(measured)) if ctx.accepted is not None else None
    doc |= {"trace": trace} | hw.judged_frames(t, host_run, closure) | {"perf": perf}
    doc["model"] = wc.check(predicted, measured, budget, frozenset(site for _, site in starts))
    doc["ok"] = (
        t.format_ok and doc["start"] == "first boot" and started and bool(trace["reanchored_equal"]) and
        t.end is not None and not t.stops
    )  # fmt: skip
    doc |= extra or {}  # the link's facts of the run (its end, its hand-over): in the file as in the batch's result
    (folder / f"{tag}.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return doc


def _budget(out: Path) -> float:
    return float(json.loads(_existing(str(out / "sites.json"), "sites.json").read_text(encoding="utf-8"))["budget_ms"])


def cmd_hw(a: argparse.Namespace) -> dict[str, Any]:
    from pspkit import link as lk

    out = _out(a.out)
    _existing(a.package, "package", True)
    budget, ctx = _budget(out), wc.context(Path(a.package), [(Path(x), Path(k)) for x, k in a.offsets])
    todo = _todo(out, a.only, a.batch)
    for f in todo:
        _existing(str(f / "pad.txt"), f"run {f.name}'s pad script (window.py host)")
    rows: list[dict[str, Any]] = []
    if a.channels:
        base = _existing(a.channels, "the channel folders", True)
        for f in todo:
            ch = _existing(str(base / f.name), f"run {f.name}'s channel folder", True)
            t = hw.parse(_existing(str(ch / hw.TELEMETRY), "the telemetry").read_text(encoding="utf-8").splitlines())
            rows.append(_judge(f, ch, t, budget, "hw", ctx=ctx))
    else:
        if not a.eboot:
            raise UsageError("hw needs --eboot (PSPLink) or --channels")
        eboot = _existing(a.eboot, "the frame-counter build's EBOOT (engine/tests/psp/perf)")

        def judge(f: Path, c: Path, t: hw.Telemetry, x: dict[str, Any] | None) -> dict[str, Any]:
            return _judge(f, c, t, budget, "hw", True, x, ctx)

        with lk.hold(lk.LINK_ROOT, "window.py hw", a.port) as held:
            if not lk.listening(a.port):
                lk.server_start(lk.LINK_ROOT, a.port)
            for f in todo:
                link = wl.Link(a.port, a.wait, a.start_wait, a.on_card or str(Path(a.package).resolve()))
                rows.append(wl.run(lk, held, f, eboot, link, judge, _log))
                if not rows[-1].get("ran", True):
                    break  # PSPLink does not answer, or refused the load: the rest would fare the same
    rows = wc.merged(out / "hw.json", rows, _run_order)  # a run run again replaces its own result; the others' stay
    doc = {**wc.summary(rows), "measured": _measured(out, rows, a), "results": rows}
    (out / "hw.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return {k: v for k, v in doc.items() if k != "results"}


def _measured(out: Path, rows: list[dict[str, Any]], a: argparse.Namespace) -> dict[str, Any]:
    """The runs' times by site as tools/sitetimes.py writes them (utsusemi-measured/4, which the cost pass reads with
    --measured; its frames put to sites by this judge's own attribution, `slicekit.windowcheck.sites`): one `--run
    TELEMETRY STEPS PACKAGE` per run (its channel's telemetry, its steps with the host run beside them, the package)
    and the package's site prices (`--prices`, the sites the model draws at) into RUN/measured.json, where the tool is
    in this tree; else the command, for the main loop to run with the full runs' triples beside these."""
    prices = Path(a.prices) if a.prices else Path(a.package) / "ir" / "site_prices.json"
    triples = []
    for r in rows:
        tele = Path(str(r.get("channel", ""))) / hw.TELEMETRY
        if r.get("channel") and tele.is_file():
            triples.append([str(tele), str(out / "runs" / str(r["run"]) / "steps.jsonl"), str(a.package)])
    tool = ROOT / "tools" / "sitetimes.py"
    cmd = [sys.executable, "-I", str(tool)] + [x for t in triples for x in ("--run", *t)]
    cmd += ["--prices", str(prices), "--out", str(out / "measured.json"), "--json"]
    doc: dict[str, Any] = {"format": "utsusemi-measured/4", "runs": len(triples), "command": cmd, "written": False}
    if triples and tool.is_file() and prices.is_file():
        got = subprocess.run(cmd, capture_output=True, text=True, check=False)
        doc |= {"written": got.returncode == 0, "exit": got.returncode, "out": str(out / "measured.json")}
    return doc


def _ppsspp_pad(pad: str, from_title: bool) -> str:
    """A run's pad script in PPSSPP: its own; with `from_title` New game's twin of a run that QUITs at a session frame
    (a UsageError for one that does not)."""
    if not from_title:
        return pad
    quits = [x.split() for x in pad.splitlines() if x.endswith(" QUIT")]
    stop = next((int(x[1]) for x in quits if x[0] == "session"), None)
    limit = next((int(x[1]) for x in quits if x[0] == "frame"), None)
    if stop is None or limit is None:
        raise UsageError("--from-title needs a run whose pad script QUITs at a session frame")
    return wc.title_script(stop, limit + 600)


def cmd_ppsspp(a: argparse.Namespace) -> dict[str, Any]:
    out = _out(a.out)
    package = _existing(a.package, "package", True)
    eboot = _existing(a.eboot, "the frame-counter build's EBOOT (engine/tests/psp/perf)")
    headless = _existing(str(ROOT / ".tools" / "ppsspp" / "PPSSPPHeadless"), "PPSSPPHeadless")
    budget, ctx = _budget(out), wc.context(Path(a.package), [(Path(x), Path(k)) for x, k in a.offsets])
    rows = []
    for f in _todo(out, a.only, a.batch):
        pad = _existing(str(f / "pad.txt"), f"run {f.name}'s pad script (window.py host)").read_text(encoding="utf-8")
        text = _ppsspp_pad(pad, a.from_title)
        dumps = [int(x) for x in a.dumps.split(",")] if a.dumps else []
        extra = "".join(f"op {n} DUMP\n" for n in dumps)
        name = f.name + ("-title" if a.from_title else "")
        game = _card(out / "ppsspp" / name, eboot, package)
        (game / "pad.txt").write_text(text + extra, encoding="utf-8")
        cmd = [str(headless), "--graphics=software", f"--timeout={a.timeout}", str(game / "EBOOT.PBP")]
        with (game.parents[4] / "headless.log").open("w", encoding="utf-8") as log:
            rc = subprocess.run(cmd, env={"HOME": str(game.parents[4] / "home")}, stdout=log, stderr=log, check=False)
        t = hw.parse((game / hw.TELEMETRY).read_text(encoding="utf-8").splitlines() if (game / hw.TELEMETRY).is_file()
                     else [])  # fmt: skip
        tag = "ppsspp-title" if a.from_title else "ppsspp"
        doc = _judge(f, game, t, budget, tag, not a.from_title, ctx=ctx)
        rows.append({**doc, "exit": rc.returncode})
    doc = {**wc.summary(rows), "results": rows}
    (out / f"ppsspp{'-title' if a.from_title else ''}.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return {k: v for k, v in doc.items() if k != "results"}


def _card(work: Path, eboot: Path, package: Path) -> Path:
    """A fresh emulated Memory Stick under `work`/home (no earlier run's save data: a first boot), the build in its game
    folder with the package's files linked beside it; the game folder."""
    import shutil

    shutil.rmtree(work, ignore_errors=True)
    game = work / "home" / ".ppsspp" / "PSP" / "GAME" / "utsusemi_perf"
    game.mkdir(parents=True)
    (game / "EBOOT.PBP").write_bytes(eboot.read_bytes())
    for f in sorted(package.iterdir()):
        if f.suffix == ".usp" or f.name == "manifest.json":
            (game / f.name).hardlink_to(f)
    return game


def cmd_same(a: argparse.Namespace) -> dict[str, Any]:
    doc = wc.same(_existing(a.a, "channel folder a", True), _existing(a.b, "channel folder b", True))
    doc["ok"] = doc["equal"]
    return doc


def _parser() -> argparse.ArgumentParser:
    """The command line (see the module text)."""
    p = argparse.ArgumentParser(prog="window.py", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    pr = sub.add_parser("prices", help="every session the PSP can run, priced frame by frame by the cost model")
    for name in ("--game", "--en-game", "--data", "--package", "--out"):
        pr.add_argument(name, required=True)
    pr.add_argument("--fonts", default=str(FONTS))
    pr.add_argument("--horizon-minutes", type=float, default=180.0, help="no session is walked further than this")
    se = sub.add_parser("select", help="the riskiest windows into runs that fit a batch of PSP minutes")
    se.add_argument("--minutes", type=float, default=30.0)
    se.add_argument("--top", type=int, default=12, help="the sites the model prices highest")
    se.add_argument("--per-class", type=int, default=2, help="the costliest sites of each risk class")
    se.add_argument("--sites", help="measure exactly these sites (a to-measure list: lane COSTFIT's to_measure.json)")
    se.add_argument("--batches", type=int, default=50, help="with --sites: at most this many batches of the minutes")
    en = sub.add_parser("entry", help="the header's entry session from its start, as the run `entry`")
    en.add_argument("--minutes", type=float, default=3.0)
    ho = sub.add_parser("host", help="each run's session on the host against its steps; its pad script")
    ho.add_argument("--workers", type=int, default=4)
    hp = sub.add_parser("hw", help="the runs on the PSP over PSPLink (or collected channel folders), checked")
    hp.add_argument("--eboot", help="the frame-counter build's EBOOT.PBP: run it through PSPLink")
    hp.add_argument("--on-card", help="the package's folder on the PSP (ms0:/PSP/GAME/<folder>/); else PKG over USB")
    hp.add_argument("--port", type=int, default=None, help="usbhostfs_pc's base port")
    hp.add_argument("--wait", type=float, default=90.0, help="seconds PSPLink may take to answer between runs")
    hp.add_argument("--start-wait", type=float, default=90.0, help="seconds a loaded program may take to start")
    hp.add_argument("--channels", help="collected channel folders, DIR/<run>/")
    hp.add_argument(
        "--prices", help="the site prices whose sites the measured times go to (default PKG/ir/site_prices.json)"
    )
    pp = sub.add_parser("ppsspp", help="the runs in PPSSPPHeadless, checked")
    pp.add_argument("--eboot", required=True)
    pp.add_argument("--from-title", action="store_true", help="New game's run of the same session (the entry's)")
    pp.add_argument("--dumps", help="the ops (counts) a frame dump is taken after, comma-separated")
    pp.add_argument("--timeout", type=int, default=1800)
    for x in (hp, pp):  # a held or skip run's offsets by unit and word (ruling LR-319; tools/sitetimes.py's)
        x.add_argument("--offsets", nargs=2, action="append", default=[], metavar=("STEPS", "PACKAGE"))
    for x in (se, en, ho, hp, pp):
        x.add_argument("--package", required=True)
        x.add_argument("--out", required=True)
    for x in (ho, hp, pp):
        x.add_argument("--only", help="the runs, by name (comma-separated)")
        x.add_argument("--batch", type=int, help="the runs of this batch (select --sites)")
    sk = sub.add_parser("skip", help="New game's session with the skip check's key: its host run and pad script")
    sk.add_argument("--mode", choices=("held", "first", "onoff"), required=True)
    sk.add_argument("--minutes", type=float, default=3.0)
    hd = sub.add_parser("hold", help="a session skipped to a target op, then each line held: host run and pad script")
    hd.add_argument("--root", required=True, help="the session's root unit, by its hash")
    hd.add_argument("--word", type=int, required=True, help="the target op's word in the root's unit")
    hd.add_argument("--name", default="hold")
    hd.add_argument("--margin", type=int, default=40, help="the ops before the target at which skipping stops")
    hd.add_argument("--frames", type=int, default=3600, help="the frames each line is held")
    hd.add_argument("--lines", type=int, default=2)
    hd.add_argument("--cap-minutes", type=float, default=240.0, help="the most a host run may take, virtual minutes")
    for x in (sk, hd):
        x.add_argument("--package", required=True)
        x.add_argument("--out", required=True)
    rb = sub.add_parser("rebase", help="another RUN folder's runs made runnable on this package (same game)")
    rb.add_argument("--source", required=True, help="the RUN folder whose runs/ to carry over")
    rb.add_argument("--workers", type=int, default=4)
    rb.add_argument("--package", required=True)
    rb.add_argument("--out", required=True)
    rb.add_argument("--only", help="the runs, by name (comma-separated)")
    sa = sub.add_parser("same", help="two runs' channel folders compared: op rows and session dumps")
    sa.add_argument("--a", required=True)
    sa.add_argument("--b", required=True)
    for x in (pr, se, en, ho, hp, pp, rb, sk, hd, sa):
        x.add_argument("--json", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    a = _parser().parse_args(argv)
    from pspkit import link as lk

    if a.cmd == "hw" and a.port is None:
        a.port = lk.BASE_PORT
    cmds = {"prices": cmd_prices, "select": cmd_select, "entry": cmd_entry, "host": cmd_host, "hw": cmd_hw,
            "ppsspp": cmd_ppsspp, "rebase": cmd_rebase, "skip": cmd_skip,
            "hold": cmd_hold, "same": cmd_same}  # fmt: skip
    try:
        with lifetime.sigterm_exits():  # a stopped run stops its pool and the runs it started
            doc = cmds[a.cmd](a)
    except UsageError as err:
        print(f"window.py: {err}", file=sys.stderr)
        return 2
    except (MissingError, pkg.PackageError) as err:
        print(f"window.py: {err}", file=sys.stderr)
        return 3
    except lk.LinkError as err:  # the link is busy or does not answer: no run was disturbed
        print(f"window.py: {err}", file=sys.stderr)
        return 1
    print(json.dumps(doc, indent=None if a.json else 1))
    return 0 if doc.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
