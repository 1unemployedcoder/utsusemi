#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Utsusemi Authors
# Own work.
"""The GE rates the cost model lacks from a Check 3 result file with item 12 (engine/hwtest/item12.c; rulings LR-162,
LR-178, LR-191): each rate a pair of cases that differ in it alone, drawn as two adjacent frames of a round; the PSP
writes, per condition and pair, the median of the pair's differences within a round and its 95% interval by order
statistics (c3.item12.d.<cond>.<pair>.median, .lo, .hi, in us, on the clock c3.item12.clock names; since ruling LR-191
the mean of the pair's two orders' and what being drawn first adds, .first_us), and this divides them by what the two
cases differ in (pixels, binds, sprites, palette loads, texels). The rates are the `load` condition's (beside the real
load, the cost model's condition). A rate is identified when its interval is narrow: at most a tenth of its difference
either side, or WIDTH_FLOOR_US (a difference that small over millions of pixels is no cost: identified as free when its
interval holds zero); one wider is identified as free when the `quiet` condition's interval holds zero within
WIDTH_FLOOR_US and the load's holds zero (what costs nothing without the load gains no work beside it: the load only
slows the texels' reads, which both cases make alike); else refused naming its interval, as is one wholly below zero
where only a cost can be (VRAM against RAM may be either). The T8 texel's rate is its case less the empty frame, its
binds and its palette loads at the rates found; minification's, per texel more than the screen pixels it fills, is
its case less `tiles` and its binds more at the bind's rate. A pair a run before ruling LR-191 did not draw (`tile`,
`align`, `minify`) is reported not measured. The noise of the cases, p99 - p50 of single frames (the median over the
cases), is split: the measurement point (the main thread's clock against the GE's, beside the load), the load (the
GE's clock beside the load against with none) and the GE's own (the GE's clock with no load). Prints, with --toml, the
cost model's [[derive]] entries citing the result keys in style.md's form (`r:<file>:<key>`), for the main loop to
adopt; nothing is written into the specs.

    uv run --locked --project converter python -I tools/rates.py RESULTS [--toml] [--json]

Exit 0 every rate identified, 1 a rate refused, 2 usage, 3 the file or a key missing."""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path

WIDTH_FLOOR_US = 20.0  # an interval this narrow either side identifies a difference however small (about a frame's
# fixed time: a tenth of a percent of a frame's budget)
WIDTH_SHARE = 0.10  # else at most this share of the difference either side
COND = "load"


class RatesError(Exception):
    """A key the result file lacks."""


@dataclass(frozen=True)
class Rate:
    """One rate: its name, value, unit, the cases it is the difference of (minuend, subtrahend), the divisor's name and
    value, its 95% interval in its unit, whether it is identified, and why (or why not)."""

    name: str
    value: float
    unit: str
    cases: tuple[str, str]
    per: str
    divisor: int
    lo: float
    hi: float
    identified: bool
    why: str = ""
    first_us: float | None = None  # what drawing a frame first in its pair added (us; None: a run before LR-191)


@dataclass(frozen=True)
class Pair:
    """A rate's pair as item12.c names it, the rate's name, the divisor's name, the keys whose difference is the divisor
    (or a key that is it), the scale to the unit (1000: us to ns), the unit; `signed`: a rate that may fall below
    zero; `since`: a pair item 12 draws since ruling LR-191 (absent from a run before: not measured)."""

    pair: str
    name: str
    per: str
    divisor: tuple[str, ...]
    scale: float
    unit: str
    signed: bool = False
    since: bool = False


