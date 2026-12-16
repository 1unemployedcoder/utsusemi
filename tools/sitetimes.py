#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""Hardware runs' GE times by site (rulings LR-193, LR-198: every run measured), for pass 10 (`utsusemi lower
--measured`, `convert --measured`: where the PSP ran a site within the budget, the cost pass takes no remedy there;
where it ran it over, the remedies run): the frame-counter build's telemetry (utsusemi-hwlink/2: a frame row holds the
GE time of the list the frame before built, as display lines from its hand-over) put to sites by the run judge's own
attribution (`slicekit.windowcheck.sites`, the only one: the run's ops paired with the timeline's steps, each frame at
the site the model draws at whose op last started on the run's clock, each miss with the frame whose work overran;
lane COSTLOOP, record 470; the frames a build's channel writes overlapped the GE in left out, ruling LR-276). Per
site: its frames, the p99 over them of the GE's lines where the fence waited past the
CPU, else the CPU's lines (the GE took no longer), the GE's own p99 and frames apart (what tools/bands.py fits), its
misses, those the GE caused over the budget and the median of their GE times (a site's p99 hides its few costliest
frames among its many reading frames; the cost pass counts these against spec/cost-model.toml [measured], scales its
remedy's target by the time and lists the other misses, the CPU's, for the engine); and what the run's package drew
differently from pass 8's classes (its cost.json: the pairs it moved to class X, the `BLUR` ops it gave a factor),
which the cost pass reads as the run's configuration. Hashes and numbers only.

    uv run --locked --project converter python -I tools/sitetimes.py --run TELEMETRY STEPS PACKAGE [--run ...]
        --prices SITE_PRICES [--offsets STEPS PACKAGE ...] --out FILE [--bands FILE] [--json]

A run whose steps carry no source offsets (window.py's held and skip runs build them from their host run) takes each
op's offset by its unit and word from the sourced runs `--offsets` names (a steps.jsonl with offsets, its host run
beside it, the package it ran) where that package's code of the unit is the run's own, word for word; an op none met is
`slicekit.windowcheck.UNKNOWN`, past which no frame is put to a site.

Exit 0 written, 2 usage, 3 an input missing or not of its format."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from utsusemi.gen import cost as gc
from utsusemi.ir.pricing import measured_over

from slicekit import expect as ex
from slicekit import hostrun as hr
from slicekit import hw
from slicekit import package as pkg
from slicekit import windowcheck as wc

FORMAT = "utsusemi-measured/4"
PRICES_FORMAT = "utsusemi-site-prices/1"  # converter/src/utsusemi/cli/cost.py's


def drawn_sites(prices: Mapping[str, Any]) -> set[str]:
    """The sites the model draws frames at (a conversion's site_prices.json), as the judge names them."""
    return {f"{s['file_hash']}:{int(s['src'], 16):#x}" for s in prices["sites"]}


def run_doc(
    telemetry: Sequence[str],
    steps: Sequence[Mapping[str, Any]],
    host: Sequence[hw.Op] | None,
    units: Mapping[int, str],
    cost: Mapping[str, Any],
    drawn: set[str],
    name: str,
    perf: Mapping[str, str],
) -> dict[str, Any]:
    """One run's times by site and its package's configuration (see the module text): `units` its package's unit index
    -> file name hash, `host` the host run's ops that give the steps their words (None: aligned by name), `perf` its
    channel's perf.txt fields (its build's writer: the frames its writes overlapped left out, ruling LR-276)."""
    t = hw.parse(telemetry)
    p = wc.paired(t, steps, host)
    starts, measured = wc.sites(t, p, units, drawn, perf)
    budget = gc.BUDGET_GE_FRAME_P99_MS
    rows = []
    for site, m in sorted(measured.items()):
        h, src = site.split(":")
        rows.append(
            {
                "file_hash": h,
                "src": int(src, 16),
                "p99_ms": round(wc.p99(m.bound), 3) if m.bound else None,
                "frames": m.frames,
                # the GE's own times alone (the frames whose GE was the longer side): what tools/bands.py fits
                "ge_p99_ms": round(wc.p99(m.ge), 3) if m.ge else None,
                "ge_frames": len(m.ge),
                "missed": m.missed,
                "ge_missed": m.ge_over(budget),
                "ge_missed_ms": round(x, 3) if (x := m.ge_over_ms(budget)) is not None else None,
            }
        )
    held = hw.dump_held(t)  # a frame dump's hold is no miss of the session's (ruling LR-299)
    ses = [f for f in t.frames if f.flags & hw.FLAGS["SESSION"] and f.n not in held]
    return {
        "run": name,
        "sites": [r for r in rows if r["p99_ms"] is not None],
        "moved": sorted([m["unit_hash"], m["old"], m["new"]] for m in cost.get("moved_to_x", [])),
        "factors": sorted([b["blur"]["file_hash"], int(b["blur"]["src"], 16)] for b in cost.get("blur_factors", [])),
        # how much of the run the attribution holds: the ops paired of the steps compared, the session's misses put
        # to a site of the run's
        "paired": [len(starts), len(p.want)],
        "misses": [sum(m.missed for m in measured.values()), sum(1 for f in ses if f.elapsed > 1)],
        # the session frames its build's channel writes overlapped, left out (none where it writes in the idle tail)
        "write_frames": len(wc.write_frames(t, perf) & {f.n for f in ses}),
    }


def _load(tele: Path, steps: Path, package: Path) -> tuple[list[str], list[dict[str, Any]], Any, dict[int, str], Any]:
    """A run's inputs: its telemetry's lines, its steps, the host run beside them (or None), its package's unit index
    by name hash and its cost.json."""
    host = steps.parent / "hostrun.txt"
    host_ops = hr.parse(host.read_text(encoding="utf-8").splitlines()).ops if host.is_file() else None
    units = {i: f"{h:016x}" for h, i in pkg.directory(package).units.items()}
    cost = json.loads((package / "ir" / "cost.json").read_text(encoding="utf-8"))
    return tele.read_text(encoding="utf-8").splitlines(), ex.read_steps(steps), host_ops, units, cost


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="sitetimes.py", description=__doc__.splitlines()[0])
    p.add_argument(
        "--run",
        nargs=3,
        action="append",
        required=True,
        metavar=("TELEMETRY", "STEPS", "PACKAGE"),
        help="a run: its hwlink/telemetry.txt, the timeline's steps of the session it ran (tools/slice.py expect or "
        "tools/window.py select: steps.jsonl, its host run's hostrun.txt beside it when there is one) and the package "
        "it ran (its script pack and ir/cost.json); one for every run",
    )
    p.add_argument(
        "--prices",
        required=True,
        help="a conversion's site prices (DATA_OUT/ir/site_prices.json): the sites the model draws frames at, the "
        "only ones a frame is put to (the judge's rule)",
    )
    p.add_argument(
        "--offsets",
        nargs=2,
        action="append",
        default=[],
        metavar=("STEPS", "PACKAGE"),
        help="a sourced run (its steps.jsonl with offsets, its hostrun.txt beside it) and the package it ran: the "
        "offsets of the runs whose steps carry none, by unit and word where the unit's code is the same",
    )
    p.add_argument(
        "--bands",
        help="per class of frame the model's error against the runs, (model - PSP) / PSP at p05 and p95, a JSON "
        "object {class: [p05, p95]} (ruling LR-200: the cost pass's certain and to-measure bands)",
    )
    p.add_argument("--out", required=True, help="the measured times' file (outside the repository)")
    p.add_argument("--json", action="store_true")
    try:
        a = p.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    prices_path = Path(a.prices)
    prices = json.loads(prices_path.read_text(encoding="utf-8")) if prices_path.is_file() else None
    if not isinstance(prices, dict) or prices.get("format") != PRICES_FORMAT:
        print(f"sitetimes: {a.prices} is missing or not a {PRICES_FORMAT} document", file=sys.stderr)
        return 3
    drawn = drawn_sites(prices)
    sources = wc.offset_sources([(Path(s), Path(k)) for s, k in a.offsets])
    runs = []
    for tele, steps, package in a.run:
        paths = [Path(tele), Path(steps), Path(package) / pkg.SCRIPT_PACK, Path(package) / "ir" / "cost.json"]
        missing = [str(x) for x in paths if not x.is_file()]
        if missing:
            print(f"sitetimes: missing {', '.join(missing)}", file=sys.stderr)
            return 3
        try:
            loaded = _load(Path(tele), Path(steps), Path(package))
        except pkg.PackageError as e:
            print(f"sitetimes: {e}", file=sys.stderr)
            return 3
        channel = paths[0].parent.parent
        lines, rows, host_ops, units, cost = loaded
        rows, took = wc.with_offsets(rows, host_ops, Path(package), sources)
        runs.append(run_doc(lines, rows, host_ops, units, cost, drawn, channel.name, hw.perf_record(channel)))
        if took is not None:
            runs[-1]["offsets"] = took
    doc: dict[str, Any] = {"format": FORMAT, "prices": prices_path.name, "runs": runs}
    if a.bands:
        if not Path(a.bands).is_file():
            print(f"sitetimes: missing {a.bands}", file=sys.stderr)
            return 3
        doc["bands"] = json.loads(Path(a.bands).read_text(encoding="utf-8"))
    Path(a.out).write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    budget = gc.BUDGET_GE_FRAME_P99_MS
    over = [
        sum(
            1
            for s in r["sites"]
            if measured_over(s["ge_p99_ms"] or 0.0, s["ge_missed"], budget, gc.MEASURED_GE_MISSES_MAX)
        )
        for r in runs
    ]
    sites = [len(r["sites"]) for r in runs]
    summary = {"ok": True, "runs": len(runs), "sites": sites, "over_budget": over,
               "paired": [r["paired"] for r in runs], "misses": [r["misses"] for r in runs], "out": a.out}  # fmt: skip
    print(json.dumps(summary) if a.json else f"sitetimes: {sites} sites, {over} over the budget -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
