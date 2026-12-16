#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The cost model's error bands per class of frame (rulings LR-200, LR-201): the model's price of every site the PSP
measured against the measured time, written into the runs' measured-times file for pass 10 (`utsusemi lower|convert
--measured`), which takes a remedy only where a modelled verdict is certain.

The chain, one command each: `tools/sitetimes.py --run ...` (any number of runs: the full runs of the opening and the
session windows, each a session started directly and timed from its own start as its steps are) writes the runs'
times by site; a conversion writes `ir/site_prices.json` (per site its costliest frame before any remedy: its class,
price, the class-C pairs it draws and its blur's op); this tool fits them; the next conversion reads the bands.

The fit: per run, per site with at least MIN_FRAMES frames whose GE was the longer side (the GE's own times: a frame
whose CPU was longer bounds the GE from above only), the residual (model - PSP) / PSP of the site's price against its
GE p99, left out where the run drew one of the site's class-C pairs in class X or its blur with a factor (the run
did not draw what the model prices); per class (`ir.pricing.frame_class`) the residuals' 5th and 95th percentiles,
a class with fewer than MIN_SITES residuals taking every class's pooled band. Hashes and numbers only.

    uv run --locked --project converter python -I tools/bands.py MEASURED PRICES [--out FILE] [--json]

MEASURED is rewritten with its bands (or --out names another file). Exit 0 written, 1 no residual to fit, 2 usage,
3 an input missing or not of its format."""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

MEASURED_FORMAT = "utsusemi-measured/4"  # tools/sitetimes.py's, converter/src/utsusemi/cli/cost.py's
PRICES_FORMAT = "utsusemi-site-prices/1"
CLASSES = ("transition", "blur", "xfade", "masked", "plain")  # ir.pricing.CLASSES
MIN_FRAMES = 10  # GE-longer frames a site's p99 is taken over
MIN_SITES = 20  # residuals a class's own band is taken over


def quantile(values: list[float], p: float) -> float:
    s = sorted(values)
    return s[min(len(s) - 1, int(p * len(s)))]


def residuals(measured: dict, prices: dict) -> dict[str, list[float]]:  # type: ignore[type-arg]
    """Per class the residuals of every measured site the runs drew as the model prices it (see the module text)."""
    by_site = {(r["file_hash"], int(r["src"], 16)): r for r in prices["sites"]}
    out: dict[str, list[float]] = defaultdict(list)
    for run in measured["runs"]:
        moved = {tuple(k) for k in run.get("moved", [])}
        factors = {tuple(k) for k in run.get("factors", [])}
        for s in run["sites"]:
            p = by_site.get((s["file_hash"], int(s["src"])))
            ge = s.get("ge_p99_ms")
            if p is None or ge is None or ge <= 0 or s.get("ge_frames", 0) < MIN_FRAMES:
                continue
            if any(tuple(k) in moved for k in p["pairs"]) or (p["blur"] is not None and tuple(p["blur"]) in factors):
                continue
            out[p["class"]].append((p["model_ms"] - ge) / ge)
    return out


def bands(res: dict[str, list[float]]) -> tuple[dict[str, list[float]], dict[str, int]]:
    """Per class its band [p05, p95] (a class short of residuals: the pooled one) and the residuals it was fitted on."""
    pooled = [r for rs in res.values() for r in rs]
    band = [round(quantile(pooled, 0.05), 4), round(quantile(pooled, 0.95), 4)]
    out: dict[str, list[float]] = {}
    counts: dict[str, int] = {}
    for c in CLASSES:
        rs = res.get(c, [])
        own = len(rs) >= MIN_SITES
        out[c] = [round(quantile(rs, 0.05), 4), round(quantile(rs, 0.95), 4)] if own else band
        counts[c] = len(rs) if own else 0
    return out, counts


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="bands.py", description=__doc__.splitlines()[0])
    p.add_argument("measured", help="the runs' measured times (tools/sitetimes.py)")
    p.add_argument("prices", help="a conversion's site prices (DATA_OUT/ir/site_prices.json)")
    p.add_argument("--out", help="the file to write (default: MEASURED, rewritten)")
    p.add_argument("--json", action="store_true")
    try:
        a = p.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    docs = []
    for path, fmt in ((Path(a.measured), MEASURED_FORMAT), (Path(a.prices), PRICES_FORMAT)):
        doc = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
        if not isinstance(doc, dict) or doc.get("format") != fmt:
            print(f"bands: {path} is missing or not a {fmt} document", file=sys.stderr)
            return 3
        docs.append(doc)
    measured, prices = docs
    res = residuals(measured, prices)
    if not any(res.values()):
        print("bands: no measured site the runs drew as the model prices it", file=sys.stderr)
        return 1
    measured["bands"], counts = bands(res)
    measured["calibration"] = {"prices": Path(a.prices).name, "residuals": counts, "min_frames": MIN_FRAMES}
    out = Path(a.out or a.measured)
    out.write_text(json.dumps(measured, indent=1) + "\n", encoding="utf-8")
    summary = {"ok": True, "bands": measured["bands"], "residuals": counts, "out": str(out)}
    print(
        json.dumps(summary)
        if a.json
        else "\n".join(f"{c}: {measured['bands'][c]} ({counts[c]} sites)" for c in CLASSES)
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