NS = 1000.0
PAIRS = (
    Pair("clear", "clear_ns_px", "px", ("clear.px",), NS, "ns/px"),
    Pair("px", "big_ns_px", "px", ("big.px", "big_half.px"), NS, "ns/px"),
    Pair("tile", "tile_ns_px", "px", ("tiles.px",), NS, "ns/px", since=True),
    Pair("align", "align_ns_px", "px", ("tiles.px",), NS, "ns/px", since=True),
    Pair("bind", "bind_us", "bind", ("rebind.binds", "tiles.binds"), 1.0, "us"),
    Pair("linear", "linear_ns_px", "px", ("tiles.px",), NS, "ns/px"),
    Pair("blend", "blend_ns_px", "px", ("tiles.px",), NS, "ns/px"),
    Pair("cut", "cut_ns_px", "px", ("tiles.px",), NS, "ns/px"),
    Pair("sprite", "sprite_ns", "sprite", ("thin.sprites", "tiles.sprites"), NS, "ns"),
    Pair("clut", "clut_us", "palette load", ("cluts.loads",), 1.0, "us"),
    Pair("copy", "copy_ns_px", "px", ("copy.px",), NS, "ns/px"),
    Pair("vram", "vram_ns_px", "px", ("vram.px",), NS, "ns/px", signed=True),
)
CASES = ("empty", "clear", "big", "big_half", "tiles", "tiles_al", "rebind", "tiles_lin", "tiles_min", "tiles_blend",
         "cut", "thin", "cluts", "t8", "copy", "vram")  # fmt: skip


def read(path: Path) -> dict[str, str]:
    """A result file's key=value lines (a key written twice: its last value)."""
    return dict(x.split("=", 1) for x in path.read_text(encoding="utf-8").splitlines() if "=" in x)


def _get(r: dict[str, str], key: str) -> str:
    k = f"c3.item12.{key}"
    if k not in r:
        raise RatesError(
            f"{k}: missing (item 12 did not write it: a result of the item before lane BENCH2, or cut short)"
        )
    return r[k]


def _int(r: dict[str, str], key: str) -> int:
    return int(_get(r, key))


def clock(r: dict[str, str]) -> str:
    """The clock the PSP's differences are on: `ge` (the GE's own) or `cpu` (the main thread's)."""
    return _get(r, "clock")


def _judge(d: float, lo: float, hi: float, signed: bool) -> tuple[bool, str]:
    half = max(d - lo, hi - d)
    if not signed and hi < 0:
        return False, f"its interval [{lo:g}, {hi:g}] us lies below zero, where only a cost can be"
    if half > max(WIDTH_SHARE * abs(d), WIDTH_FLOOR_US):
        return False, f"its interval [{lo:g}, {hi:g}] us is wider than a tenth of {d:g} us (or {WIDTH_FLOOR_US:g} us)"
    if lo <= 0 <= hi and not signed:
        return True, f"free: its interval [{lo:g}, {hi:g}] us holds zero within {WIDTH_FLOOR_US:g} us"
    return True, ""


def _interval(r: dict[str, str], cond: str, pair: str) -> tuple[float, float, float]:
    key = f"d.{cond}.{pair}"
    return float(_int(r, f"{key}.median")), float(_int(r, f"{key}.lo")), float(_int(r, f"{key}.hi"))


def _free_quietly(r: dict[str, str], p: Pair, lo: float, hi: float) -> str:
    """Why a pair whose interval beside the load is wide is free (empty: it is not): its quiet interval holds zero
    within the floor and its load interval holds zero (see the module text)."""
    if p.signed or not lo <= 0 <= hi:
        return ""
    _, qlo, qhi = _interval(r, "quiet", p.pair)
    if -WIDTH_FLOOR_US <= qlo <= 0 <= qhi <= WIDTH_FLOOR_US:
        return (f"free: with no load its interval [{qlo:g}, {qhi:g}] us holds zero within {WIDTH_FLOOR_US:g} us, "
                f"beside the load [{lo:g}, {hi:g}] us holds zero")  # fmt: skip
    return ""


def _first(r: dict[str, str], pair: str) -> float | None:
    k = f"c3.item12.d.{COND}.{pair}.first_us"
    return float(r[k]) if k in r else None


def _rate(r: dict[str, str], p: Pair) -> Rate:
    key = f"d.{COND}.{p.pair}"
    if p.since and f"c3.item12.{key}.cases" not in r:
        return Rate(p.name, 0.0, p.unit, ("-", "-"), p.per, 0, 0.0, 0.0, False, "not measured (a run before LR-191)")
    a, b = _get(r, f"{key}.cases").split("-")
    d, lo, hi = _interval(r, COND, p.pair)
    divs = [_int(r, k) for k in p.divisor]
    n = divs[0] - divs[1] if len(divs) == 2 else divs[0]
    if n <= 0:
        return Rate(p.name, 0.0, p.unit, (a, b), p.per, n, 0.0, 0.0, False, f"{a} and {b} differ by no {p.per}")
    ok, why = _judge(d, lo, hi, p.signed)
    if not ok and "wider" in why:
        quietly = _free_quietly(r, p, lo, hi)
        ok, why = (True, quietly) if quietly else (ok, why)
    k = p.scale / n
    return Rate(p.name, round(d * k, 3), p.unit, (a, b), p.per, n, round(lo * k, 3), round(hi * k, 3), ok, why,
                _first(r, p.pair))  # fmt: skip


def rates(r: dict[str, str]) -> list[Rate]:
    """The rates, each from its pair (see the module text), the frame's fixed time and the T8 texel's."""
    empty = _int(r, f"{COND}.empty.{clock(r)}_us.p50")
    frame = Rate("frame_us", float(empty), "us", ("empty", "-"), "frame", 1, empty, empty, empty > 0,
                 "" if empty > 0 else "no time")  # fmt: skip
    out = [frame, *(_rate(r, p) for p in PAIRS)]
    got = {x.name: x for x in out}
    bind, clut = got["bind_us"], got["clut_us"]
    less = _int(r, "t8.binds") * bind.value + _int(r, "t8.palettes") * clut.value
    t8 = _less(r, "t8", ("t8", "empty"), (_int(r, "t8.px"), less), bind.identified and clut.identified)
    out.append(t8)
    if f"c3.item12.d.{COND}.minify.cases" not in r:
        out.append(Rate("minify_ns", 0.0, "ns", ("tiles_min", "tiles"), "texel", 0, 0.0, 0.0, False,
                        "not measured (a run before LR-191)"))  # fmt: skip
        return out
    texels = _int(r, "tiles_min.texels") - _int(r, "tiles.texels")
    less = (_int(r, "tiles_min.binds") - _int(r, "tiles.binds")) * bind.value
    out.append(_less(r, "minify", ("tiles_min", "tiles"), (texels, less), bind.identified))
    return out


def _less(r: dict[str, str], pair: str, cases: tuple[str, str], over: tuple[int, float], base_ok: bool) -> Rate:
    """A rate whose pair's difference holds work at rates found too: its median less that work (`over`: the divisor
    and the work, us), per its divisor (t8: per pixel, its binds and palette loads less; minify: per texel more, its
    binds more less)."""
    name, per = ("t8_ns_px", "px") if pair == "t8" else ("minify_ns", "texel")
    unit = "ns/px" if pair == "t8" else "ns"
    n, less = over
    d, lo, hi = _interval(r, COND, pair)
    ok, why = _judge(d, lo, hi, False)
    value = round(NS * (d - less) / n, 3) if n else 0.0
    if not base_ok:
        ok, why = False, "its binds' or palette's rate not identified"
    elif value <= 0:
        ok, why = False, f"its case less the work at the other rates comes out at {value} {unit}"
    lo_v = round(NS * (lo - less) / n, 3) if n else 0.0
    hi_v = round(NS * (hi - less) / n, 3) if n else 0.0
    return Rate(name, value, unit, cases, per, n, lo_v, hi_v, ok, why, _first(r, pair))


def noise(r: dict[str, str]) -> dict[str, int]:
    """p99 - p50 of single frames, the median over the cases but the empty one, per condition and clock, and its split:
    the measurement point (beside the load, the main thread's clock less the GE's), the load (the GE's clock, beside
    the load less with none) and the GE's own (the GE's clock with no load)."""
    out: dict[str, int] = {}
    cases = [c for c in CASES if c != "empty" and f"c3.item12.load.{c}.ge_us.p50" in r]  # a run before LR-191: fewer
    for cond in ("load", "quiet"):
        for c in ("cpu", "ge"):
            spreads = [_int(r, f"{cond}.{case}.{c}_us.p99") - _int(r, f"{cond}.{case}.{c}_us.p50") for case in cases]
            out[f"{cond}_{c}_us"] = round(statistics.median(spreads))
    out["measurement_point_us"] = out["load_cpu_us"] - out["load_ge_us"]
    out["load_us"] = out["load_ge_us"] - out["quiet_ge_us"]
    out["ge_own_us"] = out["quiet_ge_us"]
    return out


def toml(rs: list[Rate], cite: str, clock_name: str = "ge") -> str:
    """The cost model's [[derive]] entries of the identified rates, their inputs the result keys (`r:<cite>:<key>`)."""
    lines = ["# GE rates measured by Check 3 item 12 (rulings LR-162, LR-178, LR-191; tools/rates.py)"]
    for x in rs:
        if not x.identified:
            continue
        if x.why.startswith("free"):
            lines += [f"# rates.{x.name}: {x.why}", ""]
            continue
        if x.name == "frame_us":
            ka = f"r:{cite}:c3.item12.{COND}.empty.{clock_name}_us.p50"
            lines += ["[[derive]]", f'path = "rates.{x.name}"', 'expr = "a"', f'inputs = {{ a = "{ka}" }}', ""]
            continue
        pair = {"t8_ns_px": "t8", "minify_ns": "minify"}.get(x.name) or next(p.pair for p in PAIRS if p.name == x.name)
        kd = f"r:{cite}:c3.item12.d.{COND}.{pair}.median"
        if x.name == "minify_ns":  # less its binds more at the bind's rate, per texel more than its pixels
            lines += [
                "[[derive]]",
                f'path = "rates.{x.name}"',
                'expr = "round(1000 * (d - (b_a - b_b) * bind) / (t_a - t_b), 3)"',
                f'inputs = {{ d = "{kd}", b_a = "r:{cite}:c3.item12.tiles_min.binds", '
                f'b_b = "r:{cite}:c3.item12.tiles.binds", bind = "s:cost-model:rates.bind_us", '
                f't_a = "r:{cite}:c3.item12.tiles_min.texels", t_b = "r:{cite}:c3.item12.tiles.texels" }}',
                "",
            ]
            continue
        if x.name == "t8_ns_px":  # less its binds and its palette loads at the rates above
            lines += [
                "[[derive]]",
                f'path = "rates.{x.name}"',
                'expr = "round(1000 * (d - n_b * bind - n_p * clut) / px, 3)"',
                f'inputs = {{ d = "{kd}", n_b = "r:{cite}:c3.item12.t8.binds", bind = "s:cost-model:rates.bind_us", '
                f'n_p = "r:{cite}:c3.item12.t8.palettes", clut = "s:cost-model:rates.clut_us", '
                f'px = "r:{cite}:c3.item12.t8.px" }}',
                "",
            ]
            continue
        scale = "1000 * " if x.unit.startswith("ns") else ""
        lines += [
            "[[derive]]",
            f'path = "rates.{x.name}"',
            f'expr = "round({scale}d / n, 3)"',
            f'inputs = {{ d = "{kd}", n = {x.divisor} }}  # per {x.per}, 95% [{x.lo}, {x.hi}] {x.unit}',
            "",
        ]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="rates.py", description=__doc__.splitlines()[0])
    p.add_argument("results", help="a Check 3 result file (results/check3_<date>_<time>.txt) with item 12")
    p.add_argument("--toml", action="store_true", help="print the cost model's [[derive]] entries")
    p.add_argument("--json", action="store_true", help="one JSON document")
    try:
        a = p.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    path = Path(a.results)
    if not path.is_file():
        print(f"{path}: missing", file=sys.stderr)
        return 3
    try:
        r = read(path)
        rs = rates(r)
        split = noise(r)
        clock_name = clock(r)
    except RatesError as e:
        print(str(e), file=sys.stderr)
        return 3
    ok = all(x.identified for x in rs)
    if a.json:
        doc = {
            "ok": ok,
            "file": path.name,
            "clock": clock_name,
            "rates": [x.__dict__ | {"cases": list(x.cases)} for x in rs],
            "noise": split,
        }
        print(json.dumps(doc, indent=1))
    else:
        for x in rs:
            state = f"  ({x.why})" if x.identified and x.why else "" if x.identified else f"  NOT IDENTIFIED: {x.why}"
            first = "" if x.first_us is None else f", first frame +{x.first_us:g} us"
            pair = f"{x.cases[0]} - {x.cases[1]} per {x.per}{first}"
            print(f"{x.name} = {x.value} {x.unit} [{x.lo}, {x.hi}] ({pair}){state}")
        print("noise (us, p99 - p50, median over the cases): " + ", ".join(f"{k}={v}" for k, v in split.items()))
        if a.toml:
            print(toml(rs, path.stem, clock_name))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
